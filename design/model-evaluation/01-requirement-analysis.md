# 01 · 需求分析：因子组合的模型化评估

> 来源：评估 RD-Agent 集成时发现——它在因子场景里用 LGBM 做评估，而本项目只算单因子 IC。
>
> 结论：这是一个**独立于因子挖掘的缺口**，值得单独立项，而不是塞进 `rd-agent-integration`。

## 1. 两个不同的问题

因子研究里有两个问题，本项目只回答了第一个：

| 问题 | 度量 | 本项目 |
|---|---|---|
| 「**这个**因子强不强」 | 单因子 IC / IR | ✅ `bench_runner` |
| 「**这批**因子加起来有没有用」 | 组合的预测力 | ❌ **没有** |

第二个问题不是第一个的简单加总。原因有三：

**(a) 冗余**：两个因子的 IC 都是 0.02，但它们可能只是同一个信号的两种写法。
单看各自都不错，合起来没有增量。

**(b) 交互**：某些因子单独很弱（IC 0.008），但与另一个因子配合时有条件预测力
（比如"低波动 + 高动量"在小盘股上）。单因子 IC 完全看不到这种结构。

**(c) 非线性**：IC 是秩相关，只度量单调关系。而树模型能捕捉阈值效应
（"成交额放大 1.5 倍以上才有效"这类）。

## 2. RD-Agent 是怎么做的

它的 qlib factor scenario 里，LGBM 扮演**评估器**：

```
LLM 生成一批因子表达式
  → 编译成 Qlib 因子（面板数据）
  → 把这批因子作为特征，连同未来收益作为标签
  → 训练 LGBM → 预测 → 算【模型的 IC / RankIC】
  → 这个数作为反馈，进入下一轮
```

**LGBM 在这里不是被优化的对象**，是把"一堆因子的组合预测力"压成一个标量的工具。

> 注意：RD-Agent 另有 `qlib_model` scenario，那里 LGBM 的结构与超参才是被搜索的对象。
> **那个是另一件事**，本文不涉及。

## 3. 本项目现状（实测 2026-11-29）

### 3.1 依赖

```
sklearn    1.9.1    ✅  pyproject.toml: "scikit-learn>=1.3.0"
scipy      1.17.1   ✅
lightgbm            ❌  未装、未声明
xgboost             ❌
torch               ❌
```

### 3.2 因子形态

```
src/factors/zoo/ 下 429 个因子
  · 用 sklearn / lightgbm / xgboost 的：0 个
  · alpha101 平均 65 行/文件（含 meta 与注释），最长 92 行
  · 全部是 compute(panel) -> DataFrame，纯表达式
```

### 3.3 评估链

| 环节 | 实现 | 是否含模型 |
|---|---|---|
| 单因子 IC | `factor_analysis_core.compute_ic_series` | ❌ |
| 批量评估 | `bench_runner.run_bench` | ❌ |
| 严格评估 | `bench_runner_strict`（随机对照 + OOS + DSR） | ❌ |
| 分档回测 | `bench_runner` 的分位组合 | ❌ |

### 3.4 策略层的 ML 不解决这个问题

`src/skills/ml-strategy/SKILL.md` 用 sklearn 的 `RandomForest` / `GradientBoosting` / `Ridge`
做 walk-forward 训练，但它的定位是：

> Machine-learning predictive strategy ... **generate trading signals**

它是**策略**（输出 `[-1, 1]` 的信号），消费的是原始 OHLCV 而非因子库里的因子。
所以它既不做因子筛选，也不度量"这批因子组合起来好不好"。

## 4. 三个方案

### A · 不做

保持单因子 IC，组合阶段交给 `multi-factor` skill（等权 / IC 加权）或人工。

| 优点 | 缺点 |
|---|---|
| 零成本 | 挖出的因子可能"单看不错、组合后冗余" |
| 评估链路不变，没有新风险 | 无法判断"新一批因子是否有增量" |

### B · sklearn 模型 IC（推荐）

每轮结束，把该轮 `confirmed_alive` 因子 + 已有因子作为特征，训练
`sklearn.ensemble.GradientBoostingRegressor`，算模型的 IC。

**核心指标是两个，不是一个**：

```python
# ① 这批因子的整体预测力
ic_model = ic(pred, forward_return)

# ② 新因子的边际贡献（更重要）
delta = ic_model(all_factors ∪ new) - ic_model(all_factors)
```

**第 ② 个才是筛因子的依据**。一个因子自身 IC 0.02、加入后模型 IC 提升 0.005，
说明它有增量；另一个自身 IC 0.03、加入后模型 IC 不升反降，说明它是冗余的。

`delta <= 0` 的因子应该被标为"冗余"，而不是"有效"。

| 优点 | 缺点 |
|---|---|
| **零新依赖**（sklearn 已装） | 每次评估多几秒 |
| 能识别冗余——这是单因子 IC 做不到的 | 模型的超参需要固定（不能每轮调，否则过拟合） |
| 与现有评估链正交，只是**加一个指标** | |

### C · 接入 lightgbm

完整 ML 流水线，替代 sklearn。

| 优点 | 缺点 |
|---|---|
| 大数据集上快（直方图算法） | 新依赖，用户环境 / CI / 版本冲突 |
| 更好的缺失值处理 | ~400 行而非 ~150 行 |

**收益有限**：我们的量级是"几十~几百因子 × 5,000 股 × 703 天"，
约 10⁷ 量级样本、特征数 < 500。这个规模 sklearn 的 `GradientBoosting` 够用，
lightgbm 的速度优势发挥不出来。

