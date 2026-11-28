# 02 · 架构设计

> **v0.8 方向修正**：本方案**完全独立在 Vibe-Trading 内实现**，对 ztrade 只借鉴
> 设计思想（分区布局、数据卡片、原子写），**不读取它的数据、不调用它的接口、
> 不写入它的目录**。v0.7 及更早版本"采集后写入 ztrade 湖"的设计已作废，理由见 §8。

---

## 0. 决策状态：已确定 · 采用 B 方案

| 项 | 值 |
|---|---|
| 状态 | **DECIDED（定稿，作为实施依据）** |
| 选定方案 | **B · Vibe-Trading 自建本地数据仓**（§2） |
| 决策日期 | 2026-11-28 |
| 数据落点 | `~/.vibe-trading/datasets/local/`（可用 `VIBE_TRADING_LOCAL_DATASET_ROOT` 覆盖） |
| 读取方式 | 自有 DuckDB reader（`hive_partitioning=true`，分区裁剪） |
| 与 ztrade 的关系 | **无运行时依赖**，仅借鉴设计 |
| **复权口径** | **只存原始价 + 复权因子，读取侧实时复权**（§2.2，不可协商） |

实施时以本篇为架构依据：字段契约见 03、数据说明见 08、模块拆分见 10、
工程细节见 06、调度与 UI 见 07。

---

## 1. 目标与非目标

### 目标

1. 在 `/data` 页面选择「数据集 + 日期范围」，一键采集到**本地自有仓**
2. 支持增量（已有分区不重拉）与定时（每日收盘后自动补）
3. 采集后可用自有 `reader` 查询（DuckDB 直接扫 Parquet）
4. 后续回测可直接从本地读取，不再走网络

### 非目标

- ❌ **不依赖 ztrade 的任何运行时**（不装它的包、不启它的进程、不读它的文件）
- ❌ 不把数据写进其他项目的数据目录
- ❌ 不在页面上动态生成 Prefect flow 代码
- ❌ 不试图把期权链 / L2 / 新闻 / 排行快照本地化
- ❌ 不追求"被 ztrade 自动识别"（若将来需要，做成显式导出，另议）

---

## 2. 方案选择：采用 B（Vibe-Trading 自建仓）

### 2.1 对比与结论

| 维度 | A. 写入 ztrade 的湖（已废弃） | **B. Vibe-Trading 自建仓（选定）** |
|---|---|---|
| 采集在哪跑 | Vibe-Trading | Vibe-Trading |
| **数据归属** | 混乱：自己采的住在别人家 | **自有**：`~/.vibe-trading/datasets/local/` |
| **契约来源** | 必须读 ztrade 的 `view_columns` | **自定卡片**（借鉴其字段设计） |
| **读取方式** | ztrade `api.read` | **自有 DuckDB reader** |
| **外部进程** | 需子进程调 `C:\Python311\python.exe` | **无** |
| **额外动作** | 采集后要触发 `ztrade lake build` | **无** |
| 双写冲突 | 若 ztrade 也采同一数据集则可能撞车 | **不可能** |
| 卸载/清理 | 不敢删（怕误删 ztrade 数据） | 删自己目录即可 |
| 复用 ztrade 已有数据 | 天然 | **放弃**（见 §8 的取舍说明） |
| 新增代码量 | 少（借 `api.read`） | 多写 ~80 行 reader |

**选定 B**：数据所有权不能两家共有。多写 80 行 reader 换取"零外部依赖 + 零污染风险"
是明确划算的，且 `duckdb` 已是现有依赖。

**决策已定稿**，A 方案仅作为决策记录保留，不再作为备选。

### 2.2 复权：架构级约束（不可协商）

复权不是"实现细节"，它决定存储格式，必须在架构层定死。

**根因**：前复权价锚定「最新交易日的因子」——

```
前复权价(t) = 原始价(t) × adj_factor(t) / adj_factor(最新)
```

