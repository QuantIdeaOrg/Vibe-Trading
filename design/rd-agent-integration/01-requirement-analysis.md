# 01 · 需求分析

> 调研依据：本项目代码实测（`code-explorer` 全仓扫描）+ RD-Agent 官方仓库 README。
> 所有"本项目有什么"的结论都带文件行号；所有"RD-Agent 怎么工作"的结论来自其 README，
> 未核实处已标注。

## 1. 要解决的问题

当前项目的因子来源是**人工编写**：

```
src/factors/zoo/<zoo_id>/<alpha>.py
  ├── ALPHA_ID
  ├── __alpha_meta__      # 元数据字面量
  └── compute(panel)      # 宽表 DataFrame -> 宽表 DataFrame
```

因子库规模靠人写，无法规模化探索。RD-Agent 解决的正是这个问题：**让 LLM 提出假设、
写成可执行形式、跑真实评估、把结果反馈回去，形成循环**。

目标不是"引入 RD-Agent 这个项目"，而是**获得"自动提出并验证因子"的能力**。RD-Agent
是当前最成熟的开源参考实现，但不排除更轻量的自建方案（见 §6）。

## 2. RD-Agent 的工作机制

来源：`microsoft/RD-Agent` README（15.5k stars, MIT）。

### 2.1 核心循环（RDLoop）

```
propose    LLM 基于已有因子库 + 历史反馈 + 研报，提出新假设
   ↓
exp_gen    把假设实例化为一次 Experiment（写 workspace 文件）
   ↓
code       生成/多轮修正代码，落到 workspace
   ↓
run        Runner 在 Docker 或本地执行，取回指标
   ↓
feedback   解析指标与报错，形成 Feedback
   ↓
record     写入 trace + 向量知识库，供下一轮检索
   └────────────► 回到 propose，支持并行多实验与早停
```

### 2.2 场景的四件套（可替换）

| 组件 | 职责 | 更换代价 |
|---|---|---|
| `Scenario` | 全局配置 + 数据接口 | 中 |
| `Experiment/Task` | 实验定义 + 结果 schema | 中 |
| `Workspace` | 代码模板（因子/模型落成什么文件） | **大**（决定因子表示） |
| `Runner/Environment` | 执行与回测 | 中 |

官方判断：**替换 Qlib 在架构上可行，但属"新增 scenario + 自写 Runner"级开发**，
不是改配置项。

### 2.3 因子在 RD-Agent 里是什么

**Qlib 表达式字符串**，不是任意 Python：

```
$close / Ref($close, 1) - 1
Mean($volume, 20)
Corr($close, Log($volume), 10)
```

设计意图：表达式空间受限，天然可序列化、可去重、可校验。代价是无法表达需要复杂
控制流的因子——那类需求被推到"模型"环节。

> 模型与流水线（预处理、标签、回测配置）才是 Python 代码。**因子不等于代码**。

### 2.4 硬性前提

| 项 | 要求 |
|---|---|
| 操作系统 | **仅 Linux** |
| 多数场景 | 需要 Docker（免 sudo 可运行） |
| Python | 3.10 / 3.11 |
| 数据 | Qlib 本地数据目录（`~/.qlib/qlib_data/cn_data`） |
| LLM | LiteLLM 兼容（OpenAI / DeepSeek / 任意兼容供应商），**这层开箱可换** |

## 3. 本项目现状（实测）

### 3.1 已有：完整的因子工具链

