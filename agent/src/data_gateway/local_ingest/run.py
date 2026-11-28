"""Execute a planned ingest job, one trading date at a time.

Dates run sequentially on purpose. A-share sources throttle by IP, and the
cross-section fetch for one day is already a handful of paginated requests — the
wall-clock gain from concurrency is far smaller than the rate-limit risk.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from . import cards as cards_module
from . import contract, fetchers, reader
from .errors import classify, is_retryable
from .plan import Plan, build_plan
from .settings import LocalIngestSettings, load_settings
from .store import IngestStore, JobRow, _now

logger = logging.getLogger(__name__)

_MAX_ATTEMPTS = 3
_BACKOFF_SECONDS = (5, 20)


def partition_path(settings: LocalIngestSettings, dataset: str, trade_date: str) -> Path:
    """Where one date's data belongs."""
    return settings.dataset_root / dataset / f"trade_date={trade_date}" / "part-0000.parquet"


def _align_to_card(frame: pd.DataFrame, card: cards_module.DatasetCard) -> pd.DataFrame:
    """Cast columns to the dtypes the card declares.

    Without this step the storage type is whatever the source happened to
    produce. Eastmoney's ``ACCUM_AMOUNT`` is a whole number, so an undeclared
    ``DOUBLE`` column lands as BIGINT and every later read reports a dtype
    mismatch that is really just a casting omission here.

    ``DATE`` columns are intentionally left alone: the mapper already emits
    ``YYYY-MM-DD`` strings, which DuckDB stores as ``DATE``. Passing a
    ``datetime64`` through would produce ``TIMESTAMP`` instead.
    """
    aligned = frame.copy()
    for column in card.columns:
        if column.name not in aligned.columns:
            continue
        target = column.dtype.upper()
        if target == "DOUBLE":
            aligned[column.name] = pd.to_numeric(
                aligned[column.name], errors="coerce"
            ).astype("float64")
        elif target in {"BIGINT", "INTEGER"}:
            aligned[column.name] = pd.to_numeric(
                aligned[column.name], errors="coerce"
            ).astype("Int64")
        elif target == "VARCHAR":
            aligned[column.name] = aligned[column.name].astype("string")
    return aligned


def _fetch_with_retry(
    dataset: str,
    trade_date: str,
    *,
    card: cards_module.DatasetCard,
) -> tuple[object | None, str | None]:
    """Fetch one date, retrying only transient failures.

    Returns:
        ``(frame, error)``. Exactly one is non-None: ``frame`` for success,
        ``error`` for a terminal failure worth recording on the chunk.
    """
    attempt = 0
    while True:
        attempt += 1
        try:
            return fetchers.fetch(dataset, trade_date, card=card), None
        except NotImplementedError as exc:
            return None, f"contract: {exc}"
        except Exception as exc:  # noqa: BLE001 - classified immediately below
            kind = classify(exc)
            if is_retryable(kind) and attempt < _MAX_ATTEMPTS:
                delay = _BACKOFF_SECONDS[min(attempt - 1, len(_BACKOFF_SECONDS) - 1)]
                logger.info(
                    "local_ingest: %s %s attempt %d failed (%s), retrying in %ss",
                    dataset,
                    trade_date,
                    attempt,
                    kind.value,
                    delay,
                )
                time.sleep(delay)
                continue
            return None, f"{kind.value}: {exc}"


def execute(
    job_id: str,
    plan: Plan,
    *,
    store: IngestStore,
    settings: LocalIngestSettings,
) -> JobRow | None:
    """Run every pending date in *plan*, recording each outcome.

    Args:
        job_id: Job to update.
        plan: The plan produced by :func:`plan.build_plan`.
        store: Open store handed in by the caller (keeps connections per-thread).
        settings: Resolved settings.

    Returns:
        The final job row, or ``None`` when the job vanished.
    """
    card = cards_module.load(plan.dataset, settings=settings)
    if card is None:
        store.mark_job(
            job_id,
            state="failed",
            error=f"cards/{plan.dataset}.yaml 不存在或格式非法",
            finished_at=_now(),
        )
        return store.get_job(job_id)

    store.mark_job(job_id, state="running", started_at=_now())

    for trade_date in plan.pending:
        # Cancellation is cooperative: checked between dates so an in-flight
        # fetch finishes and no partition is ever left half-written.
        current = store.get_job(job_id)
        if current is None or current.state == "cancelled":
            logger.info("local_ingest: job %s cancelled before %s", job_id, trade_date)
            break

        started = time.monotonic()
        frame, fetch_error = _fetch_with_retry(plan.dataset, trade_date, card=card)

        if fetch_error is not None:
            store.finish_chunk(job_id, trade_date, state="failed", error=fetch_error)
            continue

        if frame is None or frame.empty:
            # Empty is not a failure: holidays and half-days legitimately have no
            # rows, and counting them as failures would make `partial` meaningless.
            store.finish_chunk(job_id, trade_date, state="skipped", error="源返回空数据")
            continue

        frame = _align_to_card(frame, card)
        violations = contract.validate(frame, card=card, trade_date=trade_date)
        if contract.has_fatal(violations):
            fatal = [item for item in violations if item.fatal]
            store.finish_chunk(
                job_id,
                trade_date,
                state="failed",
                error="; ".join(f"{item.rule}: {item.detail}" for item in fatal),
            )
            continue

        target = partition_path(settings, plan.dataset, trade_date)
        try:
            written = reader.write_partition(frame, target)
        except Exception as exc:  # noqa: BLE001 - recorded, then the next date runs
            store.finish_chunk(job_id, trade_date, state="failed", error=f"write: {exc}")
            continue

        store.finish_chunk(job_id, trade_date, state="done", rows_written=written)
        logger.info(
            "local_ingest chunk dataset=%s date=%s rows=%d elapsed=%.1fs",
            plan.dataset,
            trade_date,
            written,
            time.monotonic() - started,
        )

    reader.invalidate(plan.dataset)
    job = store.recount(job_id)
    if job is None:
        return None

    final_state = "completed" if job.failed_chunks == 0 else "partial"
    store.mark_job(job_id, state=final_state, finished_at=_now())
    return store.get_job(job_id)


