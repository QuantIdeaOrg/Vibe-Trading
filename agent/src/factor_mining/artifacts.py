"""Persist mining outcomes as research artifacts.

The loop already produces everything a record needs — a hypothesis, the
mechanism behind it, the measured IC, and a verdict — and writes it to
``report.json`` inside the job directory. What it did not do is put that
anywhere durable outside the job. So a refuted hypothesis lived in one run's
report until the run was deleted, and the next propose call had no way to learn
that the idea had already been tried.

One artifact per hypothesis, not one per run. The unit a reader cares about is
"the claim about volatility reversion", and successive tests of that claim are
revisions of it — which is what makes the artifact table answer "has this been
tried, and what happened" instead of "what did run 391a79e2 produce".
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

#: Verdicts that mean the hypothesis did not survive evaluation.
_REFUTED = frozenset({"dead", "refuted", "rejected", "failed"})


def _verification_status(verdict: str) -> str:
    """Map a mining verdict onto the artifact vocabulary.

    Args:
        verdict: The candidate's verdict string.

    Returns:
        ``verified``, ``refuted`` or ``unverified``.
    """
    normalised = (verdict or "").strip().lower()
    if normalised in _REFUTED:
        return "refuted"
    if normalised in {"verified", "confirmed", "survived"}:
        return "verified"
    return "unverified"


def _render(candidate: dict[str, Any], round_index: int, universe: str) -> str:
    """Render one candidate as the artifact body.

    Written as prose rather than a JSON dump on purpose: this text is what a
    later propose call reads when deciding whether an idea is worth trying, and
    a reader deciding the same thing months afterwards. Numbers without the
    claim they support are not a record.

    Args:
        candidate: One candidate from a round.
        round_index: Which round produced it.
        universe: Bench universe key.

    Returns:
        Markdown body.
    """
    metrics = candidate.get("metrics") or {}
    score = metrics.get("ic_mean")
    score_text = f"{score:+.4f}" if isinstance(score, (int, float)) else "n/a"
    count = metrics.get("ic_count")
    ratio = metrics.get("ic_positive_ratio")
    ratio_text = f"{ratio:.2f}" if isinstance(ratio, (int, float)) else "n/a"

    lines = [
        f"# {candidate.get('hypothesis') or candidate.get('factor_id')}",
        "",
        f"**Mechanism.** {candidate.get('economic_logic') or 'not stated'}",
        "",
        f"**Formula.** `{candidate.get('formula_sketch') or 'not stated'}`",
        "",
        f"**Theme.** {candidate.get('theme') or 'unknown'} · "
        f"**expected direction** {candidate.get('expected_direction') or 'unknown'} · "
        f"**universe** {universe}",
        "",
        "## Result",
        "",
        f"- factor `{candidate.get('factor_id')}`",
        f"- verdict **{candidate.get('verdict')}**",
        f"- IC mean {score_text} over {count if count is not None else 'n/a'} sessions",
        f"- IC positive ratio {ratio_text}",
        f"- produced in round {round_index}",
        "",
    ]

    error = candidate.get("validate_error")
    if error:
        lines.extend(["## Failure", "", f"Validation rejected the module: {error}", ""])

    if _verification_status(str(candidate.get("verdict"))) == "refuted":
        lines.extend(
            [
                "## What this rules out",
                "",
                "The claim above was measurable on this universe and did not predict "
                "returns at the stated horizon. Re-testing the same mechanism on the "
                "same universe would produce the same answer; a later attempt should "
                "change the mechanism, not the window.",
                "",
            ]
        )
    return "\n".join(lines)


def record_mining_artifacts(
    *,
    job_id: str,
    universe: str,
    rounds: list[dict[str, Any]],
    data_as_of: str,
) -> int:
    """Write one artifact revision per mined hypothesis.

    Never raises. A mining run that produced results must not be marked failed
    because recording them went wrong — the run's own report is authoritative,
    and this is a derived index over it.

    Args:
        job_id: Job the candidates came from, recorded as evidence provenance.
        universe: Bench universe key.
        rounds: The ``rounds`` list from the mining result.
        data_as_of: Last session covered by the panel used for evaluation.

    Returns:
        Number of revisions written.
    """
    from src.research_artifacts import ResearchArtifactStore

    written = 0
    store: Any | None = None
    try:
        store = ResearchArtifactStore()
        for round_ in rounds:
            round_index = round_.get("index")
            for candidate in round_.get("candidates") or []:
                hypothesis = (candidate.get("hypothesis") or "").strip()
                factor_id = (candidate.get("factor_id") or "").strip()
                if not hypothesis or not factor_id:
                    continue

                # Append to the series that already exists for this claim, so a
                # re-run shows up as a new revision rather than a second row
                # that happens to share a sentence.
                existing = store.search(subject=hypothesis, universe=universe, limit=1)
                artifact_id = existing[0].artifact_id if existing else None

                metrics = candidate.get("metrics") or {}
                evidence = [
                    {
                        "kind": "factor_backtest",
                        "run_id": job_id,
                        "factor_id": factor_id,
                        "ic_mean": metrics.get("ic_mean"),
                        "ic_count": metrics.get("ic_count"),
                        "verdict": candidate.get("verdict"),
                        "round": round_index,
                    }
                ]
                store.save(
                    artifact_id=artifact_id,
                    subject=hypothesis,
                    universe=universe,
                    content=_render(candidate, round_index or 0, universe),
                    data_as_of=data_as_of,
                    evidence=evidence,
                    verification_status=_verification_status(str(candidate.get("verdict"))),
                    hypothesis_id=factor_id,
                    run_id=job_id,
                )
                written += 1
    except Exception as exc:  # noqa: BLE001 - an index must never fail the run
        logger.warning("mining artifacts not recorded (%s): %s", type(exc).__name__, exc)
    finally:
        if store is not None:
            try:
                store.close()
            except Exception:  # noqa: BLE001
                pass
    return written
