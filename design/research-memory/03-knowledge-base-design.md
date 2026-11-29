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

    # 下一步（refuted 也必须有）
    next_step: str                   # 此路不通时，旁边哪条路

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

### 为什么 scope 只有三个维度（外加 data_version）

「一个因子在不同方向上效果不一样」是常被提出的问题。**答案不是加维度，而是分清哪些是 scope，哪些是结论的边界。**

「方向」可能指五种东西：

| 方向 | 例子 | 归属 |
|---|---|---|
| `universe` | csi300 / csi500 | ✅ scope |
| `horizon` | 5 日 / 20 日 | ✅ scope |
| `period` | 2024–2026 | ✅ scope |
| 市场状态（regime） | 牛 / 熊 / 震荡 | ❌ **进 `regime_note`** |
| 多空方向 | long-only / long-short | ❌ **已由 IC 符号表达** |

**判断标准只有一条：拆开之后条目数乘以 2 以上，就不拆。**

regime 拆开会这样：

```
csi300 × 5d × 2024-2026 × {bull, bear, calm} = 3 倍
再细分高波动/低波动 = 6 倍
6 条机制 → 36 条
```

**而在 703 个交易日里，切 3 段每段约 230 天勉强够，切 6 段每段 115 天已不足以做统计判断。**

**所以：拆分粒度的唯一标准是样本量。拆完每段还够做统计，才能拆。**

**反直觉的结论**：「效果不一样」不等于「该拆记录」。拆开后每条样本都不够，得到的是 6 个 `inconclusive`，而不是 6 个精确结论。

**regime 的正确写法**：

```yaml
id: ivol_puzzle
scope:
  universe: csi300
  horizon: 5
  period: [2024-01-02, 2026-11-27]
status: refuted
regime_note: >
  全样本不成立。分状态看，高波动期失效最明显，低波动期接近 0。
  但这不足以支撑「换状态就能用」——每段只有 200 天上下。
```

| | scope | regime_note |
|---|---|---|
| 作用 | 决定**要不要返回这条** | 返回后**额外告诉你的边界** |
| 拆分成本 | 每条独立统计 | 0 |
| 何时被看到 | 检索时 | 人读详情 / 模型看到结论后 |

**scope 管「匹配」，note 管「边界」。** 把边界塞进 scope，等于让匹配条件携带了不该携带的信息。

**多空方向不需要新维度**：`IC = -0.0345` 的含义就是「因子值高 → 收益低 → 做空高分组才有效」。符号本身就是方向。加一个 `direction` 字段会与 IC 符号重复，而且可能矛盾（`direction: long` 配 `IC -0.03` 是什么意思）。`verdict` 里的 `reversed` 已经承担了「方向与预期相反」这件事。

### 判断重复的决策树

**分两层，判据不同。**

**第一层：机制层**（决定「要不要新建一条记录」）

```
候选假设 → 归到某个 mechanism_id
              ↓
      该机制在 scope 下有结论吗？
              ├ 无 → 新建 revision，status = untested
              └ 有 → 追加 revision
                      ↓
                新结论与旧结论一致吗？
                      ├ 一致 → 加固，status 不变
                      └ 相反 → 看样本量（§5）
                              ├ 新样本 > 旧样本 × 1.5 → 翻转 status
                              └ 否则 → 保持旧 status，记 note
```

**关键**：`scope` 匹配才合并；不匹配就是**独立记录**，不是重复。

```
ivol_puzzle 在 csi300/5d   → refuted
ivol_puzzle 在 csi500/20d  → 新 scope，独立记录，untested
```

**这两条不是重复，是同一机制的两个域。**

**第二层：因子层**（决定「要不要重算」）

```
候选因子 → 算 code_hash
              ↓
      库里有同 hash 吗？
              ├ 有 → 完全一样，连算都不用算
              └ 无 → 算与其他因子的值相关性
                      ├ max|ρ| ≥ 0.5 → 冗余，判 high_corr，不入库
                      └ 否则 → 新因子
```

**两层分开的理由**（`05 §3.2`）：

| | 判断什么 | 键 |
|---|---|---|
| 机制层 | 这个**研究方向**试过吗 | `mechanism_id` + `scope` |
| 因子层 | 这个**具体实现**是新的吗 | `code_hash` + 值相关性 |

**同一个 `mechanism_id` 下可以有多个不同因子**（不同实现测同一件事）；**同一个因子也可能被复用到不同机制**（少见但可能）。

### 策略是第三层，现在不存在

```
机制    经济逻辑          ivol_puzzle：特质波动率风险未被补偿
  ↓
因子    可计算的量        20日特质波动率，截面排序
  ↓
策略    怎么用它          月度调仓、做空最高 20%、等权
```

