"""Command line for the local warehouse.

Backfilling a dataset meant writing a throwaway script: the web routes build a
plan and a job, but nothing exposed that outside an HTTP request. The pieces
were all there — ``build_plan`` decides which dates are missing, ``execute``
runs them and records each outcome — so this module is wiring, not logic.

``run`` is synchronous on purpose. A backfill is a deliberate act with a
visible duration; printing progress to the terminal is the point, and a
background job would need a second command to watch it.
"""

from __future__ import annotations

import argparse
import time
from typing import Any

#: Datasets with a card and a fetcher, in the order a reader usually wants.
_REPORTABLE = (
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


def add_subparser(subparsers: Any) -> None:
    """Register ``local-ingest`` with its subcommands.

    Args:
        subparsers: Object returned by ``ArgumentParser.add_subparsers``.
    """
    parser = subparsers.add_parser(
        "local-ingest",
        help="Inspect and backfill the local market-data warehouse",
        description=(
            "The warehouse is filled by a daily job that re-fetches a short "
            "trailing window. Backfilling is the other half: it walks a range, "
            "skips partitions that already exist, and records each day's outcome."
        ),
    )
    commands = parser.add_subparsers(dest="ingest_command", required=True)

    status = commands.add_parser("status", help="Coverage of every dataset on disk")
    status.add_argument(
        "--dataset",
        action="append",
        metavar="NAME",
        help="Restrict to one dataset (repeatable). Default: all of them.",
    )

    run = commands.add_parser("run", help="Backfill a dataset over a date range")
    run.add_argument("dataset", help="Dataset name, e.g. daily_basic")
    run.add_argument("--start", required=True, metavar="YYYY-MM-DD")
    run.add_argument("--end", required=True, metavar="YYYY-MM-DD")
    run.add_argument(
        "--force",
        action="store_true",
        help="Rewrite partitions that already exist instead of skipping them",
    )
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be fetched, then stop",
    )

    jobs = commands.add_parser("jobs", help="Recent ingest jobs and their outcomes")
    jobs.add_argument("-n", "--limit", type=int, default=10, metavar="N")

    slots = commands.add_parser("auto", help="Which datasets the daily job touches")
    slots.add_argument(
        "action", choices=("list", "enable", "disable"), nargs="?", default="list"
    )
    slots.add_argument("dataset", nargs="?", help="Required for enable/disable")
    slots.add_argument("--lookback", type=int, default=None, metavar="DAYS")


def _settings() -> Any:
    from .settings import load_settings

    return load_settings()


def dispatch(args: argparse.Namespace) -> int:
    """Route to the selected subcommand.

    Args:
        args: Parsed arguments carrying ``ingest_command``.

    Returns:
        Process exit code.
    """
    return {
        "status": _status,
        "run": _run,
        "jobs": _jobs,
        "auto": _auto,
    }[args.ingest_command](args)


def _status(args: argparse.Namespace) -> int:
    """Print the covered range of each dataset.

    Args:
        args: Parsed arguments.

    Returns:
        Process exit code.
    """
    from . import reader

    settings = _settings()
    wanted = args.dataset or list(_REPORTABLE)

    print(f"{'dataset':<18}{'first':<12}{'latest':<12}{'parts':>7}{'rows':>12}")
    print("-" * 61)
    for name in wanted:
        try:
            stats = reader.stats(name, settings=settings)
        except Exception as exc:  # noqa: BLE001 - one bad dataset must not hide the rest
            print(f"{name:<18}error: {str(exc)[:36]}")
            continue
        if stats.partitions == 0:
            print(f"{name:<18}{'—':<12}{'—':<12}{0:>7}{'':>12}")
            continue
        rows = f"{stats.rows:,}" if stats.rows else "?"
        print(
            f"{name:<18}{stats.first or '—':<12}{stats.latest or '—':<12}"
            f"{stats.partitions:>7}{rows:>12}"
        )
    return 0


