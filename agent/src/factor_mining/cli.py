"""CLI entry for the mining loop.

Registers ``vibe-trading factor-mining run``, mirroring the shape of
``src/research_lab/cli.py``: ``add_subparser`` builds the parser, ``dispatch``
executes and returns an exit code.

Console first, by design. `04 §8` notes that the CLI and any future UI read the
same ``report.json``, so building the CLI first fixes the contract before a
second consumer can drift from it.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path


def add_subparser(subparsers):
    """Register the ``factor-mining`` command tree.

    Args:
        subparsers: The object returned by ``ArgumentParser.add_subparsers(...)``.

    Returns:
        The parser for this command.
    """
    parser = subparsers.add_parser(
        "factor-mining",
        help="Propose, generate and evaluate new alpha factors in a loop",
    )
    commands = parser.add_subparsers(dest="mining_command", required=True)

    run = commands.add_parser(
        "run",
        help="Run the mining loop; writes report.json and per-round traces",
    )
    run.add_argument("--universe", default="csi300", help="Bench universe key (default: csi300)")
    run.add_argument("--rounds", type=int, default=1, help="Propose/evaluate passes (default: 1)")
    run.add_argument("--candidates", type=int, default=3, help="Hypotheses per round (default: 3)")
    run.add_argument(
        "--period",
        default=None,
        help="start/end, e.g. 2025-01-02/2026-11-27 (default: 2025-01-02 through today)",
    )
    run.add_argument("--objective", default="", help="Extra steer for the propose step")
    run.add_argument(
        "--horizon",
        type=int,
        default=5,
        help="Forward-return horizon in bars (default: 5, matching decay_horizon)",
    )
    run.add_argument(
        "--target",
        type=int,
        default=8,
        help="Stop early once this many factors survive (default: 8)",
    )
    run.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Where to write the zoo and trace (default: ~/.vibe-trading/factor_mining/<timestamp>)",
    )
    run.add_argument("--model", default=None, help="Model override; provider default when omitted")
    run.add_argument(
        "--max-calls",
        type=int,
        default=60,
        help="Stop between rounds once this many model calls were spent (default: 60)",
    )
    run.add_argument("--no-refine", action="store_true", help="Skip the deterministic transform pass")
    run.add_argument("--no-combine", action="store_true", help="Skip combining each round's survivors")
    run.add_argument("--no-reflect", action="store_true", help="Skip diagnosing a round that produced nothing")
    run.add_argument("--json", action="store_true", help="Emit the complete trace as JSON")
    return parser


def _default_output_dir() -> Path:
    """Timestamped directory under the user's Vibe-Trading home.

    Returns:
        A path that does not exist yet.
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return Path.home() / ".vibe-trading" / "factor_mining" / stamp


def dispatch(args: argparse.Namespace) -> int:
    """Execute the requested mining command.

    Args:
        args: Parsed arguments.

    Returns:
        Process exit code: 0 on success, 2 when the run raised.
    """
    if args.mining_command != "run":
        return 2

    from src.factor_mining.loop import run_mining

    output_dir = args.output_dir or _default_output_dir()
    try:
        result = run_mining(
            universe=args.universe,
            rounds=args.rounds,
            candidates=args.candidates,
            period=args.period,
            objective=args.objective,
            output_dir=output_dir,
            model=args.model,
            max_calls=args.max_calls,
            horizon=args.horizon,
            target=args.target,
            refine=not args.no_refine,
            combine=not args.no_combine,
            reflect=not args.no_reflect,
        )
    except Exception as exc:  # noqa: BLE001 - surface any failure as a non-zero exit
        print(f"factor-mining failed: {type(exc).__name__}: {exc}")
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        confirmed = result.get("confirmed") or []
        print(f"\noutput: {output_dir}")
        print(f"model calls: {result.get('llm_calls')}")
        print(f"confirmed: {len(confirmed)}")
        for item in confirmed:
            ic = item.get("ic")
            ic_text = f"{ic:+.4f}" if isinstance(ic, (int, float)) else "n/a"
            count = item.get("ic_count")
            # Printing the sample count next to IC is the difference between
            # "IC +0.2549 alive" and "IC +0.2549 alive over 5 sessions", and the
            # first one is how a noise result gets taken seriously.
            count_text = f"n={count}" if isinstance(count, int) else "n=?"
            print(
                f"  {item.get('factor_id', '?'):<32} IC {ic_text}  "
                f"{count_text:<8} {item.get('verdict')}"
            )
        for combo in result.get("combinations") or []:
            print(
                f"  combo r{combo.get('round')} {combo.get('method')}: "
                f"IC {combo.get('ic'):+.4f} vs best single {combo.get('best_single_ic'):+.4f}"
                f" (n={combo.get('n')})"
            )
        for round_ in result.get("rounds") or []:
            reason = round_.get("stop_reason")
            if reason:
                print(f"stopped: {reason}")
    return 0
