# 05 · factor_mining 需要的 skill

> ⚠ **本文的 `factor-dsl` 部分已作废**：`03 §7.0.1` 的 P0b 实测显示，LLM 直接写 `.py`
> 的一次通过率是 **90%**（10 个假设，含 5 个复杂因子），修复后 100%。DSL 编译器取消，
> 配套的语法教学 skill 也就没有存在意义。
>
> **仍然有效的是 `factor-mining`**（§5）：它讲的是"怎么提出值得验证的假设"，
> 与因子怎么写无关。阅读时可跳过 §4。

> 前提：`03` 选了「自建循环 + DSL 编译」，`04` 定了界面落点。本文只回答一件事——
> 循环里每一步需要的知识，哪些已有、哪些要新建。

## 1. 一个决定设计规模的前提

**循环是代码编排的，不是 LLM 自由发挥的。**

`03 §6.3` 的八步里，`validate` / `evaluate` / `transform` / `combine` / `feedback` / `select`
**完全由代码执行**，LLM 只参与 `propose`（提假设）和 `generate`（写代码）两步。

所以 skill 的定位不是"教 LLM 怎么走完整流程"，而是**给这两个步骤提供知识**：

| 步骤 | 谁做 | 需要什么知识 | 靠什么提供 |
|---|---|---|---|
| ① propose | LLM | 什么假设值得验证 | **新 skill（本文唯一要建的）** |
| ② generate | LLM | 怎么写一个合规因子 | **few-shot：429 个现成 zoo 因子** |
| ③ validate | 代码 | AST 白名单 + 契约 | 代码（`test_alpha_purity` + `AlphaMeta`） |
| ④ evaluate | 代码 | IC/IR 判据 | 代码（`run_bench_strict`） |
| ⑤ transform | 代码 | 变换动作 | 代码（`ACTIONS` 注册表，`07`） |
| ⑥ combine | 代码 | 合成方法 | 代码（`07 §4`） |
| ⑦ reflect | LLM | 失败归因 | 复用 `factor-mining`，不另建 |
| ⑧ select | 代码 | 阈值 | 代码（`StrictThresholds`） |

**因此只需 1 个新 skill**，而不是 8 个（每步一个）——避免把流程知识错配成 prompt 文本。

> 原设计是 2 个（多一个 `factor-dsl` 教 DSL 语法）。P0b 证明写 `.py` 不需要专门教学，
> 所以少了那一个。

## 2. 现有 skill 的边界（可复用清单）

| skill | 行数 | 已覆盖 | 对 factor_mining 的价值 |
|---|---|---|---|
| **`factor-research`** | 178 | 因子评估工作流 + **IC/IR 判读标准**（完整阈值表）+ 组合方法 | ✅ 判据直接可用，**不重复写** |
| `alpha-zoo` | 45 | 因子库查询 + 决策树 + **查重** | ✅ propose 步骤用来避免重造 |
| `multi-factor` | 57 | 多因子截面合成（`ZooSignalEngine`） | ✅ 合成阶段可用 |
| `strategy-generate` | 216 | 生成 `SignalEngine` 代码 | ⏭ factor_mining 不产出策略，暂不需要 |
| `quant-statistics` | 274 | ADF/协整/自相关等统计检验 | ⏭ 与因子挖掘不直接相关 |
| `research-discipline` | 24 | AI 研究偏差自检 | ✅ 应prompt 里引用，防"只报好看的" |

`factor-research` 的 IC/IR 表（实测值）：

```
IC mean > 0.03  基本预测力      IR > 0.5   稳定有效
IC mean > 0.05  较强预测力      IR > 1.0   极强（罕见）
IC > 0 占比 > 55%  方向稳定
IC mean > 0.10  异常高，查前视偏差
```

**这套阈值与 `bench_runner_strict` 的 `StrictThresholds` 一致**，所以不需要在挖矿 skill 里重述。

## 3. 缺口矩阵

