"""Scheduler integration points for the local dataset warehouse.

``src/scheduling/system_jobs.py`` deliberately reads zero environment, so the
enable predicate and the schedule derivation live here, in the domain module.
Both are evaluated lazily inside ``ensure_system_jobs`` (at lifespan startup,
after dotenv load) and neither ever raises — one typo'd variable must not be able
to take the API server down.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

#: Weekdays at 19:00 Asia/Shanghai. The 18:00–19:00 window is when tushare and
#: Eastmoney see their heaviest shared load, so the job starts after it.
DEFAULT_CRON = "0 19 * * 1-5"

#: Cron schedules are interpreted against this zone.
TIMEZONE = "Asia/Shanghai"

_AUTO_ENV = "VIBE_TRADING_LOCAL_INGEST_AUTO"
_CRON_ENV = "VIBE_TRADING_LOCAL_INGEST_CRON"


def auto_enabled() -> bool:
    """Whether the daily ingest job may be seeded at all.

    Defaults to **off**, matching ``br_data.sync_job_enabled``: turning the
    scheduler on must never silently start writing datasets to disk unattended.
    Opt in with ``VIBE_TRADING_LOCAL_INGEST_AUTO=1``.

    A dataset still has to be enrolled in the ``local_ingest_auto`` table before
    anything is collected, so this flag alone does not write anything.
    """
    raw = os.environ.get(_AUTO_ENV, "").strip().lower()
    return raw not in {"", "0", "false", "no", "off"}


def daily_cron_from_env() -> str:
    """Return the 5-field cron for the daily job.

    Falls back to :data:`DEFAULT_CRON` when unset or malformed, logging once so a
    mistyped override does not fail silently.
    """
    raw = os.environ.get(_CRON_ENV, "").strip()
    if not raw:
        return DEFAULT_CRON

    fields = raw.split()
    if len(fields) != 5:
        logger.warning(
            "local_ingest: %s=%r is not a 5-field cron; using %r",
            _CRON_ENV,
            raw,
            DEFAULT_CRON,
        )
        return DEFAULT_CRON
    return raw
