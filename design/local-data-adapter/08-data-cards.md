# 08 · 数据说明体系（借鉴 ztrade 的 cards）

> 本篇回答一个问题：**ztrade 那套"每个数据集带一份说明书"的设计，哪些该借鉴到
> Vibe-Trading，怎么借鉴，哪些不该照抄。**

---

## 1. 参照对象：ztrade 的说明体系（四层）

> 以下描述的是 **ztrade 侧**的结构，作为本方案的设计参考。
> v0.8 之后 Vibe-Trading **不复用其中任何一层**，只借鉴字段设计与分层思路。

| 层 | 载体 | 内容 | 服务谁 |
|---|---|---|---|
| **卡片（源）** | `src/ztrade/catalog/cards/<name>.yaml` | 手写的列级语义、粒度、主键、时区 | 生产方自查 + CI 校验 |
| **目录（快照）** | `lake.duckdb` 的 `dataset_catalog` 表 | 卡片的扁平化 + 运行时状态（`n_files`/`n_corrupt`/`built_at`） | 快速列表查询 |
| **聚合（接口）** | `api.describe(name)` | 卡片 + 存在性 + 分区数 + 最新日期 + 列类型/单位/可空 + `card_warnings` | 消费方 |
| **校验（CI）** | `scripts/check_lake.py`、CI 的 card 校验 | 实际 schema 与卡片是否一致 | 生产方 |

卡片实际结构（`daily_kline.yaml` 摘录）：

```yaml
name: daily_kline
title: A股日线行情
card_version: 1
grain: 一行 = 一只股票在一个交易日的日线行情（未复权原始价）
primary_key: [ts_code, trade_date]
time:
  field: trade_date
  type: DATE
  format: YYYY-MM-DD
  timezone: Asia/Shanghai
columns:
  - name: close
    dtype: DOUBLE
    unit: 元
    nullable: true
    semantics: 未复权收盘价
  - name: pre_close
    dtype: DOUBLE
    unit: 元
    nullable: true
    semantics: >-
      **除权调整后**的昨收，不等于前一日的 close。
      除权日 = 前日 close ÷ (adj_factor_t / adj_factor_{t-1})，非除权日 = 前日 close。
      实测三条样本精确到分（见 02 §2.2.1）。
  - name: vol
    dtype: DOUBLE
    unit: 手
    nullable: true
    semantics: 成交量（手）
```

**注意 `pre_close` 那行**：它把最容易踩的坑写进了数据结构本身——
读卡片的人会立刻知道「这个字段不能直接和前一日 close 比」。
这比写在长文档里有效，因为卡片是采集与读取时都会看到的东西。

> 这条语义在 2026-11-28 实测修正过：早先写的是"未复权昨收价"，
> 与实际行为不符。**一个字段的 semantics 写错，比不写更危险**——
> 不写会让人去查证，写错会让人直接相信。

---

## 2. 归属权原则（v0.8 简化）

v0.7 曾主张"说明的权威副本归数据生产方，消费方只透传"——那是因为数据在 ztrade 家里。
**v0.8 数据全部自有，归属问题直接消失**：

| 数据 | 谁写说明 | 存放位置 |
|---|---|---|
| 自有仓的所有数据集 | **Vibe-Trading 自己** | `agent/src/data_gateway/local_ingest/cards/*.yaml` |
| 采集自东财 / tushare 的数据 | 同上（采集端即生产端） | 同上 |

**唯一原则**：卡片与数据同仓、同主、同次提交。改数据必须改卡片，反之亦然。

**为什么仍要卡片，而不是从 Parquet 推断列信息**：

- Parquet 只有物理类型（`DOUBLE`），没有业务语义（`元` / `手` / `NULL=未披露`）
- 卡片是**人工审过的契约**，schema 是**机器产出的现状**；两者不一致时应该报警（§6），
  而不是默默相信其中一个

**v0.7 的错误做法（已废弃）**：在 Vibe-Trading 里维护一份 ztrade 卡片的副本，
或运行时调 `describe()` 透传 —— 两者都建立在"数据在别人家"这个前提上。

---

## 3. 值得借鉴的六项（按价值排序）

| # | 字段 | 解决的问题 | Vibe-Trading 现状 |
|---|---|---|---|
| 1 | **`grain`** | 一行代表什么？多表 join 前是否要先去重 | ❌ 完全没有 |
| 2 | **`unit` + `semantics`** | `vol` 是手还是股？`amount` 缺失等于 0 吗 | ❌ 只有 `volume_units` 一个粗粒度声明 |
| 3 | **`nullable` 的业务含义** | NULL = 未披露 还是 = 0 | ❌ 无 |
| 4 | **`primary_key`** | 拼接/去重依据 | ❌ 无 |
| 5 | **`time.timezone`** | 跨市场时对齐 | ❌ 无（06 §9 只说"不做时区转换"，没说是什么时区） |
| 6 | **`card_warnings`** | 实际 schema 与说明漂移 | ❌ 无 |

