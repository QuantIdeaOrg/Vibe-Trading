# 07 · 因子质量优化（`06` 的缺口补齐）

> `06` 的反馈机制解决的是"让候选跑通并获得评估"，`repair` 修语法、`mutate` 调窗口。
> 但 quantified 实务里，**同一个信号的表达和处理方式，IC 能差好几倍**——这部分在
> `06` 里几乎是空白。本文补上。

## 1. 先承认缺口的性质

`06` 的五个动作各自解决什么：

| 动作 | 解决 | 没解决 |
|---|---|---|
| `repair` | DSL 写错 | 逻辑对了但表达弱 |
| `discard` | 不可救或同质 | — |
| `mutate` | 参数不合适 | 结构性缺陷（暴露未处理） |
| `explore` | 方向错 | 方向对但没榨干 |
| `exploit` | 好方向加码 | 同样没榨干 |

**共同盲点**：它们都在"换一个因子"，而没在"把这个因子做得更好"。

## 2. 因子优化的四个层次

| 层 | 目标 | 手段 | 执行者 | 单次成本 |
|---|---|---|---|---|
| **L1 修** | 能跑 | 改语法、换字段 | LLM | 1 次 LLM 调用 |
| **L2 改** | **表达更好** | **标准化 / 中性化 / 平滑** | **代码** | **一次 IC 计算** |
| **L3 合** | **协同** | **多因子合成** | **代码** | **一次 IC 计算** |
| **L4 思** | 逻辑对错 | 反思假设 | LLM | 1 次 LLM 调用 |

**核心判断：L2 和 L3 不需要 LLM，却能带来最大边际提升。**

理由是量化的常识——一个原始信号（比如"20 日收益"）直接算 IC 往往 0.01 左右；
做了截面排名 + 行业中性 + 5 日平滑之后，同样逻辑的 IC 可能到 0.03。**信号没变，处理和表达变了。**

而 `06` 的设计里，这类因子会在 `decide_action` 被判成 `dead` 然后丢掉。

## 3. L2：因子精炼管道

### 3.1 变体生成（确定性，无 LLM）

对一个已编译的因子 `f0`，生成至多 6 个变体：

| # | 变体 | 作用 | 实现 |
|---|---|---|---|
| 1 | `rank(f0)` | 截面分位，抗极值 | ✅ `base.py:rank` |
| 2 | `zscore_by_group(f0, industry)` | **行业中性** | ✅ `base.py:zscore_by_group` |
| 3 | `zscore_by_group(f0, size_bucket)` | 市值分组中性 | ✅ 同上（需先算分桶） |
| 4 | `decay_linear(f0, 5)` | 时序平滑，降换手 | ✅ `base.py:decay_linear` |
| 5 | `orthogonalize(f0, alive_zoo)` | 去掉与已有因子的共线 | ⚠️ 需新写 ~40 行 |
| 6 | `neutralize(f0, $amount)` | 去掉流动性暴露 | ⚠️ 同上 |

每个变体评估一次 → 取最优（**但必须过 OOS**，见 §6）。

### 3.2 为什么行业中性常常有效

`zscore_by_group` 的 docstring 里有一句话值得注意：

> the z-scoring sibling of the per-row sector demean **the industry-neutralized
> alpha101 alphas use**

也就是说 **alpha101 zoo 里的因子本身就已经做了行业中性化**。

这说明两件事：

1. 中性化是项目的既定做法，不是新发明
2. 如果 factor_mining 生成的因子不做中性化，它与 zoo 里的因子**不在同一处理标准上比较**——IC 天然吃亏

**结论：中性化不是"优化技巧"，而是"及格线"。**

### 3.3 一个必须注意的点

`decay_linear` 会降低换手，但也会滞后信号。所以要**同时看 IC 和换手**：

```python
if ic_improved and turnover_dropped:
    keep_variant()
elif ic_improved and turnover_rose:
    # 可能是噪声拟合，丢弃
```

