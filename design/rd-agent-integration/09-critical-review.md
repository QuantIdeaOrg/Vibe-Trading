# 09 · 批判性审视：这套设计是否站得住

> 前 8 篇回答"做什么、怎么做"。本文反过来问：**这些前提成立吗？内部一致吗？**
>
> 结论先说：**有 3 个前提未验证，其中一个可能让整个方案的价值大打折扣；另有 4 处内部逻辑不一致。**

## 0. 问题清单（按严重度）

| 级 | # | 问题 | 性质 |
|---|---|---|---|
| **A** | A1 | **本地仓新采的数据，因子层完全看不到** | 价值上限 |
| **A** | A2 | DSL vs 直接写 `.py` 未做对比 | 方案选型 |
| **A** | A3 | 成本模型缺失，且优化方向可能错 | 可行性 |
| **B** | B1 | `mutate` 与 `transform` 触发区间重叠 | 逻辑冲突 |
| **B** | B2 | `07` 与 `08` 是两套并行机制，无统一执行层 | 架构 |
| **B** | B3 | 未区分粗筛与精评 | 成本 |
| **C** | C1 | P2 验收标准错位（验编译器 ≠ 验生成成功率） | 验收 |
| **C** | C2 | 失败退出的产出形态未定义 | 完整性 |
| **C** | C3 | 前端中断/恢复未设计 | 完整性 |
| **C** | C4 | 多循环并行的编排未设计 | 扩展性 |
| **D** | D1 | `research_lab` 的超时是否支持长任务 | 待确认 |

---

## A1 · 最严重：采了数据，因子层看不见

### 事实

本地仓已经采了 11 个数据集，其中三个是**价格之外的增量信息**：

| 数据集 | 内容 | 行数 |
|---|---|---|
| `moneyflow` | 16 档买卖分解（大/中/小单 × 买/卖） | 364 万 |
| `dragon_tiger` | 龙虎榜上榜明细 | 5.9 万 |
| `block_trades` | 大宗交易（含折价率） | 10 万 |
| `lockup_expiry` | 限售解禁事件 | 7,438 |

而因子 `panel` 里有什么？实测（`src/factors/zoo/fundamental/*.py`）：

```
价格：open high low close volume vwap amount
基本面：fund:roe fund:roa fund:revenue_growth fund:operating_income
        fund:revenue fund:leverage fund:gross_profitability fund:cfo
        fund:capex fund:shares_diluted fund:net_income fund:earnings_growth
        fund:total_assets fund:cash fund:total_equity fund:asset_growth
        fund:accruals
估值：val:ps_ttm val:pb val:dv_ttm
分组：sector
```

**`moneyflow` / `dragon_tiger` / `block_trades` 一个都不在。**

### 后果

这直接决定了 DSL 的价值上限：

```
DSL 能表达的字段 = panel 里的字段 = 价格 + 基本面
现有 zoo 已覆盖    = 429 个因子（alpha101 101 + gtja191 191 + qlib158 147 + ...）
```

**两者高度重叠。** 用 DSL 重新挖掘价格类因子，大概率产出的是这 429 个的变体——换个窗口、换个算子组合，相关性 > 0.9。

而真正可能有增量价值的，恰恰是**资金流分层、龙虎榜席位、大宗折价**这些本地仓独有的数据。**但它们不在 panel 里，DSL 和 `.py` 都用不了。**

### 结论

`03` 用大量篇幅论证 DSL 的语法、算子、覆盖率，但**即使 DSL 完美工作，能挖的空间也已经很小**。

**这应该排在 P1 之前**：把本地仓数据接入 panel，才是让 factor_mining 有意义的先决条件。

具体做法：`Registry.build_caliber_panel`（或等价的 panel 构造处）增加本地仓数据源，字段命名沿用现有约定：

```
mf:buy_lg mf:sell_lg mf:buy_elg mf:sell_elg mf:main_net   ← moneyflow
dt:net_buy dt:is_listed                                   ← dragon_tiger
bt:discount bt:deal_amount                                ← block_trades 按日聚合
```

**先有数据，再谈挖掘。**

---

## A2 · DSL 与「直接写 .py」未做对比

> **✅ 已由 P0b 解决（2026-11-29）**：`03 §7.0.1` 实测 10 个假设，
> `.py` 直写一次通过率 **9/10 = 90%**，一次修复后 **100%**，平均 1.1 次调用、6.1 秒。
> 唯一失败源于契约细节（`sector` 要用 `requires_sector` 而非 `columns_required`），
> 不是能力问题。
>
> **结论：取消 P2 的 DSL 编译器（500–800 行）。** 下面保留原始论证，因为
> "先测再选"这个方法本身值得记录——如果直接按原计划开工，这笔钱会白花。

