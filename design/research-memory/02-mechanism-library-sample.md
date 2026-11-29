# 02 · 机制库样例：volatility

阶段 1 的样例，用于确认口径。**内容待评审，不是最终版本。**

先说结论：现有 20 条 artifact 里，**15 条属于 volatility 主题，可以归并成 6 个机制**。
其中 6 条是同一个机制的不同窗口——它们之所以被反复提出，正是因为当时没有机制这一层。

## 1. 归并前：15 条 artifact

| # | factor_id | IC | 说明 |
|---|---|---|---|
| 5 | `idio_vol_20d_rank` | -0.0345 | 20 日特质波动率 |
| 15 | `idio_vol_abn_turnover_60d` | -0.0065 | 特质波动率 × 异常换手 |
| 7 | `rv_shock_20_120` | -0.0046 | 20 日相对 120 日波动冲击 |
| 12 | `rv_ratio_5_60` | -0.0182 | 5 日 / 60 日波动比 |
| 16 | `rv_spike_5_60_rank` | -0.0153 | 同上，截面排序版 |
| 17 | `vol_ratio_5_60_neg` | +0.0152 | 同上，方向取反 |
| 18 | `vol_spike_ratio_5_60d` | -0.0145 | 同上，换 horizon |
| 19 | `vol_shock_ratio_5d60d` | -0.0169 | 同上 |
| 8 | `vol_of_vol_5d_60d` | -0.0208 | 波动的波动 |
| 14 | `vol_of_vol_20_60` | -0.0181 | 同上，换窗口 |
| 9 | `downside_semidev_20d` | +0.0232 | 下行半方差 |
| 13 | `semivol_gap_60d` | +0.0218 | 上下行半方差差 |
| 3 | `on_id_vol_ratio_20d` | -0.0114 | 隔夜 / 日内波动比 |
| 10 | `overnight_var_share_20d` | -0.0122 | 隔夜方差占比 |
| 20 | `parkinson_range_to_close_var_20d` | -0.0039 | 日内波幅 / 收盘波幅 |

**15 条，IC 全在 ±0.035 内，全部 refuted。** 下面是归并后的样子。

## 2. 归并后：6 个机制

```python
MECHANISMS = [
    {
        "id": "ivol_puzzle",
        "theme": "volatility",
        "tags": ("risk_premium", "cross_sectional"),
        "claim": "特质波动率高的股票，未来收益偏低——这部分风险没有被定价补偿",
        "proxy": "std(个股日收益对市场收益回归的残差, 20d)，截面排序",
        "reference": "Ang, Hodrick, Xing, Zhang (2006), Journal of Finance",
        "data": "available",
        "status": "refuted",
        "next_step": "不要重试。符号稳定且幅度比门槛低 40%，本 universe 上改窗口不会改变结论。"
                     "若要继续，换 universe（csi500）而非换参数。",
        "evidence": ["idio_vol_20d_rank IC -0.0345", "idio_vol_abn_turnover_60d IC -0.0065"],
    },
    {
        "id": "vol_shock_vs_baseline",
        "theme": "volatility",
        "tags": ("behavioural", "time_series"),
        "claim": "短期波动率相对自身基线的冲击，预示后续收益方向——超调后回归",
        "proxy": "std(returns, 5d) / std(returns, 60d)",
        "reference": "无单一出处；等价于短期反转的波动率版本",
        "data": "available",
        "status": "refuted",
        "next_step": "比率形式已穷尽（6 次、5 个窗口、2 个方向），不要再试窗口变体。"
                     "若认为波动率仍有信息，改用绝对水平或分位数，不要用相对基线。",
        "evidence": [
            "rv_shock_20_120 IC -0.0046",
            "rv_ratio_5_60 IC -0.0182",
            "rv_spike_5_60_rank IC -0.0153",
            "vol_ratio_5_60_neg IC +0.0152",
            "vol_spike_ratio_5_60d IC -0.0145",
            "vol_shock_ratio_5d60d IC -0.0169",
        ],
        "note": "六次测试、五个窗口、两个方向，全部落在 ±0.019。符号不稳定说明这不是"
                "一个稳健信号，而是噪声在不同切法下的不同投影。",
    },
    {
        "id": "vol_of_vol",
        "theme": "volatility",
        "tags": ("risk_premium", "uncertainty"),
        "claim": "波动率自身的不稳定性（vol-of-vol）构成额外风险，需风险溢价补偿",
        "proxy": "std(std(returns, 5d), 60d)",
        "reference": "Baltussen, Van Bekkum, Van der Grient (2018), JFQA",
        "data": "available",
        "status": "refuted",
        "next_step": "符号一致但幅度不足，可能是样本期问题而非机制问题。"
                     "在 csi500 或更长样本（2020-2026）上重测一次，仍不达标则封存。",
        "evidence": ["vol_of_vol_5d_60d IC -0.0208", "vol_of_vol_20_60 IC -0.0181"],
        "note": "两次测试符号一致（均为负），但幅度远低于可交易阈值。",
    },
    {
        "id": "downside_asymmetry",
        "theme": "volatility",
        "tags": ("behavioural", "risk_premium"),
        "claim": "上行与下行波动的差异被单独定价——只惩罚下行的那部分",
        "proxy": "std(负收益, 20d) - std(正收益, 20d)",
        "reference": "Ang, Chen, Xing (2006), RFS（下行风险溢价）",
        "data": "available",
        "status": "inconclusive",
        "next_step": "唯一值得再试的机制。扩到 csi500 + 2020-2026（约 1400 日），"
                     "**保持 20d 窗口不变**——换窗口会让结论无法比较。",
        "evidence": ["downside_semidev_20d IC +0.0232", "semivol_gap_60d IC +0.0218"],
        "note": "两次测试都是本批里 IC 绝对值最大的（+0.023），且符号一致。"
                "但 |IC| 仍在 0.025 门槛之下，样本 90 余个交易日的置信区间跨零。"
                "**这是唯一值得再试一次的机制**，下一步应换更长样本而不是换窗口。",
    },
    {
        "id": "overnight_intraday_decomp",
        "theme": "volatility",
        "tags": ("microstructure", "behavioural"),
        "claim": "收益方差在隔夜与日内的分配方式含有信息——隔夜主导的方差来自不同参与者",
        "proxy": "var(隔夜收益) / var(日收益)",
        "reference": "Lou, Polk, Skouras (2019), JFE（隔夜收益与动量）",
        "data": "available",
        "status": "refuted",
        "next_step": "**先读原文**。论文研究隔夜收益，我们测的是隔夜方差——这个 refuted 可能是转译错误，"
                     "不是机制错误。用隔夜收益重新构造一次，再判。",
        "evidence": ["on_id_vol_ratio_20d IC -0.0114", "overnight_var_share_20d IC -0.0122"],
        "note": "两次测试符号一致但幅度小。原论文的结论建立在隔夜**收益**而非隔夜**方差**上，"
                "这个机制可能被错误地转译了——值得重新读原文再提一次。",
    },
    {
        "id": "range_vs_close",
        "theme": "volatility",
        "tags": ("microstructure",),
        "claim": "日内高低区间与收盘价波动的偏离，反映的是流动性摩擦而非信息",
        "proxy": "parkinson_var(20d) / var(close returns, 20d)",
        "reference": "Parkinson (1980); Andersen, Bollerslev, Diebold, Labys (2003)",
        "data": "available",
        "status": "refuted",
        "next_step": "两条文献讲的都是波动率**估计效率**，不是收益预测。"
                     "这个方向可能从前提上就不成立，封存；若要用区间信息，改去 beta 侧（波动率预测）。",
        "evidence": ["parkinson_range_to_close_var_20d IC -0.0039"],
        "note": "单次测试，IC 接近零。原文献讨论的是**波动率估计效率**，不是收益预测；"
                "把估计量差异当作信号使用，转换本身可能就不成立。",
    },
]
```

