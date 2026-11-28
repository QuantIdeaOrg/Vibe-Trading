# 01 · 现状盘点

> 所有数字为 2026-11-28 在本机实测，命令与来源标注在每节末尾。
>
> **v0.8 说明**：本篇描述的 ztrade 数据湖、`data.api`、`dataset_catalog` 等，
> 自 v0.8 起**仅作为设计参考**保留。当前方案（02 §8.1）不再接入 ztrade 的任何运行时，
> 数据写入自有仓 `~/.vibe-trading/datasets/local/`。

---

## 1. Vibe-Trading 的数据取用能力

### 1.1 行情数据源（`agent/backtest/loaders/registry.py`）

`FALLBACK_CHAINS` 定义了按市场的尝试顺序，共 27 个已注册 loader：

| 市场 | 默认链 |
|---|---|
| `a_share` | tencent → eastmoney → baostock → yahoo → akshare → tushare → local |
| `us_equity` | yahoo → stooq → sina → eastmoney → yfinance → … → local |
| `hk_equity` | tencent → eastmoney → yahoo → futu → akshare → yfinance → tushare → longbridge → local |
| `crypto` | okx → binance → ccxt → yfinance → local |
| `futures` | akshare → local |
| `fund` | tushare → akshare → local |
| `macro` | akshare → tushare |

**关键约束**（`registry.py:36-38`, `:101-129`）：

- `VALID_SOURCES` 是**硬编码集合**，回测 config 的 `source` 字段校验依赖它
- `_loader_modules` 是**硬编码模块列表**，新 loader 必须加入才会被自动发现
- 有回归测试 `test_valid_sources_covers_all_registered_loaders` 强制两者一致
- `MARKET_DATA_ORDER_*` 环境变量**只能重排已有源**，不能新增

→ 新增本地源必须改代码，这一步无法绕过。

### 1.2 数据类工具（`agent/src/tools/`，29 个）

按「能否变成时序面板」的三分法：

| 分类 | 工具 | 结论 |
|---|---|---|
| **面板型（可落地）** | `get_market_data` · `get_fund_flow` · `get_dragon_tiger` · `get_margin_trading` · `get_block_trades` · `get_shareholder_count` · `get_lockup_expiry` · `get_financial_statements` · `get_fund_nav` · `get_sector_info` · `screen_market`(部分) · `get_northbound_flow` | 约 12 个 |
| **半结构化（可落但需转换）** | `get_fundamentals`(PIT) · `get_institutional_holdings`(13F/季) · `etf_holdings`(季) · `get_stock_profile`(键值周更) | 约 4 个 |
| **快照/查询型（不宜落地）** | `get_options_chain` · `orderbook_depth` · `get_stock_news` · `get_research_reports` · `search_broker_reports` · `get_cn_announcements` · `research_papers` · `prediction_market` · `iwencai_search` · `search_symbol` · `get_sec_filings` | 约 11 个 |

**判断标准**：能被「某一天的完整横截面」描述 → 可落地；只能被「某个时刻」描述 → 不落地。

### 1.3 取数主源分布（`agent/src/tools/*.py`）

| 数据 | 主源 | tushare 角色 |
|---|---|---|
| 资金流 | `push2his.eastmoney.com/api/qt/stock/fflow/...` | 回退 |
| 龙虎榜 | `datacenter-web.eastmoney.com` + `RPT_DAILYBILLBOARD_DETAILS` | 回退 |
| 两融 | `RPTA_WEB_RZRQ_GGMX` | 回退 |
| 大宗交易 | `RPT_DATA_BLOCKTRADE` | 无回退 |
| 股东户数 | `RPT_HOLDERNUM_DET` | 无回退 |
| 解禁 | `RPT_LIFT_STAGE` | 无回退 |
| 三张报表 | `RPT_F10_FINANCE_*` | A股不走 tushare |
| 板块 | `push2.eastmoney.com/api/qt/slist/get` | 无回退 |

→ 采集器复用这些工具即可，**不需要在 ztrade 侧重写取数逻辑**。

---

## 2. ztrade 的数据现状（实测）

### 2.1 数据湖目录

```
c:/Users/zouha/ztrade/data/lake/
  lake.duckdb          5.0 MB     ← 含 dataset_catalog（BASE TABLE）+ 10 个视图
  published/        2855.0 MB     ← Parquet 分区目录
```

`lake.duckdb` 中的对象（`information_schema.tables`）：

```
VIEW        cf_individual / cf_industry / daily_basic / daily_kline /
            dt_daily / etf_daily / fund_adj / fund_nav / index_daily / industry_kline
BASE TABLE  dataset_catalog / lake_build
```

### 2.2 已落地数据集（`published/` 目录扫描）

