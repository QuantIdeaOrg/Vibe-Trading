"""DuckDB access to the own Parquet warehouse.

This module is the only place that talks to DuckDB. Everything else (planner,
runner, routes) goes through here, so the storage engine stays swappable and
query correctness lives in one file.

Partition layout: ``<root>/<dataset>/trade_date=YYYY-MM-DD/part-*.parquet``.
``hive_partitioning=true`` lets DuckDB derive ``trade_date`` from the directory
name and push date predicates down to partition pruning.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import duckdb
import pandas as pd

from . import cards as cards_module
from .cards import ColumnSpec
from .settings import LocalIngestSettings, load_settings

logger = logging.getLogger(__name__)

_STATS_TTL_SECONDS = 300
_stats_cache: dict[str, tuple[float, "DatasetStats"]] = {}


@dataclass(frozen=True)
class DatasetStats:
    """Physical footprint and coverage of one dataset on disk."""

    name: str
    partitions: int
    first: str | None
    latest: str | None
    rows: int | None
    bytes: int


def dataset_root(settings: LocalIngestSettings) -> Path:
    """Return the warehouse root."""
    return settings.dataset_root


def datasets(root: Path) -> list[str]:
    """List dataset directories present on disk.

    Entries starting with ``_`` or ``.`` are skipped so that ``_archive`` and
    temporary probe files never register as datasets.
    """
    if not root.is_dir():
        return []
    names = [
        entry.name
        for entry in root.iterdir()
        if entry.is_dir() and not entry.name.startswith(("_", "."))
    ]
    return sorted(names)


def partitions(root: Path, dataset: str, partition: str = "trade_date") -> list[str]:
    """List the partition values present for one dataset, ascending.

    Args:
        root: Warehouse root.
        dataset: Dataset name.
        partition: Partition column; ``trade_date`` unless the card says otherwise.
    """
    base = root / dataset
    if not base.is_dir():
        return []
    prefix = f"{partition}="
    dates: list[str] = []
    for entry in base.iterdir():
        if not entry.is_dir() or not entry.name.startswith(prefix):
            continue
        value = entry.name.split("=", 1)[1]
        if value:
            dates.append(value)
    return sorted(dates)


def partition_key(
    dataset: str,
    *,
    settings: LocalIngestSettings | None = None,
) -> str:
    """Resolve the directory partition column from the dataset's card.

    Most datasets partition on ``trade_date``. Event tables (share lockups) use
    their own date column instead, because their rows are not a daily
    cross-section. Falls back to ``trade_date`` when no card exists, which matches
    every dataset written before partitioning became configurable.
    """
    resolved = settings or load_settings()
    card = cards_module.load(dataset, settings=resolved)
    return card.partition_key if card is not None else "trade_date"


def glob_for(root: Path, dataset: str, partition: str = "trade_date") -> str:
    """Build a forward-slash glob so DuckDB parses it correctly on Windows."""
    return f"{(root / dataset).as_posix()}/{partition}=*/*.parquet"


def _dir_bytes(path: Path) -> int:
    """Total size of all files under *path* in bytes."""
    if not path.is_dir():
        return 0
    total = 0
    for file in path.rglob("*"):
        if file.is_file():
            try:
                total += file.stat().st_size
            except OSError:
                continue
    return total


def _connect() -> duckdb.DuckDBPyConnection:
    """Open an in-memory DuckDB connection (parquet reads need no catalog)."""
    return duckdb.connect(database=":memory:")


def stats(
    dataset: str,
    *,
    settings: LocalIngestSettings | None = None,
    refresh: bool = False,
) -> DatasetStats:
    """Return partitions, row count, byte size and date coverage.

    ``COUNT(*)`` reads Parquet row-group metadata rather than row data, but it
    still costs 1–3s per dataset with thousands of partitions, so the result is
    cached for :data:`_STATS_TTL_SECONDS`.
    """
    resolved = settings or load_settings()
    key = f"{resolved.dataset_root}|{dataset}"
    now = time.monotonic()
    cached = _stats_cache.get(key)
    if not refresh and cached is not None and (now - cached[0]) < _STATS_TTL_SECONDS:
        return cached[1]

    key = partition_key(dataset, settings=resolved)
    dates = partitions(resolved.dataset_root, dataset, key)
    rows: int | None = None
    if dates:
        try:
            with _connect() as con:
                rows = int(
                    con.execute(
                        "SELECT COUNT(*) FROM read_parquet(?, hive_partitioning=true)",
                        [glob_for(resolved.dataset_root, dataset, key)],
                    ).fetchone()[0]
                )
        except Exception as exc:  # noqa: BLE001 - stats are advisory, never fatal
            logger.warning("local_ingest: COUNT(*) failed for %s: %s", dataset, exc)

    result = DatasetStats(
        name=dataset,
        partitions=len(dates),
        first=dates[0] if dates else None,
        latest=dates[-1] if dates else None,
        rows=rows,
        bytes=_dir_bytes(resolved.dataset_root / dataset),
    )
    _stats_cache[key] = (now, result)
    return result


def invalidate(dataset: str | None = None) -> None:
    """Drop cached statistics, for one dataset or all of them."""
    if dataset is None:
        _stats_cache.clear()
        return
    for key in [key for key in _stats_cache if key.endswith(f"|{dataset}")]:
        _stats_cache.pop(key, None)


def read(
    dataset: str,
    start: str | None = None,
    end: str | None = None,
    *,
    codes: list[str] | None = None,
    code_column: str = "stock_code",
    columns: list[str] | None = None,
    limit: int | None = None,
    settings: LocalIngestSettings | None = None,
) -> pd.DataFrame:
    """Read a dataset for a date range.

    Args:
        dataset: Dataset name (directory under the warehouse root).
        start: Inclusive lower bound on the partition date (``YYYY-MM-DD``).
        end: Inclusive upper bound on the partition date.
        codes: Optional ``stock_code`` filter, pushed into the query. Selecting a
            handful of symbols out of a whole-market dataset is the normal case
            for the backtest loader, and filtering after the fact would read
            hundreds of thousands of irrelevant rows to throw them away.
        columns: Optional projection; ``None`` selects every column.
        limit: Optional row cap applied after ordering.
        settings: Settings override (defaults to the environment).

    Returns:
        A DataFrame ordered by the partition date; empty when the dataset is
        absent or the range has no partitions.

    Raises:
        ValueError: When *columns* names a column the dataset does not declare.
    """
    resolved = settings or load_settings()
    key = partition_key(dataset, settings=resolved)
    if not partitions(resolved.dataset_root, dataset, key):
        return pd.DataFrame()

    projection = "*" if not columns else ", ".join(f'"{name}"' for name in columns)
    clauses: list[str] = []
    params: list[object] = [glob_for(resolved.dataset_root, dataset, key)]

    if start:
        clauses.append(f"{key} >= ?")
        params.append(start)
    if end:
        clauses.append(f"{key} <= ?")
        params.append(end)
    if codes:
        placeholders = ", ".join("?" for _ in codes)
        clauses.append(f"{code_column} IN ({placeholders})")
        params.extend(codes)

    sql = f"SELECT {projection} FROM read_parquet(?, hive_partitioning=true)"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += f" ORDER BY {key}"
    if limit:
        sql += f" LIMIT {int(limit)}"

    with _connect() as con:
        frame = con.execute(sql, params).df()

    if columns:
        missing = [name for name in columns if name not in frame.columns]
        if missing:
            raise ValueError(f"{dataset}: columns not present in data: {missing}")
    return frame


def write_partition(
    frame: pd.DataFrame,
    target: Path,
    *,
    compression: str = "zstd",
) -> int:
    """Atomically write one partition, using DuckDB rather than pyarrow.

    The project does not ship ``pyarrow``/``fastparquet``, so ``DataFrame.to_parquet``
    is unavailable. DuckDB writes Parquet natively and is the same engine used for
    reads, which also guarantees identical type round-tripping.

    The frame is first written to a sibling ``.tmp-<uuid>`` file and then renamed,
    so a crash can never leave a half-written partition that DuckDB would happily
    read as truncated data (see ``03 §1``).

    Args:
        frame: Rows belonging to exactly one ``trade_date``.
        target: Final ``part-*.parquet`` path.
        compression: DuckDB compression codec; ``zstd`` matches the project default.

    Returns:
        Number of rows written.

    Raises:
        ValueError: When *frame* is empty (empty partitions must never be created).
    """
    if frame.empty:
        raise ValueError(f"refusing to write an empty partition to {target}")

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".tmp-{uuid4().hex}")
    # DuckDB interpolates the path into SQL, so escape single quotes defensively.
    escaped = tmp.as_posix().replace("'", "''")

    try:
        with _connect() as con:
            con.register("_frame", frame)
            con.execute(
                f"COPY (SELECT * FROM _frame) TO '{escaped}' "
                f"(FORMAT PARQUET, COMPRESSION {compression.upper()})"
            )
        tmp.replace(target)
    finally:
        if tmp.exists():
            tmp.unlink()

    return len(frame)


def schema_from_disk(
    dataset: str,
    *,
    settings: LocalIngestSettings | None = None,
) -> list[ColumnSpec]:
    """Read one partition's footer to discover concrete column types.

    Returns:
        Column specs with empty ``unit``/``semantics`` (those live only in the
        card), suitable for :func:`cards.diff_against_schema`.
    """
    resolved = settings or load_settings()
    key = partition_key(dataset, settings=resolved)
    if not partitions(resolved.dataset_root, dataset, key):
        return []

    with _connect() as con:
        rows = con.execute(
            "DESCRIBE SELECT * FROM read_parquet(?, hive_partitioning=true) LIMIT 0",
            [glob_for(resolved.dataset_root, dataset, key)],
        ).fetchall()

    return [
        ColumnSpec(
            name=str(row[0]),
            dtype=str(row[1]),
            unit="",
            nullable=True,
            semantics="",
        )
        for row in rows
    ]


def _json_safe(value: Any) -> Any:
    """Convert a pandas/numpy scalar into something ``json.dumps`` accepts.

    A NULL is returned as ``None`` rather than ``"NaN"`` or ``0`` — the card's
    ``semantics`` may say "NULL = 未披露", and turning it into zero would make the
    preview lie about the data.
    """
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        # pd.isna raises on non-scalar containers; those are not expected here.
        pass
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()[:10]
    if isinstance(value, (bool, int, float, str)):
        return value
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return item()
        except (AttributeError, ValueError):
            return str(value)
    return str(value)


def sample(
    dataset: str,
    *,
    limit: int = 10,
    trade_date: str | None = None,
    settings: LocalIngestSettings | None = None,
) -> tuple[list[dict[str, Any]], list[ColumnSpec], str | None]:
    """Read a handful of real rows so the UI can verify the card against the data.

    Defaults to the newest partition: that is the one a user is most likely
    looking at when asking "does this look right".

    Args:
        dataset: Dataset name.
        limit: Row cap (1–100).
        trade_date: Partition to read; newest when omitted.
        settings: Settings override.

    Returns:
        ``(rows, actual_columns, trade_date)``. ``trade_date`` is ``None`` when
        the dataset has no partitions; ``rows`` is then empty.

    Raises:
        ValueError: When *trade_date* names a partition that does not exist.
    """
    resolved = settings or load_settings()
    key = partition_key(dataset, settings=resolved)
    dates = partitions(resolved.dataset_root, dataset, key)
    if not dates:
        return [], [], None

    target = trade_date or dates[-1]
    if target not in dates:
        raise ValueError(f"{dataset}: no partition for {key}={target}")

    # Scope the read to this one partition. Reading the whole dataset glob makes
    # DuckDB unify schemas across partitions and report the merged dtype instead
    # of what this partition actually stores — which hides exactly the drift the
    # preview exists to surface.
    day_glob = (
        f"{(resolved.dataset_root / dataset / f'{key}={target}').as_posix()}/*.parquet"
    )
    with _connect() as con:
        frame = con.execute(
            "SELECT * FROM read_parquet(?, hive_partitioning=true) LIMIT ?",
            [day_glob, max(1, min(int(limit), 100))],
        ).df()
        described = con.execute(
            "DESCRIBE SELECT * FROM read_parquet(?, hive_partitioning=true) LIMIT 0",
            [day_glob],
        ).fetchall()

    columns = [
        ColumnSpec(name=str(row[0]), dtype=str(row[1]), unit="", nullable=True, semantics="")
        for row in described
    ]
    rows = [
        {key: _json_safe(value) for key, value in record.items()}
        for record in frame.to_dict(orient="records")
    ]
    return rows, columns, target
