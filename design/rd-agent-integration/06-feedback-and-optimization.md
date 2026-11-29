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
| **知识检索（CoSTEER 的核心）** | 按需检索历史经验，而不是全量塞 prompt | **结构化检索**，详见 §12.2 |
| **多轮修正（CoSTEER 的一部分）** | 代码跑不通就改，直到通过或超限 | `repair` 动作，**上限 2 次** |
| **早停** | 连续无改进则停 | 连续 N 轮无 `confirmed_alive` 则停 |
| **并行多实验** | 多实验并行取最优 | `swarm` 承载（P3 之后） |

**不借鉴**：

| 不做 | 原因 |
|---|---|
| 无限自我修正 | 会烧光预算且掩盖"这个方向不对"的信号 |
| 自动扩大算子集 | 算子集是 `base.py` 的契约，不能由循环改动 |
| 自动调整阈值 | `StrictThresholds` 是评估标准，改它等于自己给自己降标准 |
| 向量检索知识库 | **检索思想要借，向量实现不要**——用结构化检索，见 §12.2 |

> 上一版把 CoSTEER 只写成"多轮修正代码"，那是它最小的一部分。CoSTEER 的全名是
> **Co**llaborative **K**nowledge-**ST**udying-**E**nhanced **E**volution by **R**etrieval
> ——重心在**知识**与**检索**，不在改代码。完整对比见 §12。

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
| **① 生成/校验层** | 语法错误、AST 白名单拒绝、`__alpha_meta__` 非法、字段名错 | LLM | `repair` |
| **② 运行层** | NaN > 95%、含 ±inf、形状不符 | LLM 或丢弃 | `repair` 或 `discard` |
| **③ 统计层** | IC 低、IR 低、`alpha_t < 2.0` | LLM | **`transform`**（`07`）或 `discard` |
| **④ 方向层** | 多轮同类假设全 dead | **代码 + LLM** | `explore` |

> 第一层原称"编译层"，对应 DSL 编译器。P0b 取消 DSL 后，同一层仍然存在，
> 只是拒绝者从"编译器"换成"`tests/factors/test_alpha_purity.py` + `AlphaMeta` 校验"。
> **层级结构没变，变的只是谁说不。**

**关键**：前三层是"这个因子"的问题，第四层是"这个思路"的问题。混在一起会导致
反复修补一个根本走不通的方向。

## 4. 四种自动优化动作

### 4.1 `repair` —— 修正校验/运行错误

```
输入：原模块 + 校验报错（含行号或字段名）
输出：修正后的模块
上限：2 次/候选
```

报错要精确到字段或行，否则 LLM 只能瞎猜。三种真实形态：

```json
// ① 元数据校验（P0b 实测：10 个假设里唯一的失败）
{"ok": false, "stage": "meta",
 "error": "AlphaMeta validation failed: unknown panel column: sector",
 "hint": "'sector' 用 requires_sector 声明，不放进 columns_required"}

// ② AST 闸门
{"ok": false, "stage": "purity",
 "error": "forbidden import: os", "line": 3}

// ③ 运行期
{"ok": false, "stage": "compute",
 "error": "shape (300, 24) != panel (300, 24)", "line": 41}
```

**2 次上限的理由**：连续两次修不好，通常说明假设本身有问题，而不是拼写错误。

### 4.2 `discard` —— 直接丢弃

触发条件（任一）：

| 条件 | 原因 |
|---|---|
| `repair` 用尽仍不通过 | 模块不可救 |
| NaN 比例 > 95% | 数据覆盖不足，算出来也没意义 |
| 与 trace 里已有因子**完全相同** | 重复劳动 |
| 与主库因子相关性 > 0.9 | 实质是同一个因子 |

**丢弃必须记录原因**，否则下一轮会重新提出同样的假设。

### 4.3 `mutate` —— 已删除，由 `07` 的 `transform` 取代

原设计是"IC 接近但不够时调参数"（换窗口、换字段、加中性化）。**不要实现**：

- 触发区间（`0.02 ≤ IC < 0.03`）与 `07 §3` 的精炼管道重叠
- 自由度太高：可以让 LLM 任意改，而"试多个窗口挑最好的"正是 `07 §6`
  认定的选择性偏差主要来源

