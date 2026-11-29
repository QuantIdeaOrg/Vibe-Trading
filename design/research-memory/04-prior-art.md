# 04 · 先行工作

2026-11-29 的调研。目的：这个方向是否已有可用的开源实现，我们的设计有哪些漏洞。

**结论先说**：方向是活跃前沿，有一篇论文（X-ALPHA）几乎逐条对应我们的需求；但**没有可直接使用的实现**，而且它们都缺我们已有的 `scope`。

## 1. 检索范围

```
关键词：量化因子知识库 / alpha factor library LLM
       LLM agent quantitative research memory mechanism library
       paper to hypothesis automated finance research agent
       FactorMiner / XALPHA / QuantaAlpha / AlphaMemo
覆盖：arXiv、GitHub、HAL、中文技术媒体
```

## 2. 四个核心对标

### 2.1 X-ALPHA — 港大 + GIM，arXiv 2607.08332

**最接近我们的设计**。它的核心是两种记忆：

> 外部**研报**的知识提供方向，自己**试错**的经验避免踩坑。

逐条对照：

| 我们的需求（`01`） | X-ALPHA 的做法 |
|---|---|
| 两类来源（文献 + 实验） | ✅ 研报记忆 + 经验记忆 |
| 机制（mechanism） | ✅ **archetype（原型）** |
| 归因 | ✅ **FAA**：Factor-to-Archetype Attribution，把成败因子追溯到原始机制 |
| `next_step` | ✅ 好坏反馈摘要，在**原型 / 世代 / 周期**三层更新 |
| 转译错误检测 | ✅ **三重对齐判官**：假设 ↔ 代码 ↔ 金融原理 |
| `scope` | ❌ 无显式建模 |

**三重对齐判官**这一项我们完全没有，而它正是我们踩过的坑：

> `overnight_intraday_decomp`：论文讲隔夜**收益**，代码算隔夜**方差**
> `range_vs_close`：文献讲波动率**估计效率**，代码当**收益预测**信号

我们在 `02` 里给这两条写了「先读原文」作为 `next_step`——**X-ALPHA 把这件事做成了自动检查**。

报告指标：IC 0.0619、IR 1.5368、AR 17.95%、AER 14.43%（CSI300）。

**开源**：未找到官方仓库。搜索结果中的 `refraction-ray/xalpha` 是同名但无关的基金回测库。

### 2.2 FactorMiner — 清华，KDD'26，arXiv 2602.14670

记忆内容与我们的 `next_step` 高度重合：

> 将历史挖掘试验提炼成可操作洞察（**成功模式和失败约束**），通过 **Ralph 循环**（检索 → 生成 → 评估 → **提炼**）迭代利用记忆先验引导探索。

它记录的东西长这样：

```
成功的挖掘模式
  成交额效率：Returns/Amount 平滑排序，与纯价格因子正交

失败的挖掘模式（禁止方向）
  VWAP 聚类：收盘价与 VWAP 简单偏离的变体，与现有因子相关性 >0.5
  数学等价陷阱：对数差分与除法构造的同质信号
```

**「数学等价陷阱」是 `mechanism_id` 去重抓不到的**——两个因子 id 不同、表达式不同，但数学等价。

论文报告：有记忆的效率是**无记忆的 3 倍**，IC 8.25%。

**开源**：官方未找到；社区实现 `demo234kun/FactorMiner`（自称"inspired by"论文）。

### 2.3 QuantaAlpha — 有开源，~1100★

`github.com/QuantaAlpha/QuantaAlpha`

> 将进化主体从「公式树」升级为**完整的因子挖掘轨迹**（假设 → 构建 → 实现 → 回测），经验可继承、可复用。

**必须先说清一点**：它的「方向」（`direction_id`）**不是持久化的知识**，而是每次运行开始时由 `generate_parallel_directions` 临时生成的。那段 prompt 全文 18 行，只有一句约束：

```yaml
1) Diversity: directions must differ in data signals, time horizons, or reasoning frameworks.
```

**没有一句提到历史。** 所以它做的是「单次运行内 N 个方向彼此正交」，**不做「跨运行不重复研究方向」**——后者是我们机制层要解决的问题，它从未面对。

