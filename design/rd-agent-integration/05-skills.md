# 05 · factor_mining 需要的 skill

> 前提：`03` 选了「自建循环 + DSL 编译」，`04` 定了界面落点。本文只回答一件事——
> 循环里每一步需要的知识，哪些已有、哪些要新建。

## 1. 一个决定设计规模的前提

**循环是代码编排的，不是 LLM 自由发挥的。**

`03 §6.3` 的六步里，`compile` / `evaluate` / `feedback` 三步**完全由代码执行**，LLM 只参与
`propose`（提假设）和 `specify`（写表达式）两步。

所以 skill 的定位不是"教 LLM 怎么走完整流程"，而是**给这两个步骤提供知识**：

| 步骤 | 谁做 | 需要什么知识 | 靠什么提供 |
|---|---|---|---|
| ① propose | LLM | 什么假设值得验证 | **新 skill** |
| ② specify | LLM | DSL 怎么写 | **新 skill** |
| ③ compile | 代码 | 语法规则 | 代码（解析器） |
| ④ evaluate | 代码 | IC/IR 判据 | 代码（`run_bench_strict`） |
| ⑤ feedback | 代码 | — | — |
| ⑥ select | 代码 | 阈值 | 代码（`StrictThresholds`） |

**因此只需 2 个新 skill**，而不是 6 个（每步一个）。这是本文最重要的结论——避免把流程知识
错配成 prompt 文本。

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
| **DSL 语法与算子语义** | ❌ **完全没有** | **新建 `factor-dsl`** |
| **怎么提出值得验证的假设** | ⚠️ 只在 swarm preset 的 prompt 里，不在 skill 里 | **新建 `factor-mining`** |
| 怎么避免同质化 | ❌ 无 | 并入 `factor-mining` |
| 晋级 review 标准 | ❌ 无 | 并入 `factor-mining`（见 §6） |

## 4. 新 skill 一：`factor-dsl`

**定位**：表达式语言的规格书。LLM 在 `specify` 步骤加载，写表达式前必读。

```yaml
name: factor-dsl
category: analysis
description: 因子表达式 DSL 的语法、算子清单与常见错误；写表达式前必读
```

### 章节结构

```markdown
# Factor DSL

## Purpose
为什么用表达式而不是自由写 Python：输出空间受限 → 生成成功率高；
编译器保证产物一定通过 AST 闸门。

## Grammar
表达式 := term (('+'|'-') term)*
term   := factor (('*'|'/') factor)*
factor := NUMBER | FIELD | CALL | '(' 表达式 ')'
CALL   := name '(' 参数列表 ')'
FIELD  := $close | $open | $high | $low | $volume | $vwap | $amount | $returns

## Operators
（表格：名称 / 签名 / 语义 / NaN 行为 / 对应 base.py 函数）

### 时序
ts_mean(x, n)     滚动均值        → ts_mean
ts_std(x, n)      滚动标准差      → ts_std
ts_sum(x, n)      滚动求和        → ts_sum
ts_max / ts_min   滚动极值        → ts_max / ts_min
ts_rank(x, n)     时序分位        → ts_rank
ts_argmax / ts_argmin              → ts_argmax / ts_argmin
ref(x, n)         滞后 n 期        → ref（n>=1，禁止负值）
delta(x, n)       x - ref(x, n)   → delta

### 相关
ts_corr(x, y, n)  滚动相关        → ts_corr
ts_cov(x, y, n)   滚动协方差      → ts_cov

### 截面
rank(x)           截面排名        → rank
zscore(x)         截面标准化      → zscore
scale(x, a=1)     截面缩放        → scale

### 变换
abs / log / sign                  → 新增包装
signed_power(x, p)                → signed_power
decay_linear(x, n) 线性衰减加权    → decay_linear

### 条件
greater(x, y) / less(x, y)        返回 0/1，NaN 传播（不得当 False）
if_else(cond, a, b)               条件选择

## Complete Examples
5–10 条 Alpha101 公式 + 对应的 DSL 写法 + 编译后的代码片段

## Common Errors
- ref 用了负数（前视）
- 窗口 < 1 或非整数
- 引用了不存在的字段（$pe 之类）
- 除以可能为 0 的量（应包 safe_div 或由编译器自动处理）
- 输出里出现了中文字段名

## Output Contract
propose 阶段必须返回 JSON：
{"hypothesis": "...", "economic_logic": "...", "expression": "...",
 "expected_ic_sign": "positive|negative", "expected_ic_range": [0.02, 0.06],
 "data_requirements": ["$close", "$volume"]}
```

### 为什么这个 skill 必须存在

DSL 是本项目**新定义**的语言，模型训练数据里没有。不提供规格就要求 LLM 写，成功率会很低。
这份文档相当于给模型一份"语法手册 + 示例集"。

**它同时是编译器的对外说明**：`dsl/operators.py` 的白名单与这份文档的算子表必须一致，
建议加一个测试断言两者同步。

## 5. 新 skill 二：`factor-mining`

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

同理没建 `factor-compile`（编译器说明）——编译器是代码，LLM 不需要读它的规则；
它只需要读 DSL 语法（`factor-dsl`）。

## 7. 加载时机（谁在什么时候调 `load_skill`）

```
循环启动
  ├─ 加载 factor-mining（方法论）          ← 常驻本轮，可缓存
  └─ 每轮 propose
       ├─ alpha-zoo（查重，可选）          ← 若需要看现有因子
       └─ factor-dsl（写表达式前）          ← 每轮都可能需要

每轮 specify → factor-dsl（同上，通常已在上下文里）
每轮 select   → 不加载，代码按 StrictThresholds 判定
```

**注意**：`load_skill` 是工具调用，会占 turn。所以循环实现里应该：

- `factor-mining` 在**第一轮之前**加载一次，之后靠对话历史保留
- `factor-dsl` 同理，只在第一轮加载
- 不要每轮都调 —— 那会让 5 轮循环多出 10 次工具调用

## 8. 与现有 system prompt 机制的关系

按 `04`（前端）与 system prompt 的两段式设计：

| 层 | 内容 |
|---|---|
| system prompt 的 `## Skills` 段 | 只多两行摘要（约 100 字节） |
| `load_skill` 按需读 | 全文 |

两行摘要建议：

```
  - factor-dsl: 因子表达式 DSL 的语法、算子清单与常见错误；写表达式前必读
  - factor-mining: 假设驱动的因子挖掘方法论：如何提假设、避免同质化、晋级标准
```

**摘要要包含"什么时候用"**，因为 LLM 只看得到这一行来判断要不要加载。

## 9. 实现清单

| 文件 | 内容 | 行数 |
|---|---|---|
| `src/skills/factor-dsl/SKILL.md` | 语法 + 算子表 + 示例 + 错误 | ~220 |
| `src/skills/factor-mining/SKILL.md` | 方法论 + 反模式 + 晋级 | ~150 |
| 两个 `frontmatter` | `name` / `category` / `description` | — |
| 一致性测试 | `operators.py` 白名单 == `factor-dsl` 算子表 | ~30 |

**合计约 400 行**，全部是文档，无逻辑代码。

## 10. 一个待定项

`factor-dsl` 的示例集用**英文还是中文**？现有 skill 的正文以英文为主
（`factor-research`、`strategy-generate` 都是），但 `description` 与部分说明是中文。

建议：**正文英文 + 关键术语中英对照**，与现有 85 个 skill 保持一致；
表达式与代码块本身与语言无关。
