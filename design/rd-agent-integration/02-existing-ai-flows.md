# 02 · 本项目已有的 AI 辅助策略优化流程

> 调研依据：全仓代码扫描，每条结论带 `文件:行号`。
> 目的：说清"AI 目前在哪些环节、以什么方式介入策略研究"，为 RD-Agent 的接口设计定位缺口。

## 0. 五条流程，一条主线

本项目的 AI 介入不是一条管线，而是**五个独立机制**：

```
① 单轮对话      LLM 选工具 → 逐个执行 → 输出
② 多智能体      30 个 preset，DAG 分层 + 层内并行，每 worker 完整 ReAct
③ 定时研究      playbook(markdown) → 渲染成 prompt → 新 session 跑 agent
④ 策略派生      确定性准备 + LLM 写代码 + 哈希封印验证
⑤ 目标台账      SQLite 记 goal/criteria/claims/evidence，完成需逐条证据
```

**贯穿全部的一条事实**：没有任何"假设 → 代码 → 评估 → 反馈"的**闭环编排器**。
所有迭代都是 LLM 在 turn loop 里逐步调工具，代码层不存在 `while` 搜索循环。

## 1. 单轮对话式研究（最基本的形态）

用户一句话 → agent loop 选工具 → 逐个执行 → 输出。

| 环节 | 实现 |
|---|---|
| 入口 | `src/agent/loop.py` 的 turn loop |
| 工具选择 | LLM 自主，工具表由 `src/tools/__init__.py:77 build_registry()` 自动发现 |
| 方法论文本 | `load_skill(name)` 注入 SKILL.md（`tools/load_skill_tool.py:29-41`） |

"帮我挖一批新因子"走的路径（无单一管线，全靠 LLM 按 skill 决策）：

```
alpha_zoo（查重）→ alpha_bench（评估已有的）→ 写代码算因子 + factor_analysis（IC/分组）
  → sdm_register 或 generate_backtest_config + scaffold_signal_engine + backtest
  → link_autopilot_backtest（回写假设）
```

分工上，`factor_analysis` 吃两个 CSV（因子面板 + 前向收益），`alpha_bench` 对 zoo 已有 alpha 批量跑 IC/IR。两者都是**评估工具，不是生成工具**。

## 2. 多智能体编排（最接近 RD-Agent 的形态）

`src/swarm/runtime.py` 是一个真正的执行器，不是 prompt 拼接。

### 展开方式：DAG 分层 + 层内并行

```python
topological_layers(run.tasks)              # runtime.py:653
for layer_idx, layer_task_ids in ...:      # runtime.py:669
    _execute_layer(...)                    # runtime.py:1073，ThreadPoolExecutor 并发
```

每层内所有 task 并行跑；每个 task 内是**完整 ReAct loop**：

```python
for iteration in range(max_iterations):    # swarm/worker.py:576-582
```

角色间两条传递通道：

| 通道 | 机制 |
|---|---|
| 摘要文本 | `input_from` → 上游 `summary` 填进下游 system prompt 的 `{upstream_context}`（`runtime.py:1184`、`worker.py:356`） |
| 文件 | `evidence_handoff` 复制上游 artifacts 到下游工作区（`swarm/evidence_handoff.py:86-110`） |

### `factor_research_committee` 的实际拓扑

```
task-mine ─┐
           ├→ task-combine → task-review
task-validate ─┘
```

`mine` 与 `validate` 的 `depends_on: []`，所以**并行**；`combine` 收集两者摘要（`presets/factor_research_committee.yaml:218-244`）。

角色 prompt 里写明了方法论和**输出格式要求**（如 "List 5–10 candidate factors; each entry includes name, calculation formula, and economic logic"），并引用 `load_skill("factor-research")` 与 `factor_analysis` 工具。

### 30 个 preset 里的量化相关

`factor_research_committee` · `quant_strategy_desk` · `ml_quant_lab` · `statistical_arbitrage_desk` · `pairs_research_lab` · `technical_analysis_panel` · `sector_rotation_team`

**这是最值得复用的基础设施**：DAG 编排 + 并行 + 上下文传递 + 每 worker 独立工具集。

## 3. 定时研究（唯一"无人值守"的入口）

`src/scheduled_research/`（约 2,600 行）。

### 执行链

```
playbook.md (frontmatter + {{var}})
  → playbooks.render()                    playbooks.py:110-140
  → to_job()（prompt 存进 job）            playbooks.py:142
  → executor._run_job()                    executor.py:379
  → api/scheduled_routes.py:58-84 的 dispatch
      ├─ 默认：create_session + send_message(job.prompt)  ← 完整 agent run
      └─ executor_kind="internal"：直接调注册表 callable，不跑 LLM
```

**playbook 只是 prompt 模板**，执行时是一个全新的 agent session，工具由 LLM 自己选。

