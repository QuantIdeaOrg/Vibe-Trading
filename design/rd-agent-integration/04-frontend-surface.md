# 04 · 前端落点：factor_mining 放在哪、以什么形式呈现

> 前提：`03` 推荐了路径 A——自建循环，因子由 LLM 直接写成 `.py`（P0b 之后取消了 DSL 编译）。
> 本文只解决界面问题——一个多轮、长时、需要看 trace 的任务，放在哪个页面、
> 用几个状态、每个状态显示什么。

## 1. 先看这个任务长什么样

factor_mining 的交互特征与现有功能都不同：

| 特征 | 说明 |
|---|---|
| **多轮** | 5–20 轮，每轮产出 5–10 个候选 |
| **长时** | 每轮含一次 `run_bench_strict`（随机对照 + OOS），3–10 分钟 |
| **可中断** | 用户可能想"跑 3 轮就停，看看结果" |
| **要看过程** | 光看最终因子表没有价值——关键是"第 2 轮为什么全 dead" |
| **产物属于 zoo** | 挖出来的因子最终要进因子库 |

第三条和第四条决定了它不能只是个"提交后等结果"的按钮。

## 2. 五个候选位置

| 位置 | 现有形态 | 适配度 |
|---|---|---|
| **`/research-lab`** | action tabs（4 种）+ 表单 + 轮询 | ✅ **形态完全匹配** |
| `/alpha-zoo` | 因子库浏览、搜索、筛选、对比（1218 行） | ⚠️ 只读，混入写操作会破坏定位 |
| `/scheduled` | 任务列表 + 下次运行 + 失败历史 | ✅ 适合"定时挖矿"，不适合交互式 |
| `/pixel-office` | 手工任务板（121 行，纯 CRUD） | ❌ 刻意无执行能力 |
| 新页面 `/factor-mining` | — | 成本最高，性价比最低 |

### 为什么 ResearchLab 最合适

它的现有结构就是这个问题的一般形式：

```34:34:frontend/src/pages/ResearchLab.tsx
const [action, setAction] = useState<LabAction>("cost_sensitivity");
```

```
选一种研究作业 → 填参数 → 提交 → 轮询 job → 看结果
```

四个现有 action（`cost_sensitivity` / `walk_forward` / `factor_audit` / `replay`）都是这个模式。
factor_mining 只是第五种"研究作业"。

后端基建也可直接复用：`runs/study-<32hex>/` 作业目录、`report.json`、`execution.lock`、
`getResearchLabJob(id)` 轮询、`saved` job 恢复。

**要改的只有三处**：

```diff
- export type LabAction = "cost_sensitivity" | "walk_forward" | "factor_audit" | "replay";
+ export type LabAction = ... | "factor_mining";
```

```
后端 service 加一个 action 分支
前端 ResearchLab.tsx 加一个 tab 与三个状态块
```

## 3. 一个必须扩展的地方

现有四个 action 都是**一次性重跑**，进度是 `pending → running → completed`。
factor_mining 是**多轮迭代**，需要更丰富的进度模型：

| 现有 | factor_mining 需要 |
|---|---|
| `status: pending/running/completed/failed` | 同上，外加**轮次** |
| 无中间产物 | 每轮的假设、生成的代码、评估结果 |
| 结果是一次性 metrics | 结果是**时间线 + 因子集合** |

所以 `report.json` 需要多一层：

```json
{
  "action": "factor_mining",
  "params": {"universe": "csi300", "max_rounds": 5, "candidates": 8},
  "rounds": [
    {"index": 1, "started_at": "...", "hypotheses": 8, "validated": 7,
     "results": [{"id": "...", "ic": 0.041, "ir": 0.62, "verdict": "confirmed_alive"}]}
  ],
  "summary": {"total_candidates": 40, "confirmed": 4, "dead": 31, "compile_failed": 5}
}
```

## 4. 三个界面状态

### 状态 A · 提交表单

沿用 ResearchLab 的 tab 形态，加第五个 tab：

```
┌─ /research-lab ────────────────────────────────────────────────────┐
│ [成本敏感性] [走查] [因子审计] [重放] [因子挖掘 ●]                  │
│                                                                     │
│  universe      csi300 ▾        （或 sp500 / custom symbols）        │
│  轮数          5               （1–20，预估耗时 = 轮数 × 3–10 分钟） │
│  每轮候选      8               （3–12）                              │
│  算子范围      [基础] [Alpha101] [全量]                              │
│  预算上限      $5.00 / 30 分钟                                       │
│                                                                     │
│  ⓘ 每轮会跑一次严格评估（含随机对照），成本主要来自这里              │
│                                                    [开始挖掘]        │
└─────────────────────────────────────────────────────────────────────┘
```

预算字段不是装饰——`goal/store.py:786` 已有 `account_usage` 管 token/turn/时间，
这里可以直接复用那套记账。

### 状态 B · 运行中

这是设计重点。**必须能看到"当前在想什么"**，否则用户面对一个转圈的进度条毫无判断依据。