它记录「搜索过什么」靠四层（详见 §7、§8）：表达式 MD5 主键、`FactorRegulator` 的子树匹配与复杂度上限、知识库的图/向量、轨迹池。

它的冗余管控比我们细：

> 传统方法「仅能过滤数值高度相关的因子，**无法识别核心逻辑一致、仅数学表达不同的结构性冗余**」。

指标：CSI300 IC 0.1501 / RankIC 0.1465 / ARR 27.75% / MDD 7.98%。

正在做 QuantaAlpha-claw，明确提到「**持久化因子记忆 · 血统可追踪**」，与我们 `03` 的 revision 链同构。

### 2.4 其它

| 项目 | 亮点 | 开源 |
|---|---|---|
| **AlphaMemo**（HAL hal-05641856） | Structured Search-Process Memory for alpha mining agents | 论文 |
| **loopera**（~550★） | 「自动提假设、验因子，**沉淀可复用的投研记忆**」 | ✅ |
| **Money-Agent** | GraphRAG + RAPTOR 层次检索 + Milvus 语义去重 + 6 大因子库 | ✅ |
| **WikiAlpha**（factor-mining-showcase） | 340 因子 / 113 族包 + Web 控制台 + 因子库页面 | ✅ |
| **CogAlpha**（ACL'26 Oral） | 7 层 21 agent，代码级进化 | 论文 |
| **HARLA**（中科院计算所） | LLM 采样 + 进化算法两阶段协同 | 论文 |

## 3. 我们缺的四个机制

`03` 的结构是完整的，但少了四件具体的东西。**它们都不是设计缺陷，而是我们还没想到的实现细节。**

### ① Refine 步（FactorMiner）

我们现在是：

```
propose → generate → evaluate → [job 结束] → 批量写入记忆
```

FactorMiner 是：

```
检索 → 生成 → 评估 → **提炼回记忆** → 下一轮检索
```

**差别**：我们的记忆在这一轮内不可用，要等任务结束。**第二轮读不到第一轮学到的东西。**

### ② 结构性冗余检查（QuantaAlpha / FactorMiner）

我们只有 `mechanism_id`。它抓不到：

- 数学等价但写法不同（`log(a)-log(b)` vs `a/b`）
- 核心逻辑一致、仅窗口或表达式不同

`02` 的样例里 `vol_shock_vs_baseline` 吸收了 6 条 alias，那是**人工归并**的结果。自动去重还需要一层。

### ③ FAA 归因（X-ALPHA）

我们让模型**写入时选** `mechanism_id`。X-ALPHA 是**评估后反向归因**。

差别在出错时的表现：模型选的 id 可能和因子实际测的东西不一致，而**这恰好是那两条转译错误的成因**。

### ④ 三重对齐判官（X-ALPHA）

```
假设说的  ↔  代码做的  ↔  金融原理
```

三者不一致就拒绝或返修。**价值最高**，因为它直接解决我们已经踩过的坑，而且我们有现成的训练样本（那两条转译错误）。

## 4. 我们独有的一件事

**`scope`（universe / horizon / period）显式建模。**

X-ALPHA、FactorMiner、QuantaAlpha **都没有**。它们的记忆是全局的：一个机制失败就整体标记失败。

我们的 `03` 区分了：

```
「在 csi300 / 5d / 2024-2026 上失败」
≠「在任何地方都失败」
```

**这是不宜直接套用现成实现的主要理由**——它们的记忆结构比我们粗，套进去要改。

## 5. 结论

**不 fork。** 三个理由：

1. 它们的输入是「研究方向文本 → 因子」，我们是「对话 + 本地 11 个数据集 + 20 条历史」，集成成本高于重写记忆层
2. 我们的 `scope` 比它们细，套用要改它们的记忆结构
3. FactorMiner / X-ALPHA **无官方代码**，社区实现质量未知

**要做的是：补四个机制，保留 `scope`。**

优先级：

