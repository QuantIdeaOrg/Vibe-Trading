# 05 · 实施计划

供审查。**不含代码实现**，只说明改哪里、改多少、怎么验收、顺序为什么是这样。

## 0. 现状与落点

已确认的现有结构：

```
agent/src/research_artifacts/models.py   ResearchArtifactRevision（18 个字段）
agent/src/research_artifacts/store.py    SQLite，CREATE TABLE IF NOT EXISTS
                                         字段：revision_id / artifact_id / revision_number /
                                               subject / universe / content / *_hash /
                                               data_as_of / evidence_json /
                                               verification_status / completeness /
                                               hypothesis_id / goal_id / session_id / run_id

agent/src/factor_mining/mechanisms.py    6 条机制（volatility），已有 next_step
agent/src/factor_mining/artifacts.py     record_mining_artifacts()：一假设一条
agent/src/factor_mining/prompts.py       PROPOSE_USER L53「Already in the zoo」单段语气
agent/src/factor_mining/loop.py          _propose / _format_existing / _write_module
```

**缺的四样**：`mechanism_id` / `theme` + `tags` / `scope`（只有 universe，缺 horizon、period）/ `source`。

**因子代码的现状**（实测 14 个 run）：

```
落盘位置   mining/zoo/experimental/<factor_id>.py    20 个文件，1.4KB/个
内存       loop.py:399  candidate.code = code
artifact   evidence 里只有 factor_id，无 code、无 code_hash
```

代码**没有丢**，但**结论和代码之间只有一条 id 字符串相连**。删掉那 14 个 study 目录，20 条结论就失去依据。详见 §3.1–§3.3。

## 1. 顺序与依赖

```
阶段 1  表结构扩展          ← 一切的前提
  ├─→ 阶段 2  写入按机制聚合
  │     └─→ 阶段 3  检索 + 三段语气（prompt 改造）
  │           └─→ 阶段 6  逻辑一致性判官（需要「竞争机制」字段）
  ├─→ 阶段 4  去重：值相关性 + 复杂度上限（需要因子值缓存）
  │     └─→ 阶段 7  其余 theme + 人工提报入口
  ├─→ 阶段 5  DSL 化（中期选项，见 §6）
  └─→ 阶段 8  全部进 git（本地缓存 + 主动同步）（独立，见 §9）

**阶段 8 与其余阶段互不重叠**：它只改**存储介质**（Python 常量 + SQLite → YAML + JSONL + git），不改数据结构、不改检索逻辑。可以在任何时点插入。

**为什么阶段 1 必须在前**：`04 §8.4` 的结论是「语气由 scope 决定」，而 scope 现在是缺的。没有它，三段语气只能写成一段，等于回到硬禁止。

**阶段 5 从「算子指纹」改名的原因**：原计划照抄 FactorMiner 的算子组合指纹和 QuantaAlpha 的语法树匹配，但两者都建立在**因子是表达式 DSL** 这个前提上。我们的因子是 Python 函数，同一计算可以有无数种写法，没有稳定的结构指纹（见 §6）。**结构去重在我们这里做不到，只能靠输出值。**

## 2. 阶段 1 · 表结构扩展

**改哪里**

```
models.py    ResearchArtifactRevision 加 4 个字段
store.py     _init_db 加一段列检查 + ALTER TABLE ADD COLUMN
             save() 签名加 4 个参数，写库时带上
             search() 加 theme / mechanism_id / source 三个过滤维度
