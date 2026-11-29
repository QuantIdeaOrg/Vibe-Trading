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


def _normalise_tushare(
    frame: pd.DataFrame | None,
    card: DatasetCard,
    *,
    code_column: str = "stock_code",
) -> pd.DataFrame:
    """Rename tushare's ``ts_code`` and convert its ``YYYYMMDD`` date.

    Every tushare endpoint used here shares this shape, so the two conversions
    live in one place — a dataset that forgets them fails rule 1 loudly rather
    than writing a date string that never matches its partition.

    Args:
        frame: Raw tushare frame.
        card: Target card (used only for the empty case's column shape).
        code_column: Card column that ``ts_code`` maps to. Stock datasets use
            ``stock_code``; security-master derives and fund datasets use
            ``security_code``.

    Deliberately does **not** project onto the card's columns: callers that derive
    extra fields (``moneyflow.main_net``) must add them before the projection, and
    projecting here first would pad them with NaN and hide a genuine omission.
    """
    if frame is None or frame.empty:
        return _empty(card)

    normalised = frame.rename(columns={"ts_code": code_column}).copy()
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


def fetch_daily_basic(trade_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Fetch one day of per-stock valuation and share-count snapshot.

    Stock-only: tushare's ``daily_basic`` has no rows for indices or listed
    funds, so this dataset is narrower than the panel datasets beside it. That
    is not a gap to fill — a valuation ratio has no meaning for an index.

    Values are stored exactly as delivered, including negative ``pe`` for
    loss-making companies. Substituting zero or NaN there would turn a real
    number into a missing one and quietly change every cross-sectional ranking
    that uses it.
    """
    frame = _tushare_client().daily_basic(trade_date=trade_date.replace("-", ""))
    return _normalise_tushare(frame, card).reindex(columns=card.column_names)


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


#: tushare stock_basic columns worth keeping.
_SECURITY_STOCK_FIELDS = (
    "ts_code,name,industry,market,exchange,list_status,list_date,delist_date"
)


def _clean_code(code: Any) -> str:
    """Return the code unchanged.

    tushare marks one delisted row as ``T600018.SH`` and, tempting as it is to
    strip the ``T`` so the code joins against bars, doing so is wrong: ``600018.SH``
    is **already taken** by the replacement listing. The two rows are the same
    ticker at different times —

        T600018.SH  上港集箱(退)   list 2000-07-19  delist 2006-10-20
         600018.SH  上港集团       list 2006-10-26  (still listed)

    Stripping the prefix collapses them into one ``security_code`` and violates
    the primary key, which is exactly how the first attempt failed. The marker
    stays; the row is simply out of range for any modern backtest.
    """
    return str(code or "").strip()


def _iso_date(value: Any) -> str | None:
    """Convert a tushare ``YYYYMMDD`` cell to ``YYYY-MM-DD``, blank to None."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "nat"}:
        return None
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return text[:10]


def fetch_security_master(snapshot_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Snapshot every listed security: stocks plus on-exchange ETFs.

    Stocks come from ``stock_basic`` in both ``L`` and ``D`` states. Delisted rows
    are kept deliberately — "this code delisted in 2019" is exactly the fact that
    a backtest needs to avoid selecting a company that no longer exists, and
    dropping them would leave "code unknown" indistinguishable from "delisted".

    ETFs are identified by name rather than by code prefix: ``fund_basic`` has no
    ETF label, and filtering on the ``15/16`` prefixes would sweep in 731 LOF/FOF
    funds while missing 96 real ETFs that use the newer ``52`` block.
    """
    pro = _tushare_client()

    stock_frames: list[pd.DataFrame] = []
    for status in ("L", "D"):
        chunk = pro.stock_basic(
            exchange="", list_status=status, fields=_SECURITY_STOCK_FIELDS
        )
        if chunk is not None and not chunk.empty:
            stock_frames.append(chunk)

    records: list[dict[str, Any]] = []
    for frame in stock_frames:
        for row in frame.to_dict("records"):
            records.append(
                {
                    "security_code": _clean_code(row.get("ts_code")),
                    "snapshot_date": snapshot_date,
                    "name": row.get("name"),
                    "market": row.get("market"),
                    "exchange": row.get("exchange"),
                    "list_status": row.get("list_status"),
                    "list_date": _iso_date(row.get("list_date")),
                    "delist_date": _iso_date(row.get("delist_date")),
                    "is_etf": False,
                    "industry": row.get("industry"),
                    "source": "tushare",
                }
            )

    funds = pro.fund_basic(market="E")
    if funds is not None and not funds.empty:
        names = funds["name"].fillna("")
        core = funds[names.str.contains("ETF", na=False) & ~names.str.contains("联接", na=False)]
        for row in core.to_dict("records"):
            code = str(row.get("ts_code") or "")
            suffix = code.rsplit(".", 1)[-1] if "." in code else ""
            records.append(
                {
                    "security_code": _clean_code(code),
                    "snapshot_date": snapshot_date,
                    "name": row.get("name"),
                    "market": "ETF",
                    "exchange": {"SH": "SSE", "SZ": "SZSE", "BJ": "BSE"}.get(suffix),
                    "list_status": row.get("status"),
                    "list_date": _iso_date(row.get("list_date")),
                    "delist_date": _iso_date(row.get("delist_date")),
                    "is_etf": True,
                    "industry": None,
                    "source": "tushare",
                }
            )

    if not records:
        return _empty(card)

    frame = pd.DataFrame(records)
    return frame.reindex(columns=card.column_names)


def _etf_universe(day: str) -> set[str]:
    """ETF codes listed on *day*.

    ``fund_daily`` and ``fund_adj`` cover LOF and closed-end funds as well as ETFs
    (prefixes 16xxxx and 50xxxx). Filtering by code prefix already proved wrong in
    both directions — 96 real ETFs sit in the newer 52 block, and 731 LOF/FOF
    share the 15/16 prefixes — so the authority is ``security_master.is_etf``.

    Derived per *day* rather than taken from the newest snapshot: replaying 2024
    with today's ETF list would silently exclude funds that have since closed.
    Falls back to a live ``fund_basic`` query only when the master is unavailable,
    which is the current-list approximation the derivation exists to avoid.

    Returns:
        The ETF code set; empty when neither source is usable, which makes the
        caller skip the day rather than store non-ETF rows.
    """
    try:
        from src.data_gateway.local_ingest.settings import load_settings
        from src.data_gateway.local_ingest.universe import universe_at

        derived = universe_at(day, etf_only=True, settings=load_settings())
        if derived:
            return derived
        logger.warning(
            "local_ingest: universe_at(%s) returned no ETFs; falling back to "
            "the upstream current list",
            day,
        )
    except Exception as exc:  # noqa: BLE001 - fall through to the upstream query
        logger.warning("local_ingest: universe derivation failed (%s)", exc)

    funds = _tushare_client().fund_basic(market="E")
    if funds is None or funds.empty:
        return set()
    names = funds["name"].fillna("")
    core = funds[names.str.contains("ETF", na=False) & ~names.str.contains("联接", na=False)]
    return set(core["ts_code"].astype(str))


def _keep_etf_only(
    frame: pd.DataFrame,
    card: DatasetCard,
    *,
    dataset: str,
    day: str,
) -> pd.DataFrame:
    """Drop LOF / closed-end funds so the dataset holds ETFs only."""
    universe = _etf_universe(day)
    if not universe:
        logger.warning(
            "local_ingest: %s skipped — no ETF universe available for %s "
            "(security_master empty and fund_basic unusable)",
            dataset,
            day,
        )
        return _empty(card)
    kept = frame[frame["security_code"].astype(str).isin(universe)]
    dropped = len(frame) - len(kept)
    if dropped:
        logger.debug(
            "local_ingest: %s dropped %d non-ETF rows for %s", dataset, dropped, day
        )
    return kept.reindex(columns=card.column_names)


def fetch_fund_adj(trade_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Fetch one day of adjustment factors for on-exchange funds, ETFs only."""
    frame = _tushare_client().fund_adj(trade_date=trade_date.replace("-", ""))
    normalised = _normalise_tushare(frame, card, code_column="security_code")
    if normalised.empty:
        return normalised
    return _keep_etf_only(normalised, card, dataset="fund_adj", day=trade_date)


def fetch_etf_daily(trade_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Fetch one day of raw ETF OHLCV, excluding LOF and closed-end funds."""
    frame = _tushare_client().fund_daily(trade_date=trade_date.replace("-", ""))
    normalised = _normalise_tushare(frame, card, code_column="security_code")
    if normalised.empty:
        return normalised
    return _keep_etf_only(normalised, card, dataset="etf_daily", day=trade_date)


#: Dataset name -> fetcher. Adding a dataset is one function plus one entry here.
_FETCHERS: dict[str, Callable[..., pd.DataFrame]] = {
    "dragon_tiger": fetch_dragon_tiger,
    "block_trades": fetch_block_trades,
    "southbound": fetch_southbound,
    "moneyflow": fetch_moneyflow,
    "daily_basic": fetch_daily_basic,
    "adj_factor": fetch_adj_factor,
    "daily_kline": fetch_daily_kline,
    "security_master": fetch_security_master,
    "fund_adj": fetch_fund_adj,
    "etf_daily": fetch_etf_daily,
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