`bench_runner` 的输出里有 `trade_count` / `total_turnover`（`research_lab` 的 metrics 里也有），
可以直接用。

## 4. L3：多因子合成

### 4.1 什么时候做

**每轮结束后**，对本轮产出的 `confirmed_alive` 因子做合成尝试，而不是每轮都做。
理由：单轮可能只有 1–2 个 alive，少于 2 个无法合成。

### 4.2 四种合成方式

| 方法 | 公式 | 优点 | 风险 |
|---|---|---|---|
| 等权 | `mean(z_i)` | 稳健，无需估计 | 忽略质量差异 |
| IC 加权 | `Σ ic_i·z_i / Σ ic_i` | 简单有效 | IC 估计不稳时放大噪声 |
| IC_IR 加权 | `Σ (ic/σ)_i·z_i` | 兼顾稳定性 | 需要足够样本估 σ |
| 正交后等权 | 先残差化再等权 | 去掉共线，最稳 | 计算量大 |

`multi-factor` skill 已写了合成方法与 `ZooSignalEngine`，**不需要重新设计**。

### 4.3 合成的评估

合成因子也要过完整评估（`run_bench_strict`），判据同单因子。

**一个常见结果**：两个 IC 0.02 的低相关因子，合成后 IC 0.035 且 IR 明显提升。
这种"1+1>2"正是 `L3` 的价值。

### 4.4 合成的边界

合成因子进结果集时，要记录**它的成分**：

```json
{"id": "combo_20261129_01", "type": "composite",
 "components": ["vol_adj_momentum", "amihud_illiq"],
 "method": "ic_weighted", "weights": [0.6, 0.4],
 "ic": 0.035, "ir": 0.71, "verdict": "confirmed_alive"}
```

否则下游无法复现，也无法判断"组合有效"还是"某个成分在起作用"。

## 5. L4：假设层面的反思

### 5.1 触发条件

- 一轮内 **全部** `dead`，或
- 某类 `evidence_source` 连续 3 轮全 `dead`（与 `06 §4.4` 的 `explore` 共用触发）

### 5.2 反思要回答的三个问题

```
1. 这批假设的共同缺陷是什么？
2. 失败属于哪一类：
   a) 经济逻辑本身不成立（→ 放弃该来源）
   b) 逻辑成立但表达错了（→ 回 L2 做变换，或换字段）
   c) 逻辑成立但方向反了（→ 检查 reversed，可能是好因子）
3. 若是 (b)，具体改哪里？
```

### 5.3 如何用评估结果区分 (a)(b)(c)

**这是代码可以辅助判断的**：

| 观察 | 推断 | 动作 |
|---|---|---|
| IC ≈ 0 且方向随机 | 逻辑可能不成立 | `explore` 换来源 |
| IC 方向对但幅度小（0.005–0.02） | 表达或处理有缺陷 | **回 L2 变换** |
| IC 方向**反**且显著（`reversed_strict`） | 信号存在，符号写反 | **保留为反向因子** |
| IC 高但 `alpha_t` 低 | 可能是噪声/多重检验 | `discard` |

**第三种情况最容易被浪费**：`reversed_strict` 在 `bench_runner_strict` 里是一个明确的分档，
它意味着"这个因子显著但方向与假设相反"——**反转符号就是一个合格因子**。
`06` 的 `decide_action` 已经返回 `keep_reversed`，但需要确保下游真的把它反转后使用。

### 5.4 反思的产出不是"再来一次"

反思要产出一个**约束**，写进下一轮 prompt：

```
反思路径：从「动量类」转向「财报结构类」
放弃的信号：${close} 的短窗口变化（3 轮 IC 全部 < 0.008 且方向不稳）
保留的线索：ts_corr($close, $volume, n) 在 n=20 时 IC=0.019 但换了窗口就崩，
            疑似过拟合，建议放弃该族
```

## 6. 防过拟合：L2/L3 的最大风险

