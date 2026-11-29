"""The mining loop: propose → generate → validate → evaluate, repeated.

Scope of this first version: **single-pass evaluation only**. Each candidate goes
through `run_bench` (1x cost) and nothing finer. `run_bench_strict` costs 6x —
one real run plus five random controls — and `03 §7.4` reserves it for candidates
that already survived the coarse pass. Adding it later is a sequencing change,
not a redesign.

What is deliberately absent, and why:

- **No refinement pipeline** (`07`): it needs the ACTIONS registry and the
  multi-testing wiring, neither of which exists yet.
- **No remedy table** (`08`): same, plus it only pays off once there is a corpus
  of trace to learn from.
- **No mutation**: `07 §6` rejects searching over windows as selection bias.
- **No parallelism**: `03 §7.2` defers it; three unresolved questions (budget
  split, dedup, global early stop) would each get decided accidentally here.

The loop writes its trace after every round, so an interrupted five-round run
keeps whatever finished (see `trace.py`).
"""

from __future__ import annotations

import ast
import json
import re
import time
from pathlib import Path
from typing import Any

from src.factor_mining import prompts
from src.factor_mining.trace import Candidate, Round, Trace

_DEFAULT_PERIOD_START = "2025-01-02"


def _strip_fences(text: str) -> str:
    """Remove a markdown code fence if the model wrapped its answer in one.

    Asked not to, models still do it roughly one time in five. Cheaper to strip
    than to spend a repair turn on formatting.

    Args:
        text: Raw model output.

    Returns:
        The inner code when a fenced block is present, otherwise the input with
        surrounding whitespace trimmed.
    """
    match = re.search(r"```(?:python)?\s*\n(.*?)```", text, re.DOTALL)
    return (match.group(1) if match else text).strip()


def _extract_json(text: str) -> dict[str, Any]:
    """Parse the JSON object in a model reply, tolerating a fence around it.

    Args:
        text: Raw model output.

    Returns:
        The parsed object.

    Raises:
        ValueError: If no JSON object can be parsed.
    """
    cleaned = _strip_fences(text)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Fall back to the outermost braces; models occasionally prepend a
        # sentence despite being told not to.
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise ValueError(f"no JSON object in reply: {cleaned[:200]!r}") from None
        return json.loads(cleaned[start : end + 1])


class _LLM:
    """Thin wrapper that counts calls.

    The count is the only budget signal this version reports. `06` limits
    repairs per candidate; a run-level cap falls out of ``max_calls`` here.
    """

    def __init__(self, model: str | None = None, timeout: int = 180) -> None:
        from src.providers.chat import ChatLLM

        self._llm = ChatLLM(model) if model else ChatLLM()
        self._timeout = timeout
        self.calls = 0
        self.last_error = ""

    def ask(self, system: str, user: str) -> str:
        """Send one system+user pair and return the text reply.

        A provider failure returns an empty string instead of raising. One
        timeout during a five-round run should cost that round, not the whole
        run: the trace already holds the rounds that finished, and the empty
        reply flows into the ``no_hypotheses`` accounting rather than aborting.

        Args:
            system: System prompt.
            user: User prompt.

        Returns:
            The reply content, or an empty string on error.
        """
        self.calls += 1
        try:
            response = self._llm.chat(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                timeout=self._timeout,
            )
        except Exception as exc:  # noqa: BLE001 - a provider failure is expected
            self.last_error = f"{type(exc).__name__}: {exc}"
            return ""
        return (response.content or "").strip()


def _panel_fields() -> str:
    """Field inventory for the prompt, read from the loaders that serve it.

    Every name here must be spelled exactly: an unknown one aborts the whole
    bench, not just that factor. Hardcoding them in the prompt failed twice —
    ``buy_lg`` instead of ``buy_lg_amount``, then ``pb_ttm`` instead of ``pb`` —
    each costing a full round. Reading from the loader constants means the
    prompt cannot drift from what the loaders actually accept.

    Returns:
        A short bullet list.
    """
    from backtest.loaders.moneyflow_loader import MONEY_FLOW_FIELDS
    from backtest.loaders.valuation_loader import VALUATION_FIELDS

    return (
        "- prices: open high low close volume vwap amount\n"
        f"- `val:<field>`: {', '.join(VALUATION_FIELDS)}\n"
        f"- `mf:<field>`: {', '.join(MONEY_FLOW_FIELDS)}\n"
        '- `sector`: declare `"requires_sector": true` and read panel["sector"]'
    )


