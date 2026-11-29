# 03 · 方案对比与推荐

> 立场调整：**不追求引入 RD-Agent 这个库**，而是借鉴其架构思想适配本项目。
> 本文给出三条路径的代价量化，以及推荐方案的骨架。

## 1. 一个改变判断的发现

`src/factors/zoo/alpha101/alpha_001.py` 的 docstring：

```
Formula (paper appendix):
  rank(ts_argmax(SignedPower((returns<0)?stddev(returns,20):close, 2.), 5)) - 0.5
Source: Kakushadze (2015), "101 Formulaic Alphas"
```

而它的代码是：

```python
from src.factors.base import rank, ts_argmax, signed_power, ts_std, ...
```

**这个 zoo 本身就是「表达式 → Python 模块」的人工编译结果。**

也就是说：
- 项目已经有"公式化因子"的**表达习惯**（Alpha101 / qlib158 两个 zoo 都是）
- 算子集已固定（`base.py` 26 个）
- 缺的只是**把人工翻译自动化**

这让"受限表达式"方案从"发明新机制"变成"自动化已有的手工流程"，风险大幅下降。

## 2. 借鉴什么，不借鉴什么

### 值得借鉴的三个思想

| 思想 | RD-Agent 的做法 | 在本项目的落地 |
|---|---|---|
| **受限输出空间** | 因子必须是 Qlib 表达式，不能是任意代码 | 因子必须是受限 DSL，编译成合规 `.py` |
| **闭环 + 沉淀** | RDLoop 六步，trace 与向量知识库供下轮检索 | 每轮假设/结果写 JSON，下轮拼进 prompt |
| **评估即反馈** | 指标回灌给 LLM 决定下一步 | `run_bench_strict` 的结果作为下一轮输入 |

**第一条是核心**。限制 LLM 的输出空间，是它因子生成成功率高的根本原因——不是因为 Qlib 表达式"更好"，而是因为**空间小到模型几乎不会写错**。

### 不值得借鉴的

| 不借鉴 | 原因 |
|---|---|
| Qlib 数据格式 | 本项目宽表 `dict[str, DataFrame]` 已覆盖同等信息 |
| Docker Runner | 本项目有子进程 + AST 闸门 + 哈希封印，更轻也更严 |
| LiteLLM 依赖 | 本项目有 `ChatLLM`，换供应商只需改配置 |
| 它的事件总线 / `LoopBase` | `swarm/runtime.py` 的 DAG 编排已够用，且支持并行 |
| ALFRED/vintage 那套 | 与因子挖掘无关 |

### 一条明确的边界

RD-Agent 允许 Agent 生成任意 Python 并执行。本项目**不允许**——`tests/factors/test_alpha_purity.py` 的 AST 闸门 + `backtest/runner.py:838-865` 的静态检查是既定防线。

**这条不能妥协**，否则所有安全论证失效。

## 3. 三条路径

### 路径 A：纯自建循环，借鉴 RDLoop 结构

新增 `src/factor_mining/`，实现：

```
while 轮次 < N:
    ① propose   LLM 读历史 trace + 已有因子 → 输出候选假设（JSON）
    ② generate  假设 → 受限表达式（**已改为直接写 .py**，见 §7.0.1）
    ③ compile   DSL → .py 模块（确定性编译器，非 LLM）
    ④ evaluate  写到实验 zoo → run_bench_strict(...)
    ⑤ feedback  指标 + 失败原因 → trace
    ⑥ select    保留 alive/confirmed，丢弃 dead/noise
```

| 复用 | 新写 |
|---|---|
| `ChatLLM` | 循环编排器（~250 行） |
| `Registry(zoo_root=)` 动态加载 | DSL 解析器 + 代码生成（~500 行） |
| `run_bench_strict`（含随机对照/OOS/DSR） | trace 存储（~120 行） |
| `swarm`（可选，做并行） | prompt 与 schema（~200 行） |

**估算：约 1,100 行，8–12 人日。**

### 路径 B：引入 rdagent 库，替换 Runner

需要：Linux + Docker（当前 Windows）；写 Scenario / Experiment / Runner / Workspace 四件套适配；处理上游版本演进。

| 优点 | 缺点 |
|---|---|
| 直接获得成熟编排 | **强制 Linux + Docker** |
| trace/知识库现成 | 需适配 Qlib 表达式 → 本项目 `.py` |
| | 每次上游更新都可能破坏适配层 |
| | 两套 LLM 配置并存 |

**估算：约 800 行适配代码，但是跨平台/跨版本的双重维护成本。**

