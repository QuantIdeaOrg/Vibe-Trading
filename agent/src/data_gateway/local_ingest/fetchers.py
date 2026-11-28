"""Per-dataset upstream fetchers, each returning a card-shaped frame.

Every fetcher takes one ``trade_date`` and returns the full cross-section for
that day, already renamed to the card's columns. Mapping lives here rather than
in the runner so that adding a dataset means adding one function and one registry
entry — the runner never learns a field name.

All requests go through :func:`backtest.loaders.eastmoney_client.get_json`, which
applies the shared per-host throttle; Eastmoney rate-limits by IP.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

import pandas as pd

from backtest.loaders.eastmoney_client import get_json

from .cards import DatasetCard

logger = logging.getLogger(__name__)

_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_PAGE_SIZE = 500
_MAX_PAGES = 50  # 25k rows: a runaway guard, not an expected limit

# Eastmoney field -> card column. The payload carries ~36 fields; only the ones
# the card declares are kept, so upstream additions never leak into storage.
_DRAGON_TIGER_FIELDS: dict[str, str] = {
    "SECUCODE": "stock_code",
    "TRADE_DATE": "trade_date",
    "SECURITY_NAME_ABBR": "name",
    "CLOSE_PRICE": "close",
    "CHANGE_RATE": "pct_chg",
    "BILLBOARD_NET_AMT": "net_buy",
    "BILLBOARD_BUY_AMT": "buy_amount",
    "BILLBOARD_SELL_AMT": "sell_amount",
    "BILLBOARD_DEAL_AMT": "billboard_amount",
    "ACCUM_AMOUNT": "amount",
    "TURNOVERRATE": "turnover_rate",
    "DEAL_AMOUNT_RATIO": "amount_ratio",
    "EXPLANATION": "reason",
}


def _empty(card: DatasetCard) -> pd.DataFrame:
    """An empty frame already carrying the card's columns."""
    return pd.DataFrame(columns=card.column_names)


def _fetch_datacenter_filter(
    report: str,
    filter_expr: str,
    *,
    sort_columns: str,
) -> list[dict[str, Any]]:
    """Page through one Eastmoney report with an arbitrary filter expression.

    Args:
        report: ``reportName`` value.
        filter_expr: Complete filter clause, e.g. ``(TRADE_DATE='2026-11-27')``.
        sort_columns: Stable multi-column sort so pagination cannot skip rows.

    Returns:
        Raw rows as returned by the endpoint (possibly empty).
    """
    rows: list[dict[str, Any]] = []
    page = 1
    while page <= _MAX_PAGES:
        payload = get_json(
            _DATACENTER_URL,
            params={
                "reportName": report,
                "columns": "ALL",
                "filter": filter_expr,
                "pageSize": _PAGE_SIZE,
                "pageNumber": page,
                "sortColumns": sort_columns,
                "sortTypes": ",".join("1" for _ in sort_columns.split(",")),
                "source": "WEB",
                "client": "WEB",
            },
        )
        result = (payload or {}).get("result") or {}
        data = result.get("data") or []
        rows.extend(data)

        total = result.get("count")
        if not data or len(data) < _PAGE_SIZE:
            break
        if total is not None and len(rows) >= int(total):
            break
        page += 1

    if page > _MAX_PAGES:
        logger.warning(
            "local_ingest: %s hit the page cap at %d rows", report, len(rows)
        )
    return rows


def _fetch_datacenter(
    report: str,
    trade_date: str,
    *,
    sort_columns: str,
) -> list[dict[str, Any]]:
    """Page through one report for a single ``trade_date``.

    Thin wrapper over :func:`_fetch_datacenter_filter` for the daily panel reports.
    """
    return _fetch_datacenter_filter(
        report, f"(TRADE_DATE='{trade_date}')", sort_columns=sort_columns
    )
    rows: list[dict[str, Any]] = []
    page = 1
    while page <= _MAX_PAGES:
        payload = get_json(
            _DATACENTER_URL,
            params={
                "reportName": report,
                "columns": "ALL",
                "filter": f"(TRADE_DATE='{trade_date}')",
                "pageSize": _PAGE_SIZE,
                "pageNumber": page,
                "sortColumns": sort_columns,
                "sortTypes": ",".join("1" for _ in sort_columns.split(",")),
                "source": "WEB",
                "client": "WEB",
            },
        )
        result = (payload or {}).get("result") or {}
        data = result.get("data") or []
        rows.extend(data)

        total = result.get("count")
        if not data or len(data) < _PAGE_SIZE:
            break
        if total is not None and len(rows) >= int(total):
            break
        page += 1

    if page > _MAX_PAGES:
        logger.warning(
            "local_ingest: %s %s hit the page cap at %d rows", report, trade_date, len(rows)
        )
    return rows