### 2.1 新增两个字段（`03 §2` 的结论）

上面的 6 条样例没有写这两个字段，因为它们全是 `alpha`、都没有 regime 结论——**默认值即可**。但格式上要留位：

| 字段 | 取值 | 何时非默认 |
|---|---|---|
| `layer` | `alpha` / `beta` / `both` | 机制产出择时信号时（`beta-factor-evaluation`） |
| `regime_note` | 自由文本 | 结论随市场状态明显变化时 |

**为什么 `layer` 不是可有可无**：`design/beta-factor-evaluation` 已确认，截面因子和择时信号的评价指标完全不同（IC vs TM/HM 的 γ）。**检索时若不区分，会把 IC 结论拿去判断择时信号。**

示例（假设 `overnight_intraday_decomp` 后来被证明能产出择时信号）：

```python
{
    "id": "overnight_intraday_decomp",
    "layer": "both",
    "regime_note": "截面方向无信号；隔夜收益占比作为择时信号在 2024 年的高波动期有效，样本不足。",
}
```

**为什么 `regime_note` 不是 scope 的第四个维度**：

```
703 个交易日
  切 3 段（bull/bear/calm）  → 每段约 230 天，勉强够
  切 6 段（再分高低波动）    → 每段约 115 天，已不够统计
```

**拆分粒度的唯一标准是样本量。拆完每段还够做统计，才能拆。** 否则得到的是 6 个 `inconclusive`，而不是 6 个精确结论。

**「效果不一样」不等于「该拆记录」**——这是 `03 §2` 记下的判断，也是本节存在的理由。

## 3. 这份样例暴露的问题

**① 机制层直接解释了 6 条重复**

`vol_shock_vs_baseline` 一条就吸收了原来 6 条 artifact。有了机制库，propose 看到的是「这个机制已 refuted，附 6 次证据」，而不是 6 条各说各话的记录。

**② 「refuted」需要区分两种**

- `vol_of_vol`：符号一致但幅度不够 → 可能只是**样本期**问题
- `vol_shock_vs_baseline`：符号在 5 个窗口里跳来跳去 → **机制本身不成立**

**前者值得在别的 universe 重试，后者不值得。** 现在两者都是 `refuted`，没有区分。建议加一个 `fragility` 标记，或让 `note` 强制说明。

**③ 两条 `note` 指出了转译错误**

`overnight_intraday_decomp` 和 `range_vs_close` 的原始文献讨论的不是收益预测，而是波动率**估计**或**收益分解**。模型把它们当信号用了。

**这类错误只有读原文才能发现**——也说明「人工研究」那条路径不能省。

**④ `downside_asymmetry` 是唯一有希望的**

两次测试 |IC| 0.023，符号一致，在同批里最大。它被标成 `refuted` 是粒度问题：样本不足以下结论。

## 4. 待确认的口径问题

| 问题 | 本样例的取值 | 备选 |
|---|---|---|
| `tags` 用哪套 | 理论来源（risk_premium / behavioural / microstructure） | 数据依赖（价量 / 财务 / 资金流） |
| `status` 取值 | refuted / inconclusive / untested | 加 `promising` 一档 |
| `evidence` 存什么 | 一句话 + IC | 完整 evidence dict |
| `note` 是否必填 | 否 | 必填，用于记录"为什么" |

**其中第二条最关键**：`downside_asymmetry` 现在无处安放。标 `refuted` 会让系统永不再试，标 `untested` 又丢失"试过两次"的信息。