def start_in_background(
    job_id: str,
    plan: Plan,
    *,
    settings: LocalIngestSettings | None = None,
) -> None:
    """Run a job on a daemon thread so the HTTP request returns immediately.

    The thread owns its own store connection: SQLite connections are not safe to
    share across threads, and the request's connection closes when it returns.
    """
    resolved = settings or load_settings()

    def _worker() -> None:
        store: IngestStore | None = None
        try:
            store = IngestStore(resolved.db_path)
            execute(job_id, plan, store=store, settings=resolved)
        except Exception:  # noqa: BLE001 - a crash must not leave the job "running"
            logger.exception("local_ingest: job %s crashed", job_id)
            if store is not None:
                try:
                    store.mark_job(
                        job_id, state="failed", error="内部错误，详见服务端日志", finished_at=_now()
                    )
                except Exception:  # noqa: BLE001
                    logger.exception("local_ingest: could not mark job %s failed", job_id)
        finally:
            if store is not None:
                store.close()

    threading.Thread(target=_worker, name=f"local-ingest-{job_id}", daemon=True).start()


def run_daily_incremental(
    *,
    settings: LocalIngestSettings | None = None,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Collect the recent window for every dataset enrolled in the daily job.

    Zero-argument by contract: it backs ``local_ingest.run_daily`` in the
    scheduler's internal-callable allowlist, which cannot pass parameters. Which
    datasets run, and how far back they look, therefore come from the
    ``local_ingest_auto`` table.

    Recent days are re-checked rather than skipped by date alone. A small overlap
    is cheap (``plan`` skips partitions that already exist) and is what repairs a
    night that failed.

    Args:
        settings: Settings override.
        today: Reference date, injectable for tests.

    Returns:
        One report per dataset, ``state`` among ``completed`` / ``partial`` /
        ``failed`` / ``skipped`` / ``blocked``. The caller decides whether that
        counts as a failed scheduled attempt.
    """
    resolved = settings or load_settings()
    reference = today or date.today()

    store = IngestStore(resolved.db_path)
    try:
        targets = store.auto_targets()
        if not targets:
            logger.info("local_ingest: daily job has no enrolled datasets")
            return []

        # A manual job may already be writing; two writers would race on the same
        # partitions, and the store models one running job by design.
        running = store.running_job()
        if running is not None:
            logger.info(
                "local_ingest: daily job skipped, %s is already running", running.job_id
            )
            return [
                {
                    "dataset": "-",
                    "state": "skipped",
                    "reason": f"job {running.job_id} is running",
                }
            ]

        reports: list[dict[str, Any]] = []
        for target in targets:
            dataset = str(target["dataset"])
            lookback = int(target["lookback_days"])
            start = (reference - timedelta(days=lookback)).isoformat()
            end = reference.isoformat()

            plan = build_plan(dataset, start, end, settings=resolved)
            if not plan.writable:
                reports.append({"dataset": dataset, "state": "blocked", "blockers": plan.blockers})
                continue
            if not plan.pending:
                reports.append({"dataset": dataset, "state": "skipped", "reason": "already current"})
                continue

            job_id = store.create_job(
                dataset=dataset,
                start_date=start,
                end_date=end,
                dates=plan.dates,
                existing=plan.existing,
                blockers=plan.blockers,
                schedule="daily",
            )
            job = execute(job_id, plan, store=store, settings=resolved)
            reports.append(
                {
                    "dataset": dataset,
                    "job_id": job_id,
                    "state": job.state if job is not None else "failed",
                    "rows": job.rows_written if job is not None else 0,
                }
            )
            logger.info(
                "local_ingest: daily %s -> %s (%s rows)",
                dataset,
                reports[-1]["state"],
                reports[-1]["rows"],
            )
        return reports
    finally:
        store.close()