| 知识 | 现状 | 结论 |
|---|---|---|
| 什么因子算好 | ✅ `factor-research` | 复用 |
| 怎么查重 | ✅ `alpha-zoo` | 复用 |
| 怎么合成 | ✅ `multi-factor` | 复用 |
| ~~DSL 语法与算子语义~~ | ~~❌ 完全没有~~ | **不再需要**（P0b：直接写 `.py`） |
| **怎么提出值得验证的假设** | ⚠️ 只在 swarm preset 的 prompt 里，不在 skill 里 | **新建 `factor-mining`** |
| 怎么避免同质化 | ❌ 无 | 并入 `factor-mining` |
| 晋级 review 标准 | ❌ 无 | 并入 `factor-mining`（见 §6） |

## 4. `factor-dsl`：不做

DSL 编译器取消，配套的语法教学 skill 一并取消。

**依据**：`03 §7.0.1` 实测，LLM 直接写 `.py` 的一次通过率 **9/10 = 90%**，
一次修复后 **10/10 = 100%**。既然不需要一门新语言，教它语法的文档就没有存在意义。

**省下**：约 220 行语法文档 + 30 行算子白名单一致性测试。

写代码所需的上下文由现成的 429 个 zoo 因子提供——它们就是最好的 few-shot 示例。

## 5. `factor-mining`（唯一要建的 skill）

**定位**：一轮循环里"想什么"的方法论。LLM 在 `propose` 步骤加载。

```yaml
name: factor-mining
category: analysis
description: 假设驱动的因子挖掘方法论：如何提出值得验证的假设、如何避免同质化
```

### 章节结构

```markdown
# Factor Mining

## Purpose
这不是"随机组合算子找高 IC"。每个候选因子必须先有一个能用一句话说清的经济逻辑，
统计结果只是验证它，不是发现它。

## What Makes a Good Hypothesis
- 有行为金融或风险补偿的解释（为什么这个信号该有 alpha）
- 能说清"谁在错误定价、为什么这个错误会持续"
- 可以证伪（预期 IC 方向明确，若相反则应被否掉）
- 不依赖未来信息（数据在 as-of 时刻可获得）

反例：`ts_corr($close, $volume, 20)` —— 有统计意义但没有经济解释，
属于数据挖掘，即使 IC 达标也不应保留。

## Evidence Sources
按可信度排序：
1. 学术文献中的经典异象（动量/反转/低波动/应计）
2. 财报结构变化（毛利率趋势、应计异常）
3. 市场微观结构（大宗折价、龙虎榜席位）
4. 资金流分层（大单/小单背离）
5. 跨市场传导（南向资金、ETF 申赎）

## Avoiding Duplication
加载 alpha-zoo 查现有因子；读本轮 trace 里已生成的表达式，
新假设必须与它们在**逻辑上**不同，而不是只换个窗口参数。

## Round Objective
每轮产出 5–10 个候选。宁可少而清晰，不要多而雷同。
若某轮全部被否，记录否定原因——下一轮不要重复同类思路。

## Promotion Criteria
仅当以下全部满足才标记"建议晋级"：
- confirmed_alive（含随机对照 alpha_t > 2.0）
- 经济逻辑能落到具体机制，不是"统计上有效"
- 与现有主库因子相关性 < 0.7（避免同质）
- 在不同 universe 上不塌（至少两个市场或两个时间段复现）

## Anti-patterns
- 用 20 个窗口扫描同一个逻辑，挑最好的一个报（选择性偏差）
- 只报 IC 高的，不报失败的（`research-discipline` 已列此项）
- 表达式复杂度上升但没有对应的逻辑上升
```

### 为什么不能只靠 swarm preset

`factor_research_committee.yaml` 的 `factor_miner` prompt 已经写了类似的挖掘方法论，
但那是**多智能体讨论的场景**（委员会评审）。factor_mining 是**单线循环**，
需要的是"每轮独立产出一批候选"的紧凑规范，不是"开一场会"。

两者可以并存：`factor-mining` 用于循环，preset 用于人工发起的一次性深度讨论。