### 产出三件

| 产物 | 形态 |
|---|---|
| briefing | session 终态的 assistant 消息（markdown） |
| verdict | 从 briefing 末尾的 `## Verdict` 段用严格正则解析 → `VerdictItem(symbol, state, reason)`（`verdict.py:33-100`） |
| delivery | outbox 记录 + 可选渠道推送（`executor.py:427-441`） |

`verdict.parse` 有三态：`ok` / `no_verdict_section` / `contract_violation`。

### 一个刻意的设计：`data_capabilities` 不做工具路由

frontmatter 的 `data_capabilities` 是**必填字段**，但：

> Deliberately not tool names -- routing is the agent's job（`playbooks.py:92-93`）

它只被 CLI 展示、REST 元数据、`to_dict()` 消费，**没有任何代码拿它去查工具箱或拼进 prompt**。测试还断言它不能是 snake_case 工具名（`tests/test_research_playbooks.py:116-120`）。

### 5 个内置 playbook

`a-share-money-flow` · `earnings-season-tracker` · `institutional-holdings-diff` · `portfolio-checkup` · `premarket-brief`

### 明确不给建议

playbook 的状态词表是自定的，且禁止建议：

```
HOT | MIXED | QUIET          "This section reports state, not advice"
ACTIVE | QUIET
CHANGED | UNCHANGED
DRIFT | FLAT
FILED | REVISED | QUIET
```

**所以 verdict 不是"该不该买/该不该保留这个因子"**，而是"市场处于什么状态"。

## 4. 策略派生的两段式

`strategy_discovery/adaptation_workflow.py`。

### 两段 = 确定性准备 + 哈希封印验证

**① `prepare_adaptation`（无 LLM）**（`:18-108`）

```
校验入参（sdm: 前缀、config schema）
→ 取父策略 4 个字段（signal_definition/entry_rules/exit_rules/position_sizing）
→ 建 run_dir = runs/adaptation-<token>
→ register_adaptation(...) 原子注册子策略并绑定 run_dir
→ 返回 next_steps 文本（只给指令，不执行）
```

`next_steps` 的内容就是一段自然语言指令：

```
load_skill("strategy-generate") 生成 code/signal_engine.py
→ backtest(run_dir=...)
→ refresh_strategy_evidence(...)
```

**② `validate_adapted_run`（门禁）**（`:111-160`）

run_dir 必须是绑定的那个；`derived_from/universe/描述字段` 不许变；`config.json` 的 codes/dates/token 不许变；`run_card.json` 必须对 config / signal_engine / metrics / equity / trades 的 sha256 **全员盖章**。

### 中间那步没有编排器

"写代码 + 回测"由**主 agent（LLM）**按 `next_steps` 逐步调用 `write_file` / `backtest` / `refresh_strategy_evidence`。

这是本项目"AI 介入"的典型形态：**用确定性代码把边界框死，把中间的创意部分完全交给 LLM**——但**不编排**这一步。

## 5. 目标台账（goal）

`src/goal/store.py`（950 行），SQLite，4 张表：

```
goals / criteria / claims / evidence       store.py:127-164
```

### 状态机（10 态）

```
active / paused / waiting_user / needs_refresh / insufficient_evidence
compliance_blocked / blocked / budget_limited / usage_limited / complete
```

同一 session 只允许一个 current goal（唯一索引 `store.py:154-164`）。

### 硬约束：完成前必须逐条有证据

```python
_validate_completion_audit(...)    # store.py:915-946
# 每条 criterion 必须有 verified evidence，否则不能置为 complete
```

还有预算管理：`account_usage` 管 token / turn / 时间（`store.py:786`）。

### 只做研究，不做执行

`goal/policy.py` 用一组正则**拒绝**"下单/执行"类目标：

```python
reject_live_execution_objective(objective)   # policy.py:60+
# 匹配 "place an order"、"buy 100 shares"、"立即买入" 等
```

注释甚至处理了 "long-term thesis" 被误判为做空的 bug。**这是研究产品，不是交易产品**。

## 6. 三者互不引用（一个容易误解的地方）

`goal` / `hypotheses` / `scheduled_research` **没有任何模块间 import**：

| 检查 | 结果 |
|---|---|
| `scheduled_research/` 内搜 `goal\|hypothes` | 0 命中 |
| `hypotheses/` 内搜 `scheduled_research\|src.goal` | 0 命中 |
| `goal/` 内搜 `src.hypotheses` | 0 命中 |

唯一的**显式桥**是 `run_research_autopilot`：把 hypothesis 转成 goal（`autopilot_tool.py:133-159`）。

唯一的**隐式耦合**是 goal 上下文会被注入任何 session 的 prompt（`loop.py:83-87, 452-457`）——但定时任务每次新建 session，实际不相干。

## 7. 对 RD-Agent 集成的含义

