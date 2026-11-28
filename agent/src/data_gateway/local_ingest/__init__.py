"""Local dataset warehouse: collect remote datasets into a project-owned store.

The public surface is deliberately two names. Everything else is internal and
may be reorganised without notice — keep external imports limited to this module
so the package stays movable (``docs/local-data-adapter/09-repo-boundary.md`` §6).

The warehouse owns its data end to end: it writes Parquet under
``~/.vibe-trading/datasets/local``, reads it back with DuckDB, and describes it
with YAML cards. No external project's data, API, or directory is involved.
"""

from .routes import register_local_data_routes
from .settings import load_settings

__all__ = ["register_local_data_routes", "load_settings"]