`transform` 用**固定 6 个变体**替代它——一个是搜索，一个是预设菜单；
样本量有限时后者更安全。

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
    # ① 生成/校验层（原"编译层"）
    if not candidate.validate.ok:
        return "repair" if candidate.validate.attempts < 2 else "discard"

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

> 本节是**基本做法**（按轮次折叠）。更精确的做法是 §12.2 的**检索式**——
> 只取与当前假设相关的历史，而不是全部轮次的摘要。两者递进，先实现本节即可。

反馈**不是**把整个 trace 塞进 prompt。按轮次折叠：

```markdown
## 前几轮的结果（摘要）

第 1 轮：8 候选 → 2 confirmed_alive（动量类）· 3 dead · 3 校验未过
  成功示例：ts_mean($close,20)/ts_mean($close,60) - 1   IC=0.041
  失败模式：所有"隔夜反转"类假设都 dead（IC≈0.005）

第 2 轮：8 候选 → 1 confirmed_alive（财报类）· 6 dead

## 已用过的因子（不要重复）
- ts_mean($close,20)/ts_mean($close,60) - 1
- ts_std($returns,20) * -1
- ...

## 本轮要求
模式：explore —— 「动量」已连续 3 轮无产出，请改用「财报结构」类证据来源。
```

三个设计点：

**① 成功和失败都给**。只报失败会让模型反复试同类；只报成功会让它固守一个方向。

**② 已用因子列出来**。这是防同质化最直接的手段——比事后算相关性便宜。

**③ 本轮要求是代码给的**，不是让 LLM 自己判断"该换方向了吗"。

## 8. 防退化的三道闸

| 风险 | 闸门 | 位置 |
|---|---|---|
| **过拟合**（调到评估集好看） | 随机对照 + OOS + DSR | `run_bench_strict`（已有） |
| **同质化**（20 轮都在变一个因子） | 已用因子列表 + 相关性 < 0.7 | trace + `alpha_compare` |
| **无限重试**（烧光预算） | `repair` 上限 2、轮数上限、预算上限 | `decide_action` / `should_stop` |

第一道是现成的，第二三道要新写，但都很薄。

**关于过拟合值得多说一句**：本文的动作里，过拟合的主要入口是 `repair` 之后的"看起来修好了"
和 `exploit` 的"同方向多生成几个"。缓解手段：

- `exploit` 加码的变体必须与主线**逻辑同源**，不能顺手换字段碰运气
- 任何变体都在**同一评估窗口**上验证，不能换窗口
- IC 提升但 `alpha_t` 没提升 → 视为噪声，丢弃

（更系统的防护在 `07 §6`：精炼管道的 6 个变体是固定菜单，且变体数会传给 DSR 做多重检验校正。）

## 9. 与现有组件的对接

| 需要 | 现成组件 | 用法 |
|---|---|---|
| 校验 | `test_alpha_purity` + `AlphaMeta` | AST 白名单 + 元数据校验，**已存在** |
| 评估 | `run_bench_strict` | `confirmed_alive` / `reversed_strict` / `dead` |
| 相关性 | `alpha_compare` | 与主库因子比对 |
| 查重 | `alpha_zoo` | 列表里已有 id |
| 偏差自检 | `research-discipline` skill | prompt 里引用 |

**判据不需要新造**：`StrictThresholds` 已有 `alpha_t > 2.0`，`bench_runner` 已有
`alive` 的三条件（IC>0.02 且 IC 正比例≥0.55 且 |t|>2）。反馈层只做**动作映射**。

## 10. 分阶段实现

> F1–F4 与主线的对应关系见 `03 §7.1.1`（统一视图）。

| 期 | 内容 | 验收 |
|---|---|---|
| **F1** | `decide_action` 纯函数 + 单测 | 给定候选与 trace，动作判定可复现 |
| **F2** | `repair` 闭环（校验错误 → 修正 → 重试 2 次） | 失败候选的挽救率 > 50% |
| **F3** | trace 累积 + 摘要生成（`§7` 的全量折叠版） | 第 3 轮的 prompt 里能看到前 2 轮的成功与失败模式 |
| **F4** | `explore` / `exploit` 轮次策略 | 连续 3 轮 dead 后自动换来源 |

