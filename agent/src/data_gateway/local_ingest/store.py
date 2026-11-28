"""SQLite persistence for ingest jobs and their per-date chunks.

Stored per date rather than as a single progress ratio so that resuming knows
*which* date failed. A job that finished 241 of 244 dates is repairable; one that
reports "98.8% done" is not.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS local_ingest_jobs (
  job_id        TEXT PRIMARY KEY,
  dataset       TEXT NOT NULL,
  start_date    TEXT NOT NULL,
  end_date      TEXT NOT NULL,
  interval      TEXT NOT NULL DEFAULT '1D',
  schedule      TEXT NOT NULL DEFAULT 'manual',
  state         TEXT NOT NULL,
  total_chunks  INTEGER NOT NULL DEFAULT 0,
  done_chunks   INTEGER NOT NULL DEFAULT 0,
  skipped_chunks INTEGER NOT NULL DEFAULT 0,
  failed_chunks INTEGER NOT NULL DEFAULT 0,
  rows_written  INTEGER NOT NULL DEFAULT 0,
  blockers_json TEXT,
  error         TEXT,
  created_at    TEXT NOT NULL,
  started_at    TEXT,
  finished_at   TEXT
);

CREATE TABLE IF NOT EXISTS local_ingest_chunks (
  job_id       TEXT NOT NULL,
  trade_date   TEXT NOT NULL,
  state        TEXT NOT NULL,
  rows_written INTEGER NOT NULL DEFAULT 0,
  attempts     INTEGER NOT NULL DEFAULT 0,
  error        TEXT,
  updated_at   TEXT NOT NULL,
  PRIMARY KEY (job_id, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_local_chunks_state
  ON local_ingest_chunks (job_id, state);

-- Which datasets the unattended daily job collects, and how far back it looks.
-- Deliberately separate from the scheduler's env flag: that flag decides whether
-- the job exists, this table decides what it touches.
CREATE TABLE IF NOT EXISTS local_ingest_auto (
  dataset       TEXT PRIMARY KEY,
  enabled       INTEGER NOT NULL DEFAULT 0,
  lookback_days INTEGER NOT NULL DEFAULT 3,
  updated_at    TEXT NOT NULL
);
"""

#: Job lifecycle. ``partial`` means "some dates failed, the rest are usable".
JOB_STATES = ("queued", "running", "paused", "completed", "partial", "failed", "cancelled")
CHUNK_STATES = ("pending", "running", "done", "skipped", "failed")


def _now() -> str:
    """UTC timestamp in ISO-8601 seconds."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_job_id() -> str:
    """A sortable job id: ``ing_<utc-stamp>_<8 hex>``."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"ing_{stamp}_{uuid.uuid4().hex[:8]}"


@dataclass
class JobRow:
    """One ingest job as stored."""

    job_id: str
    dataset: str
    start_date: str
    end_date: str
    state: str
    total_chunks: int
    done_chunks: int
    skipped_chunks: int
    failed_chunks: int
    rows_written: int
    error: str | None
    created_at: str
    started_at: str | None
    finished_at: str | None
    blockers: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        """Serialize for HTTP responses."""
        return {
            "job_id": self.job_id,
            "dataset": self.dataset,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "state": self.state,
            "total_chunks": self.total_chunks,
            "done_chunks": self.done_chunks,
            "skipped_chunks": self.skipped_chunks,
            "failed_chunks": self.failed_chunks,
            "rows_written": self.rows_written,
            "error": self.error,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "blockers": self.blockers,
        }


