"""Write-time validation against a dataset card.

Implements the nine checks from ``docs/local-data-adapter/03-data-contract.md`` §5.
Three of them only fire for OHLC datasets; the rest apply to every dataset.

A violation carries ``fatal`` — fatal ones reject the partition, the others are
recorded as warnings and the write proceeds. That split matters: a plausible row
count that is 20% off is worth knowing about, but refusing to store the day over
it would leave permanent holes.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import pandas as pd

from .cards import DatasetCard

logger = logging.getLogger(__name__)

#: A dataset is treated as OHLC (and therefore subject to price checks) when it
#: declares all four of these columns. ``dragon_tiger`` has ``close`` but no
#: ``open``/``high``/``low``, so it is correctly excluded.
_OHLC_COLUMNS = frozenset({"open", "high", "low", "close"})

#: Fallback row-count band used when a card does not declare ``row_bounds``.
#: Wide on purpose: the check is a warning, and halts/half-days move the count.
_DEFAULT_ROW_BOUNDS = (1, 20_000)

#: Amount unit -> yuan multiplier, used by rule 7. Datasets differ here (tushare
#: reports 千元, Eastmoney 元), so the check must read the card rather than assume.
_AMOUNT_UNIT_TO_YUAN: dict[str, float] = {
    "元": 1.0,
    "千元": 1_000.0,
    "万元": 10_000.0,
    "百万元": 1_000_000.0,
}


@dataclass(frozen=True)
class Violation:
    """One failed check.

    Attributes:
        rule: Stable identifier (``partition_mismatch`` etc.).
        detail: Human-readable explanation, shown in the UI.
        fatal: Whether the partition must be rejected.
    """

    rule: str
    detail: str
    fatal: bool

    def as_dict(self) -> dict[str, object]:
        """Serialize for HTTP responses and job records."""
        return {"rule": self.rule, "detail": self.detail, "fatal": self.fatal}


def is_ohlc(card: DatasetCard) -> bool:
    """Whether the dataset carries OHLC columns and needs price checks."""
    return _OHLC_COLUMNS.issubset(set(card.column_names))


def missing_columns(card: DatasetCard, frame: pd.DataFrame) -> list[str]:
    """Declared columns absent from the frame."""
    return [name for name in card.column_names if name not in frame.columns]


def unexpected_columns(card: DatasetCard, frame: pd.DataFrame) -> list[str]:
    """Frame columns the card does not declare."""
    declared = set(card.column_names)
    return [name for name in frame.columns if name not in declared]


def check_columns(card: DatasetCard, frame: pd.DataFrame) -> list[Violation]:
    """Rule 5: the frame's columns must match the card exactly.

    Extra columns are rejected rather than silently dropped. A stray column now
    means an upstream rename that the card has not caught up with, and dropping
    it would hide the drift until someone queries a missing field months later.
    """
    violations: list[Violation] = []

    missing = missing_columns(card, frame)
    if missing:
        violations.append(
            Violation("columns_mismatch", f"卡片声明但数据缺失：{missing}", True)
        )

    extra = unexpected_columns(card, frame)
    if extra:
        violations.append(
            Violation("columns_mismatch", f"数据存在但卡片未声明：{extra}", True)
        )

    return violations


def validate(
    frame: pd.DataFrame,
    *,
    card: DatasetCard,
    trade_date: str | None = None,
) -> list[Violation]:
    """Run every applicable check.

    Args:
        frame: Rows about to be written, already mapped to the card's columns.
        card: The dataset contract.
        trade_date: The single partition this frame is destined for, or ``None``
            for a range fetch that will be split across partitions afterwards.
            A range fetch cannot satisfy rule 1 by construction, so it is skipped
            there and the split is what guarantees each partition holds one date.

    Returns:
        Violations found; empty means the data is clean. Callers reject the write
        when any violation is fatal (see :func:`has_fatal`).
    """
    violations: list[Violation] = []
    ohlc = is_ohlc(card)

    # --- Rule 5: columns match the card ---
    violations.extend(check_columns(card, frame))

    if frame.empty:
        # Emptiness is handled by the caller as "skip", not "fail", so the
        # remaining content checks have nothing to inspect.
        return violations

    # --- Rule 1: partition consistency (single-date writes only) ---
    # DuckDB derives the partition column from the directory name when reading
    # with hive_partitioning, so a frame carrying a second value would be
    # silently relabelled — every row would come back with the wrong date.
    # The column to check comes from the card: most datasets partition on
    # trade_date, but snapshot datasets use snapshot_date.
    if trade_date is not None:
        key = card.partition_key
        if key in frame.columns:
            distinct = {str(value)[:10] for value in frame[key].dropna().unique()}
            if distinct != {trade_date}:
                violations.append(
                    Violation(
                        "partition_mismatch",
                        f"分区 {trade_date} 但数据包含 {key} {sorted(distinct)}",
                        True,
                    )
                )
        else:
            violations.append(
                Violation("partition_mismatch", f"缺少 {key} 列", True)
            )

    # --- Rule 2: primary key uniqueness ---
    key_columns = [name for name in card.primary_key if name in frame.columns]
    if key_columns:
        duplicated = int(frame.duplicated(subset=key_columns).sum())
        if duplicated:
            violations.append(
                Violation(
                    "duplicate_key",
                    f"主键 {key_columns} 有 {duplicated} 行重复",
                    True,
                )
            )

    # --- Rule 3: OHLC consistency (market datasets only) ---
    if ohlc:
        subset = frame[["open", "high", "low", "close"]].apply(pd.to_numeric, errors="coerce")
        bad = subset[
            (subset["low"] > subset[["open", "close"]].min(axis=1))
            | (subset["high"] < subset[["open", "close"]].max(axis=1))
        ]
        if not bad.empty:
            violations.append(
                Violation("ohlc_inconsistent", f"{len(bad)} 行 high/low 与 open/close 矛盾", True)
            )

    # --- Rule 4: finite values always; non-negative only for OHLC ---
    # Panel datasets legitimately carry negative numbers (net inflow, percentage
    # change), so the sign check is restricted to price/volume/amount datasets.
    # Infinities are never acceptable anywhere.
    numeric = frame.select_dtypes(include="number")
    if not numeric.empty:
        if ohlc:
            # Only price / volume / amount must be non-negative. ``change`` and
            # ``pct_chg`` are signed by definition — a falling stock has both
            # negative — so including them turned every down day into a FATAL.
            signed_by_nature = {"change", "pct_chg"}
            candidates = [
                column for column in numeric.columns if column not in signed_by_nature
            ]
            negative = [
                column for column in candidates if bool((numeric[column] < 0).any())
            ]
            if negative:
                violations.append(
                    Violation("negative_values", f"价格/量/额出现负值：{negative}", True)
                )
        infinite = [
            column
            for column in numeric.columns
            if bool(numeric[column].map(lambda value: isinstance(value, float) and math.isinf(value)).any())
        ]
        if infinite:
            violations.append(
                Violation("infinite_values", f"出现无穷值：{infinite}", True)
            )

    # --- Rule 6: plausible row count (warning only) ---
    low, high = card.row_bounds or _DEFAULT_ROW_BOUNDS
    if not (low <= len(frame) <= high):
        violations.append(
            Violation(
                "row_count",
                f"行数 {len(frame)} 不在卡片声明的 [{low}, {high}]",
                False,
            )
        )

    # --- Rule 7: unit self-check (market datasets only) ---
    if ohlc and {"amount", "close", "vol"}.issubset(frame.columns):
        # amount carries whatever unit the card declares (千元 for tushare), while
        # close × vol × 100 yields yuan. Comparing them directly flagged every row.
        scale = _AMOUNT_UNIT_TO_YUAN.get(
            str(card.caliber.get("amount_unit", "元")).strip(), 1.0
        )
        subset = frame[["amount", "close", "vol"]].apply(pd.to_numeric, errors="coerce").dropna()
        subset = subset[(subset["vol"] > 0) & (subset["close"] > 0)]
        if not subset.empty:
            implied_yuan = subset["close"] * subset["vol"] * 100
            actual_yuan = subset["amount"] * scale
            off = (actual_yuan - implied_yuan).abs() > implied_yuan.abs() * 0.15
            if bool(off.any()):
                violations.append(
                    Violation(
                        "unit_mismatch",
                        f"{int(off.sum())}/{len(subset)} 行 amount(按 {card.caliber.get('amount_unit', '元')} 折元) "
                        f"与 close×vol×100 偏差超 15%",
                        False,
                    )
                )

    # --- Rule 9: price caliber (market datasets only) ---
    # A forward-adjusted series has pre_close == prior close on ex-dates, which
    # erases the dividend gap. Detecting that here is the only chance to stop
    # contamination before it reaches storage.
    if ohlc and "pre_close" in frame.columns and len(frame) > 1:
        ordered = frame.sort_values("trade_date")
        expected_gap = ordered["pre_close"].iloc[1:].to_numpy() - ordered["close"].iloc[:-1].to_numpy()
        if expected_gap.size and bool((expected_gap == 0).all()):
            violations.append(
                Violation(
                    "price_caliber",
                    "pre_close 恒等于前一日 close，疑似前复权价（除权跳空被抹平）",
                    True,
                )
            )

    return violations


def has_fatal(violations: list[Violation]) -> bool:
    """Whether any violation forbids writing the partition."""
    return any(violation.fatal for violation in violations)
