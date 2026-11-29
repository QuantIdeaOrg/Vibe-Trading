"""Generate new factor modules.

This is a separate tool rather than another action on ``research_lab``, and the
reason is measured. ``research_lab``'s description opens with "run research-only
experiments from saved run artifacts" — accurate for five of its six actions,
which all take a ``run_dir``. Mining does not. Given "帮我挖一批波动率因子", the
model called ``alpha_bench`` (scores the 183 existing GTJA factors and returned a
ranking) instead of this, because the tool that actually mines was an exception
buried in an enum.

The distinction the description has to carry: ``alpha_bench`` scores factors that
already exist; this one invents ones that do not.
"""

from __future__ import annotations

from typing import Any

from src.agent.tools import BaseTool

_THEMES = [
    "momentum",
    "reversal",
    "volume",
    "volatility",
    "quality",
    "value",
    "liquidity",
    "microstructure",
    "sentiment",
    "growth",
    "leverage",
]


class FactorMiningTool(BaseTool):
    """Propose, write and evaluate new factors that are not in the zoo yet."""

    name = "factor_mining"
    description = (
        "Create NEW alpha factors that do not exist yet: propose hypotheses, write .py modules, "
        "validate them and measure their IC. "
        "This is NOT the same as alpha_bench. alpha_bench scores factors already in the zoo and "
        "returns a ranking; factor_mining invents new ones and reports which survived. "
        "Use factor_mining when the user asks to mine, discover, create or invent factors. "
        "Use alpha_bench when they ask which existing factors are strong. "
        "A round takes about 30 seconds and is synchronous, so use rounds=1 from a conversation; "
        "for a longer run tell the user to execute 'vibe-trading factor-mining run --rounds N'."
    )
    is_readonly = False
    repeatable = True
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "universe": {
                "type": "string",
                "description": "Bench universe. Default csi300.",
                "enum": ["csi300", "sp500", "nifty100"],
            },
            "rounds": {
                "type": "integer",
                "description": "Propose/evaluate passes. Keep at 1 in conversation; each round takes minutes.",
                "minimum": 1,
                "maximum": 5,
                "default": 1,
            },
            "candidates": {
                "type": "integer",
                "description": "Hypotheses per round.",
                "minimum": 1,
                "maximum": 6,
                "default": 2,
            },
            "horizon": {
                "type": "integer",
                "description": "Forward-return horizon in bars. Default 5, matching decay_horizon.",
                "minimum": 1,
                "maximum": 20,
                "default": 5,
            },
            "theme": {
                "type": "string",
                "description": (
                    "Focus the proposals on one theme. Without it the model picks, and it "
                    "favours whichever namespace lists the most fields."
                ),
                "enum": _THEMES,
            },
            "exclude_themes": {
                "type": "array",
                "items": {"type": "string", "enum": _THEMES},
                "description": "Themes the hypotheses must avoid. Use when the user says 'not money flow again'.",
            },
            "objective": {
                "type": "string",
                "description": "Free-form steer passed to the hypothesis prompt.",
            },
        },
        "additionalProperties": False,
    }

    def execute(self, **kwargs: Any) -> str:
        """Run one mining job through the shared job/report envelope.

        Args:
            **kwargs: ``universe``, ``rounds``, ``candidates``, ``horizon``,
                ``theme``, ``exclude_themes``, ``objective``.

        Returns:
            A short human-readable summary of what survived.
        """
        from src.research_lab import service

        payload = {key: value for key, value in kwargs.items() if value is not None}
        try:
            job = service.run("factor_mining", payload)
        except Exception as exc:  # noqa: BLE001 - surface failures as text, not a raise
            return f"factor_mining failed: {type(exc).__name__}: {exc}"

        if job.get("status") != "completed":
            return f"factor_mining did not complete: {job.get('error') or job.get('status')}"

        result = job.get("result") or {}
        rounds = result.get("rounds") or []
        confirmed = result.get("confirmed") or []

        lines = [
            f"factor_mining on {result.get('universe')}, {len(rounds)} round(s), "
            f"{result.get('llm_calls')} model calls.",
            f"Survivors: {len(confirmed)}.",
        ]
        for item in confirmed:
            ic = item.get("ic")
            ic_text = f"{ic:+.4f}" if isinstance(ic, (int, float)) else "n/a"
            count = item.get("ic_count")
            lines.append(
                f"  {item.get('factor_id')}: IC {ic_text} over {count} sessions "
                f"({item.get('verdict')})"
            )
        for round_ in rounds:
            for candidate in round_.get("candidates") or []:
                metrics = candidate.get("metrics") or {}
                ic = metrics.get("ic_mean")
                ic_text = f"{ic:+.4f}" if isinstance(ic, (int, float)) else "n/a"
                action = metrics.get("refined_action")
                suffix = f" (refined by {action})" if action else ""
                lines.append(
                    f"  round {round_.get('index')}: {candidate.get('factor_id')} "
                    f"IC {ic_text} {candidate.get('verdict')}{suffix}"
                )
            if round_.get("stop_reason"):
                lines.append(f"  stopped: {round_['stop_reason']}")

        if not confirmed:
            lines.append(
                "No hypothesis survived. That is a result about the hypotheses, not a failure "
                "to run: the evaluation rejected them on IC, stability and sample count."
            )
        lines.append(f"Artifacts: {result.get('zoo_root')}")
        return "\n".join(lines)
