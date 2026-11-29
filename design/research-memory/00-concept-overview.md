# 00 · 概念速览

读五篇文档之前先读这一篇。它把「因子怎么存、怎么去重、怎么防止重复搜索」串成一条线，不展开论证——论证在 `01`–`05`。

## 1. 一条数据流

```
LLM 提出假设
   ↓
LLM 写代码            candidate.code（内存）
   ↓
代码落盘              mining/zoo/experimental/<factor_id>.py   1.4KB
   ↓
执行 + 算 IC          metrics（内存 + report.json）
   ↓
规则判定 verdict      alive / reversed / dead —— 规则算，不是 LLM 自评
   ↓
写入知识库            artifact revision，evidence 里带 code / code_hash
```

**现状断在第四层和第五层之间**：代码落盘了，但 artifact 里只有 `factor_id` 字符串（`05 §3.1`）。

## 2. 存储：三层，生命周期不同

| 层 | 存什么 | 存在哪 | 现状 |
|---|---|---|---|
| **代码** | 因子模块源码 | 目标：artifact evidence | 只在 `zoo/experimental/*.py`，删目录即失 |
| **度量** | IC、IC 正比例、样本数、`expected_direction` | `report.json` + evidence | 度量在，`expected_direction` 只在正文 |
| **结论** | 机制成立与否、`next_step` | artifact revision | ✅ 已有（6 条机制） |

**为什么代码必须进 evidence 而不是只存路径**（`05 §3.2`）：

> artifact 是索引，**索引不该依赖被索引的对象活着**。

成本 1.4KB/个，一年约 14MB——比一张 parquet 分区还小。

## 3. 去重：两层，键不同

```
mechanism_id   方向层    「ivol_puzzle 这个方向试过吗」
code_hash      因子层    「同一个 factor_id，代码换了没有」
```

**两者不能合并**（`05 §3.2`）：

> 同一个 `factor_id`、不同代码 = **两个不同的因子**。机制去重会把它们误判为重复测试，把证据丢掉。

### 3.1 为什么结构类方法都用不上

| 方法 | 出处 | 我们能用的部分 |
|---|---|---|
| 表达式 MD5 主键 | QuantaAlpha `factor_id` | 只能抓完全相同 |
| 算子组合指纹 | FactorMiner `_template()` | 太粗 |
| 语法树公共子树 | QuantaAlpha `match_alphazoo` | **不可用——依赖 DSL** |
| 因子值相关性 | FactorMiner `correlation()` | **✅ 唯一可靠** |
| 复杂度上限四条 | QuantaAlpha `FactorRegulator` | ✅ 可移植 |

**根因**（`05 §6.1`）：

```python
return ts_mean(down, 10)
return down.rolling(10).mean()
result = pd.Series(0.0, index=down.index)
for i in range(10, len(down)):
    result.iloc[i] = down.iloc[i-10:i].mean()
```

**四段代码语法树完全不同，是同一个因子。** 表达式 DSL 没这个问题——`TsMean(x,10)` 只有一种写法。

### 3.2 所以判据是「先粗后精」

```python
# 粗筛：零成本字段比较
if set(candidate.columns_required) != set(library.columns_required):  continue
if not _shares_operator_family(candidate, library):                   continue

# 精算：才值得重算因子值
corr = correlation(candidate.values, library.values)   # 时间平均截面 Spearman
if abs(corr) >= 0.5:
    reject("high_corr")
```

值相关性是 O(N×M)，所以必须先粗筛。

### 3.3 scope 只有三个维度

「一个因子在不同方向上效果不一样」不该靠加 scope 维度解决。

| 方向 | 归属 |
|---|---|
| `universe` / `horizon` / `period` | ✅ scope |
| 市场状态（牛/熊/震荡） | ❌ `regime_note` 字段 |
| 多空方向 | ❌ 已由 IC 符号表达 |

**唯一标准：拆开后条目乘 2 以上就不拆。**

```
703 个交易日
  切 3 段 → 每段 230 天，勉强够
  切 6 段 → 每段 115 天，不够统计
```

**「效果不一样」不等于「该拆记录」。** 拆开后每条样本都不够，得到 6 个 `inconclusive`，而不是 6 个精确结论（`03 §2`）。

### 3.4 复杂度上限不是去重

| 判据 | 阈值 |
|---|---|
| `compute()` 代码行数 | ≤ 30 |
| 数值常量 / 语句数 | < 0.3 |
| 局部变量 / 语句数 | < 0.5 |
| `len(columns_required)` | ≤ 4 |

50 行代码 + 12 个常量在 88 个交易日上拟合到 IC 0.03，**IC 阈值拦不住**。超限只告警不拒绝——还没有数据说明「多少行算多」。

## 4. 防重复搜索：两个时机，两道门

```
┌─ 生成前（prompt 层）─────────────────────────────┐
│  机制库 → 检索 → 三段语气 → 影响模型想什么          │
│  防止「又去挖同一个方向」                          │
└──────────────────────────────────────────────┘
              ↓ 模型产出候选
┌─ 生成后（评估层）──────────────────────────────┐
│  code_hash → 值相关性 → 影响候选能不能入库          │
│  防止「写了个等价的新公式」                          │
└──────────────────────────────────────────────┘
```