### 路径 C：不加循环，只强化现有 swarm preset

把 `factor_research_committee` 从单轮 DAG 扩成多层：

```
mine ∥ validate → combine → review → (静态的) refine → re-evaluate
```

| 优点 | 缺点 |
|---|---|
| 零新架构，改 YAML 即可（~100 行） | **DAG 是静态的**：无法"根据评估结果决定是否继续" |
| 复用全部编排能力 | 无早停、无自适应轮次 |
| | 轮次固定，浪费算力 |

**估算：约 100 行，2 人日。但只能做"固定两轮"，不是真正的搜索循环。**

## 4. 量化对比

| 维度 | A 自建 | B 引库 | C 强化 preset |
|---|---|---|---|
| 新增代码 | ~1,100 行 | ~800 行适配 + 上游依赖 | ~100 行 |
| 人日 | 8–12 | 10–15（含环境） | 2 |
| **Windows 可用** | ✅ | ❌ 需 WSL2/Docker | ✅ |
| **真正会循环** | ✅ 自适应轮次 | ✅ | ❌ 静态层 |
| **早停** | ✅ | ✅ | ❌ |
| 产物合规（AST 闸门） | ✅ 编译器保证 | ⚠️ 需额外适配 | ✅ |
| 评估口径统一 | ✅ 直接用 `run_bench_strict` | ⚠️ 需对齐 | ✅ |
| 上游变更风险 | 无 | **高** | 无 |
| 可测试性 | 高（编译器可单测） | 低（依赖容器） | 中 |

## 5. 推荐：路径 A

理由按权重排序：

**1. 产物合规是硬要求，只有编译器能保证**

LLM 直接写 `.py` 会撞 AST 闸门，失败率高且难定位。而 **DSL → 代码编译是确定性的**：表达式合法则代码必然合法，闸门必然通过。这把"生成的代码能不能跑"从概率问题变成确定问题。

**2. 不引入平台约束**

Windows 可用意味着团队任何人 `git clone` 就能跑，不需要 Docker。这与本项目"轻量、可本地运行"的取向一致。

**3. 评估口径唯一**

直接用 `run_bench_strict`（随机对照 + OOS + DSR），产出的因子与现有 zoo 里的**可比**。若走 Qlib 回测，两套指标无法比较。

**4. 复用面最大**

不重复实现编排（用 `swarm`）、不重复实现 IC 计算（用 `factor_analysis_core`）、不重复实现安全（用现有闸门）。新写的只有"循环 + 编译器"。

**5. 借鉴的是思想而非代码，不存在版本耦合**

RD-Agent 的六步结构是公开的方法论，实现它不需要它的代码。

## 6. 推荐方案的骨架

### 6.1 模块划分

```
src/factor_mining/
├── __init__.py
├── dsl/
│   ├── grammar.py       # 词法 + 递归下降解析 → AST
│   ├── operators.py     # 算子白名单（映射到 base.py）
│   └── codegen.py       # AST → 合规 .py 源码（含 __alpha_meta__）
├── loop.py              # 循环编排（八步，见 6.3）
├── refine/              # 因子质量优化（07 篇）
│   ├── pipeline.py      # 精炼管道：rank / 中性化 / 平滑 / 正交
│   ├── remedies.py      # 处方匹配（08 篇）
│   └── remedies.yaml    # 处方表数据
├── prompts/
│   ├── propose.md       # 假设生成（输入：已有因子 + trace）
│   ├── repair.md        # 编译失败时的修正提示
│   └── reflect.md       # 整轮失败后的反思提示
├── trace.py             # 每轮记录（JSON，可被下轮检索）
└── runner.py            # 调用 run_bench_strict，把结果规范化
```

`refine/` 与 `prompts/reflect.md` 是后加的——它们回答"因子弱了怎么办"，
在最初的三路径对比里没有，详见 `07` 与 `08`。

### 6.2 因子怎么写：直接生成 `.py`

不做 DSL。LLM 用现成的 429 个 zoo 因子作 few-shot，直接输出 `.py` 模块。

| 项 | 结论 |
|---|---|
| 语法 | 现有因子模板：`ALPHA_ID` + `__alpha_meta__` + `compute(panel)` |
| 算子 | `src.factors.base` 的 26 个函数（P1 补 8 个到 34 个） |
| 字段 | 价格列 + `fund:*` + `val:*` + `mf:*` |
| 校验 | `test_alpha_purity`（AST 白名单）+ `AlphaMeta`（元数据 schema） |
| 失败处理 | 错误信息回灌，LLM 修一次（上限 2 次） |

