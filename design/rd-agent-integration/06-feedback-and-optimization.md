# 06 · 反馈与自动优化

> RD-Agent 的价值不只是"生成因子"，而是**把失败变成下一轮的输入**。本文拆解它的反馈机制，
> 给出在 factor_mining 里的落地设计，以及明确不做什么。

## 1. 先看本项目已有的先例

`src/skills/backtest-diagnose/SKILL.md` 已经是一个成熟的反馈闭环：

```
## Diagnostic Workflow
1. 读产物（metrics / equity / trades）
2. 读代码（signal_engine.py / config.json）
3. 按 error taxonomy 分类根因
4. 修复（edit_file）→ 重跑
5. 验证（看新的 metrics.csv）

## Error Taxonomy
Runtime Errors:  ImportError / KeyError / IndexError / TypeError  → 各有 fix
Logic Bugs:      zero trades / late trades / capital<50% / 未平仓  → 各有 fix
Data Errors:     无数据 / 数据太少                                → 各有 fix
```

**"症状 → 根因 → 修复"的三列映射表**，就是 RD-Agent feedback 的本地化版本。

factor_mining 不需要发明新模式，照这个结构做一份**因子版 error taxonomy** 即可。

## 2. RD-Agent 的反馈机制（借鉴什么）

| 机制 | RD-Agent 的做法 | 本项目怎么落地 |
|---|---|---|
| **反馈结构化** | Summarizer 把 stdout/指标转成 Feedback 对象 | 用 JSON，不用自然语言 |
| **多轮修正（CoSTEER）** | 代码跑不通就改，直到通过或超限 | `repair` 动作，**上限 2 次** |
| **知识沉淀** | trace + 向量检索，下轮复用 | 结构化 trace + 文本摘要，**不引入向量库** |
| **早停** | 连续无改进则停 | 连续 N 轮无 `confirmed_alive` 则停 |
| **并行多实验** | 多实验并行取最优 | `swarm` 承载（P5 之后） |

**不借鉴**：

| 不做 | 原因 |
|---|---|
| 向量检索知识库 | 85 个 skill 已有目录结构；因子 trace 是结构化的，`where round > 3 and verdict='dead'` 比语义检索更准 |
| 无限自我修正 | 会烧光预算且掩盖"这个方向不对"的信号 |
| 自动扩大算子集 | 算子集是编译器的契约，不能由循环改动 |
| 自动调整阈值 | `StrictThresholds` 是评估标准，改它等于自己给自己降标准 |

## 3. 反馈信号的四层

> ⚠ **成本前提（`09 A3`）**：`run_bench_strict` 默认 `n_random_seeds=5`，
> 即一次评估 = 1 次真实 + 5 次随机对照 = **6 倍成本**。
>
> 每轮 8 个候选 × 6 = 48 次；加上 `07` 的 6 个精炼变体，单轮可达 96 次 strict 评估。
> 而 LLM 调用只有约 4 次/轮。**成本瓶颈在评估，不在生成。**
>
> 所以下面的动作判定必须配一条前置规则：**粗筛用 `run_bench`（1 倍），
> 只有粗筛通过的才进 `run_bench_strict`（6 倍）**。
> 否则"限制 LLM 调用次数"是在优化错的地方。

每一步的失败性质不同，**修正动作也不同**：

| 层 | 失败表现 | 谁能修 | 动作 |
|---|---|---|---|
| **① 编译层** | DSL 语法错误、未知算子、字段名错 | LLM | `repair` |
| **② 运行层** | NaN > 95%、含 ±inf、形状不符 | LLM 或丢弃 | `repair` 或 `discard` |
| **③ 统计层** | IC 低、IR 低、`alpha_t < 2.0` | LLM | **`transform`**（`07`）或 `discard` |
| **④ 方向层** | 多轮同类假设全 dead | **代码 + LLM** | `explore` |

**关键**：前三层是"这个因子"的问题，第四层是"这个思路"的问题。混在一起会导致
反复修补一个根本走不通的方向。

## 4. 五种自动优化动作

### 4.1 `repair` —— 修正编译/运行错误

```
输入：原表达式 + 编译器报错（含位置）
输出：修正后的表达式
上限：2 次/候选
```

报错要精确到字符位置，否则 LLM 只能瞎猜：

```json
{"ok": false, "error": "unknown operator 'tsaverage' at col 5",
 "hint": "did you mean ts_mean?", "expression": "tsaverage($close, 20)"}
```

**2 次上限的理由**：连续两次修不好，通常说明假设本身有问题，而不是拼写错误。

### 4.2 `discard` —— 直接丢弃

触发条件（任一）：