```

**新增字段**

| 字段 | 类型 | 用途 | 缺失时 |
|---|---|---|---|
| `mechanism_id` | TEXT NULL | 去重键 | 落 `unclassified` |
| `theme` | TEXT NULL | 检索主键 | 从 hypotheses 的 theme 抄 |
| `tags_json` | TEXT NULL | 细排 | 空数组 |
| `scope_json` | TEXT NULL | `{universe, horizon, period, data_version}` | 只填 universe |
| `source` | TEXT NULL | literature / experiment | `experiment` |
| `layer` | TEXT NULL | `alpha` / `beta` / `both` | `alpha` |
| `regime_note` | TEXT NULL | 结论随市场状态变化的边界 | 空 |

**后两个字段来自 `03 §2` 的结论**：

- `layer` 区分截面因子与择时信号。`03 §2` 记录了理由——两者的评价指标不同，检索时不区分会把 IC 结论拿去判断择时信号。
- `regime_note` 承接「效果随状态变化」的信息，**但不拆 scope**。拆分会让每条样本不足（`03 §2`：703 天切 6 段每段 115 天，已不够统计）。

**为什么用 JSON 列而不是拆表**：`tags` 和 `scope` 是整体读写的，从不需要按其中单个元素做 SQL 查询。拆表会引入 join，而收益只有「按 tag 过滤」——那一步可以在 Python 里做，候选集只有几十条。

**迁移成本**

SQLite 的 `ALTER TABLE ADD COLUMN` 是元数据操作，**不重写表**，默认 NULL。已有 20 行的库升级无风险。

`_init_db` 需要加约 15 行：

```python
existing = {row[1] for row in conn.execute("PRAGMA table_info(research_artifact_revisions)")}
for column, ddl in (("mechanism_id", "TEXT"), ("theme", "TEXT"), ...):
    if column not in existing:
        conn.execute(f"ALTER TABLE research_artifact_revisions ADD COLUMN {column} {ddl}")
```

**验收**

```python
# 已有 20 条记录在升级后仍可读，新字段为 NULL
rows = store.search(limit=50)
assert len(rows) == 20
assert all(r.mechanism_id is None for r in rows)

# 升级可重复执行，不报错
store.close(); store2 = ResearchArtifactStore(); assert len(store2.search(limit=50)) == 20
```

**风险**

`identity_hash` 有 UNIQUE 约束，由 content + provenance 派生。新增字段**不能**进入 hash，否则同一机制的新证据会被判为「内容不同 → 新行」而不是新 revision。**四个字段全部排除在 identity_hash 之外。**

## 3. 阶段 2 · 写入按机制聚合

**改哪里**

```
artifacts.py  record_mining_artifacts()：从「每个候选一条」改为「每个机制一条」
              _render()：正文从单次结果改为机制级小结
new           _map_candidate_to_mechanism()：候选 → mechanism_id
```

**映射规则**（三层，命中即停）

1. **机制库精确匹配**：候选的 `factor_id` 已在某条机制的 `evidence` 里出现 → 用该机制的 id
2. **主题 + 关键词**：候选的 `theme` 与机制 `theme` 相同，且 `hypothesis` 与 `claim` 有词重叠 → 取重叠最高者
3. **都不中** → `unclassified`，进 `04` 提到的审核队列

**不做 LLM 归类**，理由：一轮有 2-5 个候选，每轮一次 LLM 调用只为分类，成本高于收益；而规则 1、2 在只有 6 条机制时命中率已经很高。等机制库超过 30 条再考虑。

### 3.1 现状核实（2026-11-29）

查了现有实现与 14 个真实 run：

```
因子代码         ✅ 已落盘：mining/zoo/experimental/<factor_id>.py
                    实测 20 个文件，1.4KB/个，与 20 条 artifact 一一对应
candidate.code   ✅ 内存里有，loop.py:399 赋值
artifact 引用代码 ❌ evidence 里没有
code_hash        ❌ 不存在
expected_direction ⚠️ 正文有（_render 用了），evidence 里没有
validate_error   ⚠️ 正文有（## Failure 段），evidence 里没有
```

**核心问题不是「代码没保存」，是「代码和结论之间没有链接」**：

```
study-<id>/mining/zoo/experimental/vol_shock_ratio_5d60d.py   1.4KB
                    ↕ ← 这个对应关系只存在于 report.json 里
artifact「vol_shock_vs_baseline」的 evidence: {factor_id: "vol_shock_ratio_5d60d"}
                    ↑ 只有 id，没有代码