def _run(args: argparse.Namespace) -> int:
    """Backfill one dataset, printing progress as it goes.

    Args:
        args: Parsed arguments.

    Returns:
        Process exit code: 0 completed, 1 refused or failed.
    """
    from . import plan as plan_module
    from . import run as run_module
    from .store import IngestStore

    settings = _settings()
    if args.start > args.end:
        print(f"error: --start {args.start} is after --end {args.end}")
        return 1

    plan = plan_module.build_plan(
        args.dataset, args.start, args.end, force=args.force, settings=settings
    )
    print(f"dataset  : {plan.dataset}")
    print(f"range    : {args.start} .. {args.end}")
    print(f"trading  : {len(plan.dates)} day(s)")
    print(f"existing : {len(plan.existing)}")
    print(f"pending  : {len(plan.pending)}")

    if plan.blockers:
        print()
        for blocker in plan.blockers:
            print(f"blocked  : {blocker.get('code')}: {blocker.get('detail')}")
    if not plan.writable:
        print()
        print("refused: the plan has blockers; nothing was written")
        return 1
    if not plan.pending:
        print()
        print("nothing to do: every date in range exists (use --force to rewrite)")
        return 0

    if args.dry_run:
        preview = plan.pending[:10]
        tail = "..." if len(plan.pending) > 10 else ""
        print()
        print(f"dry run; first dates: {', '.join(preview)}{tail}")
        return 0

    store = IngestStore(settings.db_path)
    try:
        job_id = store.create_job(
            dataset=plan.dataset,
            start_date=args.start,
            end_date=args.end,
            dates=plan.dates,
            existing=plan.existing,
            blockers=plan.blockers,
            schedule="manual",
        )
        print(f"job      : {job_id}")
        print()
        started = time.monotonic()
        run_module.execute(job_id, plan, store=store, settings=settings)
        elapsed = time.monotonic() - started
        row = store.get_job(job_id)
        done = len(plan.pending) or 1
        print()
        print(f"state    : {row.state if row else 'gone'}")
        print(f"elapsed  : {elapsed:.1f}s ({elapsed / done:.2f}s/day)")
        if row is not None and row.error:
            print(f"error    : {row.error}")
            return 1
        return 0 if row is not None and row.state == "completed" else 1
    finally:
        store.close()


def _jobs(args: argparse.Namespace) -> int:
    """List recent ingest jobs, newest first.

    Args:
        args: Parsed arguments.

    Returns:
        Process exit code.
    """
    from .store import IngestStore

    settings = _settings()
    store = IngestStore(settings.db_path)
    try:
        rows = store.list_jobs(limit=args.limit)
    finally:
        store.close()

    if not rows:
        print("no ingest jobs yet")
        return 0

    print(f"{'job':<30}{'dataset':<16}{'state':<12}{'done':>7}{'failed':>8}{'rows':>10}  finished")
    print("-" * 92)
    for row in rows:
        finished = (row.finished_at or "")[:19].replace("T", " ")
        print(
            f"{row.job_id:<30}{row.dataset:<16}{row.state:<12}"
            f"{row.done_chunks:>7}{row.failed_chunks:>8}{row.rows_written:>10}  {finished}"
        )
    return 0


def _auto(args: argparse.Namespace) -> int:
    """List or change which datasets the daily job collects.

    Args:
        args: Parsed arguments.

    Returns:
        Process exit code: 0 on success, 1 on a refused change.
    """
    from . import cards
    from .store import IngestStore

    settings = _settings()
    store = IngestStore(settings.db_path)
    try:
        if args.action == "list":
            rows = sorted(store.auto_settings().items())
            if not rows:
                print("nothing enrolled; run `local-ingest auto enable <dataset>`")
                return 0
            print(f"{'dataset':<18}{'enabled':<10}{'lookback':>9}")
            print("-" * 38)
            for name, row in rows:
                print(f"{name:<18}{'yes' if row.get('enabled') else 'no':<10}{row.get('lookback_days'):>9}")
            return 0

        if not args.dataset:
            print(f"error: `auto {args.action}` needs a dataset name")
            return 1
        if cards.load(args.dataset, settings=settings) is None:
            # A typo would otherwise write a row that never collects anything and
            # never explains why.
            print(f"error: no card for {args.dataset!r} (see `local-ingest status`)")
            return 1

        enabled = args.action == "enable"
        store.set_auto(args.dataset, enabled=enabled, lookback_days=args.lookback)
        print(f"{args.dataset}: {'enabled' if enabled else 'disabled'}")
        return 0
    finally:
        store.close()