**同一因子可以构成多个策略**，而**策略的重复判据完全不同**：

| 层 | 重复判据 | 参数 |
|---|---|---|
| 因子 | 值相关性 | 无 |
| **策略** | **因子组合 + 参数**相似 | 调仓频率、持仓数、加权、成本假设 |

```python
StrategyScope = {
    "rebalance": "monthly",
    "n_holdings": 50,
    "weighting": "equal",
    "cost_bps": 20,
    "long_short": True,
}
```

**这套东西现在一行都没有**——`design/beta-factor-evaluation` 只到「信号」层，没有组合与调仓。**在它被造出来之前，不要为它设计 scope。**

### 因此要加的两个字段

| 字段 | 类型 | 用途 | 何时读 |
|---|---|---|---|
| `regime_note` | TEXT | 结论随市场状态变化的边界 | 详情页 / 模型看到结论后 |
| `layer` | TEXT | `alpha` / `beta` / `both` | 检索时过滤 |

`layer` 来自 `design/beta-factor-evaluation` 的结论：一个机制可能产出截面因子，也可能产出择时信号，而**两者的评价指标完全不同**。检索时若不区分，会把 IC 结论拿去判断择时信号。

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

### 场景 1 · 挖矿前（避坑 + 指路）

```python
def for_mining(theme: str, scope: Scope, tags: tuple[str, ...], k: int = 5) -> list[Mechanism]:
```

**不是单一排序，是固定配比**：

```python
def for_mining(theme, scope, tags, k=5):
    rows = index.by_theme(theme)

    verified = [m for m in rows if m.status_for(scope) == "verified"]
    open_    = [m for m in rows if m.status_for(scope) in {"inconclusive", "untested"}]
    refuted  = [m for m in rows if m.status_for(scope) == "refuted"]

    # 2 条可用/接近可用，1 条未试，2 条避坑 —— 前三条在给方向
    return (verified[:2] + open_[:1] + refuted[:2])[:k]
```

**为什么不是「refuted 优先」**：5 条全给 refuted，模型知道了不能走哪，**但不知道能走哪**。缩小搜索空间是必要的，不充分。

### 场景 2 · 假设卡住时（找相似）

```python
def similar(claim_text: str, k: int = 3) -> list[Mechanism]:
```

**这一层才需要语义**。但 60–80 条语料不值得引入向量库：先用关键词初筛，只在候选 >20 条时才上 embedding。

### 场景 3 · 问答

与场景 2 相同，只是不限定主题。

### 渲染：三段，语气随 scope 匹配度变化

`04 §8.4` 的结论：**措辞的强度应当由 scope 是否匹配决定**，而不是统一用「禁止」。

```
Already tested under the same conditions (do not repeat):
- vol_shock_vs_baseline  [refuted, csi300/5d] 6 tests, 5 windows, signs unstable
                                → ratio variants exhausted; use the LEVEL instead

Tested elsewhere — may not apply to your target:
- ivol_puzzle            [refuted on csi500/20d] ICS -0.0114
                                → your target is csi300/5d; this does not settle it

Last round: 「20日 Parkinson 波幅 / 收盘波幅」→ IC -0.0039, refuted at 88 sessions
The reasoning was that range variance reflects inventory noise rather than
information. Do you agree with that inference before proposing again?
```

**三段的语气不同，因为可信度不同**：

| 段 | 条件 | 语气 |
|---|---|---|
| 一 | 同 universe、同 horizon、样本重叠 | **硬禁止**（"do not repeat"） |
| 二 | scope 不匹配 | **软提示**（"may not apply"） |
| 三 | 上一轮 | **要求判断**（"do you agree"） |

第三段抄自 QuantaAlpha 的 `focus on the last one ... to see if you agree`：它不要求回避，要求**批判性继承**——比「不要重复」更能触发推理。

**约 130 tokens**（比两段式多 20，因为多了 scope 标注）。这个成本换来的是：模型知道哪些禁令是绝对的、哪些只是参考。

### 一个被推翻的假设

本节初稿把 `refuted` 一律当作「不要重复」。读完 `04` 的源码分析后改了：**同条件下禁止是数据支持的，跨条件禁止是没有依据的**——把后者也写成禁令，等于让模型放弃一个可能成立的方向。

### 配比与预算的取舍

| 配比 | tokens | 效果 |
|---|---|---|
| 5 条全 refuted | ~70 | 知道避开什么，不知道去哪 |
| **2 + 1 + 2** | **~110** | **知道两边** |
| 5 条全详情 | ~350 | 超预算，只能偶尔带，等于不带 |

