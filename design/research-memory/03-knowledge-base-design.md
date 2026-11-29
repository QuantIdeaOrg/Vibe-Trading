# 03 · 知识库设计

`01` 定了要什么（机制级、两类来源、检索有上限），`02` 给了内容样例。
本篇说**结构**：知识单元长什么样、两条写入路径怎么走、AI 怎么检索、结论怎么随证据演化。

## 1. 定位：这是结论库，不是文档库

| | 常规 RAG | 量化研究知识库 |
|---|---|---|
| 存什么 | 文档切块 | **结构化机制** |
| 检索什么 | 相关段落 | **已知结论 + 边界** |
| 模型拿到后 | 自己判断 | **直接可用 / 不可用** |
| 演化方式 | 追加新块 | **修订链，结论会变** |

**本质区别**：RAG 检索出「相关材料」，这个库检索出「**这个方向试过，在某范围内不成立**」。

一个 `refuted` 的机制，检索出来要能明确告诉模型「别再试」——RAG 做不到，因为段落里没有「结论」这个概念。

## 2. 知识单元：机制 + 作用域

核心洞察：**离开作用域，「refuted」没有意义。**

```
「特质波动率异象被推翻」
  ← 在 csi300、5 日 horizon、2024–2026 上
  ← 不等于在 csi500、20 日 horizon、2015–2020 上被推翻
```

```python
@dataclass(frozen=True)
class Scope:
    universe: str                    # csi300 / csi500 / all_a
    horizon: int                     # 5 天
    period: tuple[str, str]          # ("2024-01-02", "2026-11-27")

    def overlaps(self, other: "Scope") -> bool:
        """同 universe、同 horizon、样本期有交集。"""


@dataclass
class Mechanism:
    # 身份
    id: str                          # "ivol_puzzle"，去重键
    theme: str                       # "volatility"
    tags: tuple[str, ...]            # ("risk_premium", "cross_sectional")

    # 命题
    claim: str                       # 一句话，可验证
    rationale: str                   # 为什么应该成立
    proxy: str                       # 怎么测
    reference: str | None            # 文献出处

    # 证据
    revisions: list[Revision]        # 每条带自己的 Scope

    # 派生，不存储
    def status_for(self, scope: Scope) -> str: ...
```

### claim 必须是可验证的命题

```
✅ "特质波动率高的股票，未来 5 日收益偏低"
❌ "特质波动率"                    ← 主题，不是命题
❌ "波动率很重要"                  ← 不可证伪
```

**这是知识库质量的第一道关**，人工录入时不满足直接拒绝。理由：一条不可证伪的 claim 会永远停在 `inconclusive`，占着位置但永远给不出结论。

## 3. 两条写入路径

**关键认知：两条路径写入的是同一种对象，只是初始状态不同。**

```
人工：claim 来自文献  →  status = "unverified"    →  可选自动验证
实验：claim 来自模型  →  status = "inconclusive"  →  自带一次实测证据
```

### 3.1 人工路径

```
vibe-trading research propose \
  --theme volatility \
  --claim "high idiosyncratic volatility predicts lower returns" \
  --rationale "..." \
  --reference "Ang et al. 2006" \
  --universe csi300 --horizon 5
```

**校验三条**：

1. `claim` 可证伪（含方向、含可测量对象）
2. `reference` 非空
3. `mechanism_id` 不与已有冲突，或显式声明是变体

**写入后不自动跑**。验证一次要几分钟，何时验证由人决定。

### 3.2 实验路径

```
挖矿结束
  → 本轮候选
  → 归类到 mechanism_id
  → 每个机制追加一条 revision
```

**归类硬规则**：

```python
mechanism_id ∈ existing_ids ∪ {"unclassified"}
```

**不允许自由发明**。一旦模型可以自由命名，`ivol_puzzle` 和
`idiosyncratic_volatility_anomaly` 会成为两条记录，去重立刻失效。

选 `unclassified` 时必须同时给 `proposed_name`，进审核队列，**不直接入库**。

## 4. 检索：三种场景，一套索引

### 场景 1 · 挖矿前（避免重复）

```python
def for_mining(theme: str, scope: Scope, tags: tuple[str, ...], k: int = 5) -> list[Mechanism]:
```

过滤顺序，便宜的先做：

```python
rows = index.by_theme(theme)                                  # 1. 主题滤，11 个值
rows = [m for m in rows if m.status_for(scope) != "untested"] # 2. 作用域滤
rows.sort(key=lambda m: (m.status_for(scope) != "refuted",     # 3. refuted 优先
                         -tag_overlap(m, tags)))
return rows[:k]
```