```

**删掉那 14 个 study 目录，20 条结论就全部失去依据。**

### 3.2 evidence 要补的四个字段

```python
evidence = [{
    "kind": "factor_backtest",
    "run_id": job_id,
    "factor_id": factor_id,
    "code": "<因子模块源码>",          # 新增
    "code_hash": "a3f2...",           # 新增
    "expected_direction": "negative",  # 新增
    "validate_error": None,            # 新增
    "ic_mean": ..., "ic_count": ..., "verdict": ..., "round": ...,
}]
```

**为什么存代码文本而不是路径**（QuantaAlpha 的做法）：

> artifact 是索引，**索引不该依赖被索引的对象活着**。

成本核算：1.4KB/个。按每天 10 次、每次 3 个候选，一年约 1 万条 × 1.4KB ≈ **14MB**，比一张 parquet 分区还小。

**`code_hash` 是第二层去重，不能和 `mechanism_id` 合并**：

```
mechanism_id  判断「研究方向是否重复」     ivol_puzzle 试过了吗
code_hash     判断「因子是否重复」         同一个 id 但代码改了吗
```

同一个 `factor_id`、不同代码 = **两个不同的因子**，机制去重会把它们误判为重复。

**`expected_direction` 为什么重要**：

```
预期 negative，实际 IC +0.023   → 方向反了（符号错误，或机制理解错了）
预期 negative，实际 IC -0.003   → 方向对，但太弱（参数/窗口问题）
预期 negative，实际 IC -0.0345  → 方向对，幅度够（t 不显著）
```

三种情况对应完全不同的 `next_step`。`02` 里 `vol_of_vol` 写「换样本重测」而 `ivol_puzzle` 写「换 universe」，依据的就是这个判断——**但那个判断现在只存在于正文的一行文字里，没有结构化**。

### 3.3 保留规则随之改变

现在：`study-` 目录必须保留，否则代码丢失。

改后：**artifact 写入后，`study-` 目录可以安全删除**。代码已在 evidence 里，`report.json` 里的逐轮细节才是那个目录唯一不可替代的部分。

**验收**

```
跑一次 volatility 主题的挖矿（2 轮 × 3 候选）
→ artifact 新增 ≤ 2 条（而不是 6 条）
→ 每条 evidence 里 ≥ 1 个 factor_id，且带 code 与 code_hash
→ content 里有「预期方向 vs 实际方向」一段
→ 删除 study- 目录后，从 artifact 仍能读回完整代码

同 factor_id 改代码后重跑
→ code_hash 不同，判为新因子而非重复测试
```

**风险**

归并后单条 revision 的 `content` 变长（多个候选的结果）。控制办法：正文只写「本轮新增了哪些测试」，历史证据留在 `evidence` 数组，不重复写进正文。

**代码文本会让 artifact 体积增加约 400 倍**（从 3 字节的 id 到 1.4KB 的源码）。这是有意的：从纯索引变成自包含记录，代价是一年十几 MB。

## 4. 阶段 3 · 检索 + 三段语气

**改哪里**

```
prompts.py    PROPOSE_USER L53-54：单段 → 三段
loop.py       _propose()：调检索，把结果填进模板
new           retrieval.py：for_mining(theme, scope, tags, k=5)
```

**三段语气的分派逻辑**

```python
for mechanism in candidates:
    if scope_matches(mechanism.scope, current_scope):
        same_scope.append(mechanism)      # 段一：硬禁止
    else:
        other_scope.append(mechanism)     # 段二：软提示
# 段三：上一轮的假设 + 推导，要求模型表态
```

`scope_matches` 的判定（`03 §2`）：同 universe、同 horizon、period 有交集。

**预算**

| 段 | 条数 | tokens |
|---|---|---|
| 一（硬禁止） | ≤2 | ~40 |
| 二（软提示） | ≤1 | ~25 |
| 三（上一轮） | 1 | ~60 |
| 合计 | 4 条 | **~125** |

比现在的 `{existing}`（基本为空）增加约 125 tokens。`PROPOSE_SYSTEM` 现约 280 tokens，增幅 45%。

**验收**

```
同一参数跑两次挖矿
→ 第二次的 prompt 里段一非空
→ 第二次提出的假设与第一次不同（人工比对 hypothesis 文本）
→ report.json 里有 memory_consulted 字段，列出用了哪几条
```

**风险**

段三要求模型「判断是否同意上一轮的推理」，可能被当成新指令而改变输出风格。**先跑 2-3 次观察，如果假设质量没有改善，退回只保留段一、段二。**

## 5. 阶段 4 · 去重：值相关性 + 复杂度上限

**为什么只有值相关性**：见 §6.1。因子是代码，结构指纹不成立。

**改哪里**

```
factor_mining/loop.py   评估后、写入前加两道检查
new                      factor_similarity.py：值相关性 + 复杂度度量
```

### 5.1 第一道：先粗后精，控制 O(N×M)

```python
# 粗筛：只在可能相关的对上算相关性
if set(candidate.columns_required) != set(library_factor.columns_required):
    continue                                    # 依赖列不同，极可能无关
