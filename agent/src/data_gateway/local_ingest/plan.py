"""Plan an ingest job: trading dates, existing partitions, and blockers.

``plan`` never writes anything. Its whole purpose is to let the UI answer "what
will happen if I press start" *before* the user commits, including every reason
the run would fail (``blockers``).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import cards as cards_module
from . import fetchers, reader
from .errors import BlockerCode
from .settings import LocalIngestSettings, load_settings

logger = logging.getLogger(__name__)

#: Calendar used to expand a date range. A-share only for now; other markets
#: would need their own entry here and in ``fetchers``.
_MARKET = "a_share"


@dataclass(frozen=True)
class Plan:
    """The result of planning one dataset over one date range."""

    dataset: str
    start_date: str
    end_date: str
    dates: list[str]
    existing: set[str]
    estimated_rows: int | None
    blockers: list[dict[str, str]] = field(default_factory=list)

    @property
    def writable(self) -> bool:
        """Whether the plan has no blocking reasons."""
        return not self.blockers

    @property
    def pending(self) -> list[str]:
        """Dates that would actually be fetched."""
        return [value for value in self.dates if value not in self.existing]

    def as_dict(self) -> dict[str, object]:
        """Serialize for the ``plan`` endpoint."""
        return {
            "dataset": self.dataset,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "chunks": len(self.dates),
            "skipped_dates": len(self.dates) - len(self.pending),
            "pending_dates": len(self.pending),
            "estimated_rows": self.estimated_rows,
            "writable": self.writable,
            "blockers": self.blockers,
        }


def _weekdays(start: str, end: str) -> list[str]:
    """Weekday fallback when the calendar module is unavailable."""
    try:
        cursor = date.fromisoformat(start)
        last = date.fromisoformat(end)
    except ValueError:
        return []
    out: list[str] = []
    while cursor <= last:
        if cursor.weekday() < 5:
            out.append(cursor.isoformat())
        cursor += timedelta(days=1)
    return out


def trading_dates(start: str, end: str) -> list[str]:
    """Trading dates in ``[start, end]``, holidays excluded.

    Uses the exchange calendar so that a Spring Festival week yields zero dates
    rather than five weekday requests that can only come back empty.

    The weekday fallback exists only for markets with no declared calendar. It is
    loud on purpose: falling back quietly is what made the first backfill issue
    56 pointless requests, one per public holiday.

    Returns:
        Session dates in ascending order; empty when the whole range is closed.
    """
    try:
        from src.data_gateway.calendars import schedule as trading_schedule

        found = trading_schedule(_MARKET, start, end)
        if found is None:
            logger.warning(
                "local_ingest: no exchange calendar declared for market %r; "
                "falling back to weekdays (public holidays will be requested)",
                _MARKET,
            )
        else:
            _, _, frame = found
            # An empty frame is a legitimate answer (a fully closed range), not a
            # failure — do not fall through to weekdays in that case.
            return [str(index)[:10] for index in frame.index]
    except Exception as exc:  # noqa: BLE001 - calendar is a convenience here
        logger.warning("local_ingest: calendar lookup failed (%s); using weekdays", exc)

    return _weekdays(start, end)


def build_plan(
    dataset: str,
    start_date: str,
    end_date: str,
    *,
    force: bool = False,
    settings: LocalIngestSettings | None = None,
) -> Plan:
    """Build a plan for one dataset and range.

    Args:
        dataset: Dataset name; must have a card and a registered fetcher.
        start_date: Inclusive lower bound (``YYYY-MM-DD``).
        end_date: Inclusive upper bound.
        force: When true, existing partitions are not skipped.
        settings: Settings override.

    Returns:
        A :class:`Plan`; inspect ``blockers`` before starting anything.
    """
    resolved = settings or load_settings()
    blockers: list[dict[str, str]] = []

    card = cards_module.load(dataset, settings=resolved)
    if card is None:
        blockers.append(
            {
                "code": BlockerCode.CARD_MISSING.value,
                "detail": f"cards/{dataset}.yaml 不存在或格式非法",
            }
        )
    if not fetchers.supports(dataset):
        blockers.append(
            {
                "code": BlockerCode.CARD_MISSING.value,
                "detail": f"数据集 {dataset} 没有注册取数实现",
            }
        )

    root_error = resolved.ensure_writable()
    if root_error:
        blockers.append({"code": BlockerCode.ROOT_MISSING.value, "detail": root_error})

    dates = trading_dates(start_date, end_date)
    if len(dates) > resolved.max_dates:
        blockers.append(
            {
                "code": BlockerCode.TOO_MANY_DATES.value,
                "detail": f"{len(dates)} 个交易日超过上限 {resolved.max_dates}，请缩小范围",
            }
        )

    existing: set[str] = set()
    if dates and not force:
        existing = set(reader.partitions(resolved.dataset_root, dataset))

    estimated: int | None = None
    if existing:
        stats = reader.stats(dataset, settings=resolved)
        if stats.rows and stats.partitions:
            per_day = stats.rows / stats.partitions
            estimated = int(per_day * len([value for value in dates if value not in existing]))

    return Plan(
        dataset=dataset,
        start_date=start_date,
        end_date=end_date,
        dates=dates,
        existing=existing,
        estimated_rows=estimated,
        blockers=blockers,
    )