| 能力 | 位置 | 说明 |
|---|---|---|
| 因子契约 | `350:357:agent/src/factors/registry.py` | `compute(panel: dict[str, DataFrame]) -> DataFrame` |
| 因子注册 | `223:240:agent/src/factors/registry.py` | **文件系统 AST 扫描** `zoo/<zoo_id>/<alpha>.py`，不 import 即读 `__alpha_meta__` |
| 外部因子目录 | `208:219:agent/src/factors/registry.py` | `Registry(zoo_root=Path)` 支持指向任意目录 |
| 输出校验 | `411:432:agent/src/factors/registry.py` | 形状必须与 `close` 一致、禁 ±inf、NaN ≤95% |
| 算子库 | `79:517:agent/src/factors/base.py` | `rank / zscore / ts_mean / ts_std / ts_corr / delta / decay_linear / ...` 约 25 个 |
| 算子约束 | `8:29:agent/src/factors/base.py` | NaN 传播、禁止负向 shift（防前视） |
| IC 计算 | `8:47:agent/src/factors/factor_analysis_core.py` | 日频 Spearman rank IC，每日有效标的 <5 丢弃 |
| 批量评估 | `144:158:agent/src/factors/bench_runner.py` | `run_bench()` → 全 zoo 跑 IC，分红黑榜 |
| 严格评估 | `326:398:agent/src/factors/bench_runner_strict.py` | 强制随机对照 + OOS + `alpha_t` + DSR 多重检验 |
| 回测 | `193:256:agent/src/tools/backtest_tool.py` | `run_backtest(run_dir)`，**子进程**跑真实引擎 |
| LLM 入口 | `345:495:agent/src/providers/chat.py` | `ChatLLM.chat()` / `stream_chat()` |
| 假设登记 | `82:142:agent/src/hypotheses/registry.py` | `Hypothesis` dataclass + 状态机 + `link_backtest()` |
| 稳健性检验 | `66:211:agent/src/research_lab/studies.py` | `walk_forward`（训练/封章 OOS）、`cost_sensitivity` |

### 3.2 已有的安全约束（这是资产，不是障碍）

生成的因子代码受三重阳门：

1. **AST 纯度闸门**（`tests/factors/test_alpha_purity.py`）——只允许
   `pandas/numpy/scipy/typing/math` + `src.factors.base`；禁止
   `os/sys/subprocess/socket/requests/open/eval/exec/__import__`
2. **模块顶层只允许** import / 函数定义 / `ALPHA_ID` / `__alpha_meta__` / docstring
3. **前视哨兵测试**（约 300 行）

`__alpha_meta__` 还必须能 `ast.literal_eval` 解析——所以元数据不能含变量或函数调用。

### 3.3 明确没有的

| 缺什么 | 证据 |
|---|---|
| **Qlib 依赖** | 全仓 `import qlib` 命中 0 次；`zoo/qlib158/LICENSE.md` 写明是 clean-room 重写 |
| **因子表达式 DSL / 编译器** | `formula_latex` 纯文档字段，从不解析 |
| **代码内的挖掘循环** | `strategy_discovery/` 只提供原语，迭代靠 agent turn loop；无 `while` 搜索循环 |
| **进程内 code interpreter** | 无 `eval/exec` 路径；代码执行一律"写文件 + 子进程" |
| `weights -> backtest` 直接 API | 需先合成 `signal_engine.py`（可用 `ZooSignalEngine` 按权重合成） |

## 4. 核心矛盾：因子表达形式不兼容

> ⚠ **这个矛盾后来被证明不需要解决**：`§7.1` 的实测显示，LLM 直接生成本项目格式
> 的一次通过率是 90%，所以不必先接住 RD-Agent 的 Qlib 表达式再翻译——直接让它写
> `.py` 即可。本节保留是为了说明"为什么最初认为必须建桥"。

```
RD-Agent  产出： "Ref($close, 1) / $close - 1"       字符串，需 Qlib 表达式引擎
本项目    要求： def compute(panel): ...              Python 模块，受 AST 闸门约束
```

这不是格式差异，而是**两个不同的执行模型**：