| 顺序 | 补什么 | 出处 | 工作量 | 为什么这个顺序 |
|---|---|---|---|---|
| 1 | Refine 步 | FactorMiner | 小 | 改循环，不动数据结构 |
| 2 | 结构性冗余 | QuantaAlpha | 中 | 需要相关性 + 表达式归一 |
| 3 | FAA 归因 | X-ALPHA | 中 | 一次 LLM 调用 |
| 4 | 三重对齐判官 | X-ALPHA | 中 | **价值最高，放最后是因为依赖 3** |

第 4 项依赖 FAA：判官要判断「假设 ↔ 代码」是否一致，前提是先知道假设说的是什么机制。

## 6. 一个必须提的警示

FinLab 用 FactorMiner 的方法实测**台股**：

> 最终版首发年化 32.8%、重跑 26.6%，**三项稳健性验证都没过**

论文报告的 IC 8.25%、X-ALPHA 的 IR 1.5368、QuantaAlpha 的 IC 0.1501——**独立复现时普遍打折**。

结合我们自己的数据（20 条全 refuted，IC 在 ±0.035，**0 条 verified**），有两种解释：

| 解释 | 含义 |
|---|---|
| 我们的方法差 | 应该照抄论文的做法 |
| **A 股 csi300 的截面 alpha 已被挖干净** | 方法改进的边际收益有限 |

**我倾向第二种**，理由是我们的 IC 分布（-0.0345 ~ +0.0232）不像随机噪声，更像「真实但极弱的信号，被交易成本吃掉」。

**如果是第二种，记忆的价值反而更大**：如果有效因子本来就少，那么「不重复试已经失败的路」比「更聪明地生成」收益更高。

这也解释了为什么 `03 §9` 把优先级定在「能说不要」，而不是「能生成更好的」。

## 7. 代码层的去重管线（读源码所得）

三个仓库里只有 FactorMiner 和 QuantaAlpha 有可读代码，loopera 只有文档。它们的去重分四层，每层的做法不同。

### 7.1 指纹：判断「是不是同一个」

| 方法 | 实现 | 代价 | 抓得住 |
|---|---|---|---|
| 表达式 MD5 主键 | QuantaAlpha `factor_id` | 极低 | 完全相同 |
| 算子组合模板 | FactorMiner `_template()` | 极低 | 同族 |
| **语法树公共子树** | **QuantaAlpha `FactorRegulator`** | **低** | **结构相似** |
| 因子值相关性 | FactorMiner `correlation()` | **高**（O(N×M)） | 实际等价 |
| 向量/语义 | QuantaAlpha `knowledge/vector_base.py` | 中 | 描述相似 |
| 图结构 | QuantaAlpha `knowledge/graph.py` | 中 | 组件复用 |

### 补记：QuantaAlpha 的结构去重（此前判断有误）

本文初稿说 QuantaAlpha「只做 MD5 完全相同去重」。读 `factors/regulator/factor_regulator.py` 后修正：它有一个专门的监管器，**判据是表达式语法树的最大公共子树**。

```python
duplicated_subtree_size, duplicated_subtree, matched_alpha = match_alphazoo(
    expression, self.alphazoo
)
```

五道准入条件：

```python
cond1 = duplicated_subtree_size <= duplication_threshold      # 默认 8 个节点
cond2 = -np.log(1 - free_args_ratio) < 0.693                 # 自由参数占比 < 0.5
cond3 = -np.log(1 - unique_vars_ratio) < 0.693               # 唯一变量占比 < 0.5
cond4 = symbol_length <= symbol_length_threshold             # 符号长度
cond5 = num_base_features <= base_features_threshold         # 原始特征数
```

后四条对应论文的复杂度正则 `R_g(f,h) = α₁·SL + α₂·PC + α₃·ER`，**作用是防过拟合，不是去重**。

**关键限制：这套方法依赖「因子是表达式」。** 详见 `05 §6.1`——我们的因子是 Python 函数，同一计算有无数种写法，语法树不是稳定指纹。因此子树匹配我们能抄的只有后半部分（复杂度上限），去重只能靠因子值。

算子指纹是十行代码：