每次新除权都会让 `adj_factor(最新)` 变大，**所有历史日期的前复权价同步变小**。
因此任何前复权序列一旦落盘，下一次除权就整体失效，且**不会报错**。

| 数值示例（000001.SZ） | `adj_factor(最新)` | 2024-06-13 的前复权 close |
|---|---|---|
| 2026-11-28 存入 | 107.19 | 10.80 × 100 / 107.19 = **10.076** |
| 2027-06 再次除权 | 115.00 | 10.80 × 100 / 115.00 = **9.391**（偏差 7.3%） |

**四条铁律**（违反任一条即视为架构缺陷）：

| # | 约束 | 落地位置 |
|---|---|---|
| 1 | **只存原始价**（不复权），永不存前复权序列 | `run.py` 写入前强制检查 |
| 2 | 行情类采集必须**同批**采 `adj_factor`，不允许"有价无因子" | `plan.py` 将两者绑定为同一任务 |
| 3 | 复权在**读取侧内存**完成（`apply_qfq`），结果不落盘 | `local_dataset_loader.fetch()` |
| 4 | 写入前校验：除权日 `pre_close` 必须等于「前日 close ÷ 因子比值」，非除权日必须等于前日 close | `contract.py` 第 9 条（03 §5） |

### 2.2.1 `pre_close` 的实测语义（2026-11-28 验证）

tushare `daily` 返回的 `pre_close` **不是原始昨收**，而是**除权调整后的昨收**：

```
除权日：  pre_close = 前一日 close ÷ (adj_factor_t / adj_factor_{t-1})
非除权日：pre_close = 前一日 close
```

三条 2026-11-27 除权样本，全部精确到分：

| 代码 | 前日 close | 因子比值 | 前日 ÷ 比值 | 实际 `pre_close` | 差 |
|---|---|---|---|---|---|
| `002532.SZ` | 9.90 | 1.031244 | 9.6001 | 9.60 | 0.0001 |
| `002601.SZ` | 14.36 | 1.020611 | 14.0700 | 14.07 | 0.0000 |
| `300236.SZ` | 62.98 | 1.004799 | 62.6792 | 62.68 | 0.0008 |

对照组（因子未变）：`000001.SZ` 前日 `close=12.45`，当日 `pre_close=12.45`，相等。

**为什么必须是这个语义**：`change = close - pre_close` 与 `pct_chg` 因此反映**真实涨跌**。
以 `002532` 为例，当日 `pct_chg = 0.43 / 9.60 = 4.4792%`（与返回值一致）；
若用原始昨收 9.90 计算，会得到 `-3%` 的假暴跌——**除权日就变成一个虚假的负向信号**。

**对校验的直接影响**：第 9 条若照字面写成「`pre_close` 应等于前日 `close`」，
**每个除权日都会误报 FATAL**。公式必须带上因子比值。

**对卡片的影响**：`pre_close` 的 `semantics` 必须写明「除权调整后，不等于前日 close」，
否则下游会把它当原始昨收与 `close` 序列直接比较。

**价格本身仍未复权**：`open/high/low/close` 是原始价，只有 `pre_close` 被调整。
这正是铁律 1 要求的形态——前者可直接落盘，后者不能。

---

**因子缺失时的行为**：丢弃该标的，**不回退到原始价** —— 沿用项目既有哲学
（`tushare.py:267-276` 的注释与实现）。

**为什么不存后复权**：后复权可持久化（锚定首个交易日），但绝对价严重失真
（长期标的高达数万元），无法与市价对照，不适合作为主存储。若确需长期可比序列，
另建 `*_hfq` 数据集**并存**，不替代原始价。

**P1 范围的选择**：P1 只采 `moneyflow` / `dragon_tiger`（无复权概念），
行情类留到 P4 与 `adj_factor` 一起做。这是**规避而非绕开**——行情一旦入库，
就必须同时满足上述四条，没有中间态。

---

## 3. 推荐架构