精炼管道有 6 个变体，每个都评估取最优——**这和"扫 10 个窗口挑最好的"是同一类选择性偏差**。

三道防护，从弱到强：

### 6.1 限制变体数量

至多 6 个，且**固定的六种**（不是搜索）。这是"预设的处理菜单"，不是搜索空间。

### 6.2 强制过 OOS

变体选择必须在训练窗口，验证必须在 OOS 窗口。

`bench_runner_strict` 的 `oos_split` / `training_cutoff` 已支持：

```python
run_bench_strict(
    ...,
    random_control=...,
    oos_split=(training_cutoff, evaluation_end),
)
```

### 6.3 多重检验校正

6 个变体 + 每轮 8 个候选 = 每轮约 48 个假设。挑最好的必然有幸存者偏差。

`src/quantlib/multipletesting.py` 已有 `expected_maximum_sharpe` 与 `deflated_sharpe_ratio`，
`bench_runner` 已在用（`448-484`）。精炼管道应把"本轮试了几个变体"传给评估，
让校正知道真实的假设数。

**这是最容易被忽略的一环**：如果精炼管道偷偷把有效假设数从 8 提到 48，而校正还按 8 算，
那整个评估的显著性就虚高了。

## 7. 整合进 `06` 的动作表

```python
def decide_action(candidate, trace) -> str:
    # L1 修（生成/校验失败）
    if not candidate.validate.ok:
        return "repair" if candidate.validate.attempts < 2 else "discard"

    v = candidate.evaluate.verdict
    if v == "confirmed_alive":  return "keep"
    if v == "reversed_strict":  return "keep_reversed"     # L4 的 (c)

    # L2 改：方向对但弱 → 先做确定性变换，别急着丢
    if candidate.ic_direction_correct and 0.005 <= abs(candidate.evaluate.ic) < 0.03:
        if candidate.refinement_attempts < 1:               # 只跑一次管道
            return "transform"

    # L4 思：整轮全灭才反思
    if round_all_dead(trace) and not trace.reflected_this_round:
        return "reflect"

    return "discard"
```

三处新增：

| 新增 | 作用 |
|---|---|
| `"transform"` | 接力到 L2 管道（零 LLM 成本） |
| `refinement_attempts < 1` | 每个候选只跑一次精炼，防止递归放大 |
| `"reflect"` | 整轮失败才反思（不是每个候选都反思） |

**`L3 合成不在这棵树里**：它发生在轮次结束后、对整轮结果批量操作。

## 8. 执行顺序

一轮的完整流程变成：

```
① propose      LLM 产出 5–10 个假设
② generate     LLM 写 .py 因子模块（原 "specify 写 DSL"）
③ validate     代码校验 AST + __alpha_meta__（失败 → repair）
④ evaluate     代码跑 run_bench 粗筛 → 通过的走 run_bench_strict
⑤ transform    对"方向对但弱"的候选跑精炼管道
                  （6 个变体 → 每个评估 → 取最优但须过 OOS）