**本文只负责"失败怎么变成输入"。** 因子侧的优化（精炼管道、多重检验、合成）
是 `07` 的 R1–R5，不在上表。原来的 F5（`mutate` + 过拟合防护）已随之移交：
`mutate` 删除，防护由 `07` 的 R1/R2 承担。

**F2 的价值最高**：P0b 实测 10 个假设里 1 个首次未通过（`sector` 契约用错），
一次修复即通过。**失败率虽低但真实存在，而错误信息足够精确让修复可靠。**

## 11. 一个诚实的边界

这套反馈机制**不能**解决"这个 universe 上根本没有 alpha"的情况。它能做的是：

| 能 | 不能 |
|---|---|
| 把语法错误救回来 | 无中生有地找到不存在的信号 |
| 在接近阈值时做有理由的调整 | 保证最终一定有 `confirmed_alive` |
| 把失败原因记下来避免重蹈 | 判断"某个经济逻辑本身是错的" |

所以 `should_stop` 里那条 `3 rounds with no survivors` 是必要的——**承认失败也是一种结论**，
并且要把它写进 `report.json`，而不是继续烧预算。

---

## 12. 与 CoSTEER 的对比：借鉴两项、补一项、推迟一项、不做三项

CoSTEER 是 RD-Agent 里负责"把想法实现成代码"的组件（论文 arXiv:2407.18690）。
它的名字本身就是设计说明书：

> **Co**llaborative **K**nowledge-**ST**udying-**E**nhanced **E**volution by **R**etrieval

| 词 | 含义 | 本项目是否需要 |
|---|---|---|
| **Collaborative** | 知识/经验在多角色间共享 | ⚠️ P3 前单线程，暂不需要 |
| **Knowledge-STudying** | 知识库随任务长大，不是静态载入 | ✅ **需要**（§12.2） |
| **Evolution** | 调度能力与实现能力**双向**进化 | ✅ 需要（§12.3） |
| **Retrieval** | 按需取回相关经验，而非全量 | ✅ **需要**（§12.2） |

### 12.1 一个必须先纠正的理解偏差

把 CoSTEER 等同于"代码跑不通就改"，是看它的**最表层**。它的主张是：

> 执行 → 反馈 → 反馈同时改进"怎么做"（实现）**和**"先做什么"（调度）
> → 沉淀为新经验 → 下次遇到同类任务时**检索**复用

"改代码"只是其中一条支路，而且是最不需要"知识"的那条。

### 12.2 借鉴一：检索式反馈（本文最大的缺口）

> 与 §7 的关系：**这是替代方案，不是补充**。§7 给的是第一版（全量折叠，实现简单）；
> 本节是升级路径（只取相关的）。两者不要同时上——先跑 §7，遇到 context 压力再换本节。

**现状**：§7 的做法是把前几轮结果**全量摘要**塞进 prompt。5 轮后会出现两难：

- 写详细 → 挤占 context，第 5 轮 prompt 可能几千 token
- 写精简 → 丢掉"哪个假设为什么失败"的关键细节

**CoSTEER 的做法**：不塞全量，**按当前任务检索相关的那几条**。

**落地方式（不用向量库）**：因子 trace 是结构化的，按两个维度检索即可：

```python
def retrieve_relevant(trace, current, limit=5):
    """取与当前假设最相关的历史记录。

    两个维度：
      1. 同一 evidence_source（同类经济逻辑的历史成败）
      2. 算子集合有重叠（表达方式相似的踩坑经验）
    """
    scored = []
    for record in trace.all():
        same_source = record.evidence_source == current.evidence_source
        overlap = len(set(record.operators) & set(current.operators))
        if not same_source and overlap < 2:
            continue
        scored.append((int(same_source) * 2 + overlap, record))
    scored.sort(key=lambda pair: -pair[0])
    return [record for _, record in scored[:limit]]
```

检索结果拼成一小段（约 15 行），而不是全部历史：