P0b 实测（`§7.0.1`）：10 个假设一次通过 9 个，修复后 10 个；平均 1.1 次调用、6.1 秒。

### 6.3 一轮循环的具体动作

> 这里是八步，不是最初设计时的六步。`⑤ transform` / `⑥ combine` / `⑦ reflect` 是
> 后来补的——它们解决"因子弱了怎么办"，详见 `07` 与 `08`。

```python
for round_index in range(max_rounds):
    # ① 假设：读 trace，输出结构化 JSON（不是代码）
    hypotheses = llm.propose(trace=recent_trace, existing=zoo_summary)

    # ② 生成：每个假设 → 一个 .py 因子模块（few-shot 用现成 zoo 因子）
    modules = llm.generate(hypotheses, examples=zoo_few_shot)

    # ③ 校验：AST 白名单 + __alpha_meta__，失败可让 LLM 修一次（repair）
    accepted = [m for m in modules if purity_gate(m)]

    # ④ 评估：粗筛用 run_bench，通过的才走 strict
    write_to(experiment_zoo, accepted)
    coarse = run_bench(zoo_root=experiment_zoo, universe=...)
    results = run_bench_strict(only=coarse.confirmed_alive, ...)

    # ⑤ 精炼：对"方向对但弱"的候选跑确定性变换（零 LLM 成本）
    refined = refine_pipeline(results)          # 07 §3

    # ⑥ 合成：轮末对 alive 因子做组合尝试（≥2 个才做）
    combo = combine_alive(refined)              # 07 §4

    # ⑦ 反思：整轮全灭时产出下一轮约束（LLM，由代码触发）
    if round_all_dead(results):
        constraints = llm.reflect(trace)        # 07 §5

    # ⑧ 记录与早停
    trace.append(round_index, hypotheses, expressions, results, refined, combo)
    if should_stop(trace): break
```

**三个关键点**：

1. **第 ① 步产出的不是代码**，是"假设 + 预期 IC 方向 + 经济逻辑"——先想清楚再写，
   也让 trace 可读。
2. **第 ⑤ 步不需要 LLM**——纯确定性变换，是一次 IC 计算的成本（`07 §2`）。
3. **第 ⑦ 步由代码触发**，不是每轮都反思——只有整轮全灭才做。

### 6.4 与现有 Zoo 的边界

| 项 | 约定 |
|---|---|
| 主 zoo（`src/factors/zoo/`） | **保持只读**，不自动写入 |
| 实验 zoo | `~/.vibe-trading/experiment_zoo/<run_id>/`，由 `Registry(zoo_root=...)` 加载 |
| 晋级 | 人工 review 后 `git mv` 进主 zoo——**这一步刻意不自动化** |

理由：主 zoo 是"已验证因子"的凭证集合，自动写入会让它的语义失效。这与 `02 §8` 里"AI 不能自行扩大权限"的判断一致。

## 7. 分期计划

> ⚠ **本节已按 `09-critical-review.md` 修正**。原计划的 P1/P2 顺序把"写编译器"排在最前，
> 但那不是当前的瓶颈——先看 §7.0。

### 7.0 两个前置问题（均已解决）

`09` 的审视发现两件事，它们决定了排期：

| 问题 | 结论 |
|---|---|
| **A1** 本地仓的 `moneyflow` / `dragon_tiger` / `block_trades` 不在因子 panel 里 | ✅ **已解决**（P0a）：`mf:*` 17 个字段可用，`rank(mf:main_net/amount)` 跑出 IC +0.0302 |
| **A2** DSL 与「LLM 直接写 `.py`」未做对比 | ✅ **已解决**（P0b）：一次通过率 **9/10 = 90%**，**不写 DSL** |

| 期 | 内容 | 状态 |
|---|---|---|
| **P0a** | 本地仓数据接入因子 panel | ✅ 完成 |
| **P0b** | DSL vs 直接写 `.py` 实测 | ✅ 完成，结论见 §7.0.1 |

**P0a 决定"挖什么"，P0b 决定"怎么写"**——两项都已有确定答案，后续按 §7.1 执行。

### 7.0.1 P0b 结果：不写 DSL（2026-11-29 实测）

DSL 编译器没有实现，所以只测了 B 组（`.py` 直写）。事后看这个顺序是对的：
**B 组通过率一旦够高，A 组就没有测的必要**——省掉的不只是实验，还有编译器本身。

**方法**：10 个假设（5 个简单 + 5 个复杂：行业内中性化、条件置 NaN、
对 `val:pb` 回归取残差、三字段合成、资金价格背离符号），用真实 `ChatLLM`
（`deepseek-flash`）生成，逐级校验：