**110 tokens 是可接受的每轮成本上限**——它大约是 propose system prompt 的三分之一。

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

## 6. 正向指引：拒绝之外还需要指路

只回答「不要什么」是不够的。

```
20 条全 refuted → 检索告诉模型「这 5 个方向别试」
                → 模型知道避开 5 条路
                → 但剩下的路怎么走，它仍然随机
```

**缩小搜索空间是必要的，不充分。** 一个只会说「不」的知识库，模型在剩余空间里仍然靠猜。

### 6.1 三个来源，关键在于失败也含信息

**① 从失败里提取边界**

```
vol_shock_baseline  refuted  6 次测试，5 个窗口，符号跳变
```

表面结论是「不成立」，实际信息更多：

> 这个机制对窗口选择极度敏感，说明它不是一个稳定信号，**但波动率本身未必无效——可能错在用「比率」，而不是用「水平」。**

**指引**：换变量，不是换窗口。

**② 从「接近成功」里提取**

```
downside_asymmetry  IC +0.0232 / +0.0218   两次，90 个交易日
```

现有门槛是 `ic_mean > 0.02`。**它过了 0.02，只是 t 值不够**。

**这已经是本批最好的信号**，但设计里它和 IC -0.0345 的机制躺在同一档。

**指引**：扩样本，而不是换方向。

**③ 从文献里提取（现在完全没有入口）**

`overnight_intraday_decomp` 和 `range_vs_close` 都被 refuted，但写样例时发现：

```
Lou, Polk, Skouras (2019) 讲的是隔夜「收益」，我们用了隔夜「方差」
Parkinson (1980) 讲的是波动率「估计效率」，我们当预测信号用了
```

**这两条不是「机制无效」，是「转译错了」。**

**这是最值钱的指引**——`verified` 的机制靠实测得到，而「原文说什么、我们错在哪」只能靠人工研究。

### 6.2 因此 `next_step` 不是可选字段

```python
{
    "id": "downside_asymmetry",
    "status": "inconclusive",
    "next_step": "扩到 csi500 + 2020-2026（约 1400 日），保持 20d 窗口不变",
}
```

```python
{
    "id": "vol_shock_vs_baseline",
    "status": "refuted",
    "next_step": "窗口变体已穷尽，不要再试比率形式；若要继续，改用波动率绝对水平",
}
```

**refuted 的机制有了 `next_step`，就从「死胡同」变成「此路不通，但旁边有路」。**

**校验要求**：`status == "refuted"` 时 `next_step` 必填，且**不得是模板话**。写「再想想别的」等于没写——它必须指出**具体换什么变量、换样本、还是承认需要原文**。

### 6.3 现实的限制

补完之后，「Pursue」段的实际内容取决于有多少条非 refuted：

| 来源 | 现在有几条 |
|---|---|
| `verified` | **0** |
| `inconclusive` | **1**（`downside_asymmetry`） |
| 文献未验证 | **0**（入口还没有） |
| 带 `next_step` 的 refuted | **0**（字段刚加） |

**所以 `next_step` 是把「失败」转成「方向」的唯一途径**，在 `verified` 出现之前，`Pursue` 段几乎完全由它撑起。

而「文献未验证」那部分**必须等人工入口做出来才有内容**，它现在是空的。

## 7. 这个知识库特有的两个问题

### 7.1 时效衰减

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

### 7.2 冲突检测

同一机制在不同 scope 下结论相反是**正常的**，但必须显式：

```
ivol_puzzle
├ csi300 / 5d  → refuted
└ csi500 / 5d  → verified      ← 不是矛盾，是边界
```

**如果同一 scope 下同时出现 `verified` 和 `refuted` 且样本量相当，那是数据问题或代码问题**，应该告警，而不是静默选一个。

## 8. 存储位置与团队共享

前面的章节都在讲「存什么、怎么取」，没讲**存到哪、谁能读**。设计默认了单机单用户，这个默认在多人的场景下不成立。

### 8.1 三层知识的共享需求根本不同

| 层 | 变更频率 | 谁改 | 要人审吗 | 量级 |
|---|---|---|---|---|
| **机制库** | 低（周/月） | **人**写 | **必须审** | 几十条 |
| **artifact（结论）** | 高（每次运行） | 自动 | 否 | 上千条 |
| **因子代码** | 高 | 自动 | 否 | 与 artifact 同量 |

**差异大到不能用一种方式同步。**

### 8.2 机制库进 git

这是三层里**唯一需要评审**的，也是唯一适合版本控制的——几十条、人工写、每条都是学术判断（`claim` + `reference`）。

