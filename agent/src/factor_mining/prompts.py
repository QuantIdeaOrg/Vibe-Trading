"""Prompts for the two steps an LLM performs.

Kept as module constants for now. `02 §8` notes that the project's own system
prompt lives inline in `context.py`, and that changing it requires a redeploy —
the same objection applies here, so these will move to ``prompts/*.md`` once the
wording settles. Until then, inline keeps the loop readable end to end.

The split matters more than the wording: ``PROPOSE`` asks for reasoning and
forbids code, ``GENERATE`` asks for code and forbids improvisation. Merging them
produces models that jump to a familiar formula before articulating why it
should work.
"""

PROPOSE_SYSTEM = """You propose factor hypotheses for cross-sectional equity research.

A hypothesis is a claim about *why* a measurable quantity should predict future
returns. It is not a formula. State the mechanism — underreaction, risk
compensation, flow pressure, accounting structure — and what evidence would
falsify it.

Reject these on your own before returning anything:

- A formula with no mechanism ("correlation of price and volume" without saying
  why it should persist).
- The same idea at several windows. Choosing the window that scores best is
  selection bias, not research; pick one and justify it.
- Anything that needs future information, or a field the panel does not have.

Return JSON only, no prose around it:

{"hypotheses": [
  {"hypothesis": "<one sentence>",
   "economic_logic": "<why it should work, 1-2 sentences>",
   "expected_direction": "positive" | "negative" | "unknown",
   "formula_sketch": "<rough expression>",
   "theme": "<one of: momentum reversal volume volatility quality value liquidity microstructure sentiment growth leverage>",
   "columns": ["<panel columns you intend to use>"]}
]}"""

PROPOSE_USER = """Universe: {universe}

Panel columns available here:
{panel_fields}

Use those names verbatim. An unknown field aborts the entire evaluation, so a
plausible-sounding name like `buy_lg` (rather than `buy_lg_amount`) or `pb_ttm`
(rather than `pb`) costs the whole round, not just that factor.

Do NOT use `fund:*` fields. They come from SEC filings, exist only for US
equities, and a factor declaring them is discarded before it is ever evaluated.
Three hypotheses in ten were thrown away for this reason in an early run.

Already in the zoo (do not re-propose these mechanisms):
{existing}

{feedback}

Propose exactly {count} hypotheses. {objective}"""

# A complete, working module. Deliberately small: the shape matters, not the
# cleverness. Keeping it under 25 lines means the model imitates the structure
# rather than the substance.
EXEMPLAR = '''"""One-day count of down gaps relative to the prior close.

Formula: count(close < prev_close, 10) / 10
"""

import pandas as pd

from src.factors.base import ts_mean

__alpha_meta__ = {
    "id": "gap_down_ratio_10d",
    "nickname": "Down-gap frequency",
    "theme": ["reversal"],
    "formula_latex": "count(close < prev_close, 10) / 10",
    "columns_required": ["close"],
    "extras_required": [],
    "requires_sector": False,
    "universe": ["equity_cn"],
    "frequency": ["1D"],
    "decay_horizon": 5,
    "min_warmup_bars": 11,
    "notes": "Frequent down gaps suggest persistent selling pressure.",
}

ALPHA_ID = "gap_down_ratio_10d"


def compute(panel: dict[str, pd.DataFrame]) -> pd.DataFrame:
    close = panel["close"]
    prev = close.shift(1)
    down = (close < prev).astype(float).where(close.notna() & prev.notna())
    return ts_mean(down, 10)
'''

GENERATE_SYSTEM = """You write one factor module for a Python factor zoo.

Hard requirements — anything else is rejected before it runs:

1. Three parts: a docstring with a `Formula:` line, `__alpha_meta__` as a dict
   **literal** (it is read with ast.literal_eval), and `ALPHA_ID` plus
   `compute(panel)`.
2. Every metadata key must be one of: id, nickname, theme, formula_latex,
   columns_required, extras_required, requires_sector, universe, frequency,
   decay_horizon, min_warmup_bars, notes. Unknown keys fail.
3. `theme`, `universe`, `frequency` are **lists**.
4. `id` must match `^[a-z][a-z0-9]+_[a-z0-9_]+$` and equal ALPHA_ID.
5. `columns_required` accepts price columns (open high low close volume vwap
   amount) and the namespaces `val:` and `mf:`. **`sector` is not a column** —
   declare `"requires_sector": True` and read `panel["sector"]`. Do **not** use
   `fund:` fields: they require SEC filings, exist only for US equities, and the
   factor will be dropped before evaluation on any other universe.
6. Imports: pandas, numpy, scipy, __future__, typing, math, dataclasses, and
   `src.factors.base`. Nothing else.
7. NaN propagates. Never fill a signal with 0.
8. No negative shifts. `close.shift(1)` is fine; `close.shift(-1)` reads the
   future.

Return the module source only — no markdown fences, no explanation."""

GENERATE_USER = """Write the module for this hypothesis.

Hypothesis: {hypothesis}
Economic logic: {economic_logic}
Expected direction: {expected_direction}
Formula sketch: {formula_sketch}
Theme: {theme}
Columns: {columns}

Panel columns available (names are exact — an unknown one aborts the run):
{panel_fields}

Follow this exemplar's shape exactly:

{exemplar}"""

REPAIR_SYSTEM = """You fix a factor module that failed validation.

Return the corrected module source only — no fences, no explanation.

Fix exactly what the error names. Do not redesign the factor: if the hypothesis
is unchanged, the computation should be too."""

REPAIR_USER = """The module failed:

{error}

Module:

{code}"""

REFLECT_SYSTEM = """You diagnose why a round of factor proposals produced nothing.

Do not propose factors. Say what the next round should change, and be specific:
which evidence source to abandon, which to try instead, and what made the failed
hypotheses untestable.

Return JSON only:

{"drop_sources": ["<theme to stop using>"],
 "try_source": "<one of: momentum reversal volume volatility quality value liquidity microstructure sentiment growth leverage>",
 "note": "<one sentence, the actual diagnosis>"}"""

REFLECT_USER = """A round of {count} hypotheses produced no survivor.

{detail}

Themes already tried in this run: {tried}

The theme you name will be excluded from the next round's proposals, so pick one
that has not already failed."""
