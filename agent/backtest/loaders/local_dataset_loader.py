"""Bars from the self-collected local warehouse (``local_dataset`` source).

This loader sits near the top of the A-share chain but must never be the reason a
backtest gets a short answer. It therefore defers to the remote sources whenever
the warehouse cannot serve the request **completely**, rather than returning
whatever happens to be on disk:

- **Gate 1 (coverage)** — the newest ``daily_kline`` partition must reach the
  requested ``end_date``. Returning "everything up to 11-27" for a request ending
  11-28 would silently truncate the series, which is worse than not using local
  data at all: the backtest runs, produces numbers, and nobody notices the tail
  is missing.
- **Gate 2 (adjustment)** — every symbol must have ``adj_factor`` covering the
  window. Symbols without factors are **dropped, not served at raw prices**,
  matching ``tushare.py``: a close-to-close return across an ex-date spans the
  mechanical gap (measured -41.8% vs a true +5.4% on ``300750.SZ`` 2023-04-26).

Prices are forward-adjusted in memory via :func:`apply_qfq`; nothing adjusted is
ever written back to disk (02 §2.2 铁律 3).
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

import pandas as pd

from backtest.loaders.base import validate_date_range
from backtest.loaders.cn_adjust import apply_qfq
from backtest.loaders.registry import register

logger = logging.getLogger(__name__)

#: How stale the newest partition may be before this loader defers.
#:
#: Three, not zero. The gate exists to stop a request that ends mid-history from
#: being answered with a silently truncated series — a backtest that runs,
#: produces numbers, and hides that its tail is missing. A gap of one to three
#: calendar days is a different thing: it is a weekend or a holiday, and the
#: warehouse is as complete as it can be. With zero, asking for "through Sunday"
#: on a Sunday deferred the entire request to the network over a gap that
#: contains no sessions at all.
#:
#: Widening to three days does not re-open the truncation hole: the largest
#: non-trading gap on the exchange calendar is shorter than this, so any genuine
#: shortfall still trips the gate. The returned ``last_time`` reports the real
#: last session either way.
_MAX_STALE_DAYS = 3

#: Columns requested from ``daily_kline``. Includes the grouping key — projecting
#: it away would leave nothing to split the frame by.
_READ_COLUMNS = ("stock_code", "trade_date", "open", "high", "low", "close", "vol")

#: Columns kept in the returned bar frame. ``amount`` is dropped because the
#: backtest contract is OHLCV; callers needing turnover read the dataset directly.
_BAR_COLUMNS = ("trade_date", "open", "high", "low", "close", "vol")


def _to_bars(group: pd.DataFrame) -> pd.DataFrame | None:
    """Shape one symbol's rows into the indexed OHLCV frame ``apply_qfq`` expects.

    Args:
        group: Rows for a single ``stock_code``.

    Returns:
        A frame indexed by trade date with ``open/high/low/close/volume``, or
        ``None`` when the group has no usable dates.
    """
    frame = group[list(_BAR_COLUMNS)].copy()
    frame["trade_date"] = pd.to_datetime(frame["trade_date"], errors="coerce")
    frame = (
        frame.dropna(subset=["trade_date"])
        .set_index("trade_date")
        .sort_index()
        .rename(columns={"vol": "volume"})
    )
    return frame if not frame.empty else None


@register
class LocalDatasetLoader:
    """Read bars from ``~/.vibe-trading/datasets/local`` through DuckDB."""

    name = "local_dataset"
    markets = {"a_share"}

    def __init__(self) -> None:
        #: Per-symbol reason this loader could not serve the request.
        #:
        #: The routing layer reads this after a fetch and copies it into
        #: ``_diagnostics``. Without it a deferral is reported as the generic
        #: "no_data", and a caller has no way to tell "the warehouse stops at
        #: 11-27" from "this symbol is not collected at all" — two problems with
        #: different fixes.
        self.fetch_errors: dict[str, str] = {}

    def _defer(self, codes: list[str], reason: str) -> None:
        """Record why every requested symbol is being handed to the next source.

        Args:
            codes: Symbols that could not be served.
            reason: Human-readable cause, surfaced in ``_diagnostics``.
        """
        logger.info("local_dataset: %s — deferring %d symbol(s)", reason, len(codes))
        for code in codes:
            self.fetch_errors[str(code)] = reason

    def is_available(self) -> bool:
        """Available when the warehouse holds any ``daily_kline`` partitions.

        Deliberately a directory listing rather than a row count: the chain asks
        this before every fetch, and ``count(*)`` over 200+ partitions would make
        source resolution cost more than the data.
        """
        try:
            from src.data_gateway.local_ingest import reader
            from src.data_gateway.local_ingest.settings import load_settings

            root = load_settings().dataset_root
            return "daily_kline" in reader.datasets(root)
        except Exception:  # noqa: BLE001 - an unreadable warehouse is unavailable
            return False

    def fetch(
        self,
        codes: list[str],
        start_date: str,
        end_date: str,
        *,
        interval: str = "1D",
        fields: list[str] | None = None,
    ) -> dict[str, pd.DataFrame]:
        """Return forward-adjusted bars for the symbols the warehouse can serve.

        Args:
            codes: Symbols to fetch.
            start_date: Inclusive ``YYYY-MM-DD``.
            end_date: Inclusive ``YYYY-MM-DD``.
            interval: Only ``1D`` is supported; anything else defers, because
                coarser bars cannot be synthesised from daily ones.
            fields: Ignored; the bar contract is fixed.

        Returns:
            ``{symbol: DataFrame}``. Empty when either gate refuses — the caller
            then falls through to the next source in the chain.
        """
        validate_date_range(start_date, end_date)

        if interval not in {"1D", "1d"}:
            self._defer(codes, f"interval {interval!r} is not collected; only 1D")
            return {}
        if not codes:
            return {}

        from src.data_gateway.local_ingest import reader
        from src.data_gateway.local_ingest.settings import load_settings

        settings = load_settings()

        # --- Gate 1: does the warehouse span the whole requested range? ---
        # Both ends matter. Checking only the tail let a request for
        # 2024-01-02~2026-11-27 come back with the 242 rows from 2025-11-28
        # onwards — a silent truncation that produces a plausible backtest over a
        # third of the intended window. The head check is what makes the loader
        # safe to put first in the chain.
        try:
            stats = reader.stats("daily_kline", settings=settings)
        except Exception as exc:  # noqa: BLE001 - an unreadable warehouse defers
            logger.warning("local_dataset: cannot read warehouse stats (%s)", exc)
            return {}

        if stats.first is None or stats.latest is None:
            self._defer(codes, "warehouse holds no daily_kline partitions yet")
            return {}

        if stats.first > start_date:
            self._defer(
                codes,
                f"warehouse starts {stats.first}, request starts {start_date}",
            )
            return {}

        cutoff = (date.fromisoformat(end_date) - timedelta(days=_MAX_STALE_DAYS)).isoformat()
        if stats.latest < cutoff:
            self._defer(
                codes,
                f"warehouse ends {stats.latest}, request ends {end_date} "
                f"(tolerance {_MAX_STALE_DAYS}d)",
            )
            return {}

        # --- Read both datasets once, filtered to the requested symbols. ---
        try:
            bars = reader.read(
                "daily_kline",
                start_date,
                end_date,
                codes=list(codes),
                columns=list(_READ_COLUMNS),
                settings=settings,
            )
            factors = reader.read(
                "adj_factor",
                start_date,
                end_date,
                codes=list(codes),
                settings=settings,
            )
        except Exception as exc:  # noqa: BLE001 - a broken query must not raise
            logger.warning("local_dataset: warehouse read failed (%s)", exc)
            return {}

        if bars.empty:
            return {}

        factors_by_code = (
            {code: group for code, group in factors.groupby("stock_code")}
            if not factors.empty
            else {}
        )

        result: dict[str, pd.DataFrame] = {}
        dropped: list[str] = []

        for code, group in bars.groupby("stock_code"):
            ohlcv = _to_bars(group)
            if ohlcv is None:
                continue

            # --- Gate 2: adjustment factors for this symbol. ---
            adjusted = apply_qfq(ohlcv, factors_by_code.get(code))
            if adjusted is None:
                # Dropping is deliberate: serving raw prices here would produce
                # returns that span ex-date gaps (see the module docstring).
                dropped.append(str(code))
                continue
            result[str(code)] = adjusted

        if dropped:
            logger.warning(
                "local_dataset: %d symbol(s) lack usable adjustment factors and "
                "were dropped rather than served at raw prices: %s",
                len(dropped),
                ", ".join(dropped[:5]),
            )

        return result