| 条件 | 原因 |
|---|---|
| `repair` 用尽仍不通过 | 表达式不可救 |
| NaN 比例 > 95% | 数据覆盖不足，算出来也没意义 |
| 与 trace 里已有表达式**完全相同** | 重复劳动 |
| 与主库因子相关性 > 0.9 | 实质是同一个因子 |

**丢弃必须记录原因**，否则下一轮会重新提出同样的假设。

### 4.3 `mutate` —— 变异 ⚠ 已被 `07` 的 `transform` 取代

> **实现时不要写这个动作。** 它与 `07 §3` 的精炼管道触发区间重叠，
> 且 `07 §6` 已论证"试多个窗口挑最好的"是选择性偏差的主要来源。
> 保留此节只用于说明取舍过程。

**只在"接近但不够"时触发**，不是随机扰动：

| 触发 | 例子 |
|---|---|
| `0.02 <= IC < 0.03`（接近 `alive` 门槛） | `ts_mean($close, 20)` → 试 `10/30/60` |
| `1.5 <= alpha_t < 2.0`（接近显著性） | 换一个相关但信息更纯的字段 |
| 方向对但强度弱 | 加一层截面中性化 |

**变异的约束**：必须说明"改什么、为什么"，不能只输出一个新表达式。

```json
{"action": "mutate", "change": "window", "from": 20, "to": 60,
 "reason": "20 日窗口在该 universe 上噪声偏大，试更长窗口降低换手"}
```

**为什么被取代**：`mutate` 的自由度太高（可以让 LLM 任意改），而
`07` 的精炼管道是**固定 6 个变体**，过拟合风险可控得多。前者是搜索，
后者是预设菜单——在样本量有限时，后者更安全。

### 4.4 `explore` —— 换方向

触发：**连续 3 轮**该类假设全部 `dead`。

动作不是"再想一个类似的"，而是**换证据来源**：

```
动量类连续失败 → 转向财报结构（毛利率趋势 / 应计）
财报类连续失败 → 转向微观结构（大宗折价 / 龙虎榜席位）
微观结构失败   → 转向资金流分层（大单/小单背离）
```

来源清单来自 `05 §5` 的 `Evidence Sources`。

**这是代码判定、LLM 执行的**：代码统计"哪一类连续失败"，然后在下一轮 prompt 里
明确要求换来源。

### 4.5 `exploit` —— 加码

触发：某类假设**连续 2 轮**产出 `confirmed_alive`。

动作：下一轮在该方向多生成 2–3 个变体（不同窗口/不同字段组合）。

**风险**：容易变成"只在一个方向打转"。缓解：`exploit` 时同时保留至少 2 个
其他方向的候选，保持多样性。

## 5. 判定规则（代码执行，不是 LLM 决定）

> ⚠ **这一节只覆盖"换一个因子"的动作**。完整的判定树（含 `transform` / `reflect`）
> 在 `07 §7`，那是最终版本，实现时以那边为准。这里保留是因为它解释了三层信号
> 如何映射到动作，而 `07` 只给了合并后的树。

```python
def decide_action(candidate, trace) -> str:
    # ① 编译层
    if not candidate.compile.ok:
        return "repair" if candidate.compile.attempts < 2 else "discard"

    # ② 运行层
    if candidate.evaluate.nan_ratio > 0.95 or candidate.evaluate.has_inf:
        return "discard"
    if candidate.duplicate_of_existing:
        return "discard"

    # ③ 统计层
    v = candidate.evaluate.verdict
    if v == "confirmed_alive":
        return "keep"
    if v == "reversed_strict":
        return "keep_reversed"        # 反向因子，同样有价值
    if 0.02 <= abs(candidate.evaluate.ic) < 0.03:
        return "transform"            # 07 的精炼管道，取代原 mutate
    return "discard"                  # ← 07 在这里插入 transform / reflect
```

**`decide_action` 必须是纯函数 + 可单测**。这是整个循环里最容易出错、也最需要确定性的地方。

## 6. 轮次级策略（代码执行）

```python
def next_round_strategy(trace) -> dict:
    """决定下一轮的方向配额与提示。"""
    dead_streak = count_consecutive_dead(trace, by="evidence_source")
    alive_streak = count_consecutive_alive(trace, by="evidence_source")

    if any(streak >= 3 for streak in dead_streak.values()):
        return {"mode": "explore", "avoid": [s for s, n in dead_streak.items() if n >= 3]}
    if any(streak >= 2 for streak in alive_streak.values()):
        return {"mode": "exploit", "bias": [...], "keep_diversity": 2}
    return {"mode": "balanced"}

def should_stop(trace) -> tuple[bool, str]:
    if trace.rounds_used >= max_rounds:      return True, "reached max_rounds"
    if trace.consecutive_empty >= 3:         return True, "3 rounds with no survivors"
    if trace.budget_used >= budget:          return True, "budget exhausted"
    if trace.confirmed_count >= target:      return True, "target reached"
    return False, ""
```

