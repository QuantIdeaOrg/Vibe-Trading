"""Configuration for the local dataset warehouse.

The warehouse is owned entirely by this project: no external process, API, or
directory is consulted. See ``docs/local-data-adapter/02-architecture.md`` §2.2
for why the storage layer must stay self-contained.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from src.config.paths import get_runtime_root

_DEFAULT_DATASET_SUBDIR = ("datasets", "local")
_DEFAULT_DB_NAME = "local_ingest.db"


def _env_path(name: str) -> Path | None:
    """Read a path override from the environment, treating blank as unset."""
    raw = os.environ.get(name, "").strip()
    return Path(raw).expanduser() if raw else None


def _env_int(name: str, default: int) -> int:
    """Read an integer override, falling back on malformed input."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_flag(name: str, *, default: bool) -> bool:
    """Read a boolean override using the project's falsy spellings."""
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw not in {"0", "false", "no", "off"}


@dataclass(frozen=True)
class LocalIngestSettings:
    """Immutable snapshot of warehouse locations and limits.

    Attributes:
        dataset_root: Root of the Parquet warehouse
            (``~/.vibe-trading/datasets/local`` by default).
        db_path: SQLite file holding ingest jobs and their chunks.
        cards_dir: Directory containing the per-dataset YAML cards.
        max_dates: Upper bound on dates per job, guarding against a mis-click
            that would enqueue thousands of chunks.
        final_only: Whether to skip dates whose session has not closed yet.
        card_ttl: Seconds to cache card loads and partition statistics.
    """

    dataset_root: Path
    db_path: Path
    cards_dir: Path
    max_dates: int = 2000
    final_only: bool = True
    card_ttl: int = 300

    def ensure_writable(self) -> str | None:
        """Create the dataset root when missing and probe writability.

        Returns:
            ``None`` when the root is usable, otherwise a human-readable error
            suitable for a ``root_missing`` blocker detail.
        """
        try:
            self.dataset_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return f"cannot create {self.dataset_root}: {exc}"

        probe = self.dataset_root / ".write-probe"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            return f"dataset root is not writable: {exc}"
        return None


def load_settings() -> LocalIngestSettings:
    """Resolve settings from the environment.

    Returns:
        A frozen settings object. Directories are resolved but not created —
        callers use :meth:`LocalIngestSettings.ensure_writable` when they need
        a writable root.
    """
    runtime = get_runtime_root()
    return LocalIngestSettings(
        dataset_root=_env_path("VIBE_TRADING_LOCAL_DATASET_ROOT")
        or runtime.joinpath(*_DEFAULT_DATASET_SUBDIR),
        db_path=_env_path("VIBE_TRADING_LOCAL_INGEST_DB") or (runtime / _DEFAULT_DB_NAME),
        cards_dir=Path(__file__).resolve().parent / "cards",
        max_dates=_env_int("VIBE_TRADING_LOCAL_INGEST_MAX_DATES", 2000),
        final_only=_env_flag("VIBE_TRADING_LOCAL_INGEST_FINAL_ONLY", default=True),
        card_ttl=_env_int("VIBE_TRADING_LOCAL_INGEST_CARD_TTL", 300),
    )
