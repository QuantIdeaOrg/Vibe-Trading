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


def _fetch_datacenter(
    report: str,
    trade_date: str,
    *,
    sort_columns: str,
) -> list[dict[str, Any]]:
    """Page through one Eastmoney datacenter report for a single trade date.

    Args:
        report: ``reportName`` value.
        trade_date: ``YYYY-MM-DD`` used in the ``TRADE_DATE`` filter.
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


#: Dataset name -> fetcher. Adding a dataset is one function plus one entry here.
_FETCHERS: dict[str, Callable[..., pd.DataFrame]] = {
    "dragon_tiger": fetch_dragon_tiger,
}


def supports(dataset: str) -> bool:
    """Whether a fetcher exists for *dataset*."""
    return dataset in _FETCHERS


def fetch(dataset: str, trade_date: str, *, card: DatasetCard) -> pd.DataFrame:
    """Fetch one trade date for *dataset*, mapped to *card* columns.

    Raises:
        NotImplementedError: When no fetcher is registered for the dataset.
    """
    fetcher = _FETCHERS.get(dataset)
    if fetcher is None:
        raise NotImplementedError(f"no fetcher registered for dataset {dataset!r}")
    return fetcher(trade_date, card=card)
