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
    ② specify   假设 → 受限 DSL 表达式（LLM 输出，模板约束）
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

### 6.2 DSL 的设计取舍

**语法贴近 Alpha101**（团队与模型都熟悉）：

```
rank(ts_argmax(signed_power(close, 2), 5)) - 0.5
delta(close, 5) / ts_std(returns, 20)
ts_corr(close, volume, 10)
```

**算子白名单**（首批，覆盖 Alpha101 常用集）：

| 类别 | 算子 |
|---|---|
| 时序 | `ts_mean` `ts_std` `ts_sum`⭕ `ts_max` `ts_min` `ts_rank` `ts_argmax` `ts_argmin` |
| 位移 | `delta` `ref`⭕（纯 shift，**当前缺失**） |
| 相关 | `ts_corr` `ts_cov` |
| 截面 | `rank` `zscore` `scale` |
| 变换 | `abs`⭕ `log`⭕ `sign`⭕ `signed_power` |
| 比较 | `greater`⭕ `less`⭕ `if_else`⭕ |
| 平滑 | `decay_linear` `ts_slope` `ts_resi` |

⭕ = 需新增（`01 §7.2` 已列为 P0/P1，约 150 行）

**明确不支持**：循环、递归、自定义函数、字符串、I/O。

### 6.3 一轮循环的具体动作

> 这里是八步，不是最初设计时的六步。`⑤ transform` / `⑥ combine` / `⑦ reflect` 是
> 后来补的——它们解决"因子弱了怎么办"，详见 `07` 与 `08`。

```python
for round_index in range(max_rounds):
    # ① 假设：读 trace，输出结构化 JSON（不是代码）
    hypotheses = llm.propose(trace=recent_trace, existing=zoo_summary)

    # ② 表达式：每个假设 → 一条 DSL 字符串（受 schema 约束）
    expressions = llm.specify(hypotheses)

    # ③ 编译：确定性，失败可让 LLM 修一次（repair）
    modules = [codegen.compile(expr) for expr in expressions]

    # ④ 评估：写到实验 zoo，走严格评估
    write_to(experiment_zoo, modules)
    results = run_bench_strict(zoo_root=experiment_zoo, universe=...)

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

### 7.0 两个必须先解决的问题

`09` 的审视发现两件事，改变了排期：

| 问题 | 后果 |
|---|---|
| **A1** 本地仓的 `moneyflow` / `dragon_tiger` / `block_trades` **不在因子 panel 里** | DSL 只能表达价格 + 基本面，而现有 429 个因子已覆盖这片空间。挖出来的大概率是变体 |
| **A2** DSL 与「LLM 直接写 `.py`」**未做对比** | 项目已有 429 个手工 `.py` 因子，模板统一、AST 闸门兜底。800 行编译器的必要性未验证 |

所以先做两件事，再决定后续：

| 期 | 内容 | 验收 | 人日 |
|---|---|---|---|
| **P0a** | **把本地仓数据接入因子 panel**（`mf:*` / `dt:*` / `bt:*` 三类字段） | 能写出一个只用 `mf:main_net` 的因子并跑出 IC | 2–3 |
| **P0b** | **DSL vs 直接写 `.py` 的 A/B 实验**（5 个假设 × 两条路） | 得到一次通过率/修复后通过率/单因子成本的对比数据 | 0.5 |

**P0a 决定"挖什么"，P0b 决定"怎么写"**。两者都不做就开工，风险是：写得很好，但挖不出新东西。

### 7.1 主流路径（取决于 P0b 结论）

| 期 | 内容 | 验收 | 人日 |
|---|---|---|---|
| **P1** | 补齐 8 个缺失算子（`ref`/`sum`/`abs`/`log`/`sign`/`greater`/`less`/`if_else`） | 单测覆盖 NaN 政策 + 无前视 | 2 |
| **P2a** | *（若走 DSL）* 解析器 + 代码生成 | 429 个现有因子的公式改写后**全部**编译通过 | 3–4 |
| **P2b** | **LLM 生成成功率** | LLM 写 50 条，**一次通过率 ≥ 70%** | 0.5 |
| **P3** | 单轮闭环（假设 → 生成 → 粗筛 → 精评 → trace） | 一轮产出 ≥3 个 alive | 2 |
| **P4** | 多轮 + 早停（**不做并行**） | 5 轮内 ≥8 个 `confirmed_alive` | 2 |
| **P5** | CLI / 页面入口 | `vibe-trading factor-mining run --rounds 5` | 1 |

### 7.2 两个验收标准的修正

**P2 拆成两步——原标准验错了对象**

原文的 P2 验收是"100 条 Alpha101 公式能编译"，那验证的是**编译器正确性**（人写的表达式能否编译）。
但决定方案成败的是**LLM 的生成成功率**。

| | 验证对象 | 不过意味着 |
|---|---|---|
| P2a | 编译器 | 编译器有 bug |
| **P2b** | **LLM 生成能力** | **方案不经济** |

若 P2b 一次通过率只有 30%，即使 repair 两次也只剩 65% 有效产出。

**走 `.py` 路线时**，P2a 取消，P2b 改为"LLM 写 50 个 `.py` 的闸门通过率"。

### 7.3 P4 显式不做并行

`02` 提到 swarm 能并行多角色，但多循环并行会带来三个未定义的问题：预算分配、
结果去重、全局早停。这些问题推迟到 P6，**P4 只用单线程循环**——
否则实现时会被迫临时决策。

### 7.4 已修正的成本假设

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

### 未决问题

| # | 问题 | 影响 |
|---|---|---|
| Q1 | 实验 zoo 的因子上限（多少轮后清理） | 影响存储与评估耗时 |
| Q2 | 是否允许 LLM 修改已有因子（vs 只新增） | 涉及"变异"能力，可能是提升点也可能是污染源 |
| Q3 | 晋级到主 zoo 的 review 由谁做 | 决定是否需要配套 UI |
| Q4 | 是否需要多智能体（miner/validator 并行） | 可用 `swarm` preset 承载，但会与 P4 的循环双重编排 |

**Q4 值得先说清**：`swarm` 的 DAG 编排与 `factor_mining` 的循环编排是**两层**。建议 P4 先用单线程循环（简单、可调试），P5 之后再用 `swarm` 并行跑多个独立循环（每个循环一个 round 序列）。