def _existing_summary(registry: Any, limit: int = 40) -> str:
    """One line per existing factor, for the propose prompt.

    Truncated to ``limit`` because the point is to show what mechanisms are
    already covered, not to enumerate 478 modules.

    Args:
        registry: Registry to summarise.
        limit: Maximum entries.

    Returns:
        Newline-joined ``id: themes`` lines.
    """
    lines = []
    for factor_id in sorted(registry.list())[:limit]:
        meta = registry.get(factor_id).meta or {}
        themes = ", ".join(meta.get("theme", []) or [])
        lines.append(f"  {factor_id}: {themes}")
    return "\n".join(lines) if lines else "  (empty)"


def _is_negative(value: Any) -> bool:
    """Whether a metric is a real number below zero.

    Extracted so callers do not compare a ``None | float`` inside a generator
    expression, where a type checker cannot see the isinstance guard.

    Args:
        value: Metric value, possibly missing.

    Returns:
        True only for actual negative numbers.
    """
    return isinstance(value, (int, float)) and value < 0


def _feedback_block(trace: Trace, detail_limit: int = 6) -> str:
    """Summarise recent rounds for the next propose call.

    Three outcomes are reported, not two: kept, rejected at validation, and
    scored dead. The first version dropped the third — its branch tested
    ``candidate.validate_error``, which is empty for a module that validated and
    then failed evaluation. That is the commonest case of all, so a round whose
    nine factors all died produced a block saying only "these names are taken",
    and the next round had nothing to learn from.

    IC and the positive ratio are included because they are what distinguishes
    "no predictive power" from "systematically inverted" — and an inverted
    factor is usable (``07 §5``). The hypothesis text is included because a
    factor id alone does not say which line of reasoning failed.

    Args:
        trace: Trace so far.
        detail_limit: Candidates described in full per round; the rest are
            summarised as a count, to keep the block from crowding the prompt.

    Returns:
        A short markdown block, or empty string on the first round.
    """
    if not trace.rounds:
        return ""

    lines = ["Previous rounds:"]
    for round_ in trace.recent(3):
        summary = round_.summary()
        lines.append(
            f"  round {summary['index']}: {summary['hypotheses']} proposed, "
            f"{summary['validated']} validated, {summary['survived']} survived"
        )

        validated = [c for c in round_.candidates if c.validated]
        shown = round_.candidates[:detail_limit]
        hidden = len(round_.candidates) - len(shown)

        for candidate in shown:
            if not candidate.validated:
                lines.append(f"    rejected: {candidate.validate_error[:70]}")
                continue

            metrics = candidate.metrics or {}
            ic = metrics.get("ic_mean")
            ratio = metrics.get("ic_positive_ratio")
            ic_text = f"{ic:+.4f}" if isinstance(ic, (int, float)) else "n/a"
            ratio_text = f"{ratio:.2f}" if isinstance(ratio, (int, float)) else "n/a"
            # `excluded` means the universe cannot serve the factor's inputs —
            # it was never scored. Showing it as `dead` would suggest the idea
            # failed when in fact it was never tested.
            if candidate.survived:
                label = "kept  "
            elif candidate.verdict in {"excluded", "skipped"}:
                label = "skip  "
            else:
                label = "dead  "
            lines.append(
                f"    {label}{candidate.factor_id}  IC {ic_text}  ratio {ratio_text}"
            )
            if candidate.hypothesis:
                lines.append(f"        {candidate.hypothesis[:90]}")

        if hidden > 0:
            lines.append(f"    ... and {hidden} more")

        # A round where every validated candidate came out negative is the one
        # case where the sign, not the mechanism, is the likely problem.
        if validated and all(_is_negative(c.metrics.get("ic_mean")) for c in validated):
            lines.append(
                "  note: every candidate this round had negative IC. If any was near "
                "the threshold in magnitude, the sign may simply be inverted — "
                "proposing the reversed hypothesis is worth a round."
            )

    used = sorted({c.factor_id for r in trace.rounds for c in r.candidates if c.factor_id})
    if used:
        lines.append("Already tried (do not repeat): " + ", ".join(used))
    return "\n".join(lines)


