"""Per-stock money flow from the local warehouse, as wide panels.

The sibling of :mod:`backtest.loaders.valuation_loader`, with one structural
difference: valuation is fetched from tushare on demand, money flow is read from
the self-collected warehouse (``~/.vibe-trading/datasets/local/moneyflow``).

Why this matters for factor work: without it, every factor can only see prices
and fundamentals — a space the 429 factors already in the zoo cover thoroughly.
The sixteen buy/sell tiers are the one input the warehouse has and the panel did
not, so they are what makes a factor search find anything new.

**Point-in-time**: money flow is published after the close of the session it
describes. It is therefore usable on the *same* bar as ``close`` — no filing lag
and no ``.shift(1)``, unlike ``fund:`` fields which arrive days later.
"""

from __future__ import annotations

import logging
from typing import Any, Iterable

import pandas as pd

logger = logging.getLogger(__name__)

#: Declarable ``mf:`` fields. Kept explicit rather than derived from the card so
#: a typo in a factor's ``columns_required`` fails here instead of silently
#: producing an all-NaN column.
MONEY_FLOW_FIELDS: tuple[str, ...] = (
    "buy_sm_vol",
    "buy_sm_amount",
    "sell_sm_vol",
    "sell_sm_amount",
    "buy_md_vol",
    "buy_md_amount",
    "sell_md_vol",
    "sell_md_amount",
    "buy_lg_vol",
    "buy_lg_amount",
    "sell_lg_vol",
    "sell_lg_amount",
    "buy_elg_vol",
    "buy_elg_amount",
    "sell_elg_vol",
    "sell_elg_amount",
    "main_net",
)

#: Column that identifies the instrument in the moneyflow dataset.
_CODE_COLUMN = "stock_code"

#: Column that identifies the session.
_DATE_COLUMN = "trade_date"


def _validate_fields(fields: Iterable[str]) -> list[str]:
    """Deduplicate and validate requested fields.

    Args:
        fields: Field names without the ``mf:`` prefix.

    Returns:
        De-duplicated list, preserving first-seen order.

    Raises:
        ValueError: If any field is outside :data:`MONEY_FLOW_FIELDS`.
    """
    allowed = set(MONEY_FLOW_FIELDS)
    requested = list(dict.fromkeys(str(field).strip() for field in fields))
    unknown = [field for field in requested if field not in allowed]
    if unknown:
        raise ValueError(
            f"unknown money-flow field(s) {unknown}; "
            f"available: {sorted(allowed)}"
        )
    return requested


def _empty_frame(index: pd.Index | None, columns: list[str]) -> pd.DataFrame:
    """Build an all-NaN frame with the panel's own axes."""
    if index is None:
        return pd.DataFrame(columns=columns, dtype="float64")
    return pd.DataFrame(index=index, columns=columns, dtype="float64")


def load_moneyflow_panel(
    *,
    symbols: list[str],
    fields: Iterable[str],
    start: str,
    end: str,
    index: pd.Index | None = None,
    settings: Any = None,
) -> dict[str, pd.DataFrame]:
    """Read money flow from the warehouse and pivot each field to a wide frame.

    Args:
        symbols: Instrument codes (``000001.SZ``) to keep.
        fields: Field names without the ``mf:`` prefix.
        start: Inclusive start date (``YYYY-MM-DD``).
        end: Inclusive end date.
        index: Target DatetimeIndex (usually ``close.index``). When given, each
            frame is reindexed onto it so the caller can assign straight into the
            panel without an alignment step.
        settings: Settings override forwarded to the reader.

    Returns:
        ``{field: DataFrame}`` with ``index=交易日``, ``columns=代码``. Every
        requested field is present; a field with no rows yields an all-NaN frame
        rather than a missing key, so callers can index unconditionally.

    Raises:
        ValueError: If a requested field is not a known money-flow column.
    """
    resolved_fields = _validate_fields(fields)
    columns = list(dict.fromkeys(symbols))

    if not resolved_fields or not columns:
        return {field: _empty_frame(index, columns) for field in resolved_fields}

    from src.data_gateway.local_ingest import reader
    from src.data_gateway.local_ingest.settings import load_settings

    resolved_settings = settings or load_settings()

    try:
        long = reader.read(
            "moneyflow",
            start,
            end,
            codes=columns,
            code_column=_CODE_COLUMN,
            columns=[_CODE_COLUMN, _DATE_COLUMN, *resolved_fields],
            settings=resolved_settings,
        )
    except Exception as exc:  # noqa: BLE001 - an unreadable warehouse yields NaNs
        logger.warning("moneyflow_loader: cannot read the warehouse (%s)", exc)
        return {field: _empty_frame(index, columns) for field in resolved_fields}

    if long is None or long.empty:
        logger.info(
            "moneyflow_loader: no rows for %s~%s (%d symbols)",
            start,
            end,
            len(columns),
        )
        return {field: _empty_frame(index, columns) for field in resolved_fields}

    long = long.copy()
    long[_DATE_COLUMN] = pd.to_datetime(long[_DATE_COLUMN], errors="coerce")
    long = long.dropna(subset=[_DATE_COLUMN])

    # The partition column arrives typed DATE from DuckDB, but a warehouse built
    # before that was enforced can hold strings; normalising here keeps the
    # pivot from producing two index levels for the same session.
    result: dict[str, pd.DataFrame] = {}
    for field in resolved_fields:
        if field not in long.columns:
            result[field] = _empty_frame(index, columns)
            continue
        wide = long.pivot_table(
            index=_DATE_COLUMN,
            columns=_CODE_COLUMN,
            values=field,
            aggfunc="last",
        )
        wide = wide.reindex(columns=columns)
        if index is not None:
            wide = wide.reindex(index=index)
        result[field] = wide.astype("float64")

    return result