def _map_dragon_tiger(rows: list[dict[str, Any]], card: DatasetCard) -> pd.DataFrame:
    """Rename upstream fields to card columns and enforce card column order."""
    if not rows:
        return _empty(card)

    records: list[dict[str, Any]] = []
    for raw in rows:
        record = {target: raw.get(source) for source, target in _DRAGON_TIGER_FIELDS.items()}
        # ``TRADE_DATE`` arrives as "2024-01-02 00:00:00"; the partition key must
        # be a plain date string or rule 1 will reject every row.
        stamp = record.get("trade_date")
        record["trade_date"] = str(stamp)[:10] if stamp else None
        # ``reason`` is part of the primary key, so a null would collapse rows.
        record["reason"] = record.get("reason") or "未说明"
        record["source"] = "eastmoney"
        records.append(record)

    frame = pd.DataFrame(records)
    return frame.reindex(columns=card.column_names)


def fetch_dragon_tiger(trade_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Fetch one day of the A-share dragon-tiger list."""
    rows = _fetch_datacenter(
        "RPT_DAILYBILLBOARD_DETAILS",
        trade_date,
        sort_columns="SECUCODE,EXPLANATION",
    )
    return _map_dragon_tiger(rows, card)


# Eastmoney field -> card column for block trades. Only a subset of the 38
# upstream fields is kept: the rest are derived ratios that can be recomputed.
_BLOCK_TRADES_FIELDS: dict[str, str] = {
    "SECUCODE": "stock_code",
    "TRADE_DATE": "trade_date",
    "SECURITY_NAME_ABBR": "name",
    "SECURITY_TYPE": "security_type",
    "DEAL_PRICE": "deal_price",
    "CLOSE_PRICE": "close_price",
    "PRE_CLOSE_PRICE": "pre_close",
    "DISCOUNT_RATIO": "discount_ratio",
    "DEAL_VOLUME": "deal_volume",
    "DEAL_AMT": "deal_amount",
    "TURNOVER_RATE": "turnover_rate",
    "BUYER_NAME": "buyer",
    "SELLER_NAME": "seller",
}

#: Columns that identify one "trade slot" before ``seq`` disambiguates repeats.
_BLOCK_TRADES_SEQ_KEYS = ("stock_code", "trade_date", "deal_price", "deal_volume")


def _map_block_trades(rows: list[dict[str, Any]], card: DatasetCard) -> pd.DataFrame:
    """Rename block-trade fields to card columns and derive ``seq``.

    Upstream has no trade id, and identical rows genuinely occur (seven identical
    fills on 2026-11-23 for 688727.SH). ``seq`` is the only way to keep the card's
    primary key unique without dropping data.
    """
    if not rows:
        return _empty(card)

    records: list[dict[str, Any]] = []
    for raw in rows:
        record = {target: raw.get(source) for source, target in _BLOCK_TRADES_FIELDS.items()}
        stamp = record.get("trade_date")
        record["trade_date"] = str(stamp)[:10] if stamp else None
        record["source"] = "eastmoney"
        records.append(record)

    frame = pd.DataFrame(records)

    # Sort on every distinguishing field plus buyer/seller, with a stable kind, so
    # a re-fetch of unchanged upstream data assigns ``seq`` deterministically.
    sort_cols = [
        "stock_code", "trade_date", "deal_price", "deal_volume", "buyer", "seller",
    ]
    present = [column for column in sort_cols if column in frame.columns]
    if present:
        frame = frame.sort_values(present, kind="mergesort", na_position="last")

    seq_keys = [key for key in _BLOCK_TRADES_SEQ_KEYS if key in frame.columns]
    frame = frame.reset_index(drop=True)
    frame["seq"] = (
        frame.groupby(seq_keys, sort=False, dropna=False).cumcount()
        if seq_keys
        else 0
    )

    return frame.reindex(columns=card.column_names)


def fetch_block_trades(trade_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Fetch one day of block trades across every security type."""
    rows = _fetch_datacenter(
        "RPT_DATA_BLOCKTRADE",
        trade_date,
        sort_columns="SECUCODE,DEAL_PRICE,DEAL_VOLUME",
    )
    return _map_block_trades(rows, card)


# Eastmoney field -> card column for stock-connect flows.
_SOUTHBOUND_FIELDS: dict[str, str] = {
    "MUTUAL_TYPE": "channel",
    "TRADE_DATE": "trade_date",
    "NET_DEAL_AMT": "net_buy",
    "BUY_AMT": "buy_turnover",
    "SELL_AMT": "sell_turnover",
    "DEAL_AMT": "turnover",
    "DEAL_NUM": "deal_count",
    "INDEX_CLOSE_PRICE": "index_close",
    "INDEX_CHANGE_RATE": "index_pct",
    "LEAD_STOCKS_CODE": "lead_code",
    "LEAD_STOCKS_NAME": "lead_name",
}

#: Southbound only. The same report also carries 001/003/005 (northbound), whose
#: NET_DEAL_AMT has been null since mainland disclosure stopped in 2024-08.
_SOUTHBOUND_CHANNELS = frozenset({"002", "004"})


def _map_southbound(rows: list[dict[str, Any]], card: DatasetCard) -> pd.DataFrame:
    """Keep the two southbound channels and rename fields to card columns."""
    kept = [row for row in rows if str(row.get("MUTUAL_TYPE")) in _SOUTHBOUND_CHANNELS]
    if not kept:
        return _empty(card)

    records: list[dict[str, Any]] = []
    for raw in kept:
        record = {target: raw.get(source) for source, target in _SOUTHBOUND_FIELDS.items()}
        stamp = record.get("trade_date")
        record["trade_date"] = str(stamp)[:10] if stamp else None
        record["source"] = "eastmoney"
        records.append(record)

    frame = pd.DataFrame(records)
    return frame.reindex(columns=card.column_names)


def fetch_southbound(trade_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Fetch one day of Stock Connect flows, keeping the southbound channels."""
    rows = _fetch_datacenter(
        "RPT_MUTUAL_DEAL_HISTORY",
        trade_date,
        sort_columns="MUTUAL_TYPE",
    )
    return _map_southbound(rows, card)


# Eastmoney field -> card column for share lockups. Only fields with an
# unambiguous meaning are mapped; see the card for what was deliberately left out.
_LOCKUP_FIELDS: dict[str, str] = {
    "SECUCODE": "stock_code",
    "FREE_DATE": "free_date",
    "SECURITY_NAME_ABBR": "name",
    "FREE_SHARES_TYPE": "free_shares_type",
    "BATCH_HOLDER_NUM": "batch_holder_num",
    "LISTING_STATE": "listing_state",
    "MARKET_TYPE": "market_type",
}


def _map_lockup_expiry(rows: list[dict[str, Any]], card: DatasetCard) -> pd.DataFrame:
    """Rename lockup fields to card columns."""
    if not rows:
        return _empty(card)

    records: list[dict[str, Any]] = []
    for raw in rows:
        record = {target: raw.get(source) for source, target in _LOCKUP_FIELDS.items()}
        stamp = record.get("free_date")
        record["free_date"] = str(stamp)[:10] if stamp else None
        record["source"] = "eastmoney"
        records.append(record)

    frame = pd.DataFrame(records)
    return frame.reindex(columns=card.column_names)


def fetch_lockup_expiry_range(
    start_date: str,
    end_date: str,
    *,
    card: DatasetCard,
) -> pd.DataFrame:
    """Fetch every lockup event whose free date falls inside the window.

    One request covers the whole range: lockups are sparse events, so per-date
    paging would spend most of its budget on empty days.
    """
    rows = _fetch_datacenter_filter(
        "RPT_LIFT_STAGE",
        f"(FREE_DATE>='{start_date}')(FREE_DATE<='{end_date}')",
        sort_columns="FREE_DATE,SECUCODE,FREE_SHARES_TYPE",
    )
    return _map_lockup_expiry(rows, card)


#: Datasets fetched one range at a time rather than one cross-section per date.
_RANGE_FETCHERS: dict[str, Callable[..., pd.DataFrame]] = {
    "lockup_expiry": fetch_lockup_expiry_range,
}


def supports_range(dataset: str) -> bool:
    """Whether a range fetcher exists for *dataset*."""
    return dataset in _RANGE_FETCHERS


def fetch_range(
    dataset: str,
    start_date: str,
    end_date: str,
    *,
    card: DatasetCard,
) -> pd.DataFrame:
    """Fetch a whole window for an event-table dataset.

    Raises:
        NotImplementedError: When no range fetcher is registered.
    """
    fetcher = _RANGE_FETCHERS.get(dataset)
    if fetcher is None:
        raise NotImplementedError(f"no range fetcher registered for dataset {dataset!r}")
    return fetcher(start_date, end_date, card=card)


_TUSHARE_PLACEHOLDER_TOKENS = {"", "your-tushare-token"}


def _tushare_client() -> Any:
    """Build a tushare client from the project's configured token.

    Raises:
        RuntimeError: When no usable token is configured, which surfaces as a
            terminal chunk error instead of an empty frame.
    """
    from src.config.accessor import get_env_config

    token = (get_env_config().data.tushare_token or "").strip()
    if token in _TUSHARE_PLACEHOLDER_TOKENS:
        raise RuntimeError("TUSHARE_TOKEN is not configured")

    import tushare as ts

    return ts.pro_api(token)


def _normalise_tushare(frame: pd.DataFrame | None, card: DatasetCard) -> pd.DataFrame:
    """Rename tushare's ``ts_code`` and convert its ``YYYYMMDD`` date.

    Every tushare endpoint used here shares this shape, so the two conversions
    live in one place — a dataset that forgets them fails rule 1 loudly rather
    than writing a date string that never matches its partition.

    Deliberately does **not** project onto the card's columns: callers that derive
    extra fields (``moneyflow.main_net``) must add them before the projection, and
    projecting here first would pad them with NaN and hide a genuine omission.
    """
    if frame is None or frame.empty:
        return _empty(card)

    normalised = frame.rename(columns={"ts_code": "stock_code"}).copy()
    normalised["trade_date"] = pd.to_datetime(
        normalised["trade_date"], format="%Y%m%d", errors="coerce"
    ).dt.strftime("%Y-%m-%d")
    normalised["source"] = "tushare"
    return normalised


def fetch_moneyflow(trade_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Fetch one day of per-stock money flow from tushare.

    Stores the sixteen buy/sell tier columns as delivered and derives
    ``main_net`` locally. tushare's own ``net_mf_amount`` is deliberately dropped:
    measured against this definition it matches on 15 of 5581 rows (000001.SZ
    even has the opposite sign) and is zero for every Beijing listing.
    """
    frame = _tushare_client().moneyflow(trade_date=trade_date.replace("-", ""))
    normalised = _normalise_tushare(frame, card)
    if normalised.empty:
        return normalised

    normalised["main_net"] = (
        normalised["buy_lg_amount"]
        + normalised["buy_elg_amount"]
        - normalised["sell_lg_amount"]
        - normalised["sell_elg_amount"]
    )
    return normalised.reindex(columns=card.column_names)


def fetch_adj_factor(trade_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Fetch one day of cumulative adjustment factors for the whole market."""
    frame = _tushare_client().adj_factor(trade_date=trade_date.replace("-", ""))
    return _normalise_tushare(frame, card).reindex(columns=card.column_names)


def fetch_daily_kline(trade_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Fetch one day of raw (unadjusted) OHLCV for the whole market.

    Every price column is stored as delivered. Adjustment happens on the read
    side with ``adj_factor``; persisting a qfq series would silently invalidate
    itself on the next ex-rights date (02 §2.2).
    """
    frame = _tushare_client().daily(trade_date=trade_date.replace("-", ""))
    return _normalise_tushare(frame, card).reindex(columns=card.column_names)


#: Dataset name -> fetcher. Adding a dataset is one function plus one entry here.
_FETCHERS: dict[str, Callable[..., pd.DataFrame]] = {
    "dragon_tiger": fetch_dragon_tiger,
    "block_trades": fetch_block_trades,
    "southbound": fetch_southbound,
    "moneyflow": fetch_moneyflow,
    "adj_factor": fetch_adj_factor,
    "daily_kline": fetch_daily_kline,
}


def supports(dataset: str) -> bool:
    """Whether any fetcher (per-date or range) exists for *dataset*."""
    return dataset in _FETCHERS or dataset in _RANGE_FETCHERS


def fetch(dataset: str, trade_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Fetch one trade date for *dataset*, mapped to *card* columns.

    Raises:
        NotImplementedError: When no fetcher is registered for the dataset.
    """
    fetcher = _FETCHERS.get(dataset)
    if fetcher is None:
        raise NotImplementedError(f"no fetcher registered for dataset {dataset!r}")
    return fetcher(trade_date, card=card)