| | Qlib 表达式 | 本项目因子模块 |
|---|---|---|
| 载体 | 字符串 | `.py` 文件 |
| 执行 | Qlib 解析器 + 内置算子 | Python 解释器 + `factors/base.py` |
| 可表达范围 | 受限（无控制流） | 任意 Python（但有 AST 白名单） |
| 校验方式 | 语法 + 算子白名单 | AST 纯度闸门 + 运行时契约校验 |
| LLM 生成难度 | **低**（表达式空间小，模型训练充分） | 高（要生成合法且通过闸门的模块） |

**关键洞察**：RD-Agent 之所以用表达式，是因为它让 LLM 的输出空间可控。如果改成
"让 LLM 直接写 `.py`"，就丢掉了这个核心优势——生成失败率和安全风险都会上升。

## 5. 三个次生矛盾

### 5.1 数据接口不一致

RD-Agent 依赖 Qlib 的 `DataHandler`（二进制格式 + 表达式引擎）。本项目是
`dict[str, pd.DataFrame]` 宽表。需要适配层，且要以本项目自采仓为数据源（`daily_kline` 等）。

好消息：本项目宽表已含 `close/open/high/low/volume/vwap/amount` + `fund:*` + `val:*` + `sector`
（`62:87:agent/src/factors/registry.py`），与 Qlib 常用字段基本对齐。

### 5.2 评估口径不一致

RD-Agent 的反馈信号来自 Qlib 回测（IC、年化、回撤）。本项目有两套更强的评估：

- `run_bench`：IC + 分档（`alive` 需 IC>0.02 且正比例≥0.55 且 |t|>2）
- `run_bench_strict`：额外要求随机对照 `alpha_t > 2.0` + OOS + DSR

**若两套评估并存，因子强弱不可比**。因此评估必须统一到本项目这一侧——RD-Agent 的
Runner 应被替换掉，而不是并联。

### 5.3 运行环境不一致

RD-Agent 仅支持 Linux + Docker；当前开发环境是 Windows。

三条应对：
- WSL2 内跑 RD-Agent（保留 Docker）
- 只 `pip install rdagent` 复用其纯 Python 组件（prompt / hypothesis schema / 知识库），
  不用它的 Docker Runner——**需先验证这些组件能否在 Windows 下 import**
- 完全自建循环，只借它的 prompt 设计

## 6. 四条集成路径（初判）

> 编号仅用于本节内部对照。四条候选在 `§7` 已收敛为**候选 3**，与 `03 §5` 的
> 路径 A 是同一个方案（去掉 DSL 编译部分）。

| 候选 | 做法 | 复用 RD-Agent | 关键风险 | **P0b 后的结论** |
|---|---|---|---|---|
| **1** | 独立部署 RD-Agent + Qlib，与本项目并行 | 全部 | 两套数据/回测，**结果不可比**；需 Linux+Docker | ❌ 排除 |
| **2** | 新增 scenario，替换 Runner 为本项目回测 | 循环 + 表达式生成 | 仍需执行 Qlib 表达式 | ❌ 排除 |
| **3** | **本项目内自建轻量 RDLoop，直接生成 `.py` 因子** | 只借 prompt 思路与循环结构 | ~~放弃表达式约束，生成成功率下降~~ | ✅ **选中** |
| **4** | **表达式编译器**：Qlib 表达式 → 本项目因子模块 | 循环 + 表达式生成 | 算子覆盖不全时会退化 | ❌ 排除 |

## 7. 结论：候选 3（候选 4 的前提已被实测推翻）

四条路径里两条因**架构**出局、两条因**实测**出局：

| 候选 | 出局原因 | 依据 |
|---|---|---|
| 1 | 两套回测体系，因子强弱不可比；且强依赖 Linux + Docker | 架构 |
| 2 | 仍需执行 Qlib 表达式，而那正是候选 4 要解决的问题 | 架构 |
| 4 | **它存在的理由已经不成立**——见下 | `03 §7.0.1` 实测 |
| **3** | **选中** | — |

### 7.1 候选 4 为什么被推翻

候选 4 的全部价值建立在一个前提上：

> LLM 直接写 `.py` 的成功率低，所以需要一个受限的表达式空间来约束它。

