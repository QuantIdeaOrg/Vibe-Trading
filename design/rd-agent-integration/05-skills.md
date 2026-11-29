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
| ① propose | LLM | 什么假设值得验证 | **新 skill：`factor-mining`** |
| ② generate | LLM | 怎么写一个合规因子 | **新 skill：`factor-authoring`** + few-shot（478 个现成因子） |
| ③ validate | 代码 | AST 白名单 + 契约 | 代码（`test_alpha_purity` + `AlphaMeta`） |
| ④ evaluate | 代码 | IC/IR 判据 | 代码（`run_bench_strict`） |
| ⑤ transform | 代码 | 变换动作 | 代码（`ACTIONS` 注册表，`07`） |
| ⑥ combine | 代码 | 合成方法 | 代码（`07 §4`） |
| ⑦ reflect | LLM | 失败归因 | 复用 `factor-mining`，不另建 |
| ⑧ select | 代码 | 阈值 | 代码（`StrictThresholds`） |

**因此只需 2 个新 skill**——`factor-mining` 与 `factor-authoring`，而不是 8 个（每步一个），
避免把流程知识错配成 prompt 文本。

> 原设计也是 2 个，但其中一个换了：那时是 `factor-dsl`（教 DSL 语法），
> 现在是 `factor-authoring`（列校验真正会拒绝的错误）。
>
> **P0b 的教训是"结构可以靠 few-shot 学会，显式契约不行"**——10 个假设里 9 个一次通过，
> 唯一失败的是 `sector` 该用 `requires_sector` 而不是 `columns_required`。
> 所以 skill 的内容从"语法大全"缩到"契约清单"，行数从 220 降到 152。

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

## 4. `factor-dsl` → `factor-authoring`（已完成，121 行）

DSL 编译器取消，但**不是什么都不建**——换成了一份契约清单。

**依据**：`03 §7.0.1` 实测，LLM 直接写 `.py` 的一次通过率 **9/10 = 90%**，
修复后 100%。所以"教一门新语言"没有必要——现成的 478 个 zoo 因子就是最好的 few-shot。

但那次唯一失败暴露了一个具体缺口：

```
industry_neutral_mom → AlphaMeta validation failed:
  unknown panel column: sector
```

`sector` 要用 `requires_sector: True` 声明，不能放进 `columns_required`。
这类**显式契约 few-shot 学不到**——只有少数因子需要 sector，示例里覆盖太少，
而"我用了它所以声明它"的直觉又很强。

所以建的是**校验规则的清单**，不是语法教学：

| | `factor-dsl`（原计划） | `factor-authoring`（已建） |
|---|---|---|
| 内容 | 语法 EBNF + 算子语义 + 示例集 | 11 个 meta 字段表 + 导入白名单 + 检查清单 |
| 行数 | ~220 | **152** |
| 定位 | 教一门新语言 | 列出校验真正会拒绝的错误 |
| 依据 | 推测（DSL 难写） | **实测（10 个假设里的那 1 个失败）** |

实现：`agent/src/skills/factor-authoring/SKILL.md`（category `research`，已可被 `load_skill` 加载）。

省下的：约 70 行语法文档 + 30 行算子白名单一致性测试——因为不再有"两套算子定义"
需要同步，`factor-authoring` 里的算子列表只是 `base.py` 的快照，不参与校验。

## 5. `factor-mining`（方法论 skill）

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

每轮 generate → 已在上下文（factor-authoring 首轮加载过）
每轮 repair   → 不加载 skill，错误信息直接回灌
每轮 select   → 不加载，代码按 StrictThresholds 判定
```

**注意**：`load_skill` 是工具调用，会占 turn。所以循环实现里应该：

- `factor-mining` + `factor-authoring` 在**第一轮之前**各加载一次，之后靠对话历史保留
- **不要每轮都调** —— 5 轮循环会多出 10 次工具调用
- `factor-authoring` 只在首轮加载即可，它是静态契约，不会随轮次变化

> 两个 skill 都常驻之后，每轮的 LLM 调用只剩 `propose` 一次。这也是 P0b 的隐含结论：
> **写代码不再需要每轮现学**——一次讲清契约，后续靠示例与错误反馈。

## 8. 与现有 system prompt 机制的关系

按 `04`（前端）与 system prompt 的两段式设计：

| 层 | 内容 |
|---|---|
| system prompt 的 `## Skills` 段 | 多两行摘要（约 130 字节） |
| `load_skill` 按需读 | 全文 |

摘要建议：

```
  - factor-authoring: 因子模块的编写契约：11 个 meta 字段、导入白名单、校验会拒绝的错误
  - factor-mining: 假设驱动的因子挖掘方法论：如何提假设、避免同质化、晋级标准
```

> 原设计也是两行，但第二行是 `factor-dsl`（教 DSL 语法）。改成 `factor-authoring` 后
> 字节数几乎不变——从"一门语言的语法"变成"一份契约的清单"，摘要还能写得更具体。

**摘要要包含"什么时候用"**，因为 LLM 只看得到这一行来判断要不要加载。

## 9. 实现清单

| 文件 | 内容 | 行数 | 状态 |
|---|---|---|---|
| `src/skills/factor-authoring/SKILL.md` | meta 契约 + 导入白名单 + 检查清单 | **152** | ✅ 已建 |
| `src/skills/factor-mining/SKILL.md` | 方法论 + 反模式 + 晋级 | ~150 | 待建 |
| `frontmatter` | `name` / `category` / `description` / `description_zh` | — | — |

**约 300 行，全部是文档，无逻辑代码。**

原计划的 `factor-dsl` 是 ~220 行语法教学 + 一条算子白名单一致性测试（~30 行）。
现在 `factor-authoring` 152 行，且**不需要一致性测试**——它列的是 `base.py` 的快照，
不参与校验，所以不存在"两套算子定义漂移"的问题。

## 10. 语言：正文英文

两个 skill 的正文都用**英文**，与现有多数 skill 保持一致
（`factor-research`、`strategy-generate`、`backtest-diagnose` 的正文都是英文）。
`factor-authoring` 已按此写完。

`description` 进 system prompt（给 LLM 读，保持英文）；`description_zh` 只给前端能力面板用。
两者各服务一方，不要合并——理由见 `agent/src/agent/skills.py` 的 `get_descriptions` docstring。