if not _shares_operator_family(candidate, library_factor):
    continue                                    # 算子族不重叠

# 精算
corr = correlation(candidate.values, library_factor.values)   # 时间平均截面 Spearman
if abs(corr) >= theta:                          # theta = 0.5
    reject("high_corr")
```

粗筛两条件都是零成本的字段比较，能在候选集只有 3-5 个、库只有几十条时把精算次数压到个位数。

**值从哪来**：`zoo_root` 里有落盘的因子值，但需要能按需重算。**这是本阶段唯一的重活**——需要一个 `factor_value_cache(expression_or_module_id, window) -> DataFrame`。

### 5.2 第二道：复杂度上限（QuantaAlpha 可移植的部分）

`FactorRegulator` 的五条件里，四条不依赖 DSL，可以映射到代码：

| 它的条件 | 我们的等价物 | 建议阈值 |
|---|---|---|
| `symbol_length <= threshold` | `compute()` 的代码行数 | ≤ 30 行 |
| `free_args_ratio < 0.5` | 数值常量个数 / 语句数 | < 0.3 |
| `unique_vars_ratio < 0.5` | 局部变量个数 / 语句数 | < 0.5 |
| `num_base_features <= threshold` | `len(columns_required)` | ≤ 4 |
| `duplicated_subtree_size <= 8` | — | **无对等物** |

**这四条不是去重，是防过拟合**：50 行代码 + 12 个常量，在 88 个交易日上拟合到 IC 0.03，靠 IC 阈值拦不住。

超限时**不拒绝，只记录**：`report.json` 标 `complexity_warning`，artifact 的 `content` 里注明。理由是我们还没有数据说明「多少行算多」，先观察。

**验收**

```
构造两个高度相关的候选（同一公式换窗口）
→ 第二个被判 redundant，不进 artifact
→ report.json 记录 rejected_reason = "high_corr"

构造一个 40 行、10 个常量的因子
→ 不被拒绝，但 complexity_warning 为 true
```

**风险**

我们那 20 条里 6 条同族，说明历史上确实在重复。但**去重会减少 artifact 数量**，可能让「20 条」变成「6 条」——这正是目标，但会让历史统计突变。**建议在迁移时把旧的 20 条标 `legacy=true`，不参与新的去重。**

**这是七个阶段里最重的**，因为需要值缓存。如果审查时决定延后，其余六个阶段不受影响。

## 6. 阶段 5 · DSL 化（中期选项，不属当前实施范围）

### 6.1 为什么结构去重在我们这里行不通

本计划初稿打算照抄两家的做法：FactorMiner 的算子组合指纹、QuantaAlpha 的语法树公共子树匹配（`match_alphazoo`）。**读完代码后发现两者都有同一个前提：因子是表达式。**

```
QuantaAlpha：Rank(Sub(Mean($close,5), Mean($close,20)))   ← 只有一种写法
我们：        def compute(panel): ...                     ← 同一计算有无数种写法
```

同一因子在 Python 里的等价写法：

```python
return ts_mean(down, 10)
return down.rolling(10).mean()
result = pd.Series(0.0, index=down.index)
for i in range(10, len(down)):
    result.iloc[i] = down.iloc[i-10:i].mean()