**早停的四个条件都是代码判定的**，LLM 无权延长——这是控制成本的硬手段。

## 7. 反馈如何回到 LLM（prompt 侧）

反馈**不是**把整个 trace 塞进 prompt。按轮次折叠：

```markdown
## 前几轮的结果（摘要）

第 1 轮：8 候选 → 2 confirmed_alive（动量类）· 3 dead · 3 编译失败
  成功示例：ts_mean($close,20)/ts_mean($close,60) - 1   IC=0.041
  失败模式：所有"隔夜反转"类假设都 dead（IC≈0.005）

第 2 轮：8 候选 → 1 confirmed_alive（财报类）· 6 dead

## 已用过的表达式（不要重复）
- ts_mean($close,20)/ts_mean($close,60) - 1
- ts_std($returns,20) * -1
- ...

## 本轮要求
模式：explore —— 「动量」已连续 3 轮无产出，请改用「财报结构」类证据来源。
```

三个设计点：

**① 成功和失败都给**。只报失败会让模型反复试同类；只报成功会让它固守一个方向。

**② 已用表达式列出来**。这是防同质化最直接的手段——比事后算相关性便宜。

**③ 本轮要求是代码给的**，不是让 LLM 自己判断"该换方向了吗"。

## 8. 防退化的三道闸

| 风险 | 闸门 | 位置 |
|---|---|---|
| **过拟合**（调到评估集好看） | 随机对照 + OOS + DSR | `run_bench_strict`（已有） |
| **同质化**（20 轮都在变一个因子） | 已用表达式列表 + 相关性 < 0.7 | trace + `alpha_compare` |
| **无限重试**（烧光预算） | `repair` 上限 2、轮数上限、预算上限 | `decide_action` / `should_stop` |

第一道是现成的，第二三道要新写，但都很薄。

**关于过拟合值得多说一句**：`mutate` 是过拟合的主要入口——试 10 个窗口挑最好的，
本质是选择性偏差。缓解手段：

- `mutate` 每次只允许改**一个**参数（不是网格搜索）
- 变异后的因子必须在**同一评估窗口**上验证，不能换窗口
- 若变异后 IC 提升但 `alpha_t` 没提升，视为噪声，丢弃

## 9. 与现有组件的对接

| 需要 | 现成组件 | 用法 |
|---|---|---|
| 编译 | `dsl/codegen.py`（待建） | 返回带位置的错误 |
| 评估 | `run_bench_strict` | `confirmed_alive` / `reversed_strict` / `dead` |
| 相关性 | `alpha_compare` | 与主库因子比对 |
| 查重 | `alpha_zoo` | 列表里已有 id |
| 偏差自检 | `research-discipline` skill | prompt 里引用 |

**判据不需要新造**：`StrictThresholds` 已有 `alpha_t > 2.0`，`bench_runner` 已有
`alive` 的三条件（IC>0.02 且 IC 正比例≥0.55 且 |t|>2）。反馈层只做**动作映射**。

## 10. 分阶段实现

| 期 | 内容 | 验收 |
|---|---|---|
| **F1** | `decide_action` 纯函数 + 单测 | 给定候选与 trace，动作判定可复现 |
| **F2** | `repair` 闭环（编译错误 → 修正 → 重试 2 次） | 语法错误候选的挽救率 > 50% |
| **F3** | trace 累积 + 摘要生成 | 第 3 轮的 prompt 里能看到前 2 轮的成功与失败模式 |
| **F4** | `explore` / `exploit` 轮次策略 | 连续 3 轮 dead 后自动换来源 |
| **F5** | `mutate` + 过拟合防护 | 变异不换评估窗口；IC 升但 t 不升则丢弃 |

**F2 的价值最高**：LLM 写错 DSL 是高频事件，能自动修正一次就等于把有效候选数翻倍。

## 11. 一个诚实的边界

这套反馈机制**不能**解决"这个 universe 上根本没有 alpha"的情况。它能做的是：

| 能 | 不能 |
|---|---|
| 把语法错误救回来 | 无中生有地找到不存在的信号 |
| 在接近阈值时做有理由的调整 | 保证最终一定有 `confirmed_alive` |
| 把失败原因记下来避免重蹈 | 判断"某个经济逻辑本身是错的" |

所以 `should_stop` 里那条 `3 rounds with no survivors` 是必要的——**承认失败也是一种结论**，
并且要把它写进 `report.json`，而不是继续烧预算。