而对这个前提的实测（`03 §7.0.1`，10 个假设，含 5 个复杂因子）：

| 指标 | 结果 |
|---|---|
| 一次通过率 | **9 / 10 = 90%** |
| 一次修复后 | **10 / 10 = 100%** |
| 平均调用 | 1.1 次 / 因子 |

**前提不成立，所以编译器没有存在意义。** 500–800 行的翻译层、220 行的语法教学 skill、
以及"算子覆盖率只有 60% 需要补到 95%"这一整条工作线，全部取消。

### 7.2 候选 3 的风险标注也一并失效

原表格给候选 3 标的唯一风险是「**放弃表达式约束，生成成功率下降**」。

这条风险**实测中被推翻**——90% 的一次通过率说明：只要给出模板、算子清单和
字段清单，`.py` 这个"自由格式"并不比受限表达式难写。

唯一一次失败源于契约细节（`sector` 要用 `requires_sector` 而非 `columns_required`），
属于**文档缺失**而非能力不足。

### 7.3 三项前置验证的结果

原计划在写代码前验证三件事。现在都有答案：

| # | 验证什么 | 结果 |
|---|---|---|
| V1 | 算子集与 `base.py` 的覆盖率 | **60%**（12/20 完全对应），补 8 个可达 95%+——清单见 §7.4 |
| V2 | RD-Agent 组件能否在 Windows 下调用 | **不再需要**：候选 3 不引入其库，无跨进程问题 |
| V3 | AST 闸门能否接受生成的模块 | **已通过**：P0b 的 10 个模块 9 个一次过闸门，1 个修复后也过 |

### 7.4 算子缺口清单（P1 的输入）

`base.py` 的公开算子共 **26 个**（实测，`^def ` 扫描）：

```
rank  zscore  zscore_by_group  scale
ts_rank  ts_corr  ts_cov  ts_mean  ts_std  ts_slope  ts_resi
ts_max  ts_min  ts_argmax  ts_argmin
delta  decay_linear  signed_power  observed_over  safe_div
vwap  geometric_wma  downside_beta  factor_residuals
```

对照 Qlib 因子常用算子（Alpha158 / Alpha360 的语法集）：

| Qlib 算子 | 本项目对应 | 状态 |
|---|---|---|
| `Mean` | `ts_mean` | ✅ |
| `Std` | `ts_std` | ✅ |
| `Corr` | `ts_corr` | ✅ |
| `Cov` | `ts_cov` | ✅ |
| `Rank`（截面） | `rank` | ✅ |
| `Delta` | `delta` | ✅ |
| `Max` / `Min` | `ts_max` / `ts_min` | ✅ |
| `IdxMax` / `IdxMin` | `ts_argmax` / `ts_argmin` | ✅ |
| `Resi` / `Slope` | `ts_resi` / `ts_slope` | ✅ |
| `**Ref`（纯 shift） | 无（`delta` 是差分） | ❌ **最常用却缺失** |
| `Sum` | 无 | ❌ |
| `Abs` / `Log` / `Sign` | 无 | ❌（各 1 行 pandas 即可） |
| `Greater` / `Less` / `If` | 无 | ❌ |
| `Quantile` | 无 | ❌ |
| `Skew` / `Kurt` | 无 | ❌ |
| `Var` | 无（`ts_std**2` 可合成） | ⚠️ |
| `Power` | `signed_power` | ⚠️ 语义略窄 |
| `EMA` | `decay_linear` 近似 | ⚠️ |
| `WMA` | `geometric_wma` | ⚠️ 语义略窄 |
| `Rsquare` | 无 | ⚠️ |

**结论：完全对应 12 / 20，覆盖率约 60%。**

需要补 **8–10 个算子**（约 150 行 + 测试）：