def _compose_objective(objective: str, theme: str | None, exclude: list[str] | None) -> str:
    """Turn structured steering into the single string the propose prompt takes.

    The prompt has one free-text slot, but callers have three kinds of intent:
    a free-form steer, a theme to focus on, and themes to avoid. Composing here
    keeps the prompt unchanged and lets a conversational caller pass structure
    instead of writing English.

    Args:
        objective: Free-form steer, may be empty.
        theme: Theme to focus on, or None.
        exclude: Themes to avoid, or None.

    Returns:
        A single sentence-joined instruction, empty when nothing was given.
    """
    parts = []
    if objective.strip():
        parts.append(objective.strip())
    if theme:
        parts.append(f"Focus on the {theme} theme.")
    if exclude:
        parts.append(f"Do not propose these themes: {', '.join(exclude)}.")
    return " ".join(parts)


def _propose(llm: _LLM, registry: Any, trace: Trace, count: int, objective: str) -> list[dict]:
    """Ask the model for ``count`` hypotheses.

    Args:
        llm: Model wrapper.
        registry: Existing factors, for the duplicate-avoidance block.
        trace: Trace so far, for the feedback block.
        count: How many hypotheses to request.
        objective: Extra instruction (theme constraint, user steer).

    Returns:
        Hypothesis dicts. Empty when the reply cannot be parsed.
    """
    user = prompts.PROPOSE_USER.format(
        universe=trace.universe,
        panel_fields=_panel_fields(),
        existing=_existing_summary(registry),
        feedback=_feedback_block(trace),
        count=count,
        objective=objective,
    )
    reply = llm.ask(prompts.PROPOSE_SYSTEM, user)
    if not reply:
        # Distinguish "provider failed" from "reply had no JSON": both end as an
        # empty round, but only the first is worth showing.
        if llm.last_error:
            print(f"  model call failed: {llm.last_error}")
        return []
    try:
        payload = _extract_json(reply)
    except (ValueError, json.JSONDecodeError):
        print(f"  reply had no parsable JSON: {reply[:120]!r}")
        return []
    items = payload.get("hypotheses") or []
    return [item for item in items if isinstance(item, dict)][:count]


def _write_module(zoo_root: Path, factor_id: str, code: str) -> Path:
    """Write a generated module into the experiment zoo.

    Args:
        zoo_root: Experiment zoo root.
        factor_id: File stem.
        code: Module source.

    Returns:
        The path written.
    """
    target = zoo_root / "experimental" / f"{factor_id}.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(code, encoding="utf-8")
    return target