## 6. 为什么不建第三个 skill

### 6.0 处方表不是 skill

`08` 提出的「症状 → 处方」表**不能做成 skill**——它需要被代码按数值条件匹配，
而不是让 LLM 语义理解。

| | skill | 处方表 |
|---|---|---|
| 形态 | markdown | YAML |
| 消费方 | LLM 读 | **代码查** |
| 匹配方式 | 语义 | 数值条件 |
| 可统计 | 否 | 是（每条命中率） |

但可以配一个**解释性的** skill（`factor-remedies`，约 80 行，只给人看，
也给 LLM 在"表里没有"时参考扩展方法）。它不参与自动匹配。

### 6.1 不建 `factor-promotion`

考虑过 `factor-promotion`（晋级 review 标准）单独成篇，最终并入 `factor-mining` 的
`Promotion Criteria` 一节。理由：

| 理由 | 说明 |
|---|---|
| 它只被一个步骤用（select 之后） | 单独成篇会让 `load_skill` 多一跳 |
| 与"什么算好假设"高度相关 | 一个 skill 里形成闭环更好 |
| 总篇幅可控 | 并入后约 150 行，仍属"可一次读完"的范围 |

同理没建 `factor-compile`（校验规则说明）——AST 闸门与 `AlphaMeta` 是代码，
LLM 不需要读它们的实现，只需要在写错时被拒绝、拿到错误信息。

## 7. 加载时机（谁在什么时候调 `load_skill`）

```
循环启动
  ├─ 加载 factor-mining（方法论）          ← 常驻本轮，可缓存
  └─ 每轮 propose
       └─ alpha-zoo（查重，可选）          ← 若需要看现有因子

每轮 generate → 不加载 skill，靠现成的 429 个 zoo 因子做 few-shot
每轮 repair   → 不加载 skill，错误信息直接回灌
每轮 select   → 不加载，代码按 StrictThresholds 判定
```

**注意**：`load_skill` 是工具调用，会占 turn。所以循环实现里应该：

- `factor-mining` 在**第一轮之前**加载一次，之后靠对话历史保留
- **不要每轮都调** —— 那会让 5 轮循环多出 5 次工具调用
- 写代码不需要 skill：`src/factors/zoo/` 里的 429 个文件就是最好的模板示例

> 原设计里还有一步 `每轮 specify → factor-dsl`。DSL 取消后这一步消失，
> 写代码所需的上下文由 few-shot 示例提供（P0b 实测证明了这样够用）。

## 8. 与现有 system prompt 机制的关系

按 `04`（前端）与 system prompt 的两段式设计：

| 层 | 内容 |
|---|---|
| system prompt 的 `## Skills` 段 | 只多一行摘要（约 60 字节） |
| `load_skill` 按需读 | 全文 |

摘要建议：

```
  - factor-mining: 假设驱动的因子挖掘方法论：如何提假设、避免同质化、晋级标准
```

> 原设计是两行（多一行 `factor-dsl`）。DSL 取消后只剩一行——这也是省下的成本之一。

**摘要要包含"什么时候用"**，因为 LLM 只看得到这一行来判断要不要加载。

## 9. 实现清单

| 文件 | 内容 | 行数 |
|---|---|---|
| `src/skills/factor-mining/SKILL.md` | 方法论 + 反模式 + 晋级 | ~150 |
| `frontmatter` | `name` / `category` / `description` | — |

**约 150 行，全部是文档，无逻辑代码。**

原来还计划了 `factor-dsl`（~220 行语法教学）+ 一条算子白名单一致性测试（~30 行），
两者随 DSL 一起取消。省下的主要是"教模型怎么写"的成本——P0b 说明它不需要被教。

## 10. 语言：正文英文

`factor-mining` 的正文用**英文**，与现有 85 个 skill 保持一致
（`factor-research`、`strategy-generate`、`backtest-diagnose` 的正文都是英文）。

`description` 可以中英混排——它只进 system prompt 的一行摘要，读者是 LLM 与中文用户。
