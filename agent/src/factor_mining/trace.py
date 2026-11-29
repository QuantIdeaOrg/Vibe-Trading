"""Round-by-round record of a factor-mining run.

The trace is the loop's memory: it is what the next round's prompt is built
from, what `report.json` is assembled from, and what a crashed run can be
resumed from. It is deliberately plain dataclasses plus `asdict` rather than a
schema library — the shape is small and the JSON is the contract.

Written after every round, not once at the end. A five-round run costs tens of
minutes of evaluation; committing only at the end would mean an interruption
discards all of it.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    """UTC timestamp, second precision — enough to order rounds."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Candidate:
    """One hypothesis taken through the pipeline.

    Attributes:
        hypothesis: The claim being tested, in one sentence.
        economic_logic: Why it should predict returns. Empty means the model
            failed to justify it, which `factor-mining` treats as a defect.
        expected_direction: ``positive`` / ``negative`` / ``unknown``.
        factor_id: Registry id assigned by the model, or empty if generation failed.
        code: The generated module source.
        validated: Whether AST + metadata accepted it.
        validate_error: Rejection reason, empty when validated.
        metrics: Whatever ``run_bench`` returned for this factor.
        verdict: ``confirmed_alive`` / ``reversed_strict`` / ``dead`` / ``skipped``.
    """

    hypothesis: str = ""
    economic_logic: str = ""
    expected_direction: str = "unknown"
    # Carried through from the proposal so a run can be grouped by evidence
    # source. Nothing consumes it yet; without it the trace cannot answer "has
    # this whole family failed three rounds running", which is the question the
    # `explore` mechanism will need.
    theme: str = ""
    factor_id: str = ""
    code: str = ""
    validated: bool = False
    validate_error: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)
    verdict: str = "skipped"

    @property
    def survived(self) -> bool:
        """True when the factor is usable, in either direction.

        Two vocabularies reach this field: ``run_bench`` (coarse) reports
        ``alive`` / ``reversed`` / ``dead``, while ``run_bench_strict`` reports
        ``confirmed_alive`` / ``reversed_strict``. Both count — a significant
        factor with the wrong sign is still a factor, and dropping it discards a
        real signal.
        """
        return self.verdict in {"alive", "reversed", "confirmed_alive", "reversed_strict"}


@dataclass
class Round:
    """One pass of propose → generate → validate → evaluate."""

    index: int
    candidates: list[Candidate] = field(default_factory=list)
    started_at: str = field(default_factory=_now)
    finished_at: str = ""
    llm_calls: int = 0
    stop_reason: str = ""

    @property
    def survived(self) -> int:
        """Number of candidates usable after this round."""
        return sum(1 for candidate in self.candidates if candidate.survived)

    def summary(self) -> dict[str, Any]:
        """Compact form for the next round's prompt and for `report.json`."""
        return {
            "index": self.index,
            "hypotheses": len(self.candidates),
            "validated": sum(1 for c in self.candidates if c.validated),
            "survived": self.survived,
            "finished_at": self.finished_at,
        }


@dataclass
class Trace:
    """Everything one mining run produced.

    Attributes:
        universe: Bench universe key, e.g. ``csi300``.
        period: ``start/end`` as the bench expects.
        rounds: Completed rounds in order.
        zoo_root: Where generated modules were written.
        started_at: Run start timestamp.
    """

    universe: str
    period: str
    zoo_root: str = ""
    started_at: str = field(default_factory=_now)
    rounds: list[Round] = field(default_factory=list)
    # One entry per round that had at least two survivors. Kept at the run level
    # rather than on the round because a combination spans factors, and the
    # question later asked of it ("was the combination better than its parts")
    # is a whole-run comparison.
    combinations: list[dict[str, Any]] = field(default_factory=list)

    @property
    def confirmed(self) -> list[Candidate]:
        """Candidates that passed strict evaluation, in either direction."""
        return [c for round_ in self.rounds for c in round_.candidates if c.survived]

    @property
    def llm_calls(self) -> int:
        """Total model calls across rounds."""
        return sum(round_.llm_calls for round_ in self.rounds)

    def append(self, round_: Round) -> None:
        """Add a finished round."""
        self.rounds.append(round_)

    def recent(self, limit: int = 3) -> list[Round]:
        """Most recent rounds, for prompt construction."""
        return self.rounds[-limit:]

    def to_dict(self) -> dict[str, Any]:
        """Full serialisable form, used for ``report.json``."""
        return {
            "universe": self.universe,
            "period": self.period,
            "zoo_root": self.zoo_root,
            "started_at": self.started_at,
            "llm_calls": self.llm_calls,
            "rounds": [
                {
                    **asdict(round_),
                    "summary": round_.summary(),
                }
                for round_ in self.rounds
            ],
            "combinations": self.combinations,
            "confirmed": [
                {
                    "factor_id": candidate.factor_id,
                    "hypothesis": candidate.hypothesis,
                    "verdict": candidate.verdict,
                    "ic": candidate.metrics.get("ic_mean"),
                    "ir": candidate.metrics.get("ir"),
                    # Sample count has to travel with the score. An IC of 0.25
                    # over five non-overlapping windows is not a finding, and
                    # without this field nothing in the summary says so.
                    "ic_count": candidate.metrics.get("ic_count"),
                    "ic_positive_ratio": candidate.metrics.get("ic_positive_ratio"),
                }
                for candidate in self.confirmed
            ],
        }

    def save(self, path: Path) -> None:
        """Write the whole trace, and the latest round on its own.

        The per-round file is what makes a long run observable: the UI (or a
        human tailing the directory) can see round 3 finish without waiting for
        round 5. The aggregate is rewritten each time so a reader that only
        wants the current state never has to walk the directory.

        Args:
            path: Directory to write into. Created if missing.
        """
        path.mkdir(parents=True, exist_ok=True)
        (path / "report.json").write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if self.rounds:
            latest = self.rounds[-1]
            (path / f"round-{latest.index}.json").write_text(
                json.dumps(asdict(latest), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