```
┌─ 因子挖掘 · 运行中 ────────────────────────────────────────────────┐
│ 第 3 / 5 轮 · 已确认 7 个 · 消耗 $1.24 · 预计还需 6 分钟             │
│ ████████░░░░░░░░░░░░  60%                                          │
├─────────────────────────────────────────────────────────────────────┤
│ 轮次时间线                                                          │
│  ① 14:02  8 假设 → 7 校验通过 → 2 confirmed_alive                  │
│  ② 14:06  8 假设 → 8 校验通过 → 3 confirmed_alive                  │
│  ③ 14:11  进行中…                                                   │
├─────────────────────────────────────────────────────────────────────┤
│ 本轮候选                                                            │
│  ✓ vol_adj_momentum    IC 0.041  IR 0.62  t 2.8   confirmed_alive  │
│  ✓ ts_corr_momentum    IC 0.038  IR 0.55  t 2.3   confirmed_alive  │
│  ✗ overnight_reversal  IC 0.006  IR 0.11  t 0.4   dead             │
│  ⟳ price_volume_div    生成中…                                      │
│  ⊘ 2 个候选被丢弃（校验未过 / 与已有因子重复）                      │
│                                                                     │
│                                          [提前结束（保留已有结果）]  │
└─────────────────────────────────────────────────────────────────────┘
```

三个细节值得说明：

**① 校验失败要区分开**。`⊘ 2 个被丢弃` 里的原因分两类：AST 白名单或
`__alpha_meta__` 不合法（LLM 写错）和与已有因子重复（去重）。混在一起看不出是哪一环有问题。

> P0b 实测这个比例很低：10 个假设里只有 1 个首次未过（`sector` 用错），
> 其余一次通过。所以界面上的"丢弃"通常是去重，而不是写错。

**② 提前结束必须保留结果**。这直接影响后端设计：每轮的 `report.json` 要**增量落盘**，
而不是全部结束后一次写。否则中断就全丢。

**③ 每轮的"假设"本身要能看**。这是 RD-Agent 式循环的核心价值——如果只看 IC 排名，
和跑一遍 `run_bench` 没区别。用户需要看到"它这一轮想验证什么经济逻辑"。

### 状态 C · 完成

```
┌─ 因子挖掘 · 完成 ──────────────────────────────────────────────────┐
│ 5 轮 · 39 个候选 · 4 个 confirmed_alive · 耗时 24 分钟 · $3.10     │
│                                                                     │
│ 名称              IC      IR     t     分档            操作          │
│ vol_adj_momentum  0.041   0.62   2.8   confirmed_alive [详情][晋级] │
│ ts_corr_momentum  0.038   0.55   2.3   confirmed_alive [详情][晋级] │
│ amihud_illiq      0.033   0.41   2.1   confirmed_alive [详情][晋级] │
│ ...                                                                 │
│                                                                     │
│ [导出 JSON]   [全部晋级到实验库]   [查看完整 trace]                  │
└─────────────────────────────────────────────────────────────────────┘
```

**"晋级"的语义要说清**：它不是"复制进主 zoo"，而是复制进**实验 zoo** 并生成一份可提交的
patch 提示。主 zoo 仍由人工 review 后 `git mv`（`03 §6.4` 的边界）。

## 5. 与另外两个页面的联动

| 页面 | 联动方式 |
|---|---|
| `/alpha-zoo` | 挖出的因子出现在"实验库"筛选下；点进去能看表达式与源码。**主库与实验库分开筛选**，避免"这个因子哪来的"混淆 |
| `/scheduled` | factor_mining 可注册为 system job（每晚挖 3 轮）。复用 `scheduled_research` 的 `internal_callable` 通道——它是零参的，参数走配置表，与 `local_ingest` 完全同构 |

第二项基本是白送的：`local_ingest.run_daily` 的整套机制（零参 callable + 配置表 +
失败抛异常进重试预算）可以直接照搬。

## 6. 为什么不用 `/pixel-office`

它的页面只有 121 行，`office.py` 全是 SQLite CRUD，且 README 明确：

> Assigning a task does not launch an agent. Organizational ranks grant no trading permissions.

把一个会跑 LLM、会写文件、会占内存的循环挂到这个看板后面，等于**绕过了它刻意设立的边界**。
更重要的是，它的数据模型（`Task.result` 是人工填的字符串）无法承载"每轮 8 个候选 × 5 轮"
的结构化 trace——那需要新建表，而这个表本质上就是 `report.json`，重复建设。

## 7. 实现代价

| 部分 | 工作量 |
|---|---|
| 前端 `api.ts` 加类型 + 方法 | ~30 行 |
| `ResearchLab.tsx` 加 tab + 三个状态块 | ~250 行 |
| 轮次时间线组件 | ~120 行 |
| 后端 service 加 action 分支 | ~80 行 |
| `report.json` 增量落盘 | ~60 行 |
| **合计** | **~540 行** |

对比新开一个页面的额外成本（导航项 + 路由 + i18n + 状态恢复），这个方案省约 150 行，
更重要的是**复用已有的作业基础设施**（锁、目录、轮询、恢复）。

## 8. 一个可选的简化

如果先不想动前端，`03 §7.1` 的 **P2/P3** 完全可以用 CLI 验证（P4 才是界面）：

```bash
vibe-trading factor-mining run --universe csi300 --rounds 5 --candidates 8
```

跑出来的 `report.json` 与前端要读的是**同一份**。也就是说：**先做 CLI，界面后加**，
不影响任何后端设计。这也是 `03 §7.1` 把界面排在最后（P4）的原因。
