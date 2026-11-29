"""Report what the local warehouse and the remote sources can serve.

The question this answers is one the model asks implicitly on every price
request: *which date range will actually work, and where will the rows come
from?* Without it, a request for "the last year" ends on a weekend and the whole
call defers to the network — or worse, fails — over a gap that contains no
trading sessions at all.

Written as a tool rather than as text in a skill because the answer changes
daily. A range baked into a document is wrong the next morning; this is read
from disk each time.
"""

from __future__ import annotations

import json
from typing import Any

from src.agent.tools import BaseTool

#: Datasets worth reporting: the ones that back price and factor work.
_REPORTED = (
    "daily_kline",
    "adj_factor",
    "daily_basic",
    "moneyflow",
    "etf_daily",
    "fund_adj",
    "block_trades",
    "dragon_tiger",
    "southbound",
    "lockup_expiry",
    "security_master",
)

#: Sources that read the warehouse rather than the network.
_LOCAL_SOURCES = frozenset({"local_dataset", "local"})


class DataCoverageTool(BaseTool):
    """Query the servable date range for local and remote A-share data."""

    name = "data_coverage"
    description = (
        "Report which date range can be served, and by which source, before requesting bars. "
        "A-share daily data is read from a local warehouse first: it is free, needs no network, "
        "and covers a fixed window shown here. A request whose end date runs past the "
        "warehouse's latest session falls back to remote sources, which are slower and "
        "rate-limited. Call this when the date window matters, or right after "
        "get_market_data reports no data for a range that ought to exist."
    )
    is_readonly = True
    repeatable = True

    parameters = {
        "type": "object",
        "properties": {
            "dataset": {
                "type": "string",
                "description": (
                    "One dataset name, e.g. daily_kline. Omit for every dataset the "
                    "warehouse holds."
                ),
            },
        },
    }

    def execute(self, **kwargs: Any) -> str:
        """Collect coverage for the requested datasets.

        Args:
            **kwargs: ``dataset`` to narrow the report.

        Returns:
            JSON with ``local`` (per-dataset range), ``remote`` (fallback order)
            and ``guidance`` (how to read the numbers).
        """
        from src.data_gateway.local_ingest import reader
        from src.data_gateway.local_ingest.settings import load_settings

        settings = load_settings()
        wanted = kwargs.get("dataset")

        try:
            present = set(reader.datasets(settings.dataset_root))
        except Exception as exc:  # noqa: BLE001 - an unreadable warehouse is a report
            return json.dumps(
                {"status": "error", "error": f"cannot read warehouse: {exc}"},
                ensure_ascii=False,
            )

        names = [name for name in _REPORTED if name in present]
        if wanted:
            names = [name for name in names if name == wanted]

        local: dict[str, Any] = {}
        for name in names:
            try:
                stats = reader.stats(name, settings=settings)
            except Exception as exc:  # noqa: BLE001 - one bad dataset must not hide the rest
                local[name] = {"error": str(exc)[:120]}
                continue
            local[name] = {
                "first": stats.first,
                "latest": stats.latest,
                "partitions": stats.partitions,
                "rows": stats.rows,
            }

        # Price coverage is read from ``daily_kline`` alone. A maximum over all
        # datasets is wrong here: ``lockup_expiry`` carries future unlock dates,
        # so it reports 2027 and would advertise a range the price data cannot
        # serve. The question being answered is "how far can I ask for bars",
        # and only one dataset answers it.
        price = local.get("daily_kline") or {}
        latest_overall = price.get("latest")
        first_overall = price.get("first")

        from backtest.loaders.registry import FALLBACK_CHAINS

        chain = list(FALLBACK_CHAINS.get("a_share", []))
        remote = [source for source in chain if source not in _LOCAL_SOURCES]

        return json.dumps(
            {
                "status": "ok",
                "local": local,
                "remote": {
                    "a_share_fallback_order": remote,
                    "note": (
                        "Remote sources reach further back but are slower and rate-limited. "
                        "tushare needs a token and a quota; tencent/eastmoney need neither."
                    ),
                },
                "guidance": {
                    "servable_locally": (
                        f"{first_overall}..{latest_overall}" if latest_overall else "nothing yet"
                    ),
                    "advice": (
                        "Keep end_date at or before the local latest session when you want the "
                        "warehouse to answer. Dates past it are served remotely, or fail when "
                        "the gap exceeds a few days. A gap of one to three days is normal: it "
                        "is a weekend or holiday, not missing data."
                    ),
                },
            },
            ensure_ascii=False,
        )