**建议**：B 先上，把 `estimator` 做成可替换的参数——若将来数据量上来，
换成 lightgbm 只需改一行构造。**不为未验证的规模付依赖成本。**

## 5. 方案 B 的设计要点

### 5.1 放在哪一层

**不进 `bench_runner`**。理由：`bench_runner` 是单因子评估的稳定契约，
它的输出被 `verdict` / `alpha_compare` / 前端多处消费。加模型评估会污染它。

新增独立模块：

```
src/factors/model_ic.py     ~150 行
  ├─ build_feature_matrix(factors: dict[str, DataFrame]) -> X, y
  ├─ fit_and_score(X, y, *, split) -> ModelICResult
  └─ marginal_contribution(base_factors, new_factor) -> float
```

调用位置：`factor_mining` 每轮末尾（`P3` 的可选步骤），以及独立的分析入口。

### 5.2 时间序列切分

必须与现有 OOS 口径一致，不能另立标准：

```
训练窗口   前 70%（或到 training_cutoff）
验证窗口   后 30%（OOS）
标签        未来 5 日收益（与 bench_runner 的 horizon 一致）
```

**禁止**：随机切分。时序数据的随机切分会把未来信息泄进训练集，
模型 IC 会虚高，且高得"看起来很正常"。

### 5.3 超参固定

```python
ESTIMATOR = GradientBoostingRegressor(
    n_estimators=100, max_depth=3, learning_rate=0.1, subsample=0.8,
    random_state=42,          # 固定，保证可复现
)
```

**不做超参搜索**。一旦每轮调超参，"模型 IC 提升"就可能只是超参拟合，
而不是因子变好——这正是 `07 §6` 说的那类过拟合。

### 5.4 与单因子 IC 的关系

**不是替代，是并列**：

| 指标 | 用途 |
|---|---|
| 单因子 IC / IR | 因子的**绝对**预测力，用于初筛（`confirmed_alive` 判据不变） |
| 模型 IC | 这批因子的**组合**预测力，用于判断批次质量 |
| 边际贡献 `delta` | 单个因子在组合中的**增量**，用于识别冗余 |

**`StrictThresholds` 不改**。模型 IC 是附加信息，不参与 alive/dead 判定——
否则会让"什么算好因子"变成两个标准。

## 6. 一个必须先验证的假设

**假设**：模型 IC 能识别出单因子 IC 识别不了的冗余。

**怎么验**（成本约半天）：

```
取 429 个现有因子中的 20 个（已知其中若干高度相关）
  ├─ 单因子 IC 排序
  ├─ 模型 IC（全部 20 个）
  └─ 逐个剔除算边际贡献

预期：被单因子 IC 判为"很好"但相关性 > 0.9 的那几个，边际贡献接近 0
若预期成立，方案有价值；若不成立，说明这些因子本身就不冗余，需求是伪需求
```

**这个验证应该在写代码之前做**——它花半天，而 150 行的实现 + 调试可能两天。

## 7. 后续扩展路线

用户已明确"后续计划扩展实现"，按依赖顺序：

| 阶段 | 内容 | 前置 |
|---|---|---|
| **M1** | `model_ic.py` + 边际贡献（方案 B） | 本文 §6 的验证通过 |
| **M2** | 接入 `factor_mining` 的轮末（作为 `P3` 可选步骤） | M1 + `rd-agent-integration` 的 P3 |
| **M3** | **因子组合权重**：不只是打分，输出一组权重（`maximize IC_model` 或 IC_IR 加权） | M1 |
| **M4** | 换 lightgbm（若数据量上来） | M1，且实测 sklearn 成为瓶颈 |
| **M5** | **与 `ml-strategy` 打通**：模型 IC 高的因子组合 → 自动生成 `SignalEngine` 骨架 | M2 + M3 |

### 7.1 M5 的价值

这是这条线的**终点**——从"挖出一堆因子"到"生成一个能回测的策略"：

```
factor_mining 挖出 15 个 alive 因子
  → M3 算出组合权重
  → M5 生成 SignalEngine：
        features = 这 15 个因子
        model = GradientBoosting
        signal = predict_proba 映射到 [-1, 1]
  → 走现有 backtest 流程
```

产出物与 `ml-strategy` skill 手工写的完全同构，区别只是"因子与权重是自动选的"。

### 7.2 不在路线图里的

| 不做 | 原因 |
|---|---|
| 自动搜模型结构（层数、树深、embedding） | 这是 RD-Agent 的 `qlib_model` scenario，是**另一个需求** |
| 深度学习（torch） | 依赖重，且 703 天 × 5,000 股的数据量撑不起 |
| 实时推理服务 | 这是研究工具，不是交易系统 |

## 8. 未决问题

| # | 问题 | 影响 |
|---|---|---|
| Q1 | 模型 IC 的阈值定多少算"有组合价值"？ | 需要先跑一批实测数据才能定，不能拍脑袋 |
| Q2 | 每轮都算模型 IC 会不会太慢？ | 取决于因子数；可以先做成"每 3 轮算一次" |
| Q3 | 因子数超过特征数时（如 500 因子、5,000 样本）怎么处理？ | 需要降维或正则化，但这是 M3 的问题 |
| Q4 | 模型 IC 与单因子 IC 冲突时（单高组合低）怎么呈现？ | 界面上要给用户看两个数，而不是一个结论 |