### 3.1 分层（单进程，无外部服务）

```
┌──────────────────────────────────────────────────────────────┐
│ 前端  /data → 「本地数据集」tab                               │
│   数据集列表（来自自有卡片 + 实时扫描）                        │
│   [新建采集任务] 数据集 / 起止日期 / 是否定时                  │
└───────────────────────────┬──────────────────────────────────┘
                            │ REST
┌───────────────────────────▼──────────────────────────────────┐
│ Vibe-Trading 后端（同进程，无外部依赖）                        │
│                                                               │
│  local_ingest/cards.py    自有 YAML 卡片（借鉴 ztrade 字段）   │
│  local_ingest/reader.py   DuckDB 扫 Parquet（读）              │
│  local_ingest/contract.py 列契约 + 9 条校验（03 篇）           │
│  local_ingest/plan.py     拆 chunk + blockers                 │
│  local_ingest/run.py      取数 → 转换 → 校验 → 原子写          │
│  local_ingest/store.py    SQLite 作业表（06 §2）               │
│  local_ingest/routes.py   HTTP 层                             │
└───────────────────────────┬──────────────────────────────────┘
                            │ 取数（复用现有能力）
                ┌───────────▼────────────┐
                │ backtest/loaders（27 源 + 回退链 + 限流）│
                └───────────┬────────────┘
                            │ 文件系统
┌───────────────────────────▼──────────────────────────────────┐
│ ~/.vibe-trading/datasets/local/     ← 自有数据仓              │
│   <dataset>/trade_date=YYYY-MM-DD/part-0000.parquet           │
│   （Hive 分区 + zstd + 原子 rename，布局借鉴 ztrade）           │
└──────────────────────────────────────────────────────────────┘
```

### 3.2 关键设计决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 采集器位置 | Vibe-Trading 内部 | 复用 27 源 + 回退链 + 限流，零移植 |
| **数据归属** | **自有仓** `~/.vibe-trading/datasets/local/` | 写自己家；血缘清晰，删除无风险 |
| 存储格式 | Hive 分区 + Parquet + zstd | 借鉴 ztrade：DuckDB 原生支持、按日期裁剪、可增量 |
| 数据说明 | 自有 YAML 卡片 | 借鉴 ztrade 的 `grain`/`unit`/`semantics` 设计（08 篇） |
| 读取 | 自有 DuckDB reader | 无外部进程，可跨数据集 join |
| 调度 | Vibe-Trading scheduler | 已有 `SystemJobSpec` 机制（07 篇） |
| 与 ztrade 的关系 | **无运行时依赖** | 仅设计参考，不读、不写、不调 |

---

## 4. 数据流（一次完整采集）

```
① 计划     POST /data/local-ingest/plan
             ├─ 读自有卡片得到期望列/单位/口径
             ├─ 扫自有仓判断哪些日期已有分区（幂等）
             └─ 返回 {chunks, skipped_dates, estimated_rows, writable, blockers}

② 创建     POST /data/local-ingest/jobs
             ├─ 落 job 记录（自有 SQLite）
             └─ 返回 job_id

③ 执行     worker 逐 chunk（串行）
             ├─ 取数：backtest/loaders → DataFrame
             ├─ 转换：按卡片映射列名/单位（03 篇）
             ├─ 校验：9 条规则，fatal 则跳过该日
             └─ 写盘：.tmp-<uuid> → os.replace 到 part-0000.parquet

④ 收尾     ├─ 刷新卡片缓存 + 仓扫描缓存
             └─ 记录审计（rows_written / dates_failed / duration）

⑤ 可见     GET /data/local-datasets?refresh=1
             └─ 页面显示分区数、行数、最新日期、陈旧天数
```

**与 v0.7 的差异**：④ 不再有"触发 `ztrade lake build`"——自有仓不需要视图，
DuckDB 直接扫目录。

### 幂等与断点续传