```
syntax → purity(AST) → __alpha_meta__ 可 literal_eval → Registry 加载 → 在合成面板上 compute
```

**结果**：

| 指标 | 值 |
|---|---|
| 一次通过率 | **9 / 10 = 90%** |
| 一次修复后 | **10 / 10 = 100%** |
| 平均 LLM 调用 | **1.1 次/因子** |
| 平均耗时 | **6.1 秒/因子** |

**唯一失败的是一个真实的契约知识缺口**：

```
industry_neutral_mom → AlphaMeta validation failed:
  unknown panel column: sector
  input_value=['close', 'sector']
```

模型把 `sector` 写进了 `columns_required`，但 `sector` 是特殊字段，
要用 `requires_sector: True` 声明。**这属于 prompt 里没写清的规则，不是能力不足**——
把错误信息回灌后，一次就修好了。

**生成的代码质量高于最低要求**：最复杂的那个（残差动量）自行加了
1%/99% 截面缩尾、最少观测数门槛、z-score 截断，并在 `notes` 里解释了理由。

### 7.0.2 结论：取消 P2（DSL 编译器）

| | `.py` 直写 | DSL 编译 |
|---|---|---|
| 一次通过率 | **90%** | 未测（编译器不存在） |
| 新增代码 | **0** | 500–800 行 |
| 教学成本 | 0（429 个现成示例） | 220 行 `factor-dsl` skill |
| 失败可修 | ✅ 错误信息定位到字段 | ✅ 编译错误定位到字符 |

**当一次通过率是 90% 时，"语义保证"买不到什么。** 剩下 10% 的失败，
用错误信息回灌一次即可修复，成本远低于 800 行编译器。

**所以 P1（补 8 个算子）保留**——它是 `.py` 路径也需要的能力；
**P2a/P2b 取消**，改为"把 `requires_sector` 这类契约细节写成一份清单"——
已实现为 `factor-authoring` skill（152 行，见 `05 §4`）。放 skill 而非 prompt，
因为它只在挖矿时才需要，进 system prompt 会给所有请求增加 token。

**局限（诚实标注）**：

| 项 | 说明 |
|---|---|
| 单一模型 | 只测了 `deepseek-flash`；换模型结论可能不同 |
| 合成面板 | `reference_panel` 是确定性随机数据，契约真实但分布不真实 |
| 10 个样本 | 够看趋势，不足以给出精确成功率 |
| 因子复杂度 | 最复杂的也只是单文件、无状态；不含需要多表 join 的因子 |

### 7.1 实施序列

| 期 | 内容 | 验收 | 人日 |
|---|---|---|---|
| **P1** | 补齐 8 个缺失算子（`ref` / `sum` / `abs` / `log` / `sign` / `greater` / `less` / `if_else`） | 单测覆盖 NaN 政策 + 无前视 | 2 |
| **P2** | 单轮闭环（假设 → 生成 → 校验 → 粗筛 → 精评 → trace） | 一轮产出 ≥3 个 alive | 2 |
| **P3** | 多轮 + 早停（**不做并行**） | 5 轮内 ≥8 个 `confirmed_alive` | 2 |
| **P4** | CLI / 页面入口 | `vibe-trading factor-mining run --rounds 5` | 1 |

> 原计划里的 P2a（DSL 解析器 + 代码生成）与 P2b（LLM 生成成功率）已随 DSL 取消而删除。
> 后者的意图——"先验证 LLM 能不能写对再动工"——已经由 P0b 完成（一次通过率 90%）。

### 7.1.1 统一视图：F / R / K 挂在哪

四篇各有自己的分期编号，容易看不出先后关系。这里统一：

| P（主线） | 交付 | 反馈（`06`） | 因子优化（`07`） | 处方知识（`08`） |
|---|---|---|---|---|
| **P1** 补 8 个算子 | `base.py` + 单测 | — | — | — |
| **P2** 单轮闭环 | 假设 → 生成 → 校验 → 评估 → trace | **F1** `decide_action`<br>**F2** `repair`<br>**F3** trace + 摘要 | **R1** 精炼管道（3 变体） | — |
| **P3** 多轮 + 早停 | 5 轮循环 + 自动停止 | **F4** `explore`/`exploit` | **R2** 变体数 → DSR<br>**R4** 轮末合成<br>**R5** 反思 prompt | **K1** 处方表<br>**K2** 执行 + `delta_ic` |
| **P4** CLI / 界面 | 命令行 + `/research-lab` | — | **R3** 因子间正交化 | **K3** 经验库<br>**K4** 论文检索<br>**K5** 有效性报表 |

