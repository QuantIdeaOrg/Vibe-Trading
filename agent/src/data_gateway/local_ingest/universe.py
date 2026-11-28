"""Derive "which securities existed on day X" from list/delist dates.

A daily snapshot of the security master answers that question for exactly one
day. But ``list_date`` and ``delist_date`` are enough to answer it for **any**
day, which removes the need to accumulate snapshots before a historical backtest
is meaningful.

Verified against the warehouse (2026-11-28): reconstructing 2024-06-28 yields
5,363 codes against 5,338 actually quoted that day, overlapping on 5,337 —
99.98%. The 26 reconstructed-but-unquoted codes were halted, which is correct
behaviour for a *listed* universe rather than a *traded* one.

Two known data gaps are handled explicitly:

- tushare marks one legacy delisted row with a ``T`` prefix (``T600018.SH``,
  delisted 2006). It is **kept as-is**, because ``600018.SH`` already belongs to
  the replacement listing that took over the ticker six days later — collapsing
  the two would duplicate a primary key. The row falls outside any modern
  backtest window, so it never appears in a derived universe.
- A small number of codes are absent from ``stock_basic`` entirely
  (``300114.SZ`` was quoted in 2024 but appears in neither the L nor D list).
  A known 0.02% shortfall, measured rather than assumed.
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd

from . import reader
from .settings import LocalIngestSettings, load_settings

logger = logging.getLogger(__name__)

#: Default dataset holding ``list_date`` / ``delist_date``.
MASTER_DATASET = "security_master"


def _load_master(
    settings: LocalIngestSettings,
    dataset: str,
) -> pd.DataFrame:
    """Read the newest master snapshot.

    The newest snapshot is the right one even for old dates: the master carries
    delisted rows, so one current file describes the whole history. Taking the
    newest also means a code renamed in 2026 is still discoverable when asking
    about 2024 — the derived set is keyed on code, not on name.
    """
    stats = reader.stats(dataset, settings=settings)
    if stats.latest is None:
        return pd.DataFrame()
    return reader.read(dataset, stats.latest, stats.latest, settings=settings)


def universe_at(
    day: str,
    *,
    dataset: str = MASTER_DATASET,
    etf_only: bool | None = None,
    settings: LocalIngestSettings | None = None,
) -> set[str]:
    """Securities listed on *day*, per ``list_date`` / ``delist_date``.

    Args:
        day: ``YYYY-MM-DD``; the universe *as of* that day.
        dataset: Dataset to derive from; must declare ``list_date``,
            ``delist_date``, ``security_code`` and ``is_etf``.
        etf_only: ``True`` for ETFs only, ``False`` for non-ETFs only,
            ``None`` for everything.
        settings: Settings override.

    Returns:
        The set of codes, possibly empty when the master has not been collected
        or when *day* precedes every listing.

    Note:
        Rows with a missing ``list_date`` are excluded: without it there is no
        way to tell whether the security existed on *day*. For ETFs this is
        currently 71 of 1,944 (all founded in 2026, so historical derivations are
        unaffected).
    """
    resolved = settings or load_settings()

    try:
        frame = _load_master(resolved, dataset)
    except Exception as exc:  # noqa: BLE001 - an unreadable master yields no universe
        logger.warning("universe_at: cannot read %s (%s)", dataset, exc)
        return set()

    if frame.empty:
        logger.warning("universe_at: %s is empty; no universe derivable", dataset)
        return set()

    required = {"security_code", "list_date", "delist_date", "is_etf"}
    missing = required - set(frame.columns)
    if missing:
        logger.warning("universe_at: %s lacks columns %s", dataset, sorted(missing))
        return set()

    listed = pd.to_datetime(frame["list_date"], errors="coerce")
    delisted = pd.to_datetime(frame["delist_date"], errors="coerce")
    target = pd.Timestamp(day)

    mask = listed.notna() & (listed <= target) & (delisted.isna() | (delisted > target))

    if etf_only is True:
        mask &= frame["is_etf"].fillna(False).astype(bool)
    elif etf_only is False:
        mask &= ~frame["is_etf"].fillna(False).astype(bool)

    return set(frame.loc[mask, "security_code"].astype(str))


def summarise(
    day: str,
    *,
    dataset: str = MASTER_DATASET,
    settings: LocalIngestSettings | None = None,
) -> dict[str, Any]:
    """Counts behind :func:`universe_at`, for diagnostics and the UI.

    Args:
        day: ``YYYY-MM-DD``.
        dataset: Master dataset name.
        settings: Settings override.

    Returns:
        Counts for the whole set, stocks and ETFs, plus the derivable total.
    """
    codes = universe_at(day, dataset=dataset, settings=settings)
    etfs = universe_at(day, dataset=dataset, etf_only=True, settings=settings)
    return {
        "day": day,
        "total": len(codes),
        "stocks": len(codes) - len(etfs),
        "etfs": len(etfs),
    }