def _row_to_job(row: sqlite3.Row) -> JobRow:
    """Build a :class:`JobRow` from a mapped row."""
    raw_blockers = row["blockers_json"]
    try:
        blockers = json.loads(raw_blockers) if raw_blockers else []
    except json.JSONDecodeError:
        blockers = []
    return JobRow(
        job_id=row["job_id"],
        dataset=row["dataset"],
        start_date=row["start_date"],
        end_date=row["end_date"],
        state=row["state"],
        total_chunks=row["total_chunks"],
        done_chunks=row["done_chunks"],
        skipped_chunks=row["skipped_chunks"],
        failed_chunks=row["failed_chunks"],
        rows_written=row["rows_written"],
        error=row["error"],
        created_at=row["created_at"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        blockers=blockers,
    )


class IngestStore:
    """Thin SQLite wrapper. Persistence only — no business decisions live here."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), timeout=15)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        """Close the underlying connection."""
        self._conn.close()

    # --- jobs -------------------------------------------------------------

    def create_job(
        self,
        *,
        dataset: str,
        start_date: str,
        end_date: str,
        dates: list[str],
        existing: set[str],
        blockers: list[dict[str, Any]],
        schedule: str = "manual",
    ) -> str:
        """Create a job plus one chunk row per date.

        Args:
            dataset: Dataset name.
            start_date: Requested lower bound.
            end_date: Requested upper bound.
            dates: Every trading date in range.
            existing: Dates whose partition already exists (marked ``skipped``).
            blockers: Plan blockers recorded with the job for later inspection.
            schedule: ``manual`` or ``daily``.

        Returns:
            The new job id.
        """
        job_id = new_job_id()
        now = _now()
        with self._conn:
            self._conn.execute(
                "INSERT INTO local_ingest_jobs "
                "(job_id, dataset, start_date, end_date, state, total_chunks, "
                " skipped_chunks, blockers_json, created_at) "
                "VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?)",
                (
                    job_id,
                    dataset,
                    start_date,
                    end_date,
                    len(dates),
                    len([date for date in dates if date in existing]),
                    json.dumps(blockers, ensure_ascii=False) if blockers else None,
                    now,
                ),
            )
            self._conn.executemany(
                "INSERT INTO local_ingest_chunks (job_id, trade_date, state, updated_at) "
                "VALUES (?, ?, ?, ?)",
                [
                    (job_id, date, "skipped" if date in existing else "pending", now)
                    for date in dates
                ],
            )
        return job_id

    def get_job(self, job_id: str) -> JobRow | None:
        """Fetch one job, or ``None`` when unknown."""
        row = self._conn.execute(
            "SELECT * FROM local_ingest_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        return _row_to_job(row) if row else None

    def list_jobs(self, *, limit: int = 50) -> list[JobRow]:
        """Recent jobs, newest first."""
        rows = self._conn.execute(
            "SELECT * FROM local_ingest_jobs ORDER BY created_at DESC LIMIT ?",
            (max(1, min(int(limit), 200)),),
        ).fetchall()
        return [_row_to_job(row) for row in rows]

    def running_job(self) -> JobRow | None:
        """The single job currently running, if any."""
        row = self._conn.execute(
            "SELECT * FROM local_ingest_jobs WHERE state = 'running' LIMIT 1"
        ).fetchone()
        return _row_to_job(row) if row else None

    def mark_job(self, job_id: str, **fields: Any) -> None:
        """Update job columns by name.

        Raises:
            ValueError: When *fields* names an unknown column.
        """
        allowed = {
            "state",
            "started_at",
            "finished_at",
            "error",
            "rows_written",
            "done_chunks",
            "skipped_chunks",
            "failed_chunks",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"unknown job fields: {sorted(unknown)}")
        if not fields:
            return
        clause = ", ".join(f"{name} = ?" for name in fields)
        with self._conn:
            self._conn.execute(
                f"UPDATE local_ingest_jobs SET {clause} WHERE job_id = ?",
                [*fields.values(), job_id],
            )

    # --- chunks -----------------------------------------------------------

    def pending_dates(self, job_id: str) -> list[str]:
        """Dates still awaiting an attempt, ascending."""
        rows = self._conn.execute(
            "SELECT trade_date FROM local_ingest_chunks "
            "WHERE job_id = ? AND state IN ('pending', 'failed') ORDER BY trade_date",
            (job_id,),
        ).fetchall()
        return [row["trade_date"] for row in rows]

    def chunk_states(self, job_id: str) -> dict[str, str]:
        """Map of date -> state for one job."""
        rows = self._conn.execute(
            "SELECT trade_date, state FROM local_ingest_chunks WHERE job_id = ?",
            (job_id,),
        ).fetchall()
        return {row["trade_date"]: row["state"] for row in rows}

    def finish_chunk(
        self,
        job_id: str,
        trade_date: str,
        *,
        state: str,
        rows_written: int = 0,
        error: str | None = None,
    ) -> None:
        """Record a chunk's terminal state and refresh the job counters.

        The recount runs per chunk on purpose. Tracking increments instead would
        double-count whenever a chunk is retried, and a single ``GROUP BY`` over
        one job's chunks is cheap enough that correctness wins. Without it the
        header stays at ``0/N`` for the whole run and only jumps at the end,
        which makes a long job look stuck.
        """
        if state not in CHUNK_STATES:
            raise ValueError(f"unknown chunk state {state!r}")
        with self._conn:
            self._conn.execute(
                "UPDATE local_ingest_chunks "
                "SET state = ?, rows_written = ?, error = ?, attempts = attempts + 1, updated_at = ? "
                "WHERE job_id = ? AND trade_date = ?",
                (state, rows_written, error, _now(), job_id, trade_date),
            )
        self.recount(job_id)

    # --- daily-job enrollment ---------------------------------------------

    def auto_settings(self) -> dict[str, dict[str, Any]]:
        """Enrollment rows keyed by dataset, including disabled ones."""
        rows = self._conn.execute(
            "SELECT dataset, enabled, lookback_days FROM local_ingest_auto"
        ).fetchall()
        return {
            row["dataset"]: {
                "enabled": bool(row["enabled"]),
                "lookback_days": int(row["lookback_days"]),
            }
            for row in rows
        }

    def auto_targets(self) -> list[dict[str, Any]]:
        """Datasets the daily job should collect, sorted for stable runs."""
        rows = self._conn.execute(
            "SELECT dataset, lookback_days FROM local_ingest_auto "
            "WHERE enabled = 1 ORDER BY dataset"
        ).fetchall()
        return [
            {"dataset": row["dataset"], "lookback_days": int(row["lookback_days"])}
            for row in rows
        ]

    def set_auto(
        self,
        dataset: str,
        *,
        enabled: bool,
        lookback_days: int | None = None,
    ) -> dict[str, Any]:
        """Upsert one dataset's enrollment.

        Args:
            dataset: Dataset name.
            enabled: Whether the daily job should collect it.
            lookback_days: Days to re-check each run, clamped to 1–30. Omitted
                values keep the existing setting (3 on first insert). A small
                lookback is intentional: re-checking recent days is cheap and
                repairs gaps left by a failed night.

        Returns:
            The stored row.
        """
        current = self._conn.execute(
            "SELECT lookback_days FROM local_ingest_auto WHERE dataset = ?", (dataset,)
        ).fetchone()
        fallback = int(current["lookback_days"]) if current is not None else 3
        days = max(1, min(int(fallback if lookback_days is None else lookback_days), 30))

        with self._conn:
            self._conn.execute(
                "INSERT INTO local_ingest_auto (dataset, enabled, lookback_days, updated_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(dataset) DO UPDATE SET "
                "enabled = excluded.enabled, "
                "lookback_days = excluded.lookback_days, "
                "updated_at = excluded.updated_at",
                (dataset, 1 if enabled else 0, days, _now()),
            )
        return {"dataset": dataset, "enabled": enabled, "lookback_days": days}

    def seed_auto(self, datasets: list[str], *, lookback_days: int = 3) -> int:
        """Insert a default enrollment row for datasets that have none.

        Rows are seeded **disabled**. The env flag decides whether the job is
        seeded at all; this switch decides which datasets it touches. Seeding
        enabled would let a fresh install begin writing unattended on day one.

        Returns:
            Number of rows inserted.
        """
        inserted = 0
        now = _now()
        days = max(1, min(int(lookback_days), 30))
        with self._conn:
            for dataset in datasets:
                cursor = self._conn.execute(
                    "INSERT OR IGNORE INTO local_ingest_auto "
                    "(dataset, enabled, lookback_days, updated_at) VALUES (?, 0, ?, ?)",
                    (dataset, days, now),
                )
                inserted += cursor.rowcount
        return inserted

    def recount(self, job_id: str) -> JobRow | None:
        """Recompute job counters from chunk rows and persist them.

        Counters are derived rather than incremented so that a crashed run can
        never leave the header disagreeing with the chunks.
        """
        rows = self._conn.execute(
            "SELECT state, COUNT(*) AS total, COALESCE(SUM(rows_written), 0) AS rows "
            "FROM local_ingest_chunks WHERE job_id = ? GROUP BY state",
            (job_id,),
        ).fetchall()
        by_state = {row["state"]: row["total"] for row in rows}
        total_rows = sum(int(row["rows"]) for row in rows)
        with self._conn:
            self._conn.execute(
                "UPDATE local_ingest_jobs SET done_chunks = ?, skipped_chunks = ?, "
                "failed_chunks = ?, rows_written = ? WHERE job_id = ?",
                (
                    by_state.get("done", 0),
                    by_state.get("skipped", 0),
                    by_state.get("failed", 0),
                    total_rows,
                    job_id,
                ),
            )
        return self.get_job(job_id)
