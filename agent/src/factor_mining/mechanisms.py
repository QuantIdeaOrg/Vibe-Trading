"""The mechanism library: what the system believes about research directions.

A mechanism is one rung below a theme and one above a hypothesis. ``volatility``
is a theme; "high idiosyncratic volatility predicts lower returns" is a
hypothesis tested once; the mechanism is the durable claim both belong to, the
thing that accumulates evidence across tests and ends with a verdict.

The library is data, not logic. It exists so that a mining run can be told what
has already been ruled out, and so that a new hypothesis can be filed under
something rather than starting a fresh row. Entries are added by hand: a list a
model can extend freely stops deduplicating on the first run, which is the whole
point of having one.

Design notes live in ``design/research-memory/``; ``02`` holds the worked
example this module is seeded from.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: The eleven themes the proposer may choose from.
#:
#: Duplicated from ``prompts.py`` today, where the list exists only as prose
#: inside the schema description. A mechanism naming a theme outside this set
#: would never be retrieved, because retrieval filters by theme first.
THEMES = frozenset(
    {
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
    }
)

#: Verdicts a mechanism can carry.
#:
#: ``inconclusive`` is separate from ``refuted`` on purpose. A mechanism tested
#: twice on ninety sessions with a sign-consistent IC is not refuted — the
#: sample is too short to conclude either way, and filing it as refuted would
#: stop the system from ever retrying the one thing worth retrying.
STATUSES = frozenset({"untested", "inconclusive", "refuted", "verified"})


@dataclass(frozen=True)
class Mechanism:
    """One durable research direction and what is known about it.

    Attributes:
        id: Stable short identifier, the deduplication key. Never renamed: a
            rename would orphan every artifact filed under it.
        theme: Retrieval primary key; must be in ``THEMES``.
        tags: Secondary retrieval keys, drawn from theory rather than data
            (``risk_premium``, ``behavioural``, ``microstructure``). Used to
            rank within a theme.
        claim: One falsifiable sentence. A topic name or an unfalsifiable
            statement is rejected by :func:`validate`.
        proxy: How the claim is made measurable, in words.
        reference: Literature the claim comes from, or a note that there is
            none. Blank is allowed; a fabricated citation is not.
        data: Whether the panel can support the measurement.
        status: Current verdict, scoped in the artifact store rather than here.
        next_step: Where to go when this one is closed. Required for
            ``refuted`` — a rejection with no suggestion is a dead end, and the
            library is supposed to prevent those.
        evidence: Short human-readable test outcomes, newest last.
    """

    id: str
    theme: str
    tags: tuple[str, ...]
    claim: str
    proxy: str
    reference: str = ""
    data: str = "available"
    status: str = "untested"
    next_step: str = ""
    evidence: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        """Serialise for prompts and JSON output.

        Returns:
            A JSON-compatible mapping.
        """
        return {
            "id": self.id,
            "theme": self.theme,
            "tags": list(self.tags),
            "claim": self.claim,
            "proxy": self.proxy,
            "reference": self.reference,
            "data": self.data,
            "status": self.status,
            "next_step": self.next_step,
            "evidence": list(self.evidence),
        }


#: Seeded from ``design/research-memory/02-mechanism-library-sample.md``.
#:
#: All six are refuted or inconclusive because that is the true state: twenty
#: artifacts, zero verified. The library records what was learned, not what was
#: hoped for.
MECHANISMS: tuple[Mechanism, ...] = (
    Mechanism(
        id="ivol_puzzle",
        theme="volatility",
        tags=("risk_premium", "cross_sectional"),
        claim="特质波动率高的股票，未来收益偏低——这部分风险没有被定价补偿",
        proxy="std(个股日收益对市场收益回归的残差, 20d)，截面排序",
        reference="Ang, Hodrick, Xing, Zhang (2006), Journal of Finance",
        status="refuted",
        next_step=(
            "不要重试。符号稳定且幅度比门槛低 40%，本 universe 上改窗口不会改变结论。"
            "若要继续，换 universe（csi500）而非换参数。"
        ),
        evidence=("idio_vol_20d_rank IC -0.0345", "idio_vol_abn_turnover_60d IC -0.0065"),
    ),
    Mechanism(
        id="vol_shock_vs_baseline",
        theme="volatility",
        tags=("behavioural", "time_series"),
        claim="短期波动率相对自身基线的冲击，预示后续收益方向——超调后回归",
        proxy="std(returns, 5d) / std(returns, 60d)",
        reference="无单一出处；等价于短期反转的波动率版本",
        status="refuted",
        next_step=(
            "比率形式已穷尽（6 次、5 个窗口、2 个方向），不要再试窗口变体。"
            "若认为波动率仍有信息，改用绝对水平或分位数，不要用相对基线。"
        ),
        evidence=(
            "rv_shock_20_120 IC -0.0046",
            "rv_ratio_5_60 IC -0.0182",
            "rv_spike_5_60_rank IC -0.0153",
            "vol_ratio_5_60_neg IC +0.0152",
            "vol_spike_ratio_5_60d IC -0.0145",
            "vol_shock_ratio_5d60d IC -0.0169",
        ),
    ),
    Mechanism(
        id="vol_of_vol",
        theme="volatility",
        tags=("risk_premium", "uncertainty"),
        claim="波动率自身的不稳定性（vol-of-vol）构成额外风险，需风险溢价补偿",
        proxy="std(std(returns, 5d), 60d)",
        reference="Baltussen, Van Bekkum, Van der Grient (2018), JFQA",
        status="refuted",
        next_step=(
            "符号一致但幅度不足，可能是样本期问题而非机制问题。"
            "在 csi500 或更长样本（2020-2026）上重测一次，仍不达标则封存。"
        ),
        evidence=("vol_of_vol_5d_60d IC -0.0208", "vol_of_vol_20_60 IC -0.0181"),
    ),
    Mechanism(
        id="downside_asymmetry",
        theme="volatility",
        tags=("behavioural", "risk_premium"),
        claim="上行与下行波动的差异被单独定价——只惩罚下行的那部分",
        proxy="std(负收益, 20d) - std(正收益, 20d)",
        reference="Ang, Chen, Xing (2006), RFS（下行风险溢价）",
        status="inconclusive",
        next_step=(
            "唯一值得再试的机制。扩到 csi500 + 2020-2026（约 1400 日），"
            "保持 20d 窗口不变——换窗口会让结论无法比较。"
        ),
        evidence=("downside_semidev_20d IC +0.0232", "semivol_gap_60d IC +0.0218"),
    ),
    Mechanism(
        id="overnight_intraday_decomp",
        theme="volatility",
        tags=("microstructure", "behavioural"),
        claim="收益方差在隔夜与日内的分配方式含有信息——隔夜主导的方差来自不同参与者",
        proxy="var(隔夜收益) / var(日收益)",
        reference="Lou, Polk, Skouras (2019), JFE（隔夜收益与动量）",
        status="refuted",
        next_step=(
            "先读原文。论文研究隔夜收益，我们测的是隔夜方差——这个 refuted 可能是转译错误，"
            "不是机制错误。用隔夜收益重新构造一次，再判。"
        ),
        evidence=("on_id_vol_ratio_20d IC -0.0114", "overnight_var_share_20d IC -0.0122"),
    ),
    Mechanism(
        id="range_vs_close",
        theme="volatility",
        tags=("microstructure",),
        claim="日内高低区间与收盘价波动的偏离，反映的是流动性摩擦而非信息",
        proxy="parkinson_var(20d) / var(close returns, 20d)",
        reference="Parkinson (1980); Andersen, Bollerslev, Diebold, Labys (2003)",
        status="refuted",
        next_step=(
            "两条文献讲的都是波动率估计效率，不是收益预测。"
            "这个方向可能从前提上就不成立，封存；若要用区间信息，改去 beta 侧（波动率预测）。"
        ),
        evidence=("parkinson_range_to_close_var_20d IC -0.0039",),
    ),
)


_INDEX: dict[str, Mechanism] = {item.id: item for item in MECHANISMS}


def validate() -> list[str]:
    """Check the library against its own rules.

    Called by tests rather than at import: a malformed entry should fail a test
    with a message naming the entry, not prevent the process from starting.

    Returns:
        Problems found, empty when the library is consistent.
    """
    problems: list[str] = []
    seen: set[str] = set()
    for item in MECHANISMS:
        if item.id in seen:
            problems.append(f"{item.id}: duplicate id")
        seen.add(item.id)
        if item.theme not in THEMES:
            problems.append(f"{item.id}: unknown theme {item.theme!r}")
        if item.status not in STATUSES:
            problems.append(f"{item.id}: unknown status {item.status!r}")
        if item.status == "refuted" and not item.next_step.strip():
            # The rule that makes the library useful rather than merely
            # accurate: a rejection without a direction is a dead end.
            problems.append(f"{item.id}: refuted entries must carry next_step")
        if not item.claim.strip():
            problems.append(f"{item.id}: empty claim")
    return problems


def get(mechanism_id: str) -> Mechanism | None:
    """Look up one mechanism.

    Args:
        mechanism_id: Identifier.

    Returns:
        The mechanism, or None when the id is unknown.
    """
    return _INDEX.get(mechanism_id)


def by_theme(theme: str) -> list[Mechanism]:
    """Every mechanism under a theme.

    Args:
        theme: One of ``THEMES``.

    Returns:
        Mechanisms in declaration order.
    """
    return [item for item in MECHANISMS if item.theme == theme]


def ids() -> frozenset[str]:
    """Every known mechanism id.

    Returns:
        The set a proposer may choose from.
    """
    return frozenset(_INDEX)