### 3.1 为什么 `grain` 排第一

Vibe-Trading 的 agent 经常同时取多个数据集（`daily_kline` + `moneyflow` + `daily_basic`）。
三者都是 "per stock per day"，如果不知道这一点，很容易：

- 对同一 (code, date) 直接 `concat` 导致重复计数
- 或误以为 `moneyflow` 是 "per stock per minute"

ztrade 用一句话（`grain: 一行 = ...`）就把这件事定死了。

### 3.2 为什么 `nullable` 需要业务含义

`main_net: NULL` 在资金流数据集里表示"当日未披露"，**不是 0 元净流入**。
缺了这条说明，agent 会把它当 0 参与均值计算，得到系统性偏低的结果。

ztrade 的做法是在 `semantics` 里写清，而不是单独加一个 `null_meaning` 字段 ——
保持字段少、语义集中。这个取舍值得照抄。

---

## 4. Vibe-Trading 侧的卡片格式

放在 `agent/src/data_gateway/cards/<name>.yaml`。**只保留对消费方有用的字段**，
去掉 ztrade 特有的 `onboarding` / `sync_flow` / `tier`。

```yaml
name: moneyflow
title: 个股资金流
card_version: 1
grain: 一行 = 一只股票在一个交易日的资金流分档统计（含四档买卖）
primary_key: [stock_code, trade_date]
time:
  field: trade_date
  type: DATE
  format: YYYY-MM-DD
  timezone: Asia/Shanghai
caliber:
  adjustment: not_applicable      # 资金流无复权概念
  volume_unit: 股
  amount_unit: 元
columns:
  - name: stock_code
    dtype: VARCHAR
    unit: not_applicable
    nullable: false
    semantics: 标的代码（000001.SZ）
  - name: main_net
    dtype: DOUBLE
    unit: 元
    nullable: true
    semantics: 主力净流入；NULL 表示当日未披露，不是 0
pit:
  available: same_day_close        # 收盘后可得
  lag_days: 1
freshness:
  cadence: daily
  warn_after_days: 3
source: eastmoney
```

与 ztrade 的差异：

| 项 | ztrade | 本方案 | 原因 |
|---|---|---|---|
| `onboarding` | 有 | **去掉** | 那是 ztrade 的接入流程，与消费方无关 |
| `sync_flow` | 有 | **去掉** | Vibe-Trading 不跑 Prefect |
| `tier` | 有 | **去掉** | ztrade 的数据分级体系不适用 |
| `caliber` | 无（靠 `semantics` 表达） | **新增** | 消费方需要机器可读的口径字段（`adjustment`），而非只靠自然语言 |
| `pit` | 无 | **新增** | 采集/回测必须知道可用时点（财务数据尤其） |
| `freshness` | 无 | **新增** | 本地化最大的隐性风险（05 R6） |

---

## 5. 端点与页面

### 5.1 统一的数据集说明端点

```
GET /data/datasets                    → 列表（含 card 摘要 + 实时状态）
GET /data/datasets/{name}             → 完整说明
```

响应形状（统一本地与远程，用 `origin` 区分）：

```json
{
  "name": "daily_kline",
  "origin": "local",                     // local | remote
  "title": "A股日线行情",
  "grain": "一行 = 一只股票在一个交易日的日线行情（未复权原始价）",
  "description": "...",
  "exists": true,
  "partitions": 2648,
  "latest": "2026-11-27",
  "stale_days": 1,
  "columns": [
    { "name": "vol", "dtype": "DOUBLE", "unit": "手", "nullable": true,
      "semantics": "成交量（手）" }
  ],
  "caliber": { "adjustment": "raw", "volume_unit": "手", "amount_unit": "元" },
  "warnings": [
    { "code": "stale", "detail": "industry_kline 落后 8 天" }
  ]
}
```

**`origin` 字段很关键**：前端据此决定"说明是只读（local，来自 ztrade）还是可编辑
（remote，Vibe-Trading 自己维护）"。

### 5.2 页面呈现

`/data` 的「本地数据集」tab 展开任意一行时展示：