| 优先级 | 算子 | 说明 |
|---|---|---|
| P0 | `Ref(x, n)` | Qlib 语法的基石，`Mean($close,5)/Ref($close,5)` 这类写法遍地都是。注意必须禁 `n < 0`（防前视，与 `base.py:28-29` 的既有约束一致） |
| P0 | `Sum(x, n)` | 滚动求和 |
| P1 | `Abs` / `Log` / `Sign` | 基础变换，各 1 行 |
| P1 | `Greater` / `Less` | 返回 0/1，注意 NaN 传播（不得当作 False） |
| P2 | `If(cond, a, b)` | 条件选择 |
| P2 | `Quantile` / `Skew` / `Kurt` | pandas `rolling().quantile()/skew()/kurt()` |

补算子的硬约束（继承 `base.py` 的既定政策）：

- NaN 必须传播，**不得静默填 0**（`base.py:8-26`）
- 整窗算子 `min_periods == window`
- 禁止负向 shift
- 非法窗口抛 `ValueError`

补齐后与常用因子语法的对应度可达 **95%+**。

**这份清单现在的用途变了**：它不再是"编译器能不能做"的依据，而是 **P1 的待办列表**——
`.py` 路径下同样缺 `ref`，因为 `Ref($close,1)/$close-1` 这类最基础的动量表达式
在 `base.py` 里没有对应算子。补这 8 个与 DSL 无关，是纯能力补齐。
（词法 + 递归下降 + 算子映射 + 代码生成），不在算子本身。

> 一个反直觉的发现：最缺的是 `Ref`，而不是复杂算子。Qlib 表达式里 `Ref($close, 1)`
> 的地位相当于 SQL 里的 `LAG`，几乎所有动量/反转类因子都要用。而本项目只有 `delta`
> （差分），没有纯 `shift`。

### 7.5 暂不做的

- **不移植 RD-Agent 的知识库/向量检索**：本项目的 `hypotheses/` + `research_lab` 已覆盖
  "记录与检索"，重复建设收益低
- **不做模型搜索**：本文只挖**因子表达式**，不搜模型结构或超参（那对应 RD-Agent 的
  `qlib_model` scenario，是另一个需求）。模型层由 `src/skills/ml-strategy/` 手工写。
  §「一批因子组合起来有没有用」这个评估缺口另立项目，见 `design/model-evaluation/`
- **不引入 Qlib**：既不作运行时依赖，也不作语法参照——因子直接写 `.py`，
  Qlib 提供不了本项目没有的能力

## 8. 未决问题（需要决策）

| # | 问题 | 选项 |
|---|---|---|
| ~~Q1~~ | ~~RD-Agent 跑在 WSL2 还是只装 pip 包~~ | **已消解**：候选 3 不引入其库，无跨进程问题 |
| Q2 | 生成的因子进入**主 zoo** 还是**独立的实验 zoo 目录** | 已在 `03 §6.4` 定为实验 zoo |
| Q3 | 一轮挖掘的目标规模（多少假设 / 多少并发） | 影响是否要并行与早停 |
| Q4 | LLM 用哪个供应商与预算 | P0b 用 `deepseek-flash`：1.1 次调用 / 6.1 秒 / 因子 |
| Q5 | 是否需要前端界面，还是先做成 CLI | 已在 `04` 定为 `/research-lab` 加 action |

## 9. 后续文档

本篇只判断"能不能做、矛盾在哪"。方案取舍与落地设计在后续各篇：

| 篇 | 回答 |
|---|---|
| `02` | 本项目已有的 AI 流程（LLM 在哪些环节介入） |
| `03` | 三条路径的量化对比，与 `§7` 的候选 3 收敛为同一方案 |
| `04` | 前端放在哪、三个界面状态 |
| `05` | 循环各步需要的知识，哪些已有、哪些新建 |
| `06` | 失败如何变成下一轮的输入 |
| `07` | 如何让因子变得更好（`06` 的缺口） |
| `08` | LLM 不知道"怎么改"时，知识从哪来 |
