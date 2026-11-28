"""Blocker and chunk-level error taxonomies for local ingest.

Two distinct kinds of failure exist and must not be conflated:

* :class:`BlockerCode` — a *precondition* that prevents a job from being
  created at all (missing card, unwritable root, contract mismatch). These
  surface in ``plan().blockers`` before the user commits to anything.
* :class:`ChunkError` — one date failed during execution. Retryable kinds get
  a bounded retry; the rest are terminal for that date only.
"""

from __future__ import annotations

from enum import Enum


class BlockerCode(str, Enum):
    """Reasons a dataset cannot be written right now."""

    ROOT_MISSING = "root_missing"
    CARD_MISSING = "card_missing"
    COLUMNS_MISMATCH = "columns_mismatch"
    PRICE_CALIBER = "price_caliber"
    TOO_MANY_DATES = "too_many_dates"
    JOB_RUNNING = "job_running"
    DEPENDENCY_MISSING = "dependency_missing"


class ChunkError(str, Enum):
    """Classification of a single date's failure."""

    RATE_LIMIT = "rate_limit"
    NETWORK = "network"
    AUTH = "auth"
    CONTRACT = "contract"
    DISK = "disk"
    EMPTY = "empty"


#: Kinds worth retrying — transient by nature.
_RETRYABLE = frozenset({ChunkError.RATE_LIMIT, ChunkError.NETWORK})

# Markers are matched most-specific first. Rate limits are checked before auth
# because upstream quota messages sometimes quote the token they were sent with.
_RATE_MARKERS = (
    "429",
    "每分钟",
    "每天",
    "频率",
    "rate limit",
    "too many request",
    "限流",
)
_AUTH_MARKERS = (
    "401",
    "403",
    "invalid token",
    "token 失效",
    "认证",
    "鉴权",
    "permission denied",
)
_DISK_MARKERS = ("no space", "磁盘", "只读文件系统")
_EMPTY_MARKERS = ("no data", "no valid", "无数据", "没有数据", "empty result")


def is_retryable(error: ChunkError) -> bool:
    """Whether a failed chunk should be retried."""
    return error in _RETRYABLE


def classify(exc: BaseException) -> ChunkError:
    """Map an exception to a chunk-level category.

    Args:
        exc: The exception raised while fetching or writing one date.

    Returns:
        The most specific matching category; :attr:`ChunkError.NETWORK` when
        nothing matches (the safest default, since it is retryable).
    """
    text = f"{type(exc).__name__}: {exc}".lower()
    if any(marker in text for marker in _RATE_MARKERS):
        return ChunkError.RATE_LIMIT
    if any(marker in text for marker in _AUTH_MARKERS):
        return ChunkError.AUTH
    if any(marker in text for marker in _DISK_MARKERS):
        return ChunkError.DISK
    if any(marker in text for marker in _EMPTY_MARKERS):
        return ChunkError.EMPTY
    return ChunkError.NETWORK