### 4.1 生成前：三段语气（`03 §4`，`04 §8.4`）

**核心结论**：语气随 scope 是否匹配变化，不能一律禁止。

```
Already tested under the same conditions (do not repeat):
- vol_shock_vs_baseline [refuted, csi300/5d] 6 tests, signs unstable
                                → ratio variants exhausted; use the LEVEL

Tested elsewhere — may not apply to your target:
- ivol_puzzle [refuted on csi500/20d]
                                → your target is csi300/5d; this does not settle it

Last round: 「20日 Parkinson 波幅 / 收盘波幅」→ IC -0.0039
The reasoning was that range variance reflects inventory noise. Do you agree?
```

| 段 | 条件 | 语气 |
|---|---|---|
| 一 | 同 universe/horizon/样本重叠 | **硬禁止** |
| 二 | scope 不匹配 | **软提示** |
| 三 | 上一轮 | **要求判断** |

第三段抄自 QuantaAlpha 的 `focus on the last one ... to see if you agree`。**「你同意不同意上一轮的推理」比「不要重复」有效得多——它触发的是推理，不是检索。**

预算：4 条、约 125 tokens，占 `PROPOSE_SYSTEM`（280 tokens）的 45%。

### 4.2 生成后：两道闸

```
候选 → code_hash 已存在？ → 是 → 判重复，不写新 revision
                          → 否 → 值相关性 ≥ 0.5？ → 是 → reject("high_corr")
                                                  → 否 → 入库
```

## 5. 为什么两层都必须有

**只有机制层**（我们现在的偏态）：

```
机制库说「波动率反转试过了」
→ 模型换个写法又提了一遍
→ 6 次测试、5 个窗口、符号跳变（02 的真实数据）
```

**只有因子层**（QuantaAlpha 的形态）：

```
能识别「这个公式与库内相关性 0.8」
→ 但两个公式结构不同、相关性也不高时，它不知道测的是同一件事
→ direction 每次临时生成，跨运行不比较（04 §2.3）
```

**分工是**：

```
机制层管「这个研究方向值不值得再试」   ← 经济逻辑
因子层管「这个具体实现是不是新东西」   ← 计算
```

**缺任何一层，另一层都会失效**：机制层没有因子层，会被同族公式淹没；因子层没有机制层，会在一堆「看起来不同、实际测同一件事」的因子上反复浪费。

## 6. 现状 vs 目标

| 能力 | 现状 | 目标 | 文档 |
|---|---|---|---|
| 代码存储 | ✅ 落盘 20 个文件（1.4KB/个） | 移进 artifact evidence | `05 §3.2` |
| 代码与结论关联 | ❌ 只有 `factor_id` 字符串 | `code` + `code_hash` | `05 §3.2` |
| 方向去重 | ❌ 无 | `mechanism_id` | `05 §3` |
| 因子去重 | ❌ 无 | `code_hash` + 值相关性 ≥0.5 | `05 §5` |
| 复杂度上限 | ❌ 无 | 四条 | `05 §5.2` |
| 生成前引导 | ⚠️ 一段空模板 | 三段语气 | `05 §4` |
| `expected_direction` | ⚠️ 正文有、evidence 无 | 两处都有 | `05 §3.2` |
| `next_step` | ✅ 6 条机制都有 | 沿用 | `02` |
| 机制库存储 | ⚠️ Python 常量，改机制要发版 | YAML + git，可 PR 评审 | `05 §9` |
| artifact 存储 | ⚠️ 本地 SQLite，换机即失 | JSONL 进 git，append-only | `03 §8.3` |
| 团队共享 | ❌ 知识在代码和本地文件里 | 本地 SQLite 工作区 + `research sync` | `03 §8.4` |

## 7. 一句话

**存储**：代码、度量、结论三层，**代码进 evidence 让结论自包含**——否则删目录就丢依据。

**去重**：方向靠 `mechanism_id`，实现靠 `code_hash` 加值相关性，**两层键不同、不能合并**。

**防重复搜索**：生成前用三段语气引导（同条件硬禁、跨条件软提、上一轮要它表态），生成后用 `code_hash` 和相关性把关，**两道门缺一不可**。

**团队共享**：机制库（几十条、需评审）走 git，artifact（上千条、自动生成）走共享存储。**共享时必须带 `data_version`**——两个人数据版本不同，同一个机制的 IC 会不同，会为「同一个结论」争论而其实数据不一样（`03 §8`）。

## 8. 读下去的顺序

| 想知道 | 读 |
|---|---|
| 为什么需要这个，问题有多大 | `01` |
| 一个机制长什么样 | `02` |
| 存什么、怎么取、结论怎么变 | `03` |
| 别人做到哪一步，我们抄什么 | `04` |
| 具体怎么改、什么顺序、有哪几件事要拍板 | `05` |