### 事实

| 项 | 数值 |
|---|---|
| 现有手工 `.py` 因子 | **429 个**（alpha101 101 / gtja191 191 / qlib158 147 / fundamental 21 / academic 11） |
| 模板统一度 | 高（`ALPHA_ID` + `__alpha_meta__` + `compute(panel)`） |
| AST 闸门 | 已存在且有效（`tests/factors/test_alpha_purity.py`） |

**429 个因子的存在本身就证明"人工写 .py"这条路是通的**，且模板稳定到可以 few-shot。

### 两条路的成本对比

| | DSL 编译 | 直接写 `.py` |
|---|---|---|
| 新增代码 | 编译器 500–800 行 | **0**（复用模板） |
| few-shot 示例 | 需新写 | **429 个现成** |
| LLM 失败模式 | 语法错 / 未知算子 | 缩进错 / 字段名错 / 用了禁用模块 |
| 失败可定位 | 编译器给字符位置 | AST 报错也给行号 |
| 语义保障 | 算子白名单 | AST 白名单（同样限制在 `base.py`） |
| 过闸门 | 由构造保证 | 需验证（但有闸门兜底） |

### 关键质疑

`03 §5` 的首条理由是「**编译器保证产物一定通过 AST 闸门**」。但：

- AST 闸门已经只允许 `pandas/numpy/scipy/typing/math` + `src.factors.base`
- 也就是说，**闸门本身已经把"能用的算子"限制住了**
- DSL 的算子白名单与 AST 白名单，是**同一约束的两种实现**

那么 DSL 额外买到的是什么？**只有"语义正确性"**（不会写出语法对但算子用错的代码）。这个价值是否值 800 行编译器 + 一套 DSL 语法教学（`factor-dsl` skill 220 行）？

### 结论

**必须做 A/B 实验后再决定**，而不是直接选 DSL。

实验设计（约半天）：

```
同一批 5 个假设
 ├─ A 组：LLM 用 DSL 生成 → 编译 → 评估
 └─ B 组：LLM 直接生成 .py → AST 闸门 → 评估

比：一次通过率 / 修复后通过率 / 单因子成本 / 产出因子质量
```

如果 B 组的一次通过率 ≥ 60%，**DSL 的 800 行就没有必要**，直接省掉 P2。

> 这是对 `03` 推荐方案的直接质疑。`03` 的四条理由里，第 1 条（产物合规）在 AST 闸门下并不独占，第 3、4 条（不引 Qlib、产物是 .py）两条路都满足。**只剩"语义保障"一条支撑 DSL。**

---

## A3 · 成本模型缺失，且可能优化错方向

### 事实

```python
# bench_runner_strict.py:154, 332
n_seeds: int = 5
n_random_seeds: int = 5
```

一次 `run_bench_strict` = **1 次真实 + 5 次随机对照 = 6 倍成本**。

按 `03 §6.3` 的八步循环估算：

| 环节 | 次数/轮 |
|---|---|
| 基础评估（8 个候选） | 8 × 6 = **48** |
| 07 精炼管道（6 变体） | 6 × 6 = **36**（若每个变体都 strict） |
| 08 处方（1–2 个） | ~2 × 6 = **12** |
| **合计** | **约 96 次评估/轮** |

5 轮 = **480 次 strict 评估**。

而 LLM 调用呢？propose 1 次 + specify 1 次 + 可能的 repair 2 次 ≈ **4 次/轮**，5 轮共 20 次。

### 结论：优化重点放反了

`06` 的设计重心是**限制 LLM 调用**（`repair` 上限 2 次、`should_stop` 四条）。但按上面的比例：

```
LLM 调用   ：约 20 次/run
strict 评估：约 480 次/run      ← 24 倍
```

**真正的成本在评估，不在生成。**

### 修正：两级评估（`06` 完全没提）

```python
# 第一级：粗筛，无随机对照
weak = run_bench(zoo_root=expr_zoo, only=new_ids)          # 1 倍成本

# 第二级：只对粗筛通过的做严格评估
for alpha in weak.confirmed_alive:
    run_bench_strict(alpha, random_control=True, ...)      # 6 倍，但数量少
```

`bench_runner` 与 `bench_runner_strict` 已经是两个独立函数（实测确认），所以这是**纯编排问题**，不需要改评估代码。

效果：96 次 strict → 96 次 bench + 约 10 次 strict，成本降到约 **1/6**。