**为什么 `refuted` 排前面**：告诉模型「这个别试」比「这个没试过」更有价值——后者是信息，前者是节省。

### 场景 2 · 假设卡住时（找相似）

```python
def similar(claim_text: str, k: int = 3) -> list[Mechanism]:
```

**这一层才需要语义**。但 60–80 条语料不值得引入向量库：先用关键词初筛，只在候选 >20 条时才上 embedding。

### 场景 3 · 问答

与场景 2 相同，只是不限定主题。

### 渲染：只给结论，不给全文

```
Known on csi300 / 5d / 2024-2026:
- ivol_puzzle         refuted       3 tests, best IC -0.0345 (88 sessions)
- vol_shock_baseline  refuted       6 tests, IC -0.018~+0.015, signs unstable
- downside_asymmetry  inconclusive  2 tests, IC +0.023, sample too short
- overnight_intraday  refuted       2 tests, IC -0.011
- range_vs_close      refuted       1 test,  IC -0.004
```

**5 行约 70 tokens。**

这是知识库能否「每次都进 prompt」的关键——**如果一条机制要 200 tokens，5 条就是 1000，那就只能偶尔带，等于不带。**

## 5. 状态演化：最难的部分

同一个机制会被反复测试，结论会变：

```
t1: IC +0.023,   90 sessions   → inconclusive
t2: IC +0.008, 400 sessions    → refuted      ← 样本变长后失效
t3: 换 csi500                  → verified，同时 csi300 仍 refuted
```

**revision 链的意义就在这里**：不是覆盖，而是记录「结论怎么变的」。

### 状态重算

```python
def recompute(mechanism: Mechanism, scope: Scope) -> str:
    relevant = [r for r in mechanism.revisions if r.scope.overlaps(scope)]
    if not relevant:
        return "untested"

    verified = [r for r in relevant if r.verdict == "verified"]
    refuted  = [r for r in relevant if r.verdict == "refuted"]

    if verified:
        longest = max(verified, key=lambda r: r.n_sessions)
        # 只有样本显著更长的否定才能推翻肯定，反之不成立
        contradictory = [r for r in refuted if r.n_sessions > longest.n_sessions * 1.5]
        return "refuted" if contradictory else "verified"

    if len(refuted) >= 2:
        return "refuted"

    return "inconclusive"
```

**核心规则：样本更长的否定可以推翻短样本的肯定，反之不成立。**

这条规则来自实际教训——`downside_asymmetry` 两次都测出 IC +0.023、90 个交易日。
判 `refuted` 会让系统永不再试，判 `verified` 是自欺。**样本太短，只能 `inconclusive`。**

## 6. 这个知识库特有的两个问题

### 6.1 时效衰减

一般知识库的结论不会过期，**这个会**：

```
2015 年股灾前后波动率结构不同
2023 年全面注册制后小盘股逻辑变了
```

**所以 `Scope.period` 不是元数据，是结论的一部分。** 检索时必须带出来：

```
ivol_puzzle [refuted]  csi300 / 5d / 2024-01 ~ 2026-11
```

进一步可以做：每条结论记「最后一次验证距今多久」，超期标 `stale`，挖矿时提示「这个结论可能过时」。

### 6.2 冲突检测

同一机制在不同 scope 下结论相反是**正常的**，但必须显式：

```
ivol_puzzle
├ csi300 / 5d  → refuted
└ csi500 / 5d  → verified      ← 不是矛盾，是边界
```

**如果同一 scope 下同时出现 `verified` 和 `refuted` 且样本量相当，那是数据问题或代码问题**，应该告警，而不是静默选一个。

## 7. 与现状的差距

| 组件 | 现在 | 需要 |
|---|---|---|
| 存储 | artifact 表，扁平 | 加 `scope`，支持按 scope 查询 |
| 去重键 | `subject`（长句） | `mechanism_id`（短标识） |
| 状态 | 单值 `refuted` | 按 scope 计算 |
| 已有的 20 条 | 一假设一条 | 归并成 6 个机制 × 1 个 scope |
| 人工入口 | 无 | CLI + 三条校验 |
| 检索 | 无 | 三级过滤 + 70 token 渲染 |

## 8. 优先级判断

**这个知识库的价值不在于「记住」，在于「能说不要」。**

只记录成功因子的库是没用的——成功太少。实测：**20 条数据里 0 条 `verified`，20 条 `refuted`。**

所以第一优先级不是完整性，是：

> **让「这条路不通」在下一轮提案时可见，而且足够便宜（70 tokens）以至于每轮都带得起。**

如果为了完整性把每条机制的全文都带上，这个库永远不会被检索——因为太贵。**仓促的完整比有意的残缺更没用。**