| 机制 | 做法 |
|---|---|
| 幂等 | 按 `trade_date` 判断分区是否存在；存在则跳过（除非 `force=1`） |
| 原子写 | 先写 `.tmp-<uuid>` 再 `os.replace`（同盘保证原子性） |
| 断点续传 | job 记录已完成日期集合，重启后从缺口继续 |
| 失败隔离 | 单日失败不中断整体，记入 `dates_failed` |
| 尾部保护 | 不写"未收盘"的当日数据（复用 `loader_cache_range_is_final` 语义） |
| 空数据 | 不创建空分区（避免"存在但无数据"的歧义） |

---

## 5. 接口设计

### 5.1 元数据

```
GET /data/local-datasets?refresh=0
→ {
    "ok": true,
    "root": "C:\\Users\\zouha\\.vibe-trading\\datasets\\local",
    "summary": {"datasets": 2, "rows": 1300000, "stale": 1},
    "datasets": [{
      "name": "moneyflow",
      "title": "个股资金流",
      "grain": "一行 = 一只股票在一个交易日的资金流分档统计",
      "primary_key": ["stock_code", "trade_date"],
      "exists": true,
      "partitions": 244,
      "rows": 1300000,
      "bytes": 52428800,
      "first_date": "2024-01-02",
      "latest": "2024-12-31",
      "stale_days": 1,
      "columns": [{"name": "main_net", "dtype": "DOUBLE", "unit": "元",
                   "nullable": true, "semantics": "主力净流入；NULL 表示未披露"}],
      "caliber": {"adjustment": "not_applicable", "volume_unit": "股"},
      "warnings": []
    }]
  }
```

**没有 `wired` 字段了**：数据就在自己的仓里，读得读不得由 `reader` 决定，
不需要跨系统状态。

**`caliber.adjustment` 的取值域**（与 §2.2、03 §4 对应）：

| 值 | 含义 | 适用数据集 |
|---|---|---|
| `raw` | 原始价（未复权） | `daily_kline` / `etf_daily` / `index_daily` —— **行情类唯一允许落盘的形式** |
| `not_applicable` | 该数据无价格，不涉及复权 | `moneyflow` / `dragon_tiger` / `margin_detail` |
| `hfq` | 后复权（可选并存数据集） | `daily_kline_hfq`（仅长期收益研究，不替代 `raw`） |

**不存在 `qfq` 取值** —— 前复权不落盘，需要时由 loader 用 `apply_qfq` 现算。
这个枚举本身就是 §2.2 那条铁律的机器可读表达。

### 5.2 采集

```
POST /data/local-ingest/plan
{ "dataset": "moneyflow", "start_date": "2024-01-01",
  "end_date": "2024-12-31", "force": false }
→ { "chunks": 244, "skipped_dates": 0, "estimated_rows": 1300000,
    "writable": true, "blockers": [] }

POST /data/local-ingest/jobs
{ ...同上... , "schedule": "manual" | "daily" }
→ { "job_id": "...", "state": "queued" }

GET  /data/local-ingest/jobs?state=all
GET  /data/local-ingest/jobs/{id}
POST /data/local-ingest/jobs/{id}/cancel
POST /data/local-ingest/jobs/{id}/resume
```

`blockers` 枚举见 07 §3.3。原 `not_registered`（对端未登记）替换为
**`card_missing`**（本仓卡片缺失）——校验对象从"别人的注册表"变成"自己的卡片"。

---

## 6. 模块划分

> 逐模块接口与依赖分层见 `10-module-layout.md`。

| 路径 | 职责 | 预估行数 |
|---|---|---|
| `agent/src/data_gateway/local_ingest/`（包） | `settings` / `errors` / **`cards`** / **`reader`** / `contract` / `plan` / `run` / `store` / `service` / `routes` + 测试 | ~1050 |
| `frontend/src/pages/DataCatalog.tsx` | 新增「本地数据集」tab | ~200（增量） |
| `frontend/src/components/settings/LocalIngestPanel.tsx` | 采集任务表单 + 任务列表 | ~250 |
| `agent/src/data_gateway/local_ingest/cards/*.yaml` | 每个数据集一份说明卡（08 篇） | 按数据集数 |