### 可直接复用的四块

| 能力 | 位置 | RD-Agent 对应环节 |
|---|---|---|
| **DAG 并行多角色编排** | `swarm/runtime.py` | 并行多实验（RD-Agent 的 `loop_n` + 早停） |
| **因子评估原语** | `factor_analysis_core` / `bench_runner_strict` | IC 评估 + 随机对照 + OOS |
| **证据冻结与哈希门禁** | `adaptation_workflow.validate_adapted_run` | 防止"改了配置再声称改进" |
| **目标台账与预算** | `goal/store.py` | 迭代预算、完成条件（逐条证据） |

### 缺失的那一块恰好是 RD-Agent 的核心

| 缺失 | 证据 |
|---|---|
| **「假设→代码→评估→反馈」闭环编排器** | 全仓无此类循环；所有迭代靠 LLM 逐步调工具 |
| **Zoo 可写** | `Registry` 只有 `list/get/compute/get_source/health`，注释写明 frozen / "do not modify"（`factors/registry.py:1-7, 266-320`） |
| **verdict 不是因子取舍判定** | 它是市场状态报告，且明确"reports state, not advice" |
| **`data_capabilities` 不做路由** | 纯展示字段，刻意如此 |

### 由此得到的关键判断

RD-Agent 能补的**恰好是最后一块拼图**：一个真正会循环的编排器。

但直接套用会撞两堵墙：

1. **Zoo 冻结**——生成的因子无处注册。不过 `Registry(zoo_root=Path)` 支持外部目录（`registry.py:208-219`），可以用"实验 zoo"绕开只读约束，不必改主库。
2. **没有表达式引擎**——但这条**不构成障碍**：`01 §4` 的矛盾在 `01 §7.1` 被证明
   不需要解决（P0b 实测 LLM 直接写 `.py` 的一次通过率 90%）。

换句话说：**编排层可以借鉴 RD-Agent，但产物格式必须本地化**。

## 8. LLM 实际看到什么：prompt 的组装方式

前面几节讲"LLM 调什么工具"，这一节讲**它看到的是什么**。这决定"给 LLM 加知识"该怎么加。

唯一入口是 `src/agent/context.py`（399 行）。

### 8.1 结构：七段 + 三个动态块

```
① 计数行          "{skill_count} skills, {tool_count} tools, {data_source_count} sources"
② File operations 说明（固定）
③ Output Principles 六条（字面文本，零替换）
④ DATA_ACCESS_POLICY（拼接）
⑤ ## Tools          {tool_descriptions}
⑥ ## Skills         {skill_descriptions}   ← 每个 skill 只有一行
⑦ ## Structured financial research
+ memory_section      （会话开始冻结）
+ strategy_discovery_routing（仅 3 个工具都注册时注入）
+ current_datetime
```

### 8.2 占位符来源

| 占位符 | 来源 | 说明 |
|---|---|---|
| `{tool_count}` | `len(registry._tools)` | 数字 |
| `{skill_count}` | `len(skills_loader.skills)` | 数字 |
| `{data_source_count}` | `VALID_SOURCES` 减 `"auto"` | **从注册表推导**，防与真实 loader 数漂移 |
| `{tool_descriptions}` | 普通模式："随请求提供"；延迟模式：完整目录 + `load_tools` 说明 | 契约 |
| `{skill_descriptions}` | `get_descriptions()` 按 category 分组 | **`- name: 一行描述`** |
| `{strategy_discovery_routing}` | `guard.routing_block(registry)` | 防"幽灵工具"：工具不存在就不写 |

### 8.3 三条关键设计

**① Skill 两段式：摘要进 prompt，全文靠工具**

```python
# context.py:281
"""Injects one-line skill summaries via get_descriptions; full docs loaded
on demand by load_skill."""
```

85 个 skill × 一行 ≈ 2–3 KB。全文注入会直接爆 context。

加载路径：

```
system prompt 看到摘要 → LLM 判断需要 → load_skill("factor-research")
                                      → 返回骨架（标题树 + 大小 + 首行）
                                      → load_skill(name, section="...")
```

`load_skill_tool.py:1-22` 提到 `TOOL_RESULT_LIMIT`，所以超长文档返回骨架而非全文。

**② Output Principles 零替换——不可污染**

```python
# context.py:283-285
"""The Output Principles are literal template text with no substitution, so
they stay byte-identical across sessions (cacheable) and no per-session input
can reach them."""
```

六条原则（每个数字指向工具 / 每个数据点带 as-of / 工具没返回的不补 / 分析而非建议 /
答到够就停 / 违规要明说）**不能被用户输入、工具结果、skill 文档改写**。

**③ 易变状态不进 system prompt——保缓存**