**这一条应该写进 `06` 和 `07`，因为它们都在大量调用评估。**

---

## B1 · `mutate` 与 `transform` 触发区间重叠

### 事实

```python
# 06 §5
if 0.02 <= abs(candidate.evaluate.ic) < 0.03:
    return "mutate"          # 调窗口

# 07 §7
if candidate.ic_direction_correct and 0.005 <= abs(candidate.evaluate.ic) < 0.03:
    return "transform"       # 精炼管道
```

`07` 的区间 `[0.005, 0.03)` **完全包含** 06 的 `[0.02, 0.03)`。同一个候选会同时命中两条规则。

而且 `07 §7` 的 `decide_action` **没有 `mutate` 分支**——等于把 06 的动作删掉了。

### 结论：删除 `mutate`，由 `transform` 取代

理由（`07 §6` 自己已经给出）：

> `mutate` 是过拟合的主要入口——试 10 个窗口挑最好的，本质是选择性偏差。

而 `transform` 的 6 个变体是**固定菜单**（不是搜索），过拟合风险可控得多。

所以：**`06 §4.3` 的 `mutate` 应标记为"已被 `07` 的 transform 取代"**，避免实现时两套并存。

---

## B2 · `07` 与 `08` 缺少统一执行层

### 事实

两套机制都作用于"弱因子"：

| | `07` 精炼管道 | `08` 处方表 |
|---|---|---|
| 载体 | Python 函数 | YAML + action 名 |
| 触发 | 固定 6 个全跑 | 按 `detect` 条件匹配 |
| 粒度 | `neutralize_industry(f)` | `action: neutralize_industry` |

**同一个动作，两种表示。** 我在 `07 §11` 说"08 优先"，但没说代码上如何统一。

### 结论：建立 action 注册表

```python
ACTIONS: dict[str, Callable[[pd.DataFrame, Panel], pd.DataFrame]] = {
    "rank": rank,
    "neutralize_industry": lambda f, p: zscore_by_group(f, p["sector"]),
    "decay_linear": lambda f, p: decay_linear(f, 5),
    "orthogonalize": orthogonalize,
    ...
}
```

然后：
- `07` 的 6 个变体 = 从 `ACTIONS` 取 6 个固定名字
- `08` 的处方 = 从 YAML 读 `action` 名，查 `ACTIONS`

**一份实现，两个入口。** 否则会出现两份 `neutralize_industry`，且行为可能不一致。

---

## B3 · 未区分粗筛与精评

同 A3。`06` 与 `07` 都在设计"评估后做什么"，但都假设只有一个评估函数。

---

## C1 · P2 验收标准错位（重要）

`03 §7` 的 P2 验收：

> 100 条 Alpha101 公式能编译出可跑模块，且通过 AST 闸门

**这验证的是"编译器正确性"——人写的表达式能否编译。**

但真正决定方案成败的是：**LLM 写的表达式能否一次通过**。

两者的差别很大：

| | 验证对象 | 失败意味着 |
|---|---|---|
| 现行 P2 | 编译器 | 编译器有 bug |
| **真正需要** | **LLM 生成能力** | **方案不可行** |

### 结论：P2 拆成两步

| 期 | 内容 | 门槛 |
|---|---|---|
| **P2a** | 编译器正确性：429 个现有因子的公式改写后能编译 | 100% 编译通过 |
| **P2b** | **LLM 生成成功率**：让 LLM 写 50 条表达式 | **一次通过率 ≥ 70%** |

**P2b 才是分水岭**。如果一次通过率只有 30%，即使 repair 两次也只剩 65% 有效产出，方案的经济性就不成立。

（同理，若采 A2 的结论走 `.py` 路线，这一步改为"LLM 写 50 个 `.py` 因子的闸门通过率"。）

---

## C2 · 失败退出的产出形态未定义

`06 §11` 说"承认失败也是一种结论，要写进 `report.json`"，但没定义结构。

5 轮全失败的 `report.json` 应该有：

```json
{
  "action": "factor_mining",
  "outcome": "no_survivors",
  "rounds": 5,
  "candidates_tried": 40,
  "confirmed_alive": 0,
  "failure_summary": {
    "by_evidence_source": {"momentum": 24, "fundamental": 16},
    "by_stage": {"compile": 12, "nan_ratio": 3, "ic_below": 25},
    "abandoned_directions": ["short-window price momentum"]
  },
  "recommendation": "该 universe 上价格类因子已饱和，建议接入本地仓的资金流数据后重试"
}
```