```

**四段代码语法树完全不同，但是同一个因子。** 结构指纹在这里不成立。

因此：**因子是代码时，唯一可靠的重复判据是输出值。**

### 6.2 顺带损失的另外两件事

| 能力 | 表达式 | 代码 |
|---|---|---|
| 结构去重 | ✅ 子树匹配 | ❌ |
| 复杂度度量 | ✅ `symbol_length` / 节点数 | ⚠️ 只能用代码行数代 |
| 描述与实现一致 | ✅ 从表达式生成代码 | ❌ 两者独立写，可能不符 |

第三行是我们已经踩过的坑：`overnight_intraday_decomp` 描述说隔夜收益、代码算隔夜方差。**如果代码由表达式生成，这类错误在结构上不可能发生。**

### 6.3 如果做，收益是什么

```
模型输出：  rank(ts_std(returns, 20) / ts_std(returns, 60))
    ↓ 编译器（固定模板，模型不碰）
生成的 Python 代码
```

| 项 | 现在 | DSL 化后 |
|---|---|---|
| 去重 | 只能靠值相关性（O(N×M)） | 子树匹配（O(N)，无需算值） |
| 复杂度 | 无法度量 | `symbol_length` 直接可算 |
| 一致性 | 可能代码≠描述 | 天然一致 |
| 表达能力 | 任意 Python | **受限** |
| 改造面 | 0 | **4000 行因子代码 + 全部 prompt** |

### 6.4 为什么现在不做

1. **改造面太大**：`src/factors` 12 个文件 3993 行全部建立在「因子是可执行模块」上
2. **表达能力会下降**：现在模型能写条件分支、跨列运算、自定义聚合；DSL 只允许预定义算子组合
3. **恰好那两条转译错误说明 DSL 是解药**——但这属于「另一个项目」，不应混进当前七个阶段

**触发条件**：当出现第三例「描述与代码不符」时，把 DSL 化从选项升为计划。现在有两例，且都已靠人工发现。

## 7. 阶段 6 · 逻辑一致性判官

**改哪里**

```
prompts.py   PROPOSE_SYSTEM：要求每个假设输出「竞争机制」
new          consistency.py：检查 hypothesis / code / rationale 三者一致
loop.py      生成后、评估前调用
```

**为什么最后**

它依赖「竞争机制」字段先存在。先要求模型提出替代解释，才能检查它选的那个解释与代码是否相符。

**验收**

拿那两条已确认的转译错误做回归：

```
overnight_intraday_decomp：论文讲隔夜收益，代码算隔夜方差
  → 判官应判定 mismatch

range_vs_close：文献讲估计效率，代码当预测信号
  → 判官应判定 mismatch
```

**这是唯一有现成测试样本的一步**——两条真实的错误记录。

**风险**

误报。判官可能把合法的简化判成不一致。**建议先只告警不拒绝**，观察 10 次再决定是否拦截。

## 8. 阶段 7 · 内容填充与人工入口

**两件事**

① **其余 10 个 theme 的机制**（内容工作）
- 已归并剩 5 条在等：4 条资金流 + 1 条价值
- 每个 theme 5-8 条，共约 60 条

② **人工提报入口**（`01 §4.1` 说的「更大的缺口」）
- CLI：`vibe-trading research propose --theme ... --claim ... --reference ...`
- 校验三条：claim 可证伪、reference 非空、mechanism_id 冲突检测

**顺序建议**：先做资金流（4 条已有数据），再做入口——因为入口一旦有了，人会往里填，那时库才真正开始增长。

## 9. 阶段 8 · 全部进 git，本地缓存 + 主动同步

**独立阶段，可与任何其他阶段并行。** 只改存储介质，不改数据结构。

**本节初稿只覆盖机制库，理由是「artifact 量大、SQLite 是二进制、冲突无法用 diff 表达」。修正了：二进制不行，但 JSONL 可以。**

### 9.1 结论先行

```
本地 SQLite（工作区，快）  →  导出  →  YAML / JSONL  →  commit + push
```

**git 是同步介质，不是每次操作的存储后端。** 这是 Obsidian + git、logseq + git 的同一个模式。

| 层 | 格式 | 频率 | 每次提交？ |
|---|---|---|---|
| 机制库 | `mechanisms/<theme>/<id>.yaml` | 周/月 | 人工改完手动 sync |
| artifact | `revisions/<YYYY-MM>.jsonl` | 每次挖矿 | **批量**，一次挖矿一条 commit |
| 因子代码 | **不单独存** | — | 已在 artifact 的 `evidence` 里 |

**体积实测**：1.2KB/条，每年 5000 条约 **5.8MB**，压缩后更小。

### 9.2 机制库：YAML

```yaml
# mechanisms/volatility/ivol_puzzle.yaml
id: ivol_puzzle
theme: volatility
tags: [risk_premium, cross_sectional]
claim: 特质波动率高的股票，未来收益偏低——这部分风险没有被定价补偿
proxy: std(个股日收益对市场收益回归的残差, 20d)，截面排序
reference: Ang, Hodrick, Xing, Zhang (2006), Journal of Finance
status: refuted
next_step: 不要重试。符号稳定且幅度比门槛低 40%……
evidence:
  - idio_vol_20d_rank IC -0.0345
  - idio_vol_abn_turnover_60d IC -0.0065
