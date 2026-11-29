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
agent/src/factor_mining/loop.py          _propose / _format_existing
```

**缺的四样**：`mechanism_id` / `theme` + `tags` / `scope`（只有 universe，缺 horizon、period）/ `source`。

## 1. 顺序与依赖

```
阶段 1  表结构扩展          ← 一切的前提
  ├─→ 阶段 2  写入按机制聚合
  │     └─→ 阶段 3  检索 + 三段语气（prompt 改造）
  │           └─→ 阶段 6  逻辑一致性判官（需要「竞争机制」字段）
  ├─→ 阶段 4  相关性门（独立，需要因子值）
  └─→ 阶段 5  算子指纹（独立，需要公式字符串）
        └─→ 阶段 7  其余 theme + 人工提报入口
```

**为什么阶段 1 必须在前**：`04 §8.4` 的结论是「语气由 scope 决定」，而 scope 现在是缺的。没有它，三段语气只能写成一段，等于回到硬禁止。

**为什么阶段 4、5 可以并行**：它们都只读候选的因子值和公式，不依赖记忆结构。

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
| `scope_json` | TEXT NULL | `{universe, horizon, period}` | 只填 universe |
| `source` | TEXT NULL | literature / experiment | `experiment` |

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

**验收**

```
跑一次 volatility 主题的挖矿（2 轮 × 3 候选）
→ artifact 新增 ≤ 2 条（而不是 6 条）
→ 每条 evidence 里 ≥ 1 个 factor_id
→ 同机制再次运行，revision_number 递增，artifact 总数不变
```

**风险**

归并后单条 revision 的 `content` 变长（多个候选的结果）。控制办法：正文只写「本轮新增了哪些测试」，历史证据留在 `evidence` 数组，不重复写进正文。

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

## 5. 阶段 4 · 相关性门

**改哪里**

```
factor_mining/loop.py   评估后、写入前加一道检查
new                      reuse 现有 corpus 的相关性计算（若无则加）
```

**判据**（抄 FactorMiner）

```python
theta = 0.5   # 与库内任何因子相关性超此值即冗余
```

**需要什么**

候选因子值矩阵 + 已有因子的值矩阵。已有因子在 `zoo_root` 里有落盘，需要能重新计算。

**这是四个阶段里最重的**——需要一个「因子值缓存」，否则每次重算 O(N×M) 不可接受。

**验收**

```
构造两个高度相关的候选（同一公式换窗口）
→ 第二个被判 redundant，不进 artifact
→ report.json 记录 rejected_reason = "high_corr"
```

**风险**

我们那 20 条里 6 条同族，说明历史上确实在重复。但**去重会减少 artifact 数量**，可能让「20 条」变成「6 条」——这正是目标，但会让历史统计突变。**建议在迁移时把旧的 20 条标 `legacy=true`，不参与新的去重。**

## 6. 阶段 5 · 算子指纹

**改哪里**

```
mechanisms.py   加 _fingerprint(formula) 和按指纹查重
artifacts.py    写入前算指纹，同指纹同主题视为同族
```

**实现**（FactorMiner 原文，10 行）

```python
def _fingerprint(formula: str) -> str:
    ops = [m for m in re.findall(r"[A-Z][A-Za-z]+", formula) if m in OPERATORS]
    return "+".join(sorted(set(ops))) if ops else "raw"
```

**验收**

```
Rank(TsMean(close,5)) / Std(returns,20)   → "Rank+Std+TsMean"
Rank(TsMean(close,60)) / Std(returns,20)  → "Rank+Std+TsMean"   ← 同族
```

**风险**

指纹太粗：不同经济逻辑可能用同一组算子。所以它只能做**提示**（「这个算子组合已有 6 个变体」），不能单独做拒绝。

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

## 9. 明确不做的

| 不做 | 理由 |
|---|---|
| 向量库 / embedding | 60 条机制，tag 交集够用。`04 §7.1` 的四个方案里最贵的一个 |
| LLM 自动归类 | 阶段 2 用规则，命中率够；超过 30 条再考虑 |
| 知识图谱 | QuantaAlpha 的图是给代码组件用的，机制之间没有那种结构 |
| 自动读论文 | 需要 PDF 解析 + 领域判断，是另一个项目 |
| 跨 universe 抑制 | `01 §7` 未决问题，需要数据支撑才能定 |

## 10. 需要审查决定的四件事

**① 阶段 4 要不要现在做**

它是四个阶段里最重的（需要因子值缓存），收益是「减少重复入库」。但**现在的 20 条已经在了**，做它只影响未来。

**② 旧数据怎么办**

20 条 legacy 记录是否重新归并成 6 条机制？`02 §2` 的映射已验证 15/20 可归并。重新归并会让历史好看，但会丢失「当初试了几次」的粒度。

**③ 三段语气的段三要不要**

「要求模型判断是否同意上一轮」是 QuantaAlpha 的做法，但它的目标是演化代码，我们是生成假设。**可能不适用**。

**④ `unclassified` 谁审核**

阶段 2 会产生未归类候选。没有审核流程，它们会一直堆着。最小方案：`unclassified` 超过 10 条时在 `data_coverage` 或某个工具里告警。

---

审查通过后，建议的执行顺序是 **1 → 2 → 3**，每一步单独提交、单独验证，不合并。阶段 4 和 5 可以等 1-3 跑稳再定。
