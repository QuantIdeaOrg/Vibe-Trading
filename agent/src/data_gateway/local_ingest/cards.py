"""Load, validate, and reconcile per-dataset cards.

A card is the single source of truth for what a dataset looks like: its grain,
primary key, time axis, price caliber, and every column's physical type plus
business meaning. Code must never hard-code column names — it asks a card.

See ``docs/local-data-adapter/08-data-cards.md`` for the field rationale.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .settings import LocalIngestSettings, load_settings

logger = logging.getLogger(__name__)

_REQUIRED_TOP = ("name", "title", "grain", "primary_key", "columns", "caliber")
_REQUIRED_COLUMN = ("name", "dtype", "unit", "nullable", "semantics")


@dataclass(frozen=True)
class ColumnSpec:
    """One column: physical type plus the semantics that type cannot express."""

    name: str
    dtype: str
    unit: str
    nullable: bool
    semantics: str


@dataclass(frozen=True)
class DatasetCard:
    """A dataset contract.

    Attributes:
        name: Dataset identifier, matching the directory name on disk.
        title: Human-readable Chinese title.
        grain: What one row represents — the question every join depends on.
        primary_key: Columns that uniquely identify a row.
        columns: Declared columns in contract order.
        time: Time axis descriptor (``field``/``type``/``format``/``timezone``).
        caliber: Price/volume/amount caliber (``adjustment`` and unit fields).
        pit: Point-in-time availability (``available``/``lag_days``).
        freshness: Cadence and staleness threshold.
        source_strategy: Which upstream serves history vs today.
    """

    name: str
    title: str
    grain: str
    primary_key: list[str]
    columns: list[ColumnSpec]
    time: dict[str, Any]
    caliber: dict[str, Any]
    pit: dict[str, Any] | None = None
    freshness: dict[str, Any] | None = None
    source_strategy: dict[str, str] | None = None
    row_bounds: tuple[int, int] | None = None
    partition_key: str = "trade_date"
    range_mode: bool = False
    dependencies: tuple[str, ...] = ()

    @property
    def column_names(self) -> list[str]:
        """Declared column names, in contract order."""
        return [column.name for column in self.columns]

    def column(self, name: str) -> ColumnSpec | None:
        """Look up one column by name."""
        for column in self.columns:
            if column.name == name:
                return column
        return None


def _parse_row_bounds(raw: Any, *, source: str) -> tuple[int, int] | None:
    """Parse an optional ``row_bounds: [min, max]`` declaration.

    Raises:
        ValueError: When the value is not a two-element numeric pair in order.
    """
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise ValueError(f"{source}: row_bounds must be [min, max]")
    try:
        low, high = int(raw[0]), int(raw[1])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{source}: row_bounds must be integers") from exc
    if low < 0 or high < low:
        raise ValueError(f"{source}: invalid row_bounds {low}..{high}")
    return (low, high)


def _parse_partition_key(raw: Any, *, source: str, columns: list[str]) -> str:
    """Read the directory partition column, defaulting to ``trade_date``.

    The key must be a declared column. DuckDB derives it from the directory name
    via ``hive_partitioning``, so an undeclared key would produce a dataset whose
    partitioning column silently does not exist.

    Raises:
        ValueError: When the key is not declared in ``columns``.
    """
    if not isinstance(raw, dict):
        return "trade_date"
    key = str(raw.get("key") or "trade_date")
    if key not in columns:
        raise ValueError(f"{source}: partition.key {key!r} is not a declared column")
    return key


def _parse_range_mode(raw: Any) -> bool:
    """Whether the dataset is fetched one range at a time rather than per date.

    Event tables (share lockups, dividends) have no "one cross-section per trading
    day" shape, so per-date chunking does not apply: one request covers the whole
    window and the rows are then split across partitions by their own date column.
    """
    if not isinstance(raw, dict):
        return False
    return str(raw.get("mode") or "per_date").strip().lower() == "range"


def _parse_dependencies(raw: Any, *, source: str, name: str) -> tuple[str, ...]:
    """Parse a ``requires: [dataset, ...]`` declaration.

    A dependency encodes "this dataset is meaningless without that one". The only
    current case is ``daily_kline`` → ``adj_factor``: 02 §2.2 铁律 2 requires the
    two to be collected together, so planning refuses to start when the factor
    dataset does not already cover the requested range. That makes the
    "has prices, no factors" half-state unreachable rather than merely discouraged.

    Raises:
        ValueError: When the value is not a list of non-empty strings, repeats a
            name, or references the dataset itself.
    """
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{source}: requires must be a list of dataset names")

    names: list[str] = []
    for item in raw:
        value = str(item).strip()
        if not value:
            raise ValueError(f"{source}: requires contains an empty name")
        if value == name:
            raise ValueError(f"{source}: requires cannot reference itself")
        if value not in names:
            names.append(value)
    return tuple(names)


def _parse_column(raw: Any, *, source: str) -> ColumnSpec:
    """Build a :class:`ColumnSpec`, rejecting incomplete declarations."""
    if not isinstance(raw, dict):
        raise ValueError(f"{source}: column entry must be a mapping, got {type(raw).__name__}")
    missing = [key for key in _REQUIRED_COLUMN if key not in raw]
    if missing:
        raise ValueError(f"{source}: column {raw.get('name')!r} missing {missing}")
    return ColumnSpec(
        name=str(raw["name"]),
        dtype=str(raw["dtype"]),
        unit=str(raw["unit"]),
        nullable=bool(raw["nullable"]),
        semantics=str(raw["semantics"]),
    )


def parse_card(path: Path) -> DatasetCard:
    """Parse and validate one card file.

    Raises:
        ValueError: When required fields are missing, columns are malformed,
            duplicated, or a primary-key column is not declared.
    """
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name}: root must be a mapping")

    missing = [key for key in _REQUIRED_TOP if key not in raw]
    if missing:
        raise ValueError(f"{path.name}: missing required fields {missing}")

    raw_columns = raw["columns"]
    if not isinstance(raw_columns, list) or not raw_columns:
        raise ValueError(f"{path.name}: columns must be a non-empty list")

    columns = [_parse_column(item, source=path.name) for item in raw_columns]
    names = [column.name for column in columns]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ValueError(f"{path.name}: duplicate columns {duplicates}")

    primary_key = [str(key) for key in raw["primary_key"]]
    undeclared = [key for key in primary_key if key not in names]
    if undeclared:
        raise ValueError(f"{path.name}: primary_key references undeclared columns {undeclared}")

    return DatasetCard(
        name=str(raw["name"]),
        title=str(raw["title"]),
        grain=str(raw["grain"]),
        primary_key=primary_key,
        columns=columns,
        time=dict(raw.get("time") or {}),
        caliber=dict(raw["caliber"]),
        pit=dict(raw["pit"]) if isinstance(raw.get("pit"), dict) else None,
        freshness=dict(raw["freshness"]) if isinstance(raw.get("freshness"), dict) else None,
        source_strategy=(
            {str(k): str(v) for k, v in raw["source_strategy"].items()}
            if isinstance(raw.get("source_strategy"), dict)
            else None
        ),
        row_bounds=_parse_row_bounds(raw.get("row_bounds"), source=path.name),
        partition_key=_parse_partition_key(raw.get("partition"), source=path.name, columns=names),
        range_mode=_parse_range_mode(raw.get("partition")),
        dependencies=_parse_dependencies(raw.get("requires"), source=path.name, name=str(raw["name"])),
    )


# Cached by (cards_dir, name) and invalidated on mtime change, so editing a
# card during development is picked up without a restart.
_CACHE: dict[str, tuple[float, DatasetCard]] = {}


def load(
    name: str,
    *,
    settings: LocalIngestSettings | None = None,
    refresh: bool = False,
) -> DatasetCard | None:
    """Load one card, returning ``None`` when absent or invalid.

    Invalid cards are logged rather than raised: a broken card must degrade the
    dataset to "no contract", not crash the metadata endpoint.
    """
    resolved = settings or load_settings()
    path = resolved.cards_dir / f"{name}.yaml"
    if not path.is_file():
        logger.debug("local_ingest: card %s not found at %s", name, path)
        return None

    stamp = path.stat().st_mtime
    key = f"{resolved.cards_dir}|{name}"
    cached = _CACHE.get(key)
    if not refresh and cached is not None and cached[0] == stamp:
        return cached[1]

    try:
        card = parse_card(path)
    except (ValueError, yaml.YAMLError) as exc:
        logger.warning("local_ingest: invalid card %s: %s", path.name, exc)
        return None

    _CACHE[key] = (stamp, card)
    return card


def load_all(
    *,
    settings: LocalIngestSettings | None = None,
    refresh: bool = False,
) -> list[DatasetCard]:
    """Load every card in the cards directory, skipping invalid ones."""
    resolved = settings or load_settings()
    if not resolved.cards_dir.is_dir():
        return []
    cards: list[DatasetCard] = []
    for path in sorted(resolved.cards_dir.glob("*.yaml")):
        card = load(path.stem, settings=resolved, refresh=refresh)
        if card is not None:
            cards.append(card)
    return cards


def diff_against_schema(
    card: DatasetCard,
    actual: list[ColumnSpec],
) -> list[dict[str, str]]:
    """Compare a card with the columns actually present on disk.

    Args:
        card: The declared contract.
        actual: Columns read from a real partition.

    Returns:
        Warning dicts (``code``/``detail``) describing drift; empty when the
        card and the data agree.
    """
    declared = set(card.column_names)
    present = {column.name for column in actual}
    warnings: list[dict[str, str]] = []

    missing = sorted(declared - present)
    if missing:
        warnings.append(
            {
                "code": "columns_missing_on_disk",
                "detail": f"{card.name}: 卡片声明但数据缺失 {missing}",
            }
        )

    extra = sorted(present - declared)
    if extra:
        warnings.append(
            {
                "code": "columns_not_declared",
                "detail": f"{card.name}: 数据存在但卡片未声明 {extra}",
            }
        )

    for column in card.columns:
        found = next((item for item in actual if item.name == column.name), None)
        if found is None:
            continue
        if found.dtype.upper() != column.dtype.upper():
            warnings.append(
                {
                    "code": "dtype_mismatch",
                    "detail": f"{card.name}.{column.name}: 卡片 {column.dtype} / 实际 {found.dtype}",
                }
            )

    return warnings