```

**校验规则不变**（`validate()` 现在读文件而非常量）：id 唯一、theme 合法、`refuted` 必须有 `next_step`、claim 非空。**错误要报文件名**，而不是行号。

### 9.3 artifact：JSONL

SQLite 进 git 有三个硬问题：

| 问题 | 后果 |
|---|---|
| 二进制 | 无法 diff，每次提交都是「整个文件变了」 |
| 无法 merge | 两人同时写 → 必须选一方，另一方工作丢失 |
| 页式存储 | 一个字节变化重写整页，仓库迅速膨胀 |

JSONL 一条 revision 一行，天然 append-only：

```jsonl
{"revision_id":"r1","artifact_id":"a1","mechanism_id":"ivol_puzzle","verification_status":"refuted","evidence":[{"ic_mean":-0.0345}],"created_at":"2026-11-29T10:12:00"}
{"revision_id":"r2","artifact_id":"a1","mechanism_id":"ivol_puzzle","verification_status":"refuted","evidence":[{"ic_mean":-0.0121}],"created_at":"2026-11-30T09:03:00"}
```

**git diff 出来就是一行新增。**

```
research/
├── mechanisms/<theme>/<id>.yaml
└── revisions/<YYYY-MM>.jsonl
```

**按月分文件**：单文件几万行后 diff 变慢、冲突概率上升，而按月切分后同一时刻通常只有一个月在写。

### 9.4 同步协议

**三个命令**：

```bash
vibe-trading research sync             # 导出 + commit + pull --rebase + push
vibe-trading research sync --no-push   # 只导出和提交
vibe-trading research import           # 只导入（pull 后调用）
```

**不每次提交**，而是批量。commit message 自动生成，一次挖矿一条：

```
research: 5 revisions from mining job 391a79e2