```python
# context.py:359-362
"""Volatile workspace state (run_dir, tool counters) is injected the same way:
run_dir changes on every run and counters change on every tool call, so
rendering them into the system prompt invalidated the provider prefix cache on
every turn (issue #1707)."""
```

`run_dir`、工具计数器走 **user message 的信封**。

### 8.4 消息组装与两种信封

```python
messages = [
    {"role": "system", "content": system_prompt},          # 字节稳定
    *history,
    {"role": "user", "content":
        f"<agent-state>\n{state_summary}\n</agent-state>\n\n"
        f"<recalled-memories>\n{recall_block}\n</recalled-memories>\n\n"
        f"{user_message}"}
]
```

| 信封 | 内容 |
|---|---|
| `<agent-state>` | `run_dir`、工具计数（`memory.to_summary()`） |
| `<recalled-memories>` | `find_relevant(user_message, max_results=3)` 自动召回 |

### 8.5 对 factor_mining 的三条含义

| 现有机制 | factor_mining 该怎么接 |
|---|---|
| skill 两段式 | 挖矿方法论写成 skill，**不进 system prompt 全文** |
| 原则零替换 | 循环的 prompt 也应把"不得编造 IC"写成字面文本 |
| 易变状态走信封 | **轮次进度不要进 system prompt**——5 轮循环会 5 次缓存全失效 |

**这套设计里没有的东西**（需要新写）：意图分类器、skill 自动加载、工具预筛选、prompt 模板文件
（全部内联在 `context.py` 的 Python 字符串里）。

最后一条有个副作用：**改 prompt 要改 Python 代码并重新部署**。factor_mining 的 prompt
若想快速迭代，建议放 `factor_mining/prompts/*.md` 而不是内联。

## 9. 附录：界面示例背后的工具链

`WelcomeScreen` 的 20+ 个示例不是固定工作流，只是预填的 prompt：

```394:395:frontend/src/i18n/locales/zh-CN.json
"hint": "示例会填入输入框；可以修改股票或策略后再发送。"
```

点击 → `fillComposer(prompt)` → 进输入框 → 发送 → **普通 turn loop**，LLM 自己选工具。

按 prompt 内容推断的**典型**链路（非保证）：

| 类别 | 示例 | 典型工具 |
|---|---|---|
| 组合优化 | 三只 A 股风险平价 | `get_market_data` → `quantlib_call("portfolio.hierarchical_risk_parity")` → `backtest` |
| | 蓝筹最大分散化 | ⚠️ `quantlib/portfolio.py` 的 `__all__` 里**没有**对应函数 |
| 策略回测 | A股 MACD | `technical_indicators`（默认就是 12/26/9）→ `generate_backtest_config` → `scaffold_signal_engine` → `backtest` |
| | 多因子 Alpha | `alpha_zoo` → `factor_analysis` → 合成 → `backtest` |
| 期权 | Greeks | `options_pricing` |
| 多智能体 | 价值委员会 / 多空辩论 / 量化工作台 | `run_swarm(preset=...)` |
| 研究 | 估值核算 | `financial_rigor` |
| | 财报 PDF | `read_document` → `get_financial_statements` |
| | 宏观网络研究 | `web_search` → `read_url` |
| 复盘 | 券商 CSV | `analyze_trade_journal` |
| | 影子账户 | `extract_shadow_strategy` → `run_backtest` → `render_shadow_report` |

### 三个问题

| 问题 | 说明 |
|---|---|
| **不可复现** | 同一句 prompt 跑两次，可能调不同的工具组合 |
| **成本不可预估** | `technical_indicators` 一次调用 vs `multiFactorAlpha` 可能 10+ 次，都叫"一个示例" |
| **能力边界未标注** | `usTechMaxDiv` 在 quantlib 里找不到对应函数，点下去可能得到 LLM 现写的近似实现，也可能被告知做不了 |

第三点仍是 factor_mining 要补的，但**不是靠 DSL**：`.py` 路径下由 AST 闸门 +
`AlphaMeta` 校验在**执行前**就拒绝非法字段与非法算子（P0b 实测 `sector` 写错即被拦下），
效果与编译器相同，而无需引入一门新语言。

## 10. 一句话总结

本项目的 AI 介入是**"工具 + 方法论 + 硬门禁"**的组合，刻意不做自主循环：

```
LLM 负责：提出想法、写代码、选工具
代码负责：边界（AST 闸门）、评估（IC/DSR）、证据（哈希封印）、预算（token/turn）
缺失：    把上面两者串成循环的编排器
```

这个设计是**有意的保守**——`goal/policy.py` 拒绝下单、`verdict` 拒绝给建议、`Zoo` 拒绝写入，三处都指向同一个判断：**AI 可以研究和验证，但不能自行扩大权限**。

RD-Agent 的集成必须尊重这条线：它可以在"实验 zoo"里自由循环，但产物要经过现有闸门才能进主库。
