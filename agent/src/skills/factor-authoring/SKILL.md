---
name: factor-authoring
description: Write a compliant alpha module for the factor zoo — the required three-part shape, the exact metadata contract, allowed imports and operators, and the mistakes that validation actually rejects.
description_zh: 编写符合因子库规范的 alpha 模块——必需的三段结构、精确的元数据契约、允许的导入与算子，以及校验真正会拒绝的那些错误。
category: research
---

# Factor Authoring

## Purpose

Write a `.py` module that `Registry` can load and `compute` can execute.

This is a **contract, not a tutorial**. 478 factors already exist
(alpha101 / gtja191 / qlib158 / fundamental / academic); reading two of them is
the fastest way to learn the shape. This file exists for what examples do not
teach: the fields only a handful of factors use, and the validation rules that
reject a module after it looks correct.

Measured baseline: an LLM given ten hypotheses produced **9 valid modules on the
first attempt, 10 after one repair** — the single failure was `requires_sector`
misuse (see below). So treat the structure as learnable from examples, and this
file as the list of exceptions.

## Required Shape

```python
"""One line on what the factor captures.

Formula: <the expression in readable form>
"""

import numpy as np
import pandas as pd

from src.factors.base import rank, safe_div, ts_mean

__alpha_meta__ = {
    "id": "momentum_20d_vol_adj",
    "nickname": "Volatility-adjusted 20-day momentum",
    "theme": ["momentum"],
    "formula_latex": "rank(roc_20 / ts_std(returns, 20))",
    "columns_required": ["close"],
    "extras_required": [],
    "requires_sector": False,
    "universe": ["equity_cn"],
    "frequency": ["1D"],
    "decay_horizon": 5,
    "min_warmup_bars": 21,
    "notes": "Volatility scaling keeps high-beta names from dominating.",
}

ALPHA_ID = "momentum_20d_vol_adj"


def compute(panel: dict[str, pd.DataFrame]) -> pd.DataFrame:
    close = panel["close"]
    returns = close.pct_change()
    return rank(safe_div(close / close.shift(20) - 1.0, ts_std(returns, 20)))
```

`panel` is a dict of wide frames — `index` is the trading date, `columns` are
security codes. Return a frame with the same index and columns; NaN is allowed
and means "no opinion here".

## Metadata Contract

`__alpha_meta__` must be a **dict literal** (no variables, no function calls —
it is read with `ast.literal_eval`). Unknown keys fail: the schema forbids extras.

| Field | Type | Notes |
|---|---|---|
| `id` | str | `^[a-z][a-z0-9]+_[a-z0-9_]+$` — at least `xx_y` |
| `nickname` | str \| null | Display name; optional |
| `theme` | list of enum | **List**, must be non-empty |
| `formula_latex` | str | Readable formula; not parsed |
| `columns_required` | list of str | Price columns plus `fund:` / `val:` / `mf:` |
| `extras_required` | list of str | Usually `[]` |
| `requires_sector` | bool | **See below** |
| `universe` | list of enum | e.g. `["equity_cn"]` |
| `frequency` | list of str | e.g. `["1D"]` |
| `decay_horizon` | int | 0–512; use ~holding period |
| `min_warmup_bars` | int | ≥ 0; bars consumed before the first valid value |
| `notes` | str | Design rationale; `""` is fine |

Allowed `theme` values: `momentum` `reversal` `volume` `volatility` `quality`
`value` `liquidity` `microstructure` `sentiment` `growth` `leverage`

Allowed `universe` values: `equity_us` `equity_cn` `equity_hk` `equity_in`
`equity_kr` `crypto` `futures`

## The Field Examples Do Not Teach: `requires_sector`

`columns_required` accepts only price columns and the three open namespaces:

```
open high low close volume vwap amount
fund:<field>   point-in-time fundamentals (SEC, US)
val:<field>    daily valuation (tushare daily_basic, CN)
mf:<field>     per-stock money flow (local warehouse)
```

`sector` is **not** one of them. Declaring it raises
`unknown panel column: sector` and the whole module is rejected.

```python
# WRONG — rejected at metadata validation
"columns_required": ["close", "sector"],

# RIGHT — sector is a flag, not a column
"columns_required": ["close"],
"requires_sector": True,
```

Then read it inside `compute` as `panel["sector"]`.

This is the one error that a few-shot learner misses: only a minority of zoo
factors need sector, so the pattern is underrepresented in the examples while
the temptation ("I use it, so I declare it") is strong.

## Allowed Imports

```python
pandas  numpy  scipy  __future__  typing  math  dataclasses
src.factors.base        # the only in-repo import accepted
```

Everything else is rejected — including `os`, `sys`, `subprocess`, and any
network or filesystem module. If you think you need one, the factor is doing
something a factor should not do.

Operators live in `src.factors.base`: `rank` `zscore` `zscore_by_group` `scale`
`ts_rank` `ts_corr` `ts_cov` `ts_mean` `ts_std` `ts_slope` `ts_resi` `ts_max`
`ts_min` `ts_argmax` `ts_argmin` `delta` `decay_linear` `signed_power`
`observed_over` `safe_div` `vwap` `geometric_wma` `downside_beta`
`factor_residuals`.

Before reaching for numpy directly, check whether `base` already has it.

## Two Rules That Are Not Negotiable

**NaN propagates, it is never filled with zero.** A missing quote and a flat
return are different facts. `safe_div` exists so division by zero yields NaN
rather than inf.

**No negative shifts.** `close.shift(-1)` reads the future. Every window
operator must look backwards only; `delta(x, n)` and `x.shift(n)` with `n > 0`
are fine.

## Checklist Before Submitting

- [ ] `__alpha_meta__` is a dict **literal** and every key is in the table above
- [ ] `id` matches `^[a-z][a-z0-9]+_[a-z0-9_]+$`
- [ ] `theme` / `universe` / `frequency` are **lists**, not strings
- [ ] `requires_sector` is set instead of putting `sector` in `columns_required`
- [ ] `min_warmup_bars` covers the longest window used
- [ ] Only whitelisted imports; operators come from `src.factors.base`
- [ ] No `.shift(-n)`, no `fillna(0)` on a signal
- [ ] Returns a frame matching `panel["close"]` in index and columns