配置（`agent/.env`）：

```dotenv
# ─── 自有数据仓（可改，默认 ~/.vibe-trading/datasets/local）──
VIBE_TRADING_LOCAL_DATASET_ROOT=
VIBE_TRADING_LOCAL_INGEST_DB=          # 默认 ~/.vibe-trading/local_ingest.db

# ─── 行为 ──────────────────────────────────────────
VIBE_TRADING_LOCAL_INGEST_MAX_DATES=2000
VIBE_TRADING_LOCAL_INGEST_FINAL_ONLY=1
VIBE_TRADING_LOCAL_INGEST_AUTO=1
```

**注意**：数据目录**可以配置**了。v0.7 说"路径归 ztrade 所以不可配"，
现在数据是自己的，路径自然由自己决定——只需注意换目录后旧数据不会自动迁移。

---

## 7. 与现有系统的边界

| 边界 | 约定 |
|---|---|
| **与 ztrade** | **无运行时关系**。不 import、不子进程、不读写其目录 |
| 与 `cache/loaders` | 互不复用：缓存按 `(source, symbol, range)` 分键，本方案按 `trade_date` 分区 |
| 与 `datasets/history` | 互不复用：那是 `jsonl.gz` 的下载产物，本方案是 Parquet 面板 |
| 与回测 loader | 采集读 loader，但**不回写** loader 缓存；两者独立 |
| 不覆盖既有分区 | 除非 `force=1`（只影响自己的数据，风险已大幅降低） |
| 不写"混合口径"数据 | 见 03 篇，同数据集内口径必须一致 |

---

## 8. 被放弃的方案与取舍（重要决策记录）

### 8.1 曾采用：写入 ztrade 的 Parquet 湖

**做法**：采集器在 Vibe-Trading，数据写进 `ztrade/data/lake/published/`，
读取走 `ztrade.data.api`。

**放弃理由（四条硬伤）**：

1. **所有权倒挂**：自己采的数据住在别人家，卸载/备份/清理都说不清归属
2. **契约反向耦合**：要写对列名必须先读 ztrade 的 `view_columns`——采集器反过来
   依赖被采集侧的定义
3. **绕过审计**：ztrade 的写入有 `sync_run` 审计，外部直接写文件等于绕开它
4. **双写冲突**：若 ztrade 将来也采同一数据集，两个系统写同一目录，谁覆盖谁不可预测

### 8.2 曾考虑：只读桥接 ztrade（数据自建，ztrade 仅只读）

**放弃理由**：仍然需要子进程 + `api.describe()` + 路径探测，为“看一眼别人已经有的
8 个数据集”引入一整套跨进程协议，收益远小于成本。

**替代**：如果将来确实想参考 ztrade 的数据，直接用它自己的 CLI 或 DuckDB 查看即可，
不进入本方案的运行时。

### 8.3 曾考虑：复用 `cache/loaders` 作为存储

**放弃理由**：缓存按 `(source, symbol, range)` 分键，无法做"某日全市场横截面"查询，
也不支持跨数据集 join——而这正是本方案的核心价值。

### 8.4 借鉴但不依赖的部分

| 借鉴 | 从哪来 | 怎么用 |
|---|---|---|
| Hive 分区布局 | ztrade `core/storage.py` | 自己实现写入 |
| 原子 rename | ztrade `ingest_parquet` | 自己实现 |
| 空表不建分区 | 同上 | 自己实现 |
| 数据卡片字段设计 | ztrade `cards/*.yaml` | 自己写 YAML（08 篇） |
| 卡片的 `card_warnings` 思路 | ztrade `describe()` | 自己做漂移检测 |

**一句话**：学它的**设计**，不用它的**东西**。