def _candidate_from(
    llm: _LLM,
    zoo_root: Path,
    hypothesis: dict,
    max_repairs: int = 1,
    max_calls: int = 60,
    budget_used: int = 0,
) -> Candidate:
    """Generate one module and validate it, repairing once on failure.

    The budget is checked before every model call rather than once per round:
    ``max_calls`` used to be tested only after a round finished, so a round that
    started with two calls left could still spend ten, repairs included.

    Args:
        llm: Model wrapper.
        zoo_root: Experiment zoo root.
        hypothesis: One entry from ``_propose``.
        max_repairs: Repair attempts after the first failure.
        max_calls: Hard cap on cumulative model calls.
        budget_used: Calls already spent when this candidate started.

    Returns:
        A populated candidate; ``validated`` says whether it can be evaluated.
    """
    from src.factors.registry import Registry

    candidate = Candidate(
        hypothesis=str(hypothesis.get("hypothesis", "")),
        economic_logic=str(hypothesis.get("economic_logic", "")),
        expected_direction=str(hypothesis.get("expected_direction", "unknown")),
        theme=str(hypothesis.get("theme", "")),
    )

    if llm.calls >= max_calls:
        candidate.validate_error = (
            f"model budget exhausted ({llm.calls}/{max_calls}) before generation"
        )
        return candidate

    code = _strip_fences(
        llm.ask(
            prompts.GENERATE_SYSTEM,
            prompts.GENERATE_USER.format(
                hypothesis=candidate.hypothesis,
                economic_logic=candidate.economic_logic,
                expected_direction=candidate.expected_direction,
                formula_sketch=hypothesis.get("formula_sketch", ""),
                theme=hypothesis.get("theme", ""),
                columns=", ".join(hypothesis.get("columns", []) or []),
                panel_fields=_panel_fields(),
                exemplar=prompts.EXEMPLAR,
            ),
        )
    )
    candidate.code = code

    for attempt in range(max_repairs + 1):
        factor_id = _declared_id(candidate.code)
        if not factor_id:
            candidate.validate_error = "no ALPHA_ID in module"
            break
        candidate.factor_id = factor_id
        _write_module(zoo_root, factor_id, candidate.code)

        registry = Registry(zoo_root=zoo_root)
        if factor_id in registry.list():
            candidate.validated = True
            candidate.validate_error = ""
            return candidate

        reasons = [f"{e.alpha_id}: {e.reason}" for e in registry._load_errors]
        candidate.validate_error = "; ".join(reasons[:2]) or "not loaded (unknown reason)"
        if attempt >= max_repairs or llm.calls >= max_calls:
            break
        candidate.code = _strip_fences(
            llm.ask(
                prompts.REPAIR_SYSTEM,
                prompts.REPAIR_USER.format(error=candidate.validate_error, code=candidate.code),
            )
        )

    return candidate


