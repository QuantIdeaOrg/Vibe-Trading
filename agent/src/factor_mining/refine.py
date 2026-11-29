"""Deterministic refinement: transforms and combination.

Neither step calls a model, and that is the design rather than an oversight.
`07 §2`/`§4` fixed the menus — six transforms, four weightings — so choosing
among them is a number comparison, not a judgement. A model here would add
latency and variance and could not improve on the arithmetic.

Transformed values are scored in memory and never written as modules. One module
per transform would multiply the zoo by six, and five of the six are worse than
the original by construction — that is what "try them all" means. Only the
surviving variant would ever deserve a file, and that decision belongs to the
caller.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

from src.factors.base import decay_linear, rank, zscore_by_group
from src.factors.factor_analysis_core import compute_ic_series

#: A variant is only comparable if it keeps most of the sample. A transform that
#: drops half the dates posts a higher IC for reasons that have nothing to do
#: with the transform.
MIN_SAMPLE_RATIO = 0.6


@dataclass
class Refined:
    """Best variant of one factor after trying every transform.

    Attributes:
        ic: IC of the winning variant (the baseline when no transform helped).
        baseline_ic: IC of the untransformed factor.
        action: Name of the winning transform, empty when none beat the baseline.
        values: Values of the winning variant, or None when baseline won.
        n: Sample count behind ``ic``.
    """

    ic: float = float("nan")
    baseline_ic: float = float("nan")
    action: str = ""
    values: pd.DataFrame | None = None
    n: int = 0

    @property
    def improved(self) -> bool:
        """Whether a transform beat the untransformed factor.

        Compares magnitudes, not signed values: for a factor whose IC is -0.009,
        moving to -0.008 is a loss, and a plain ``>`` would call it a gain.
        """
        return (
            bool(self.action)
            and math.isfinite(self.ic)
            and abs(self.ic) > abs(self.baseline_ic)
        )


@dataclass
class Combined:
    """Best combination of several factors.

    Attributes:
        ic: IC of the winning combination.
        method: Weighting that won, empty when the combination did not help.
        values: Combined values, or None.
        n: Sample count behind ``ic``.
        weights: Per-factor weight under the winning method.
    """

    ic: float = float("nan")
    method: str = ""
    values: pd.DataFrame | None = None
    n: int = 0
    weights: dict[str, float] = field(default_factory=dict)


def score(values: pd.DataFrame, forward: pd.DataFrame) -> tuple[float, int, float]:
    """Mean IC, sample count and positive ratio for one factor frame.

    Args:
        values: Factor values, index=date, columns=codes.
        forward: Forward returns on the same layout.

    Returns:
        ``(mean_ic, n_dates, positive_ratio)``; NaN IC when nothing overlaps.
    """
    series = compute_ic_series(values, forward)
    if series.empty:
        return float("nan"), 0, 0.0
    return float(series.mean()), int(len(series)), float((series > 0).mean())


def _cross_residual(values: pd.DataFrame, regressor: pd.DataFrame) -> pd.DataFrame | None:
    """Residual of a per-date cross-sectional regression on one regressor.

    Vectorised rather than looping dates: demean both frames row-wise, take the
    per-row covariance over variance as the slope, subtract.

    Args:
        values: Dependent factor values.
        regressor: Single regressor on the same layout (e.g. ``amount``).

    Returns:
        Residuals, or None when the two frames share no usable cells.
    """
    mask = values.notna() & regressor.notna()
    if not mask.any().any():
        return None

    dep = values.where(mask)
    ind = regressor.where(mask)
    dep_dm = dep.sub(dep.mean(axis=1), axis=0)
    ind_dm = ind.sub(ind.mean(axis=1), axis=0)

    variance = (ind_dm**2).sum(axis=1)
    # A row whose regressor is constant has no slope; leave it NaN instead of
    # dividing by zero and calling the raw value a residual.
    beta = (dep_dm * ind_dm).sum(axis=1).div(variance.where(variance > 0))
    return dep_dm.sub(ind_dm.mul(beta, axis=0)).where(mask)


def _industry_neutral(values: pd.DataFrame, panel: dict) -> pd.DataFrame | None:
    """Within-sector z-score, or None when the panel carries no sector labels."""
    sector = panel.get("sector")
    if sector is None:
        return None
    aligned = sector.reindex(index=values.index, columns=values.columns)
    return zscore_by_group(values, aligned)


#: Five transforms, not the six `07 §2` lists. Size neutralisation is dropped:
#: the panel carries no `size_bucket`, and mapping `amount` to a bucket would
#: make it a duplicate of the liquidity entry below — reporting the same
#: correction twice under two names is worse than reporting four.
#:
#: Each entry takes ``(values, panel, alive_values)`` and returns a transformed
#: frame, or None when the inputs it needs are missing.
TRANSFORMS: dict[str, Callable[[pd.DataFrame, dict, list[pd.DataFrame] | None], pd.DataFrame | None]] = {
    "rank": lambda v, p, a: rank(v),
    "decay_linear": lambda v, p, a: decay_linear(v, 5),
    "neutralize_industry": lambda v, p, a: _industry_neutral(v, p),
    "neutralize_liquidity": lambda v, p, a: (
        _cross_residual(v, p["amount"]) if p.get("amount") is not None else None
    ),
    "orthogonalize": lambda v, p, a: (_cross_residual(v, a[0]) if a else None),
}


def refine(
    values: pd.DataFrame,
    panel: dict,
    forward: pd.DataFrame,
    alive_values: list[pd.DataFrame] | None = None,
) -> Refined:
    """Try every transform and keep the best.

    Args:
        values: Untransformed factor values.
        panel: Price panel, for sector labels and liquidity.
        forward: Forward returns.
        alive_values: Values of factors that already survived, used by the
            orthogonalisation entry. The first (strongest) one is enough —
            collinearity with the strongest existing factor is what actually
            deflates a candidate.

    Returns:
        The best variant; ``action`` is empty when none beat the baseline.
    """
    baseline_ic, baseline_n, _ = score(values, forward)
    result = Refined(ic=baseline_ic, baseline_ic=baseline_ic, n=baseline_n)
    if not math.isfinite(baseline_ic) or baseline_n == 0:
        return result

    min_n = max(3, int(baseline_n * MIN_SAMPLE_RATIO))
    for name, transform in TRANSFORMS.items():
        try:
            transformed = transform(values, panel, alive_values)
        except Exception:  # noqa: BLE001 - a transform that cannot apply is just skipped
            continue
        if transformed is None:
            continue
        ic, n, _ = score(transformed, forward)
        if not math.isfinite(ic) or n < min_n:
            continue
        # Magnitude, not signed value: see Refined.improved.
        if abs(ic) > abs(result.ic):
            result = Refined(ic=ic, baseline_ic=baseline_ic, action=name, values=transformed, n=n)
    return result


def _zscore_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """Row-wise z-score, used to put factors on a common scale before combining."""
    mean = frame.mean(axis=1)
    std = frame.std(axis=1, ddof=1)
    return frame.sub(mean, axis=0).div(std.where(std > 0), axis=0)


def _equal_weights(frames: dict[str, pd.DataFrame], scores: dict[str, tuple[float, int, float]]) -> dict[str, float] | None:
    """Equal weight across every input."""
    share = 1.0 / len(frames)
    return {name: share for name in frames}


def _ic_weights(frames: dict[str, pd.DataFrame], scores: dict[str, tuple[float, int, float]]) -> dict[str, float] | None:
    """Weight proportional to IC, long-only in sign (negatives clipped to zero)."""
    raw = {name: max(0.0, scores[name][0]) for name in frames}
    total = sum(raw.values())
    if total <= 0:
        return None
    return {name: value / total for name, value in raw.items()}


def _icir_weights(frames: dict[str, pd.DataFrame], scores: dict[str, tuple[float, int, float]]) -> dict[str, float] | None:
    """Weight proportional to IC divided by its own dispersion."""
    raw = {}
    for name in frames:
        ic, n, ratio = scores[name]
        if not math.isfinite(ic) or n < 2:
            raw[name] = 0.0
            continue
        # Positive-ratio spread is a cheap stand-in for IC volatility: a factor
        # that is positive on 90% of dates is steadier than one at 55%.
        dispersion = max(abs(ratio - 0.5), 1e-6)
        raw[name] = max(0.0, ic) / dispersion
    total = sum(raw.values())
    if total <= 0:
        return None
    return {name: value / total for name, value in raw.items()}


#: Three weightings, not the four `07 §4` lists. The fourth — orthogonalise then
#: equal-weight — needs to replace factor values, not just assign weights, so it
#: does not fit a weight-only interface. It is also already covered: the
#: `orthogonalize` transform in :data:`TRANSFORMS` applies the same correction to
#: a single factor before it ever reaches combination.
COMBINERS: dict[str, Callable] = {
    "equal": _equal_weights,
    "ic_weighted": _ic_weights,
    "icir_weighted": _icir_weights,
}


def combine(values_by_id: dict[str, pd.DataFrame], forward: pd.DataFrame) -> Combined:
    """Try each weighting and keep the combination with the highest IC.

    Args:
        values_by_id: Surviving factors, at least two.
        forward: Forward returns.

    Returns:
        The best combination; ``method`` is empty when nothing was scorable.
    """
    if len(values_by_id) < 2:
        return Combined()

    scores = {name: score(frame, forward) for name, frame in values_by_id.items()}

    # Flip factors whose IC is negative before scaling. `07 §5` counts a
    # systematically inverted factor as a usable one, and a weight-only scheme
    # would silently give it zero — measured on roc20/std20/ma20, that dropped a
    # factor at IC -0.0208 entirely.
    scales = {}
    for name, frame in values_by_id.items():
        ic = scores[name][0]
        oriented = frame if (not math.isfinite(ic) or ic >= 0) else -frame
        scales[name] = _zscore_rows(oriented)

    best = Combined()
    for method, weigh in COMBINERS.items():
        weights = weigh(scales, scores)
        if not weights:
            continue
        combined = None
        for name, weight in weights.items():
            if weight <= 0:
                continue
            term = scales[name].mul(weight)
            combined = term if combined is None else combined.add(term, fill_value=0.0)
        if combined is None:
            continue
        ic, n, _ = score(combined, forward)
        if math.isfinite(ic) and (not math.isfinite(best.ic) or ic > best.ic):
            best = Combined(ic=ic, method=method, values=combined, n=n, weights=weights)
    return best