**三条读法**：

1. **P 是主线，F/R/K 是同一阶段内的并行子任务。** 例如 P2 里 F1/F2/F3/R1 可以分头做，
   但都必须在"单轮能跑通"这个前提下才有意义。
2. **P1 没有任何子任务**——补算子是纯能力补齐，与循环结构无关。
3. **K3/K4/K5 刻意压在最后**：它们依赖足够多的历史 trace（经验库要有样本、
   报表要有命中率统计），早期做没有数据可喂。

### 7.1.2 一处需要说明的次序：R1 先于 K1

`07 §11` 说"实现时优先走 `08` 的处方表"，但上表把 R1 排在 P2、K1 排在 P3。理由是**成本差**：

| | R1 精炼管道 | K1 处方表 |
|---|---|---|
| 内容 | 3 个现成函数串起来 | 12 条处方 + `detect` 匹配 |
| 代码量 | ~50 行 | ~150 行 + 人工整理处方 |
| 验证的问题 | "精炼能不能救回弱因子" | "按症状精确匹配是否更好" |

**先做 R1 验证路线成立，再投入 K1 做精度。** 两者验证的是同一个假设（"弱因子值得救"），
而 `08 §9` 自己说 K1 是分水岭——那个分水岭用 R1 就能测出来。

若 R1 已能把 `alive` 数提升 50%（它的验收标准），K1 可以推迟甚至不做。

### 7.2 P3 显式不做并行

`02` 提到 swarm 能并行多角色，但多循环并行会带来三个未定问题：预算分配、
结果去重、全局早停。**P3 只用单线程循环**，这三个问题留到并行版本再定——
否则实现时会被迫临时决策。

### 7.3 已确定的成本假设

`run_bench_strict` 默认 `n_random_seeds=5`，即**一次评估 6 倍成本**。而每轮有 8 个候选
加 6 个精炼变体，若全部走 strict，单轮约 96 次评估。

所以 P3 必须实现**两级评估**：

```
① run_bench（无随机对照）  → 粗筛全部候选
② run_bench_strict          → 只对粗筛通过的做
```

`bench_runner` 与 `bench_runner_strict` 本就是两个独立函数，这是纯编排问题。详见 `09 A3`。

## 8. 风险与未决

| 风险 | 说明 | 缓解 |
|---|---|---|
| **DSL 表达力不足** | 生成不出 Alpha101 之外的因子 | 先用 Alpha101 全集验证覆盖度；不足则扩算子而非扩语法 |
| **LLM 写不出合法表达式** | 语法错误率高 | 表达式空间小 + 编译错误回灌一次修正；实测成功率应 >80% |
| **因子同质化** | 5 轮后都在变体同一个想法 | trace 里记录已生成的表达式，prompt 明确要求避免；或加"距离惩罚" |
| **算力** | 每轮 `run_bench_strict` 含随机对照，成本高 | 每轮只评估本轮新增因子（`only=[...]`），不重跑全 zoo |
| **成本** | 每轮 2 次 LLM 调用 | 参考 RD-Agent 实测 <$10/轮的规模；可先限 3 轮 |

### 已经定下的（不再是问题）

| 项 | 结论 |
|---|---|
| 因子怎么写 | 直接生成 `.py`，AST 闸门 + `AlphaMeta` 校验（P0b） |
| 失败怎么修 | 错误信息回灌，上限 2 次 |
| 评估怎么省钱 | `run_bench` 粗筛 → `run_bench_strict` 精评 |
| 产物放哪 | 实验 zoo，主 zoo 只读 |
| 并行 | P3 不做 |
| 界面 | `/research-lab` 加 action（`04`） |

### 仍未定的（实现时必须先决策）

| # | 问题 | 为什么现在不定 |
|---|---|---|
| Q1 | 实验 zoo 的因子上限（多少轮后清理） | 取决于 P2 实测的单轮产出与单因子体积 |
| Q2 | 是否允许 LLM 修改已有因子（vs 只新增） | 是"变异"能力，可能提效也可能污染，要先跑通只新增再评估 |
| Q3 | 晋级到主 zoo 的 review 由谁做 | 决定是否需要配套 UI，属产品决策而非技术决策 |

**Q2 值得先说清**：`swarm` 的 DAG 编排与 `factor_mining` 的循环编排是**两层**。
P3 先用单线程循环（简单、可调试），并行版本再用 `swarm` 承载多个独立循环。