现在它是 `agent/src/factor_mining/mechanisms.py` 里的 Python 元组：

```python
MECHANISMS: tuple[Mechanism, ...] = (Mechanism(id="ivol_puzzle", ...), ...)
```

**改一条机制要改代码、跑测试、发版。** 但这是**知识**，不是代码——它应该能被非程序员编辑和评审。

改为：

```
mechanisms/
  volatility/
    ivol_puzzle.yaml
    vol_shock_vs_baseline.yaml
    ...
agent/src/factor_mining/mechanisms.py   # 只留加载器 + 校验
```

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

**收益**：

| 能力 | 怎么来 |
|---|---|
| 团队共享 | `git pull` |
| 审核 | PR |
| **冲突可见** | 两人改同一条会冲突，而不是静默覆盖 |
| 历史与争论 | `git log` + PR 评论 |

**保留 Python 内置常量作为 fallback**：目录不存在时用内置的 6 条，保证向后兼容和老版本可用。

### 8.3 artifact 也进 git，但换个格式

**本节初稿写的是「artifact 不进 git，因为 SQLite 是二进制」。修正了：二进制不行，但 JSONL 可以。**

SQLite 进 git 有三个硬问题：

| 问题 | 后果 |
|---|---|
| 二进制文件 | **无法 diff**，每次提交都是「整个文件变了」 |
| 无法 merge | 两人同时写 → 必须选一方，另一方的工作丢失 |
| 页式存储 | 一个字节变化重写整页，仓库迅速膨胀 |

**换成 JSONL 之后，这些问题全部消失**——一条 revision 一行，天然 append-only：

```jsonl
{"revision_id":"r1","artifact_id":"a1","mechanism_id":"ivol_puzzle","verification_status":"refuted","evidence":[{"ic_mean":-0.0345}],"created_at":"2026-11-29T10:12:00"}
{"revision_id":"r2","artifact_id":"a1","mechanism_id":"ivol_puzzle","verification_status":"refuted","evidence":[{"ic_mean":-0.0121}],"created_at":"2026-11-30T09:03:00"}
```

**git diff 出来就是一行新增。** 可读、可审、可 merge。

**体积**（实测外推）：1.2KB/条，每年 5000 条约 **5.8MB**，压缩后更小。

```
research/
├── mechanisms/<theme>/<id>.yaml    一机制一文件
└── revisions/<YYYY-MM>.jsonl       按月分文件
```

**为什么按月切分**：单文件几万行后 diff 变慢、冲突概率上升；按月切分后同一时刻通常只有一个月在写。

### 8.4 同步协议：本地缓存 + 主动同步

**不每次提交**，而是批量：

```
本地 SQLite（工作区，快）  →  导出  →  JSONL/YAML  →  commit + push
```

| 时机 | 说明 |
|---|---|
| 挖矿结束后 | 一批 3–6 条，一个 commit |
| 人工改机制后 | 手动 `research sync` |
| 定时（可选） | 每天一次兜底 |

```bash
vibe-trading research sync       # 导出 + commit + pull --rebase + push
vibe-trading research import     # 只导入
```

**commit message 自动生成**，一次挖矿一条，而不是一条假设一条：

```
research: 5 revisions from mining job 391a79e2

- ivol_puzzle        refuted       IC -0.0345
- vol_shock_baseline refuted       IC -0.0182
- downside_asymmetry inconclusive  IC +0.0232
```

**幂等的前提**：`revision_id` 必须**由客户端生成**（uuid），不能是数据库自增。这样导入时「存在即跳过」，可以在每次 `pull` 后无条件调用。

### 8.5 冲突：只有一种情况需要人

| 场景 | 是否冲突 |
|---|---|
| 两人各自挖矿，各写各的 revision | ❌ 不同 uuid，同文件不同行 |
| A 挖矿，B pull，B 再挖矿 | ❌ |
| **A 和 B 同时改同一条机制的状态** | ✅ **冲突** |

**第三种恰好是最需要人的那一种**——「这个机制到底算 refuted 还是 verified」本来就该讨论。

**git 的行为是对的**：

```diff
<<<<<<< HEAD
status: refuted
=======
status: verified
>>>>>>> origin/main
```

**它把分歧摆出来，而不是静默选一个。** 这是共享文件或在线表格做不到的。

### 8.6 与在线表格（如飞书）的对比

