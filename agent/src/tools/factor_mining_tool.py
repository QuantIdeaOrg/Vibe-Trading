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


#: Jobs this process has started and not yet finished.
#:
#: Process-local on purpose: nothing else enforces a limit on this path. The
#: web route keeps its own counter for jobs it starts, but this tool runs inside
#: the agent process and never goes through it. Two concurrent mining runs would
#: compete for the same Tushare quota and the same cores, and the second one
#: would mostly slow the first down.
_RUNNING: set[str] = set()
_MAX_RUNNING = 2


def _run_and_release(identifier: str) -> None:
    """Execute one queued job, always clearing it from the running set.

    Args:
        identifier: Job id to execute.
    """
    from src.research_lab import service

    try:
        service.execute_job(identifier)
    finally:
        _RUNNING.discard(identifier)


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
        "Queues the job and returns immediately — it does not wait for the run. "
        "Tell the user the job id and that each round appears on the research lab page as "
        "it finishes; do not invent results, and do not claim a factor was found."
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
                "description": (
                    "Propose/evaluate passes. Each round takes a few minutes and the job runs "
                    "in the background, so this no longer has to stay at 1."
                ),
                "minimum": 1,
                "maximum": 20,
                "default": 2,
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
        """Queue a mining job and return where to watch it.

        Queued, not run. A five-round job spends tens of minutes in model calls
        and evaluation, and blocking the conversation for that long gives the
        user no progress, no way to intervene, and no result if they close the
        window. Running it here in the background keeps one job store: the page
        polls what the conversation started rather than holding a second copy.

        Args:
            **kwargs: ``universe``, ``rounds``, ``candidates``, ``horizon``,
                ``theme``, ``exclude_themes``, ``objective``.

        Returns:
            A short message naming the job and where progress appears.
        """
        import threading

        from src.research_lab import service

        if len(_RUNNING) >= _MAX_RUNNING:
            return (
                f"Refused: {len(_RUNNING)} mining jobs are already running "
                f"({', '.join(sorted(_RUNNING))}). Wait for one to finish — concurrent "
                f"runs compete for the same Tushare quota and the same CPU."
            )

        payload = {key: value for key, value in kwargs.items() if value is not None}

        # The user's own words, taken from the turn context rather than from
        # `kwargs`: it never passes through the model, so it cannot be
        # paraphrased away. Empty under the CLI and in tests, which is fine —
        # the field is a record, not a requirement.
        from src.agent.turn_context import current_user_message

        prompt_text = current_user_message().strip()
        if prompt_text:
            payload["user_prompt"] = prompt_text[:4000]

        try:
            job = service.create_job("factor_mining", payload)
        except Exception as exc:  # noqa: BLE001 - surface failures as text, not a raise
            return f"factor_mining could not start: {type(exc).__name__}: {exc}"

        identifier = str(job["id"])
        _RUNNING.add(identifier)
        # Daemon: an interactive session that ends must not keep the process
        # alive waiting for a run the user has walked away from. study.json is
        # on disk either way, so the page can still show whatever finished.
        threading.Thread(
            target=_run_and_release, args=(identifier,), daemon=True
        ).start()

        request = job.get("request") or {}
        steer = f"theme={request.get('theme') or 'any'}"
        if request.get("exclude_themes"):
            steer += f", exclude={request['exclude_themes']}"
        if request.get("objective"):
            steer += f", note={request['objective']!r}"

        return "\n".join(
            [
                f"Started factor mining as job {identifier}.",
                f"  universe: {request.get('universe')}",
                f"  scale   : {request.get('rounds')} round(s) × "
                f"{request.get('candidates')} candidates, {request.get('horizon')}-bar horizon",
                f"  steer   : {steer}",
                "",
                f"Progress: [open the research lab](/research-lab?job={identifier})",
                "Each round appears there as it finishes. The job keeps running if this "
                "conversation ends, and no factor has been found yet — do not report "
                "results before checking the page. Keep that link in your reply; a bare "
                "path is not clickable.",
                f"Artifacts: ~/.vibe-trading/runs/study-{identifier}/mining/",
            ]
        )