**最后一条很重要**：失败结论应该指向"下一步该做什么"，而不只是"没挖到"。

---

## C3 · 前端中断/恢复未设计

`04` 只说了"提前结束保留已有结果"。缺三件事：

| 缺 | 影响 |
|---|---|
| 关浏览器后任务是否继续 | 用户不知道能否离开 |
| 恢复时从第几轮继续 | 重新开始等于浪费已花预算 |
| 与 `scheduled_research` 的 session 机制是否对齐 | 实现时可能造第二套 |

`research_lab` 已有 `execution.lock`（`service.py:146` 的 `O_EXCL`），说明有并发保护，但**没有"轮次检查点"概念**。

建议：`report.json` 的 `rounds` 数组天然是检查点——每轮结束落盘一次，恢复时读最后一个 `round.index + 1`。

---

## C4 · 多循环并行的编排未设计

`02` 说 swarm 能并行多角色，`03 §6.3` 是单线程循环，`03 §8` 的 Q4 提到"P5 之后用 swarm 并行多个独立循环"。

但并行带来三个未回答的问题：

| 问题 | 说明 |
|---|---|
| 预算分配 | 5 个循环各 $2，还是共享 $10 池？ |
| 结果去重 | 两个循环独立挖出同一个因子，算谁的？ |
| 全局早停 | 一个循环卡住不代表全部，如何判断"整体收敛"？ |

**建议**：P4 阶段显式声明"不做并行"，把这三个问题推到 P6。否则实现时会被迫临时决策。

---

## D1 · `research_lab` 的超时是否支持长任务

`04` 计划复用 `research_lab` 的作业基建。但：

```python
# backtest_tool.py:23
def _backtest_timeout_seconds() -> float | None:
    configured = float(get_env_config().agent_tuning.vibe_trading_tool_timeout_seconds)
```

这个超时是**为单次回测设计**的。而 factor_mining 是 30–50 分钟的多轮任务。

**需要确认**：`research_lab` 的 job 是被这个超时约束，还是有独立的生命周期。如果没有独立控制，长任务会被中断。

---

## 修正建议汇总

### 优先级要调（最重要）

```
原顺序：P1 补算子 → P2 DSL → P3 单轮闭环 → P4 多轮
问题  ：即使全做完，能挖的空间已被 429 个现有因子覆盖

调整后（前两项已完成）：
  ✅ P0a  本地仓数据接入因子 panel —— mf:* 已通，能跑出 IC
  ✅ P0b  DSL vs 直接写 .py 实测 —— 一次通过率 90%，不写 DSL
  P1    补 8 个算子（ref / sum / abs / log / sign / greater / less / if_else）
  P2    单轮闭环 + 两级评估（run_bench 粗筛 → strict 精评）
  P3    多轮 + 早停
  P4    CLI / 页面入口
```

**P0a 是让方案有价值的前提，P0b 是让方案成立的前提。** 两项都已落地：

| 期 | 结果 | 依据 |
|---|---|---|
| P0a | `mf:*` 17 个字段可用，一个 `rank(mf:main_net/amount)` 因子跑出 IC +0.0302 | 实测 |
| P0b | 10 个假设，一次通过 9/10，修复后 10/10，平均 1.1 次调用 | 实测 |

**取消的**：P2 的 DSL 编译器（500–800 行）、`factor-dsl` skill（220 行）、
算子白名单一致性测试（30 行）——合计约 850 行因"前提不成立"而省去。

### 其余修正

| # | 动作 | 改哪篇 |
|---|---|---|
| A3 | 加两级评估（bench 粗筛 → strict 精评） | `06`、`07` |
| B1 | 删除 `mutate`，标记被 `transform` 取代 | `06` |
| B2 | 建立 `ACTIONS` 注册表，统一 07/08 | `07`、`08` |
| C1 | P2 拆成 P2a（编译器）/ P2b（LLM 成功率） | `03` |
| C2 | 定义失败产出的 `report.json` 结构 | `06` |
| C3 | 用 `rounds` 数组做检查点 | `04` |
| C4 | P4 显式声明不做并行 | `03` |

---

## 一句话总结

这套设计在**机制层面是完整的**——八步循环、五种动作、处方表、精炼管道，每一环都说清了。

但它在**价值层面有个未经检验的假设**：

> 假设：用 DSL 生成价格类因子，能产出比现有 429 个更好的东西。

而现实是：**新采的差异化数据（资金流、龙虎榜、大宗）还没进入因子视野**。

所以最该先做的不是把循环写得更好，而是**让循环有东西可挖**。