| | git + JSONL | 在线多维表格 |
|---|---|---|
| 非程序员编辑 | ⚠️ 需要会 Markdown | ✅ 好 |
| diff / 历史 | ✅ 强 | ⚠️ 有，难审 |
| **冲突提示** | ✅ **显式** | ❌ 静默覆盖 |
| 离线可用 | ✅ | ❌ |
| 限流 | ❌ 无 | ⚠️ 有配额 |
| **artifact 自动写入** | ✅ 适合 | ❌ 不适合 |
| 服务端 | ❌ **不需要** | ❌ 需要 |
| 数据主权 | ✅ 完全自有 | ⚠️ 第三方 |

**推荐 git 方案**，唯一的理由是最后两行：

> **artifact 是机器自动产生的，在线表格是为人手动操作设计的。** 把机器生成的数据塞进一个有配额、为人工输入优化的系统，是在错误的地方引入复杂度。

**机制库那一层如果是非程序员维护，可以让在线表格做编辑入口、定时导出为 YAML 提交 git**——但那是可选的中间层，不是必需的基础设施。

### 8.7 因子代码跟着 artifact 走

`05 §3.2` 已定：代码文本存进 `evidence`，1.4KB/个。**这样 artifact 一旦同步，代码跟着走**，不依赖任何 run 目录。

这也是「artifact 自包含」这个决定的第二个收益——第一个是不怕删目录，第二个是不怕换机器。

### 8.8 必须补上的一维：`data_version`

**同一个机制，两个人会得出不同的 IC**：

```
A 的本地仓：2024-01-02 .. 2026-11-27
B 的本地仓：2024-01-02 .. 2026-12-15
```

**同 `universe`、同 `horizon`，IC 会不同。** 没有数据版本标识，两个人会为「同一个结论」争论，其实数据不同。

```python
scope = {
    "universe": "csi300",
    "horizon": 5,
    "period": ("2024-01-02", "2026-11-27"),
    "data_version": "...",      # 新增：仓库快照标识
}
```

`data_version` 可以是 `daily_kline` 的 `(partitions, latest, rows)` 三元组的哈希——**不需要完整数据指纹，只需要能区分「是不是同一份」**。

**这是 `§2` 的 scope 设计漏掉的一维。**

### 8.9 「A 搜过了」的正确语义

这是共享时最容易被误解的地方。

假设 A 测了 `downside_asymmetry`，结果 `inconclusive`（90 个交易日样本不足）。B 看到这条记录，应该怎么办？

| 错误理解 | 正确理解 |
|---|---|
| 「这个方向死了，别试」 | 「这个方向有 2 次测试，样本都不足」 |
| 直接跳过 | **换更长样本重试** |

**所以共享的不是「别搜了」这个结论，而是「已有什么证据、在什么条件下」。**

有了 scope，B 会看到：

```
downside_asymmetry
├ csi300 / 5d / 2024-01~2026-11  → inconclusive（90 会话，IC +0.023）
└ B 要跑 csi500 / 20d / 2020-2026 → 不匹配，可以试
```

**没有 scope，B 只看到「已测」，然后放弃一个可能成立的方向。**

### 8.10 `next_step` 需要协作补全

`02` 的 6 条机制都有 `next_step`。**这是最难写的字段**——要求写的人真的理解了失败原因。

自动流程写不出来：

```
A 测了 → 系统生成 artifact（status: refuted）
         ↓
       next_step 为空
         ↓
       需要人工补 —— 这恰恰是最有价值的部分
```

**所以共享不只是「读」，还有「协作补全」。** 建议 `next_step` 为空时，artifact 在页面上标「待补充」，像一个 todo 列表——**这样团队能看出知识库里哪些结论还没被消化**。

## 9. 与现状的差距

| 组件 | 现在 | 需要 |
|---|---|---|
| 存储 | artifact 表，扁平 | 加 `scope`，支持按 scope 查询 |
| 去重键 | `subject`（长句） | `mechanism_id`（短标识） |
| 状态 | 单值 `refuted` | 按 scope 计算 |
| 已有的 20 条 | 一假设一条 | 归并成 6 个机制 × 1 个 scope |
| 人工入口 | 无 | CLI + 三条校验 |
| 检索 | 无 | 三级过滤 + 70 token 渲染 |

## 10. 优先级判断

**这个知识库的价值不在于「记住」，在于「能说不要」。**

只记录成功因子的库是没用的——成功太少。实测：**20 条数据里 0 条 `verified`，20 条 `refuted`。**

所以第一优先级不是完整性，是：

> **让「这条路不通」在下一轮提案时可见，而且足够便宜（70 tokens）以至于每轮都带得起。**

如果为了完整性把每条机制的全文都带上，这个库永远不会被检索——因为太贵。**仓促的完整比有意的残缺更没用。**