```python
def _template(formula: str) -> str:
    ops = [m for m in re.findall(r"[A-Z][A-Za-z]+", formula) if m in OPERATORS]
    return "+".join(sorted(set(ops))) if ops else "raw"
```

`Rank(TsMean(close)) / Std(returns)` → `"Rank+Std+TsMean"`。不比数值，只比用了哪些算子。

值相关性最可靠，但最贵：

```python
def correlation(a: Signal, b: Signal) -> float:
    """时间平均截面 Spearman（ρ）。"""
    per_t = spearman_per_t(a.values, b.values)   # 每个时点一次截面秩相关
    return float(np.mean(per_t))                 # 跨时间平均
```

### 7.2 准入：两道门，顺序是设计

```python
c.ic = ic(sig, target)
c.passed_ic   = abs(c.ic) >= tau        # tau = 0.03~0.04
c.max_corr = _corr_with_library(sig, library)[0]
c.passed_corr = c.max_corr < theta      # theta = 0.5
```

**先算 IC（便宜），通过了才算相关性（贵）。** `theta = 0.5` 的含义是：与库内任何因子相关性超 0.5 即视为冗余，无论 IC 多高。

### 7.3 替换：库满了靠竞争，不是扩容

```python
k_lib = 40                 # 目标库规模，固定
replace_min_ic = 0.10      # 新因子 IC 必须 ≥ 0.10 才触发替换
replace_ic_ratio = 1.3     # 且 ≥ 1.3 × 被顶替因子
```

拒绝原因分三种，因为后续处理不同：

```python
rejected_reason: str = ""       # 'low_ic' | 'high_corr' | 'corr_replace'
replaced_id: Optional[str] = None
```

### 7.4 历史：记模式，不记实例

| 项目 | 存什么 | 上限 |
|---|---|---|
| FactorMiner | patterns / forbidden / insights / library_state | 20 / 20 / 10 |
| QuantaAlpha | 成功任务→知识字典 + 失败任务集合 | — |
| loopera（无代码） | 成功 / 失败 / **相似构造** / **未完成线索** | — |

**存储上限 20，渲染上限 8**——库变大时 prompt 不变大。

**失败优先于成功**：

```python
# 同一 pattern 既在 patterns 又在 forbidden → 优先 forbidden
for k in list(by_key.keys()):
    if k in fk:
        by_key.pop(k)
```

### 7.5 一处我们没做的判断

FactorMiner 除了 IC 均值，还算「每个截面上是否显著」：

```python
def ave_abs_p(sig, target) -> float:
    t_stat = per_t * np.sqrt((n_assets - 2) / np.maximum(1e-12, 1.0 - per_t ** 2))
    p = 2.0 * (1.0 - _st.t.cdf(np.abs(t_stat), df=n_assets - 2))
    return float(np.mean(p))
```

它能区分：IC 均值 0.02 且每个时点都不显著（噪声），与 IC 均值 0.02 但多数时点显著（弱而真实）。我们只有对时间序列做的 `t_stat`。

## 8. LLM 级的防重复（这是关键，不是代码去重）

数值去重只在**候选生成之后**起作用。能否让模型**一开始就不去想**那些方向，是 prompt 层面的事。三家做法差别很大。

### 8.1 三个层次

| 层次 | 做法 | 效果 |
|---|---|---|
| **列表式** | 把试过的列出来，让它别重复 | 弱，长列表会被忽略 |
| **对比式** | 成功与失败**配对**呈现 | 中，能归纳规律 |
| **指令式** | 显式说「聚焦哪条」「仅供参考自行判断」 | **强，改变推理方式** |

### 8.2 FactorMiner 停在第一层

prompt 全部内容：

```python
system = (
    "你是量化因子研究员。请用 FactorMiner 算子词汇生成公式化 alpha 因子。"
    f"可用算子: {', '.join(list_operators())}。"
    "每行一个公式，不要额外解释。"
)
user = f"{prior_text}\n请生成 {n} 个候选因子公式。"
```

`prior_text` 是 `to_prior_text()` 的输出：

```
[经验记忆先验]
推荐方向(高成功):
  - Rank+Std: ... (成功率 high)
禁忌方向(高相关):
  - Rank+TsMean: 与因子 f_0037 相关 0.62
战略洞察:
  - ...
```