def _declared_id(code: str) -> str:
    """Read ``ALPHA_ID`` from generated source without importing it.

    Parsed rather than regex-matched: the value may be single- or double-quoted,
    and a regex covering both needs escaping that is easy to get wrong. AST also
    rejects a module that is syntactically broken, which is the answer we want in
    that case anyway.

    Args:
        code: Module source.

    Returns:
        The declared id, or empty string when absent or unparseable.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return ""
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name) or target.id != "ALPHA_ID":
            continue
        value = node.value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return value.value
    return ""


def _evaluate(
    round_: Round, zoo_root: Path, universe: str, period: str, horizon: int = 5
) -> None:
    """Attach bench metrics to every validated candidate in one call.

    One ``run_bench`` for the whole round rather than one per candidate: the
    universe panel is loaded inside it, and that load dominates the cost at
    three or four factors.

    ``horizon`` defaults to 5 even though ``run_bench`` defaults to 1: every
    alpha101 factor declares ``decay_horizon: 5``, and money-flow signals decay
    over days rather than intraday. Scoring a five-day factor on one-day returns
    understates it, which is what the first 460-day run did — six factors all
    landed within ±0.006.

    Args:
        round_: Round whose candidates need metrics.
        zoo_root: Experiment zoo root.
        universe: Bench universe key.
        period: ``start/end``.
        horizon: Forward-return horizon in bars.
    """
    from src.factors.bench_runner import run_bench
    from src.factors.registry import Registry

    ready = [c for c in round_.candidates if c.validated]
    if not ready:
        return

    registry = Registry(zoo_root=zoo_root)
    try:
        result = run_bench(
            zoo="experimental",
            universe=universe,
            period=period,
            registry=registry,
            only=[c.factor_id for c in ready],
            horizon=horizon,
        )
    except Exception as exc:  # noqa: BLE001 - a bench failure must not kill the run
        for candidate in ready:
            candidate.verdict = "skipped"
            candidate.metrics = {"error": f"{type(exc).__name__}: {exc}"}
        return

    # run_bench reports internal failures as status="error" rather than raising,
    # so an unhandled error would leave every factor looking merely "skipped".
    if result.get("status") == "error":
        message = str(result.get("error") or "bench failed")
        for candidate in ready:
            candidate.verdict = "skipped"
            candidate.metrics = {"error": message}
        return

    # Otherwise it returns a flat summary — `rows`, `skipped`, `alive`, `dead`
    # sit at the top level, not inside a per-zoo wrapper. The verdict field is
    # `_category` (alive / reversed / dead), not `verdict`.
    rows: dict[str, dict[str, Any]] = {}
    for row in result.get("rows") or []:
        key = row.get("id") or row.get("alpha_id")
        if key:
            rows[str(key)] = row
    for entry in result.get("skipped") or []:
        key = entry.get("id") or entry.get("alpha_id")
        if key:
            rows.setdefault(str(key), {"_category": "skipped", "error": entry.get("reason")})
    # Factors whose declared inputs the universe cannot serve never reach `rows`
    # or `skipped` — they are filtered before the run. Without this they would
    # look like a silent failure.
    for factor_id in result.get("universe_excluded") or []:
        rows.setdefault(
            str(factor_id),
            {"_category": "excluded", "error": f"{universe} cannot serve its inputs"},
        )

    for candidate in ready:
        row = rows.get(candidate.factor_id) or {}
        candidate.metrics = {
            k: v for k, v in row.items() if k not in {"id", "alpha_id", "_category"}
        }
        candidate.verdict = str(row.get("_category") or row.get("verdict") or "skipped")


def _compute(registry: Any, factor_id: str, panel: dict) -> Any:
    """Compute one factor's values, or None when it raises.

    Args:
        registry: Registry holding the factor.
        factor_id: Factor to compute.
        panel: Price panel.

    Returns:
        A wide value frame, or None on failure.
    """
    try:
        return registry.compute(factor_id, panel)
    except Exception:  # noqa: BLE001 - a refinement input that fails is just unavailable
        return None


def _load_panel(universe: str, period: str, horizon: int) -> tuple[dict, Any] | None:
    """Load the panel and forward returns once for every refinement step.

    ``run_bench`` loads its own copy internally. The duplication is accepted:
    the warehouse read is about four seconds, and threading an optional panel
    through ``run_bench`` would change a signature its other callers rely on.

    Args:
        universe: Bench universe key.
        period: ``start/end``.
        horizon: Forward-return horizon in bars.

    Returns:
        ``(panel, forward)``, or None when the load fails — refinement is then
        skipped for the whole run rather than attempted per round.
    """
    from src.tools.alpha_bench_tool import _compute_forward_returns, _load_universe_panel

    try:
        panel = _load_universe_panel(universe, period)
        return panel, _compute_forward_returns(panel, horizon=horizon)
    except Exception as exc:  # noqa: BLE001 - refinement is optional, the loop is not
        print(f"  refinement disabled: panel load failed ({type(exc).__name__}: {exc})")
        return None


def _refine_round(
    round_: Round,
    zoo_root: Path,
    panel: dict,
    forward: Any,
    universe: str,
    period: str,
    min_ic: float = 0.005,
) -> dict:
    """Try deterministic transforms on candidates that died but were not flat.

    Below ``min_ic`` there is no signal to sharpen: a transform changes how a
    number is expressed, it does not create information. `07 §2` draws the same
    line at 0.005.

    The panel is assembled here rather than reused as-is: a generated factor may
    declare ``mf:`` or ``val:`` fields, and only ``_prepare_bench_panel`` attaches
    those. Without this step every ``compute`` raises and refinement silently
    finds nothing to do.

    Results are recorded on the candidate's metrics, not written back as a new
    verdict. A transformed value has not been persisted as a module, so marking
    it `alive` would put an id in the report that no file backs.

    Args:
        round_: Round whose dead candidates to retry.
        zoo_root: Experiment zoo root.
        panel: Price panel, extended in place with the declared extras.
        forward: Forward returns.
        universe: Bench universe key, needed to assemble extras.
        period: ``start/end``, needed to assemble extras.
        min_ic: Absolute IC below which a candidate is not worth transforming.
    """
    from src.factor_mining.refine import refine
    from src.factors.registry import Registry

    registry = Registry(zoo_root=zoo_root)
    ids = [c.factor_id for c in round_.candidates if c.validated and c.factor_id]
    if ids:
        try:
            from src.tools.alpha_bench_tool import _prepare_bench_panel

            panel = _prepare_bench_panel(registry, ids, panel, universe, period)
        except Exception as exc:  # noqa: BLE001 - refinement is optional
            print(f"    refine skipped: cannot assemble panel inputs ({type(exc).__name__}: {exc})")
            return panel
    alive_values = []
    for candidate in round_.candidates:
        if candidate.survived:
            values = _compute(registry, candidate.factor_id, panel)
            if values is not None:
                alive_values.append(values)

    for candidate in round_.candidates:
        ic = candidate.metrics.get("ic_mean")
        if not candidate.validated or candidate.survived:
            continue
        if not isinstance(ic, (int, float)) or abs(ic) < min_ic:
            continue
        values = _compute(registry, candidate.factor_id, panel)
        if values is None:
            continue
        result = refine(values, panel, forward, alive_values)
        candidate.metrics["refined_from"] = round(float(ic), 6)
        candidate.metrics["refined_ic"] = (
            round(result.ic, 6) if isinstance(result.ic, float) and result.ic == result.ic else None
        )
        candidate.metrics["refined_action"] = result.action
        if result.action:
            print(f"    refine  {candidate.factor_id}: {result.action} {ic:+.4f} -> {result.ic:+.4f}")

    # Returned so the caller can keep the extended panel across rounds. Rebuilding
    # it every round meant re-reading the tushare `val:` fields, which turned a
    # 57-second round into a 295-second one.
    return panel


def _combine_round(
    round_: Round, zoo_root: Path, panel: dict, forward: Any, universe: str, period: str
) -> tuple[dict | None, dict]:
    """Try weighted combinations of the round's survivors.

    Needs at least two survivors; a combination of one is the factor itself.
    The panel is assembled here for the same reason as in :func:`_refine_round`.

    Args:
        round_: Round to combine.
        zoo_root: Experiment zoo root.
        panel: Price panel, extended in place with the declared extras.
        forward: Forward returns.
        universe: Bench universe key.
        period: ``start/end``.

    Returns:
        ``(summary or None, panel)``. The panel comes back so the caller keeps the
        extended copy — the same reason as in :func:`_refine_round`.
    """
    from src.factor_mining.refine import combine
    from src.factors.registry import Registry

    alive = [c for c in round_.candidates if c.survived]
    if len(alive) < 2:
        return None, panel

    registry = Registry(zoo_root=zoo_root)
    try:
        from src.tools.alpha_bench_tool import _prepare_bench_panel

        panel = _prepare_bench_panel(
            registry, [c.factor_id for c in alive], panel, universe, period
        )
    except Exception as exc:  # noqa: BLE001 - combination is optional
        print(f"    combine skipped: cannot assemble panel inputs ({type(exc).__name__}: {exc})")
        return None, panel
    values = {}
    for candidate in alive:
        frame = _compute(registry, candidate.factor_id, panel)
        if frame is not None:
            values[candidate.factor_id] = frame
    if len(values) < 2:
        return None, panel

    result = combine(values, forward)
    if not result.method:
        return None, panel

    single_ics = [
        float(value)
        for value in (c.metrics.get("ic_mean") for c in alive)
        if isinstance(value, (int, float))
    ]
    best_single = max(single_ics, default=0.0)
    print(
        f"    combine {result.method}: IC {result.ic:+.4f} "
        f"vs best single {best_single:+.4f} (n={result.n})"
    )
    return {
        "round": round_.index,
        "method": result.method,
        "ic": round(result.ic, 6),
        "best_single_ic": round(float(best_single), 6),
        "n": result.n,
        "weights": {name: round(weight, 4) for name, weight in result.weights.items()},
    }, panel


def _reflect(llm: "_LLM", round_: Round, trace: Trace) -> str:
    """Diagnose a round that produced nothing, and return an objective for the next.

    Only called when a round had candidates and none survived. A round with no
    candidates is a parsing failure, not a research result, and there is nothing
    to diagnose.

    Args:
        llm: Model wrapper.
        round_: The round that failed.
        trace: Trace so far, for the list of themes already tried.

    Returns:
        An objective string to prepend to the next propose call, or empty.
    """
    detail = []
    for candidate in round_.candidates:
        ic = candidate.metrics.get("ic_mean")
        ic_text = f"{ic:+.4f}" if isinstance(ic, (int, float)) else "n/a"
        detail.append(
            f"- {candidate.factor_id or '(no id)'}: IC {ic_text}, "
            f"{candidate.verdict}, theme={candidate.theme or '?'}, "
            f"hypothesis={candidate.hypothesis[:80]}"
        )

    tried = sorted({c.theme for r in trace.rounds for c in r.candidates if c.theme})
    user = prompts.REFLECT_USER.format(
        count=len(round_.candidates),
        detail="\n".join(detail) or "(no candidates)",
        tried=", ".join(tried) or "(none)",
    )

    reply = llm.ask(prompts.REFLECT_SYSTEM, user)
    try:
        payload = _extract_json(reply)
    except (ValueError, json.JSONDecodeError):
        return ""

    parts = []
    drop = payload.get("drop_sources") or []
    if drop:
        parts.append(f"Do not propose these themes: {', '.join(map(str, drop))}.")
    try_source = str(payload.get("try_source") or "").strip()
    if try_source:
        parts.append(f"Use the {try_source} theme instead.")
    note = str(payload.get("note") or "").strip()
    if note:
        parts.append(note)
    objective = " ".join(parts)
    if objective:
        print(f"    reflect: {objective[:120]}")
    return objective


def run_mining(
    *,
    universe: str = "csi300",
    rounds: int = 1,
    candidates: int = 3,
    period: str | None = None,
    objective: str = "",
    theme: str | None = None,
    exclude_themes: list[str] | None = None,
    output_dir: Path | None = None,
    model: str | None = None,
    max_calls: int = 60,
    horizon: int = 5,
    target: int = 8,
    refine: bool = True,
    combine: bool = True,
    reflect: bool = True,
) -> dict[str, Any]:
    """Run the mining loop and return its trace as a dict.

    Args:
        universe: Bench universe key.
        rounds: Number of propose/evaluate passes.
        candidates: Hypotheses per round.
        period: ``start/end``; defaults to 2025-01-02 through today.
        objective: Extra free-form steer passed to the propose prompt.
        theme: Theme to focus the run on, e.g. ``volatility``. Without it the
            model picks, and it favours whichever namespace lists more fields.
        exclude_themes: Themes the proposals must avoid.
        output_dir: Where to write the zoo and trace. Required.
        model: Model override; provider default when omitted.
        max_calls: Hard cap on model calls, checked between rounds.
        horizon: Forward-return horizon in bars. Defaults to 5 to match the
            ``decay_horizon`` every alpha101 factor declares.
        target: Stop once this many factors survive.
        refine: Try deterministic transforms on dead-but-not-flat candidates.
        combine: Try weighted combinations of each round's survivors.
        reflect: Diagnose a round that produced nothing and steer the next one.

    Returns:
        The trace as serialisable JSON, also written to ``output_dir``.

    Raises:
        ValueError: If ``output_dir`` is missing.
    """
    if output_dir is None:
        raise ValueError("output_dir is required")

    from src.factors.registry import Registry

    if period is None:
        today = time.strftime("%Y-%m-%d")
        period = f"{_DEFAULT_PERIOD_START}/{today}"

    zoo_root = output_dir / "zoo"
    zoo_root.mkdir(parents=True, exist_ok=True)

    trace = Trace(universe=universe, period=period, zoo_root=str(zoo_root))
    llm = _LLM(model)
    baseline = len(Registry().list())
    empty_streak = 0

    # Loaded once for the whole run. Both refinement and combination score raw
    # value frames, which run_bench does not expose.
    panel_bundle = _load_panel(universe, period, horizon) if (refine or combine) else None
    # Carries a reflect diagnosis into the next round's propose call. The initial
    # value folds the caller's structured steering into the same free-text slot.
    pending_objective = _compose_objective(objective, theme, exclude_themes)

    for index in range(1, rounds + 1):
        round_ = Round(index=index)
        started = time.monotonic()
        calls_before = llm.calls
        print(f"\n=== round {index}/{rounds} ===")

        hypotheses = _propose(llm, Registry(), trace, candidates, pending_objective)
        print(f"  proposed {len(hypotheses)}")
        if hypotheses:
            empty_streak = 0
        else:
            # Zero hypotheses means the reply could not be parsed, not that the
            # model declined. Recording it as an ordinary empty round would let
            # three silent failures look like three rounds of research.
            empty_streak += 1
            round_.stop_reason = "no_hypotheses"

        for hypothesis in hypotheses:
            candidate = _candidate_from(llm, zoo_root, hypothesis, max_calls=max_calls, budget_used=llm.calls)
            round_.candidates.append(candidate)
            status = "ok" if candidate.validated else "rejected"
            print(f"  {candidate.factor_id or '(no id)':<32} {status}")

        _evaluate(round_, zoo_root, universe, period, horizon=horizon)
        for candidate in round_.candidates:
            if candidate.validated:
                ic = candidate.metrics.get("ic_mean")
                ic_text = f"{ic:+.4f}" if isinstance(ic, (int, float)) else "n/a"
                print(f"    {candidate.factor_id:<32} IC {ic_text}  {candidate.verdict}")

        if panel_bundle:
            panel, forward_returns = panel_bundle
            if refine:
                panel = _refine_round(
                    round_, zoo_root, panel, forward_returns, universe, period
                )
            if combine:
                combo, panel = _combine_round(
                    round_, zoo_root, panel, forward_returns, universe, period
                )
                if combo:
                    trace.combinations.append(combo)
            # Keep the extended panel: the next round's factors may use the same
            # extras, and re-reading them from tushare is the expensive part.
            panel_bundle = (panel, forward_returns)

        # Reflect before the call count is snapshotted: it is a model call and
        # belongs to this round's budget. Skipped when nothing was proposed,
        # because a parse failure is not a research result to diagnose.
        if reflect and not round_.survived and round_.candidates:
            steered = _reflect(llm, round_, trace)
            if steered:
                pending_objective = steered

        round_.finished_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        # Delta, not the running total: Trace.llm_calls sums this field, so
        # storing the cumulative value made report.json claim 6 calls for a run
        # that made 4.
        round_.llm_calls = llm.calls - calls_before

        trace.append(round_)

        # Stop conditions, evaluated after the round is recorded so the window
        # checks can see it. It used to be set after `save`, so the value only
        # reached the caller's return value and every file on disk said the run
        # ended for no stated reason.
        if llm.calls >= max_calls:
            round_.stop_reason = "max_calls"
        elif len(trace.confirmed) >= target:
            round_.stop_reason = "target_reached"
        elif empty_streak >= 2:
            round_.stop_reason = "no_hypotheses_2_rounds"
        elif len(trace.rounds) >= 3 and all(r.survived == 0 for r in trace.rounds[-3:]):
            # Three rounds with nothing to show is a conclusion, not a reason to
            # keep spending. `06 §11` requires it be written down rather than
            # silently retried.
            round_.stop_reason = "no_survivors_3_rounds"

        try:
            trace.save(output_dir)
        except OSError as exc:
            # A full disk or a permission error must not discard finished
            # rounds: the trace is still in memory and the final rewrite retries.
            print(f"  warning: could not persist trace ({exc}); continuing in memory")

        print(
            f"  round {index}: {round_.survived} survived "
            f"({time.monotonic() - started:.0f}s, {llm.calls} calls total)"
        )

        # `no_hypotheses` alone is not terminal — one unparseable reply is worth
        # another round. Two in a row is not. Every terminal reason must be
        # listed here or the loop runs to its round limit regardless.
        if round_.stop_reason in {
            "max_calls",
            "target_reached",
            "no_hypotheses_2_rounds",
            "no_survivors_3_rounds",
        }:
            break

    total = trace.to_dict()
    total["baseline_zoo_size"] = baseline
    total["new_factors"] = len(trace.confirmed)
    # Rewrite so the file carries the same fields the caller receives. The
    # per-round save inside the loop cannot know the baseline, and a reader of
    # report.json must not see a different shape from a caller of run_mining.
    (output_dir / "report.json").write_text(
        json.dumps(total, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return total