- ivol_puzzle        refuted       IC -0.0345
- vol_shock_baseline refuted       IC -0.0182
- downside_asymmetry inconclusive  IC +0.0232
```

**幂等的前提（这一条不能错）**：`revision_id` 必须**由客户端生成 uuid**，不能是数据库自增。这样 `import` 可以「存在即跳过」，在每次 `pull` 后无条件调用。

**`sessions.db` 必须进 `.gitignore`**——它是本地缓存，可从 JSONL 重建。

### 9.5 冲突：只有一种情况需要人

| 场景 | 是否冲突 |
|---|---|
| 两人各自挖矿，各写各的 revision | ❌ 不同 uuid，同文件不同行 |
| A 挖矿，B pull，B 再挖矿 | ❌ |
| **A 和 B 同时改同一条机制的状态** | ✅ **冲突** |

第三种恰好是最需要人的：**「这个机制到底算 refuted 还是 verified」本来就该讨论。** git 把分歧摆出来，而不是静默选一个。

### 9.6 验收

```
把现有 6 条机制导出为 YAML，20 条 revision 导出为 JSONL
→ load() 读回后与源数据逐字段相同（断言比对）
→ 删掉目录，回退到内置常量，服务仍能启动
→ 故意写坏一个 YAML（缺 next_step），validate() 报出该文件名
→ 同一份数据 import 两次，SQLite 行数不变（幂等）
→ 两人改同一条机制，git 产生冲突而不是静默覆盖
→ 关掉同步（research_sync_enabled=False），系统照常运行
```

**最后一条是设计要求**：单人使用时 git 是负担，所以默认关闭。

### 9.7 与在线表格方案的取舍

`03 §8.6` 有完整对照表。结论是 **git 更适合**，唯一理由是：

> **artifact 是机器自动产生的，在线表格是为人手动操作设计的。** 把机器生成的数据塞进一个有配额、为人工输入优化的系统，是在错误的地方引入复杂度。

**但如果机制库由非程序员维护**，可以让在线表格做**编辑入口**、定时导出 YAML 提交 git。那是可选中间层，不是必需基础设施。

### 9.8 顺带要加的一维

`03 §8.8` 指出 `scope` 缺 `data_version`。**这不属于本阶段的代码改动，但要在阶段 1 加字段时一并留位**：

```python
scope = {"universe", "horizon", "period", "data_version"}
```

`data_version` 可以是 `(partitions, latest, rows)` 三元组的哈希——**只要能区分「是不是同一份数据」，不需要完整指纹**。

## 10. 明确不做的

| 不做 | 理由 |
|---|---|
| **结构指纹（算子模板 / 语法树子树）** | 两个开源项目的前提都是「因子是表达式」。我们的因子是代码，同一计算无数种写法，结构不是稳定指纹（§6.1） |
| 向量库 / embedding | 60 条机制，tag 交集够用。`04 §7.1` 的六个方案里最贵的一个 |
| LLM 自动归类 | 阶段 2 用规则，命中率够；超过 30 条再考虑 |
| 知识图谱 | QuantaAlpha 的图是给代码组件用的，机制之间没有那种结构 |
| 自动读论文 | 需要 PDF 解析 + 领域判断，是另一个项目 |
| 跨 universe 抑制 | `01 §7` 未决问题，需要数据支撑才能定 |

## 11. 需要审查决定的六件事

**① 阶段 4 要不要现在做**

它是四个阶段里最重的（需要因子值缓存），收益是「减少重复入库」。但**现在的 20 条已经在了**，做它只影响未来。

**② 旧数据怎么办**

20 条 legacy 记录是否重新归并成 6 条机制？`02 §2` 的映射已验证 15/20 可归并。重新归并会让历史好看，但会丢失「当初试了几次」的粒度。

**③ 三段语气的段三要不要**

「要求模型判断是否同意上一轮」是 QuantaAlpha 的做法，但它的目标是演化代码，我们是生成假设。**可能不适用**。

**④ `unclassified` 谁审核**

阶段 2 会产生未归类候选。没有审核流程，它们会一直堆着。最小方案：`unclassified` 超过 10 条时在 `data_coverage` 或某个工具里告警。

**⑤ 中期是否 DSL 化**

§6 给了完整分析：它同时解决去重、复杂度和「描述与实现一致」三件事，但改造面是 4000 行因子代码加全部 prompt，且会限制模型的表达能力。

**建议的触发条件**：出现第三例「描述与代码不符」时再议。现在有两例，都已靠人工发现。**如果审查认为两例已经够多，可以提前。**

**⑥ 同步要不要默认开启**

§9 的方案是「本地 SQLite 工作区 + 主动 sync 到 git」，默认关闭。

**单人使用时 git 是负担**，团队使用时它是最省事的共享方式——**但「用不用」取决于使用者数量**，这个决定不该由代码替使用者做。

如果只有一个人：不开启，SQLite 就是全部。
如果两个人以上：开启，`research sync` 在每次挖矿结束后跑一次。

**这个决定可以在任何时候翻转**，因为它只改一个开关，不改数据格式。

---

审查通过后，建议的执行顺序是 **1 → 2 → 3**，每一步单独提交、单独验证，不合并。

**阶段 4（去重）单独排期**——它是唯一需要新建缓存层的阶段，和 1-3 的改动互不重叠，可以等 1-3 跑稳后单独做。

**阶段 5（DSL 化）不是当前计划**，只在出现第三例描述与实现不符时重新评估。