```
数据集   daily_kline          [local]  [已废弃 ✗]
标题     A股日线行情
粒度     一行 = 一只股票在一个交易日的日线行情（未复权原始价）
主键     ts_code + trade_date
时区     Asia/Shanghai
口径     未复权（原始价）· 成交量单位=手 · 金额单位=元
状态     2648 分区 · 最新 2026-11-27 · 陈旧 1 天

列（11）
┌────────────┬─────────┬──────┬──────┬──────────────────────────────────┐
│ 列名        │ 类型    │ 单位 │ 可空 │ 语义                              │
├────────────┼─────────┼──────┼──────┼──────────────────────────────────┤
│ pre_close  │ DOUBLE  │ 元   │ 是   │ 除权调整后昨收，不等于前日 close        │
│ vol        │ DOUBLE  │ 手   │ 是   │ 成交量（手）                       │
└────────────┴─────────┴──────┴──────┴──────────────────────────────────┘

⚠ 警告：industry_kline 落后 8 天
```

**「粒度」和「口径」两行应该置顶**——它们决定这份数据能不能直接参与计算。

---

## 6. 与采集校验的关系（03 §5 的落地依据）

03 §5 第 5 条要求"列名与 `cards/<dataset>.yaml` 的 `columns` 一致"。
卡片就是这个校验的**可读版本**：

```
采集前  → 读卡片，得到期望列名/类型/单位
写入前  → 逐列比对：名字、dtype 可兼容、单位声明一致
不匹配  → plan().blockers 返回 columns_mismatch（07 §3.3）
```

好处：报错时能说清**具体哪一列不对**，而不是笼统的"列不匹配"。

```json
{ "code": "columns_mismatch",
  "detail": "moneyflow: 期望 net_mf_amount(DOUBLE/元)，实际 net_mf_amt(FLOAT64)" }
```

---

## 7. agent 工具如何携带说明

`ztrade_local_data`（02 篇通道 B）返回数据时，应把卡片摘要一起返回：

```python
return {
    "data": df.to_dict("records"),
    "card": {
        "grain": "一行 = 一只股票在一个交易日...",
        "primary_key": ["stock_code", "trade_date"],
        "columns": {"main_net": {"unit": "元", "null_meaning": "未披露"}},
        "as_of": "2026-11-27",
        "stale_days": 1,
    },
}
```

**为什么必须带**：模型看不到 DataFrame 的 schema 语义，只能看到数字。
如果不告诉它 `main_net` 的单位是元、`vol` 是手，它就会把不同单位的数据混算。

这是本项目 `provenance` 设计（`/data/bars` 已返回来源/口径/币种）的延伸 ——
把"这份数据是什么"从**数据集级**下沉到**列级**。

---

## 8. 不该照抄的部分

| ztrade 的做法 | 为什么不适合 Vibe-Trading |
|---|---|
| `cards/*.yaml` **同时**被复制进 `dataset_catalog` 表 | 双写是为了 ztrade 自己的 `lake.duckdb` 查询加速；Vibe-Trading 只需要 `describe()` 一个入口 |
| `onboarding: {tier: config}` | 那是数据接入流程的分级，与消费无关 |
| `sync_flow`（Prefect flow 名） | Vibe-Trading 不跑 Prefect（02 §2 已决定） |
| `tier: full/config` | ztrade 的数据完整度分级，Vibe-Trading 无对应概念 |
| 对远程源也做 `n_corrupt` / `corrupt_samples` | 远程源没有"文件损坏"概念；Vibe-Trading 的等价物是**采集失败日期** |

---

## 9. 实施顺序

| 阶段 | 内容 | 依赖 | 工作量 |
|---|---|---|---|
| **A** | 为 P1 的两个数据集（`moneyflow` / `dragon_tiger`）写卡片 | 无 | ~2 个 YAML |
| **B** | `cards.py` 加载器 + 与实测 schema 比对 | A | ~80 行 |
| **C** | 采集校验改为读卡片（替代硬编码列名） | A/B | ~80 行 |
| **D** | `GET /data/local-datasets` 返回 `grain`/`columns`/`caliber` | B | ~60 行后端 |
| **E** | 前端「本地数据集」tab 渲染上述字段 | D | ~80 行 |
| **F** | agent 工具返回 `card` 摘要 | D | ~40 行 |
| **G** | 漂移检测（周期性比对卡片与实测 schema） | B | ~60 行 |

**A 是所有后续的前提**：卡片不写，`contract.py` 就没有校验依据，采集写出来的数据
可能连列名都不对。所以 P1 第一步不是写采集代码，是先定卡片。

---

## 10. 一句话总结

ztrade 的卡片设计真正的价值不在字段数量，而在**把"这一列能不能直接用"写进了
数据结构**——`unit`、`nullable`、`semantics` 三者合起来，让下游不必猜。

Vibe-Trading 缺的正是这层：它有 26 个数据源的能力矩阵（源级），却没有一行列级说明。
补上这一层，`/data` 页面才能从"有哪些源"进化到"这份数据怎么用"。