| 数据集 | 分区 | 文件 | 大小 | 起止日期 |
|---|---|---|---|---|
| `daily_basic` | 2648 | 2792 | 998.6 MB | 2016-01-04 ~ 2026-11-27 |
| `index_daily` | 2648 | 2648 | 876.9 MB | 2016-01-04 ~ 2026-11-27 |
| `daily_kline` | 2648 | 2648 | **458.5 MB** | 2016-01-04 ~ 2026-11-27 |
| `stock_cross_section_ret` | 2648 | 2648 | 234.7 MB | 2016-01-04 ~ 2026-11-27 |
| `fund_nav` | 702 | 702 | 137.8 MB | 2024-01-02 ~ 2026-11-26 |
| `etf_daily` | 2648 | 2648 | 125.3 MB | 2016-01-04 ~ 2026-11-27 |
| `industry_kline` | 2641 | 2641 | 22.9 MB | 2016-01-04 ~ **2026-11-20** |
| `fund_adj` | 0 | 1 | 0.1 MB | 单文件，无分区 |

**已观察到的陈旧问题**（正是需要页面暴露的）：

- `industry_kline` 最新到 11-20（落后 7–8 天）
- `fund_nav` 最新到 11-26（落后 1 天）

### 2.3 `dataset_catalog` 表结构（21 个字段）

```
name, title, domain, storage, date_field, code_field, db, table_name,
sync_flow, deprecated, description, query_name, view_available, view_status,
layout, n_files, n_corrupt, corrupt_samples, view_columns, built_at
```

样例（`cf_individual` 个股资金流）：

```
title        : 个股资金流向
domain       : 资金流
storage      : parquet
view_status  : created
n_files      : 2591
n_corrupt    : 0
view_columns : ["stock_code","trade_date","main_net","inflow","outflow","amount",
                "buy_sm_vol","buy_sm_amount", ... ,"net_mf_amount","source"]
```

**这是列名契约的权威来源**——采集器应从这里读列定义，而不是硬编码。

### 2.4 ztrade 官方数据 API（`src/ztrade/data/api.py`）

```python
api.list_datasets(domain=None, storage=None, include_deprecated=True) -> list[dict]
api.describe(name) -> dict   # 22 个字段
api.read(name, start, end, columns=..., filters=..., limit=...) -> DataFrame
api.latest(name) -> str | None
api.available_dates(name) -> list[str]
api.count(name) -> int
```

`describe()` 实测返回字段：

```
name, title, domain, storage, date_field, code_field, db, table,
sync_flow, description, deprecated, card, table_name, card_name,
exists, layout, partitions, latest, columns, columns_detail,
units, card_warnings
```

其中最有价值的是 `exists`（登记了但未落地会为 false）、`partitions`、
`latest`、`columns_detail`（含 dtype/unit/nullable）、`card_warnings`。

### 2.5 登记 vs 实际落地的差距

```
api.list_datasets()  → 21 个登记数据集
published/ 目录      → 8 个实际存在
```

差集包含 `cf_hsgt`、`cf_individual`、`cf_industry` 等。**这说明"登记"不等于"有数据"**，
页面必须用 `exists` 字段区分，否则会误导。

---

## 3. 环境隔离现状

| 项目 | 系统 Python `C:\Python311` | Vibe-Trading `.venv` |
|---|---|---|
| `import ztrade` | ✅ 可用 | ❌ 无 |
| `pymysql` | ✅ 有 | ❌ 无 |
| `duckdb` | ✅ 有 | ✅ 有 |
| `pandas` | ✅ 有 | ✅ 有 |
| `pytest` | — | ❌ 无（只有运行依赖） |

**结论**：

- Vibe-Trading 不能直接 `import ztrade`（也不建议装，`sqlalchemy`/`prefect` 依赖有冲突风险）
- 跨系统调用需走**子进程**：`C:\Python311\python.exe -c "..."` 输出 JSON
- ztrade 查 MariaDB（复权因子）在系统 Python 侧可行，Vibe-Trading 侧不可行

---

## 4. 两个系统的能力交集

| 能力 | Vibe-Trading | ztrade | 交集结论 |
|---|---|---|---|
| 行情日线 | 27 源实时 | 6 个数据集本地 | ztrade 覆盖面更广（含 `daily_basic` 估值） |
| 资金面（资金流/龙虎榜/两融/大宗） | 有工具，实时拉 | 部分有（`cf_*`） | **互补，可采集补齐** |
| 财务三表 | 有工具（东财） | 无 | 可采集新增 |
| 指数成分/权重 | 需 tushare | 无 | 可采集新增 |
| 期权链 / L2 / 新闻 | 有工具 | 无 | **不适合落地** |
| 定时调度 | 有 scheduler（`VIBE_TRADING_ENABLE_SCHEDULER`） | 有 Prefect | 二选一，见 05-Q5 |
| 数据读取接口 | loader + data_gateway | `data.api` + lake.duckdb | 分别服务于回测 / 研究 |

---

## 5. 本篇小结

1. Vibe-Trading 的取数能力**足以支撑采集**，不需要在 ztrade 侧重写数据源客户端
2. ztrade 已具备完整的**存储契约与读取接口**（`dataset_catalog` + `data.api`）
3. 两个系统的**边界清晰**：Vibe-Trading 负责"取"，ztrade 负责"存与读"
4. 最需要注意的不是技术可行性，而是**数据口径一致性**（见 03）
