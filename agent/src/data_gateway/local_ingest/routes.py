"""HTTP routes for the local dataset warehouse.

Mounted by ``agent/api_server.py`` via ``register_local_data_routes(app)``.
The host's authentication dependency is resolved from ``sys.modules`` so this
module never imports the server (which would be circular).
"""

from __future__ import annotations

import logging
import sys
from datetime import date
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, status
from pydantic import BaseModel, Field

from . import cards as cards_module
from . import plan as plan_module
from . import reader
from . import run as run_module
from . import scheduling as scheduling_module
from .settings import LocalIngestSettings, load_settings
from .store import IngestStore

logger = logging.getLogger(__name__)


class LocalIngestPlanRequest(BaseModel):
    """A dataset and the date range to plan for."""

    dataset: str = Field(..., min_length=1, max_length=100)
    start_date: str = Field(..., min_length=10, max_length=10, pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(..., min_length=10, max_length=10, pattern=r"^\d{4}-\d{2}-\d{2}$")
    force: bool = False


class LocalIngestCreateRequest(LocalIngestPlanRequest):
    """Plan request plus the scheduling intent."""

    schedule: Literal["manual", "daily"] = "manual"


class LocalAutoRequest(BaseModel):
    """Per-dataset enrollment in the unattended daily job."""

    enabled: bool
    lookback_days: int | None = Field(default=None, ge=1, le=30)


def _stale_days(latest: str | None) -> int | None:
    """Days between *latest* and today, or ``None`` when there is no data."""
    if not latest:
        return None
    try:
        parsed = date.fromisoformat(latest)
    except ValueError:
        return None
    return (date.today() - parsed).days


def _column_payload(column: cards_module.ColumnSpec) -> dict[str, Any]:
    """Serialize one column spec for the UI."""
    return {
        "name": column.name,
        "dtype": column.dtype,
        "unit": column.unit,
        "nullable": column.nullable,
        "semantics": column.semantics,
    }


def _dataset_payload(
    name: str,
    card: cards_module.DatasetCard | None,
    stats: reader.DatasetStats,
    warnings: list[dict[str, str]],
    auto: dict[str, Any],
) -> dict[str, Any]:
    """Merge a card with on-disk statistics into one UI row."""
    payload: dict[str, Any] = {
        "name": name,
        "auto": auto,
        "title": card.title if card else name,
        "grain": card.grain if card else None,
        "primary_key": card.primary_key if card else [],
        "columns": [_column_payload(column) for column in card.columns] if card else [],
        "caliber": card.caliber if card else None,
        "time": card.time if card else None,
        "pit": card.pit if card else None,
        "freshness": card.freshness if card else None,
        "source_strategy": card.source_strategy if card else None,
        "exists": stats.partitions > 0,
        "partitions": stats.partitions,
        "rows": stats.rows,
        "bytes": stats.bytes,
        "first_date": stats.first,
        "latest": stats.latest,
        "stale_days": _stale_days(stats.latest),
        "warnings": warnings,
    }
    if card is None:
        payload["warnings"] = [
            *warnings,
            {
                "code": "card_missing",
                "detail": f"cards/{name}.yaml 不存在，该数据集没有列契约",
            },
        ]
    return payload


def register_local_data_routes(app: FastAPI) -> None:
    """Mount the local dataset routes using the host authentication dependency."""
    host = sys.modules.get("api_server") or sys.modules.get("agent.api_server")
    if host is None:
        raise RuntimeError("register_local_data_routes requires api_server in sys.modules")
    require_auth = host.require_auth

    @app.get("/data/local-datasets", dependencies=[Depends(require_auth)])
    def list_local_datasets(refresh: bool = Query(default=False)) -> dict[str, Any]:
        """List warehouse datasets: cards merged with on-disk statistics.

        Datasets known only from a card (``exists=false``) and datasets present
        only on disk (``card_missing`` warning) are both reported, so the UI can
        distinguish "declared but never collected" from "collected without a
        contract".
        """
        settings: LocalIngestSettings = load_settings()
        root_error = settings.ensure_writable()
        cards = {card.name: card for card in cards_module.load_all(settings=settings, refresh=refresh)}
        on_disk = reader.datasets(settings.dataset_root)

        # Keep the daily-job enrollment table in step with the cards. New rows are
        # seeded disabled: the scheduler flag decides whether the job exists at
        # all, this table decides which datasets it touches.
        store = IngestStore(settings.db_path)
        try:
            store.seed_auto(sorted(cards))
            auto_settings = store.auto_settings()
        finally:
            store.close()

        rows: list[dict[str, Any]] = []
        for name in sorted(set(cards) | set(on_disk)):
            card = cards.get(name)
            stats = reader.stats(name, settings=settings, refresh=refresh)
            warnings: list[dict[str, str]] = []
            if stats.partitions:
                try:
                    actual = reader.schema_from_disk(name, settings=settings)
                    if card is not None and actual:
                        warnings = cards_module.diff_against_schema(card, actual)
                except Exception as exc:  # noqa: BLE001 - drift check is advisory
                    logger.warning("local_ingest: schema drift check failed for %s: %s", name, exc)
                    warnings = [{"code": "schema_unreadable", "detail": f"{name}: {exc}"}]
            auto = auto_settings.get(name, {"enabled": False, "lookback_days": 3})
            rows.append(_dataset_payload(name, card, stats, warnings, auto))

        total_rows = sum(row["rows"] or 0 for row in rows)
        total_bytes = sum(row["bytes"] or 0 for row in rows)
        stale = sum(1 for row in rows if (row["stale_days"] or 0) > 3)

        return {
            "ok": root_error is None,
            "root": str(settings.dataset_root),
            "writable": root_error is None,
            "root_error": root_error,
            "summary": {
                "datasets": len([row for row in rows if row["exists"]]),
                "declared": len(rows),
                "rows": total_rows,
                "bytes": total_bytes,
                "stale": stale,
            },
            "datasets": rows,
        }

    @app.get("/data/local-datasets/{name}/sample", dependencies=[Depends(require_auth)])
    def local_dataset_sample(
        name: str,
        limit: int = Query(default=10, ge=1, le=100),
        trade_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    ) -> dict[str, Any]:
        """Preview real rows paired with the card's declared type/unit/semantics.

        This is what lets a user verify "do these fields mean what the card
        claims", instead of trusting the declaration blindly. Declared and actual
        types are returned side by side so a drifted dataset is visible.
        """
        settings = load_settings()
        try:
            rows, actual, used_date = reader.sample(
                name, limit=limit, trade_date=trade_date, settings=settings
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc

        card = cards_module.load(name, settings=settings)
        actual_by_name = {column.name: column for column in actual}

        if card is not None:
            columns: list[dict[str, Any]] = [
                {
                    "name": column.name,
                    "declared_dtype": column.dtype,
                    "actual_dtype": (
                        actual_by_name[column.name].dtype
                        if column.name in actual_by_name
                        else None
                    ),
                    "unit": column.unit,
                    "semantics": column.semantics,
                    "nullable": column.nullable,
                }
                for column in card.columns
            ]
        else:
            # No card: still show the data, but there is nothing to compare with.
            columns = [
                {
                    "name": column.name,
                    "declared_dtype": None,
                    "actual_dtype": column.dtype,
                    "unit": "",
                    "semantics": "",
                    "nullable": True,
                }
                for column in actual
            ]

        declared = {column["name"] for column in columns}
        return {
            "dataset": name,
            "trade_date": used_date,
            "row_count": len(rows),
            "partition_count": len(reader.partitions(settings.dataset_root, name)),
            "columns": columns,
            "undeclared_columns": sorted(set(actual_by_name) - declared),
            "rows": rows,
        }

    @app.post("/data/local-datasets/{name}/auto", dependencies=[Depends(require_auth)])
    def local_dataset_set_auto(name: str, req: LocalAutoRequest) -> dict[str, Any]:
        """Enroll or remove a dataset from the unattended daily job.

        Records per-dataset intent only. Nothing runs unless
        ``VIBE_TRADING_LOCAL_INGEST_AUTO`` is enabled, which is echoed back so the
        UI can say so instead of leaving an inert-looking switch.
        """
        settings = load_settings()
        if cards_module.load(name, settings=settings) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"cards/{name}.yaml 不存在或格式非法",
            )

        store = IngestStore(settings.db_path)
        try:
            row = store.set_auto(name, enabled=req.enabled, lookback_days=req.lookback_days)
        finally:
            store.close()

        return {
            "ok": True,
            **row,
            "scheduler_enabled": scheduling_module.auto_enabled(),
            "cron": scheduling_module.daily_cron_from_env(),
        }

    @app.get("/data/local-datasets/{name}/gaps", dependencies=[Depends(require_auth)])
    def local_dataset_gaps(
        name: str,
        start_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
        end_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    ) -> dict[str, Any]:
        """Report trading days in range with no local partition.

        The range defaults to *first partition .. today*, not *.. latest
        partition*, so a dataset that quietly stopped updating surfaces a gap
        instead of appearing complete.
        """
        settings = load_settings()
        return plan_module.find_gaps(name, start_date, end_date, settings=settings)

    # --- ingest: plan / create / inspect / cancel -------------------------

    @app.post("/data/local-ingest/plan", dependencies=[Depends(require_auth)])
    def local_ingest_plan(req: LocalIngestPlanRequest) -> dict[str, Any]:
        """Preview a job without creating one.

        Returns the chunk count, how many dates already exist, and every reason
        the run would fail, so the UI can block the start button up front.
        """
        settings = load_settings()
        if req.start_date > req.end_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="start_date must not be after end_date",
            )
        plan = plan_module.build_plan(
            req.dataset,
            req.start_date,
            req.end_date,
            force=req.force,
            settings=settings,
        )
        return {"ok": plan.writable, **plan.as_dict()}

    @app.post("/data/local-ingest/jobs", dependencies=[Depends(require_auth)])
    def local_ingest_create(req: LocalIngestCreateRequest) -> dict[str, Any]:
        """Create a job and start it on a background thread."""
        settings = load_settings()
        if req.start_date > req.end_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="start_date must not be after end_date",
            )

        plan = plan_module.build_plan(
            req.dataset,
            req.start_date,
            req.end_date,
            force=req.force,
            settings=settings,
        )
        if not plan.writable:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"message": "采集计划不可执行", "blockers": plan.blockers},
            )
        if not plan.pending:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="所选区间已全部采集完成（如需重写请设置 force）",
            )

        store = IngestStore(settings.db_path)
        try:
            running = store.running_job()
            if running is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "message": "已有采集任务在运行，请等待完成或取消后再试",
                        "job_id": running.job_id,
                    },
                )
            job_id = store.create_job(
                dataset=req.dataset,
                start_date=req.start_date,
                end_date=req.end_date,
                dates=plan.dates,
                existing=plan.existing,
                blockers=plan.blockers,
                schedule=req.schedule,
            )
        finally:
            store.close()

        run_module.start_in_background(job_id, plan, settings=settings)
        logger.info(
            "local_ingest: queued job %s dataset=%s dates=%d pending=%d",
            job_id,
            req.dataset,
            len(plan.dates),
            len(plan.pending),
        )
        return {"job_id": job_id, "state": "queued", "pending_dates": len(plan.pending)}

    @app.get("/data/local-ingest/jobs", dependencies=[Depends(require_auth)])
    def local_ingest_jobs(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
        """Recent jobs, newest first."""
        settings = load_settings()
        store = IngestStore(settings.db_path)
        try:
            jobs = store.list_jobs(limit=limit)
        finally:
            store.close()
        return {"count": len(jobs), "jobs": [job.as_dict() for job in jobs]}

    @app.get("/data/local-ingest/jobs/{job_id}", dependencies=[Depends(require_auth)])
    def local_ingest_job(job_id: str) -> dict[str, Any]:
        """One job plus its per-date chunk states."""
        settings = load_settings()
        store = IngestStore(settings.db_path)
        try:
            job = store.get_job(job_id)
            if job is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job {job_id}"
                )
            chunks = store.chunk_states(job_id)
        finally:
            store.close()

        failed = sorted(date for date, state in chunks.items() if state == "failed")
        return {
            **job.as_dict(),
            "chunks": chunks,
            "failed_dates": failed,
        }

    @app.post("/data/local-ingest/jobs/{job_id}/cancel", dependencies=[Depends(require_auth)])
    def local_ingest_cancel(job_id: str) -> dict[str, Any]:
        """Mark a job cancelled.

        The worker thread checks this flag between dates; a date mid-flight is
        allowed to finish so no partition is left half-written.
        """
        settings = load_settings()
        store = IngestStore(settings.db_path)
        try:
            job = store.get_job(job_id)
            if job is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job {job_id}"
                )
            if job.state not in {"queued", "running", "paused"}:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"任务状态 {job.state} 不可取消",
                )
            store.mark_job(job_id, state="cancelled")
        finally:
            store.close()
        return {"job_id": job_id, "state": "cancelled"}