**没有任何额外指令**，全靠文本。而且兜底路径**完全无视记忆**——LLM 调用失败就随机生成，可能立刻撞上被禁的方向：

```python
return [self._gen(depth=3) for _ in range(n)]
```

### 8.3 QuantaAlpha 到了第三层

**① 滚动窗口，不是全量**

```python
def render_hypothesis_and_feedback(prompt_dict, trace, history_limit=DEFAULT_HISTORY_LIMIT):
    limited_trace.hist = trace.hist[-history_limit:]   # 只取最近 N 轮
```

**② 显式指定看哪一条**（`proposal.yaml`）

```
The former hypothesis and the corresponding feedbacks are as follows
(focus on the last one & the new hypothesis that it provides
 and reasoning to see if you agree):
```

这一句做了三件事：不让模型从历史里自己找重点；把注意力引向上一轮做了什么调整；**要求批判性继承，而不是简单回避**。

「你同意不同意上一轮的推理」比「不要重复」有效得多——它触发推理，而非检索。

**③ RAG 免责声明**

```
**Note:** The provided RAG is for reference only.
You must carefully assess whether the RAG aligns with the {{targets}}.
If it does not, it should not be used. Exercise caution and make your own judgment.
```

检索到的知识**不是命令，是参考**。

**④ 第一轮明确说「没有历史」**

```
{% if hypothesis_and_feedback|length == 0 %}
It is the first round of hypothesis generation. The user has no hypothesis
on this scenario yet.
```

防止模型凭空编造「上一轮说过什么」。

**⑤ 要求场景化知识**

```
explain in the context of the specific scenario to build up domain knowledge
in the specific field rather than general knowledge
```

防止记忆退化成「动量通常有效」这类废话。

**⑥ 三类检索分别限量**

```python
queried = self.former_trace_query(..., v2_query_former_trace_limit, ...)
queried = self.component_query(..., v2_query_component_limit, ...)
queried = self.error_query(..., v2_query_error_limit, ...)
```

成功轨迹 / 可复用组件 / 错误节点，各有独立配额。

**⑦ 失败挂在成功旁边**

```python
v2_add_fail_attempt_to_latest_successful_execution
```

不单列失败清单，而是把失败尝试附加到最近一次成功执行上，形成「这样做成了，但那样做失败了」的对照。**这是对比式的实现。**

### 8.4 一个反直觉的结论：语气取决于有没有 scope

| | 措辞 | 隐含假设 |
|---|---|---|
| FactorMiner | 「禁忌方向」 | 记忆是**权威**，不可违反 |
| QuantaAlpha | 「仅供参考，自行判断」 | 记忆是**线索**，可能不适用 |

**两个都对，因为它们的记忆可信度不同。**

- FactorMiner 的 `forbidden` 语义是「与现库相关性 > 0.5」——**与 universe 无关**，硬禁止成立
- QuantaAlpha 的知识是代码错误——**换场景就失效**，必须让模型判断

**我们的 `refuted` 介于两者之间**：「在 csi300/5d 上 IC 不达标」——同条件下硬禁止，换条件必须软提示。

**这是 `03` 的 `scope` 设计第一次显出必要性**：它决定了 prompt 用哪种语气，而不只是检索时的一个过滤条件。

### 8.5 因此 `PROPOSE_USER` 需要三段不同语气

现在的写法是单一语气：

```
Already in the zoo (do not re-propose these mechanisms):
{existing}
```

应为：

```
Already tested under the same conditions (do not repeat):
- vol_shock_vs_baseline [refuted] 6 tests, signs unstable across 5 windows

Tested elsewhere; may not apply to your target:
- ivol_puzzle [refuted on csi500/20d] — your target is csi300/5d

Previous round: 「20日 Parkinson 波幅…」→ IC -0.0039, refuted.
The reasoning was X. Consider whether you agree before proposing again.
```

**三段的语气不同，因为可信度不同。** 第三段对应 QuantaAlpha 的「see if you agree」——不要求回避，要求判断。