⑥ combine      轮末对 alive 因子做合成尝试
⑦ reflect      整轮全灭时反思，产出下一轮约束
⑧ select       代码汇总，写入 trace
```

`⑤⑥⑦` 都不需要 LLM 参与决策（`⑦` 需要 LLM 生成文本，但触发条件由代码判定）。

## 9. 现成组件清单

| 需要 | 现成 | 位置 |
|---|---|---|
| 截面排名 | ✅ | `base.py:rank` |
| **行业中性** | ✅ | `base.py:zscore_by_group` |
| 时序平滑 | ✅ | `base.py:decay_linear` |
| L1 归一 | ✅ | `base.py:scale` |
| 滚动残差 | ⚠️ 部分 | `base.py:factor_residuals`（因变量是收益，需改造为因子间残差） |
| 多重检验 | ✅ | `quantlib/multipletesting.py` |
| 随机对照 + OOS | ✅ | `bench_runner_strict` |
| 合成方法 | ✅ | `multi-factor` skill |
| 换手率 | ✅ | `bench_runner` 的 `trade_count` / `total_turnover` |

**只有"因子间正交化"需要新写**（约 40 行：用其余因子回归当前因子取残差）。

## 10. 分阶段

> R1–R5 与主线的对应关系见 `03 §7.1.1`（统一视图），以及 `03 §7.1.2`（为何 R1 先于 K1）。

| 期 | 内容 | 验收 |
|---|---|---|
| **R1** | 精炼管道（rank + 行业中性 + 平滑，3 个变体） | 同一批候选，跑管道后 `alive` 数提升 ≥ 50% |
| R2 | 变体数上报 + 多重检验联动 | DSR 使用真实的假设数 |
| R3 | 因子间正交化（新写 40 行） | 与主库相关性 > 0.7 的候选可被救回 |
| R4 | 轮末合成（IC 加权 + 等权） | 合成因子 IC 高于最佳单项 |
| R5 | 反思 prompt + 约束注入 | 连续失败后下一轮确实换了证据来源 |

**R1 是投入产出比最高的一步**：三个现成函数串起来，就能把 `dead` 里"方向对但弱"的那部分救回来。

## 11. 与 `08` 的分工

本文的 6 个变体是**固定菜单**：不管因子为什么弱，都跑同样的六道处理。

`08` 的处方表是**症状驱动**：先诊断"IC 低是因为暴露、极值还是换手"，
再匹配对应的处方。

| | `07` 精炼管道 | `08` 处方表 |
|---|---|---|
| 触发 | 方向对但 IC < 0.03 | 按 `detect` 条件精确匹配 |
| 处理 | 固定 6 个变体全跑 | 只跑命中的那 1–2 个 |
| 成本 | 6 次 IC 计算 | 1–2 次 |
| 覆盖 | 通用预处理 | 具体症状 |

**关系**：`07` 是"先都试一遍"的粗放版，`08` 是"诊断后再治"的精确版。
实现时建议 `08` 优先——命中处方就不必跑全管道。

### 11.1 统一执行层（否则会有两套实现）

两篇描述的是同一个动作的两种入口：

```
07 的变体：  neutralize_industry(f)          ← Python 函数
08 的处方：  action: neutralize_industry     ← YAML 字符串
```

若各自实现，会出现两份 `neutralize_industry`，且行为可能漂移。所以先建注册表：

```python
# factor_mining/refine/actions.py
ACTIONS: dict[str, Callable[[pd.DataFrame, dict], pd.DataFrame]] = {
    "rank":                lambda f, p: rank(f),
    "neutralize_industry": lambda f, p: zscore_by_group(f, p["sector"]),
    "neutralize_size":     lambda f, p: zscore_by_group(f, p["size_bucket"]),
    "decay_linear":        lambda f, p: decay_linear(f, 5),
    "orthogonalize":       orthogonalize,          # 需新写
    "neutralize_liquidity": lambda f, p: residualize(f, [p["amount"]]),
}
```

然后：

| 入口 | 怎么用注册表 |
|---|---|
| `07` 精炼管道 | 取固定 6 个名字全跑 |
| `08` 处方表 | 从 YAML 读 `action` 字段，查表执行 |

**一份实现，两个入口。** 注册表的键同时也是 `08` 处方表里 `action` 的合法值——
建议加一个测试断言两者同步（与 `05 §4` 里"算子白名单 == DSL 算子表"是同一类一致性检查）。

## 12. 一句话总结

`06` 解决的是「这个因子能不能用」，本文解决的是「这个因子能不能更好」。

两者的成本结构完全不同：

| | L1 修 / L4 思 | **L2 改 / L3 合** |
|---|---|---|
| 执行者 | LLM | **代码** |
| 单次成本 | 一次 LLM 调用 | **一次 IC 计算** |
| 边际收益 | 挽救语法错误 | **提升本来就有效的信号** |

**最该优先做的不是让 LLM 更会写因子，而是把已经写对的因子处理到它应有的水平。**