```markdown
## 相关历史（按相似度取自 3 条）
· `ts_std($returns,20) * -1`          IC 0.038  alive      ← 同类成功
· `ts_mean($close,20)/ts_mean($close,60)-1`  IC 0.019 dead  ← 同类但窗口太短
· `rank($volume)`                     IC 0.004 dead       ← 算子重叠，说明量纲未归一
```

**为什么这样比向量检索好**：`where evidence_source='momentum'` 是精确的；
语义相似度会把"动量"和"反转"算成相近（两者都是价格变化），而它们在逻辑上是**相反的假设**。

### 12.3 借鉴二：调度 → 实现的反向改进

CoSTEER 强调进化是**双向**的：

| 方向 | 本项目现状 |
|---|---|
| 实现反馈 → 改进调度 | ✅ 已有：`explore` / `exploit` 依据评估结果换方向 |
| **调度结果 → 加速实现** | ❌ **缺失** |

第二项的意思是：**知道了"这轮要挖低波动因子"，写代码时就只给相关的 few-shot 示例**，
而不是把 429 个 zoo 因子全塞进 prompt。

```python
# 现在：给示例可能是随机挑的
examples = zoo.sample(3)

# 改为：按假设的主题挑
examples = zoo.filter(theme=current.theme).sample(3) or zoo.sample(3)
```

成本极低（一次过滤），效果可能明显——写波动率因子时给 `ts_std` 的用例，
比给它看一个龙虎榜因子有用得多。

### 12.4 推迟一：MAB 调度器

R&D-Agent(Q) 用**多臂老虎机**替代硬编码规则做方向选择，比 §6 的 `dead_streak >= 3` 规则更优。

**但现在的样本量不够**：

```
5 轮 × 8 候选 = 40 个样本，分到 5 个 evidence_source = 每个 arm 8 个
```

MAB 收敛通常需要几十到上百次拉取。8 次/arm 的结果基本等于随机。

**结论**：第一版用规则（可预测、可调试），MAB 推迟到"单次运行超过 20 轮"或
"跨多次运行累积 trace"之后。**这不是不借鉴，是时机未到。**

### 12.5 不做三项

| 不做 | 原因 |
|---|---|
| **通用 `EvolvingStrategy` 泛型框架** | CoSTEER 支持"任意可演化对象"，我们只有因子一种。为不存在的需求付抽象成本 |
| **向量检索知识库** | §12.2 已说明：结构化检索更准，且同类/异类判断不能交给语义相似度 |
| **代码级反复变异**（对正确代码继续改） | 这正是 `07 §6` 认定过拟合的主要入口。只保留 `repair`（修错误）与 `transform`（固定菜单） |

### 12.6 一个真缺口：Specification Unit

R&D-Agent(Q) 有五个单元，逐项对照本文：

| RD-Agent(Q) | 本文 | 状态 |
|---|---|---|
| **Specification Unit（任务定义）** | — | ❌ **缺** |
| Synthesis Unit（假设生成） | `propose`（§4） | ✅ |
| Implementation Unit（代码实现） | `generate` + `repair` | ✅ |
| Validation Unit（回测验证） | `evaluate` | ✅ |
| Analysis Unit（分析 + 调度） | §6 轮次策略 | ⚠️ 规则，非 MAB（§12.4） |

**缺 Specification Unit 的后果**：用户说"帮我挖低波动的因子"，现在的循环不会约束方向——
LLM 想挖什么就挖什么，跑完 5 轮可能全是动量类。

**补法很小**（约 30 行）：在 `propose` 之前加一个规格对象：

```python
@dataclass
class MiningSpec:
    theme: str | None = None          # 限定主题，None 表示不限
    universe: str = "csi300"
    max_complexity: int = 4           # 因子代码里最多几个 base.py 算子
    exclude_themes: list[str] = field(default_factory=list)
```

它做三件事：约束 `propose` 的产出空间、挑选 few-shot（§12.3）、
决定 `explore` 的候选来源池。

**这个缺口值得补**，因为它把"自由挖矿"变成"有目标的挖矿"——而后者才是用户真正要的。
