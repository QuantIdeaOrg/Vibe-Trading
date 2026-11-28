# 06 · 工程细节

> 02 篇给出了架构与接口契约，本篇补充**实施时必然会碰到、但架构图上看不到**的细节：
> 子进程协议、作业表结构、状态机、错误分类、并发控制、配置清单。

---

## 1. 跨系统调用协议

### 1.1 已删除的跨进程协议

v0.7 用子进程调 ztrade 的 `data.api` 取元数据。v0.8 改为自有仓后，这整层消失：

| v0.7 的做法 | v0.8 替代 |
|---|---|
| 子进程调 `C:\Python311\python.exe` | 无外部进程 |
| `api.describe()` 取列定义 | 读自有 YAML 卡片（08 篇） |
| `api.read()` 读数据 | 自有 DuckDB 扫 Parquet |
| `__ZTRADE_JSON__` 前缀标记 stdout | 无（同进程，不解析子进程输出） |
| 30s 超时 + 四级降级分支 | 无 |
| 从 `published_root()` 读路径展示 | 直接用自有配置项 |

**连带作废的推论**：v0.7 §6.1 说"路径归 ztrade 所以只读不可配"——数据现在是自己的，
`VIBE_TRADING_LOCAL_DATASET_ROOT` **可以配置**（02 §6）。

### 1.2 读取实现（自有 DuckDB）

```python
# agent/src/data_gateway/local_ingest/reader.py
import duckdb

def read(
    dataset: str,
    start: str | None = None,
    end: str | None = None,
    *,
    columns: list[str] | None = None,
    limit: int | None = None,
) -> pd.DataFrame:
    """按日期区间读自有仓的 Parquet 分区。"""
    glob = f"{settings().root}/{dataset}/trade_date=*/*.parquet"
    select = ", ".join(columns) if columns else "*"
    where, params = [], []
    if start:
        where.append("trade_date >= ?")
        params.append(start)
    if end:
        where.append("trade_date <= ?")
        params.append(end)
    sql = (
        f"SELECT {select} FROM read_parquet(?, hive_partitioning=true)"
        + (f" WHERE {' AND '.join(where)}" if where else "")
        + " ORDER BY trade_date"
        + (f" LIMIT {int(limit)}" if limit else "")
    )
    with duckdb.connect() as con:
        return con.execute(sql, [glob, *params]).df()
```

**`hive_partitioning=true` 是关键**：让 DuckDB 从目录名解析出 `trade_date` 列，
并且把 `WHERE trade_date >= ?` 下推到**分区裁剪**——只扫相关日期的文件，
不读全量数据。

### 1.3 元数据怎么来（不再调外部接口）

| 字段 | 来源 | 成本 |
|---|---|---|
| 列名 / 类型 / 单位 / 语义 | `cards/<dataset>.yaml`（08 篇） | 读一个文件 |
| 分区数 | 数 `trade_date=*` 目录 | 毫秒 |
| 行数 | `SELECT count(*)`（走 Parquet row-group 元数据，不读数据） | 1–3 秒/数据集 |
| 起止日期 | 目录名排序取首尾 | 毫秒 |
| 总字节 | 递归 `stat` | ~100ms |
| 陈旧天数 | `today - latest` | 0 |
| 警告 | 卡片与实际 schema 比对（08 §6） | 读一个分区 footer |

**降级**：

| 情况 | 端点返回 | 前端表现 |
|---|---|---|
| 数据仓不存在 | `{"ok": false, "reason": "root_missing"}` | 「尚未采集任何数据」+ 引导按钮 |
| 卡片缺失 | `ok: true`，该行无 `columns` | 标注「无说明」，数据仍可读 |
| 分区损坏 | `ok: true`，`warnings` 带该分区 | 显示警告，不中断查询 |

**任何情况下都不抛 5xx** —— 本地数据是增强功能，不可用不应影响其他 tab。

---

## 2. 作业数据模型

采集任务需要一个轻量持久层。**不引入 ORM、不写 MariaDB**，
用独立的 SQLite 文件（默认 `~/.vibe-trading/local_ingest.db`）。

```sql
CREATE TABLE IF NOT EXISTS local_ingest_jobs (
  job_id        TEXT PRIMARY KEY,
  dataset       TEXT NOT NULL,
  start_date    TEXT NOT NULL,          -- YYYY-MM-DD
  end_date      TEXT NOT NULL,
  interval      TEXT NOT NULL DEFAULT '1D',
  schedule      TEXT NOT NULL DEFAULT 'manual',   -- manual | daily
  state         TEXT NOT NULL,          -- 见 §3
  total_chunks  INTEGER NOT NULL DEFAULT 0,
  done_chunks   INTEGER NOT NULL DEFAULT 0,
  failed_chunks INTEGER NOT NULL DEFAULT 0,
  rows_written  INTEGER NOT NULL DEFAULT 0,
  blockers_json TEXT,                   -- plan() 返回的不可写原因
  error         TEXT,
  created_at    TEXT NOT NULL,
  started_at    TEXT,
  finished_at   TEXT
);

CREATE TABLE IF NOT EXISTS local_ingest_chunks (
  job_id       TEXT NOT NULL,
  trade_date   TEXT NOT NULL,
  state        TEXT NOT NULL,           -- pending | running | done | skipped | failed
  rows_written INTEGER NOT NULL DEFAULT 0,
  attempts     INTEGER NOT NULL DEFAULT 0,
  error        TEXT,
  updated_at   TEXT NOT NULL,
  PRIMARY KEY (job_id, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_chunks_state
  ON local_ingest_chunks (job_id, state);
```

**为什么按日期存 chunk 而不是只存整体进度**：

- 断点续传需要知道**哪一天失败**，而不只是"完成了 60%"
- 重试只需扫 `state='failed'` 的行
- 幂等判断（分区是否已存在）与 chunk 表互为冗余，任一损坏都能恢复

---

## 3. 状态机

```
                    ┌──────────── pause ────────────┐
                    ↓                               │
queued ──start──→ running ──done──→ completed       │
                    │                               │
                    ├──partial(部分日期失败)──→ partial
                    ├──cancel──→ cancelled
                    └──fatal──→ failed
```

| 状态 | 含义 | 可执行操作 |
|---|---|---|
| `queued` | 已创建，未开始 | cancel |
| `running` | 正在执行 | pause / cancel |
| `paused` | 已暂停 | resume / cancel |
| `completed` | 全部日期成功 | — |
| `partial` | 部分日期失败（其余成功） | resume（只重试失败日期） |
| `failed` | 致命错误（如列契约不匹配） | 不可 resume，需修配置后新建 |
| `cancelled` | 用户取消 | — |

**`partial` 与 `failed` 的区别很重要**：前者是"3 天限流失败，其余 241 天成功"，
重试即可；后者是"moneyflow 的列名和卡片声明的 `columns` 对不上"，重试一万次也没用。

---

## 4. 错误分类与重试

| 类别 | 典型表现 | 重试 | 归类 |
|---|---|---|---|
| 限流 | 429 / "每分钟" / "太快" | 退避 5s→20s→40s，最多 3 次 | chunk 级失败 |
| 鉴权 | 401 / token 无效 | **不重试** | fatal（提示检查凭据） |
| 空数据 | 返回 0 行（节假日、停牌） | **不重试**，记 `skipped` | 正常 |
| 网络 | 超时 / 连接重置 | 重试 2 次 | chunk 级失败 |
| 契约不匹配 | 列名缺 / 类型不符 | **不重试** | fatal（整个数据集不可写） |
| 磁盘 | 空间不足 / 权限 | **不重试** | fatal |

判断顺序：**先判致命，再判可重试**。避免把"列名不对"当成"网络抖动"重试 3 次。

---

## 5. 并发与限流

| 约束 | 做法 |
|---|---|
| 单 job 内 | 串行执行 chunk（按日期升序），避免同源并发打爆配额 |
| 跨 job | 全局最多 1 个 running job（SQLite 行锁 + 内存标记） |
| per-source | 复用 `eastmoney_client` 的 per-host 间隔；tushare 用现有令牌桶 |
| 避开配额高峰 | tushare 在 18:00–19:00 是全社会高峰，本采集器排 19:00 之后 |

**为什么串行**：`_daily_panel` 类数据每天一次请求，244 个 chunk 串行约 4–8 分钟，
已在可接受范围；并发带来的收益远小于被限流的风险。

---

## 6. 配置项完整清单

### 6.1 配置分层：路径可配，因为数据是自己的

| 类别 | 例子 | 谁能改 | 生效方式 |
|---|---|---|---|
| **数据仓位置** | `VIBE_TRADING_LOCAL_DATASET_ROOT` | 用户（`.env`） | 重启生效；**旧数据不自动迁移** |
| 作业库位置 | `VIBE_TRADING_LOCAL_INGEST_DB` | 用户（`.env`） | 重启生效 |
| **业务参数** | 参与自动更新的数据集、回补天数、开关 | 页面（`local_ingest_auto` 表，07 §2.4） | 立即生效 |

> v0.7 曾论证"数据目录不可配"，前提是数据写进 ztrade 的湖（路径权威在对方）。
> v0.8 数据归自己，该约束随之消失 —— **路径可以配**，但要注意两点：
>
> 1. 换目录后旧数据**不会自动迁移**，需手动移动或重新采集
> 2. 同一台机器上不要让两个实例指向同一目录（无跨进程锁）

### 6.2 环境变量

```dotenv
# ─── 数据仓（可选，均有默认值）──────────────────────────
VIBE_TRADING_LOCAL_DATASET_ROOT=        # 留空 → {VIBE_TRADING_HOME}/datasets/local
VIBE_TRADING_LOCAL_INGEST_DB=           # 留空 → {VIBE_TRADING_HOME}/local_ingest.db

# ─── 行为 ──────────────────────────────────────────
VIBE_TRADING_LOCAL_INGEST_MAX_DATES=2000    # 单次任务最大日期跨度
VIBE_TRADING_LOCAL_INGEST_FINAL_ONLY=1      # 只写已收盘日期
VIBE_TRADING_LOCAL_INGEST_CARD_TTL=300      # 卡片与统计缓存（秒）

# ─── 定时（07 篇）───────────────────────────────────
VIBE_TRADING_LOCAL_INGEST_AUTO=1        # 是否播种每日任务（默认 off）
VIBE_TRADING_LOCAL_INGEST_CRON=0 19 * * 1-5   # 5 字段 cron，Asia/Shanghai

# ⚠ 不再有 VIBE_TRADING_ZTRADE_HOME / ZTRADE_PYTHON / PROBE_TIMEOUT /
#   CATALOG_TTL / BUILD_VIEWS —— 随 ztrade 耦合一并删除（02 §8.1）。
```

**`MAX_DATES` 的意义**：防止在页面上误选"2016-01-01 ~ 2026-12-31"而发起 2600 个
chunk 的任务。超限时 `plan()` 返回 blocker，要求用户缩小范围或分批。

### 6.2.1 这些值怎么被读进来（实测，最容易踩的一层）

`EnvConfig` 的 `model_config` 里**没有 `env_file`** —— pydantic 只读 `os.environ`。
而项目**从不把 dotenv 注入 `os.environ`**：`src/config/dotenv.py` 是自定义解析器，
`_read_env_values()` 只返回 `dict`，不写进程环境。

实际链路：

```
cli/main.py  _first_existing_env_path()  →  load_dotenv(override=False)
                                                    ↓
                                              os.environ
                                                    ↓
                            EnvConfig._load_from_env（按字段 alias 取值）
                                                    ↓
                                        get_env_config().data.some_field
```

**必须走最右边那条。**任何 `os.environ.get("VIBE_...")` 读 dotenv 键都是空字符串。

`local_ingest/scheduling.py` 首版正是这样写的：

```python
raw = os.environ.get(_AUTO_ENV, "").strip().lower()   # 永远 ""
```

后果：`VIBE_TRADING_LOCAL_INGEST_AUTO=1` 写了也不生效，任务从不播种，
而 API 只是安静地返回 `scheduler_enabled: false` —— 看起来像"开关没开"，
实际是"开关读不到"。

已改为：

```python
def auto_enabled() -> bool:
    return bool(get_env_config().data.vibe_local_ingest_auto)
```

并在 `DataConfig` 声明字段（与 `vibe_br_sync_enabled` 同一模式）：

```python
vibe_local_ingest_auto: EnvBool = Field(
    default=False, alias="VIBE_TRADING_LOCAL_INGEST_AUTO",
)
vibe_local_ingest_cron: str = Field(
    alias="VIBE_TRADING_LOCAL_INGEST_CRON", default="0 19 * * 1-5",
)
```

**只加载一个 dotenv，不合并**

```python
_ENV_PATH         = Path.home() / ".vibe-trading" / ".env"   # 第一优先
_PROJECT_ENV_PATH = _AGENT_DIR / ".env"                      # agent/.env
_CWD_ENV_PATH     = Path.cwd() / ".env"

def _first_existing_env_path():
    for path in _env_candidates():
        if path.exists():
            return path          # ← 只返回第一个，后面的不再看
```

`~/.vibe-trading/.env` 存在时，`agent/.env` **完全不被读取，且没有任何警告**。

> 实测代价：开关写在 `agent/.env`（`=1`），而 `~/.vibe-trading/.env` 也存在
> 但没有这个键 → 配置层取默认值 `False` → job 未播种 → UI 显示
> `scheduler_enabled: false`。排查花了很久，因为"文件里明明写了"。

自查命令：

```bash
python -c "from pathlib import Path as P; print([p for p in \
  (P.home()/'.vibe-trading/.env', P('agent/.env'), P('.env')) if p.exists()])"
```

第一个就是实际生效的那个。

**第三个坑：`MARKET_DATA_ORDER_*` 必须是完整排列**

```python
if not is_valid_source_order(market, order):
    logger.warning("Ignoring invalid %s=%r: value must be a permutation of "
                   "the default chain %s; keeping default order", ...)
```

它要求**源集合完全相同、只是顺序不同**。`local_dataset` 加入默认链后，
一个旧的 7 源配置（缺 `local_dataset`）就整体失效了 —— 而日志只是一条 warning，
不影响启动，所以很容易以"配置写了但没效果"的形式表现出来。

> 实测代价：`~/.vibe-trading/.env` 里存着
> `MARKET_DATA_ORDER_A_SHARE=tushare,baostock,tencent,eastmoney,yahoo,akshare,local`
> （7 个源），从 `local_dataset` 入链那天起就一直被忽略，实际始终用默认链。
> 也就是说"优先级配置生效"这件事，从来没有真的成立过。

**这三条的共同点**：都属于**静默失败**——不报错、不崩、不回滚，只是值不生效。
所以 `.env.example` 头部专门写了一段"哪个文件才会被加载"，因为这是唯一
用户必然会看、又恰好紧挨着他编辑的那几行的位置。

### 6.3 路径在页面上的呈现方式

```
┌─────────────────────────────────────────────────────────────┐
│ 数据目录  C:\Users\zouha\.vibe-trading\datasets\local        │
│           可在 .env 用 VIBE_TRADING_LOCAL_DATASET_ROOT 修改  │
│           52 MB · 2 个数据集                                 │
│                                    [复制路径] [打开目录]     │
└─────────────────────────────────────────────────────────────┘
```

- **可配置但不给编辑框**：`.env` 是部署参数，不该由单次会话随意改（改完要迁移数据）
- **标注修改方式**：写明变量名，用户知道去哪改
- **[打开目录]**：`explorer.exe <path>`，比让用户手动找有用

### 6.4 如果需要物理分离

例如热数据放 SSD、历史放 HDD，直接改 `VIBE_TRADING_LOCAL_DATASET_ROOT` 指向新盘，
但需自行迁移已有数据集（按 `dataset` 目录整体移动即可）。

**不建议**引入多仓 profile：数据要复制两份，反而增加同步负担。在 2.85 GB 级别的
规模下，单一仓库位置足够。

---

## 7. 日志与可观测性

### 7.1 结构化日志

采集器每完成一个 chunk 打一行结构化日志（便于事后统计）：

```python
logger.info(
    "ingest chunk dataset=%s date=%s state=%s rows=%d elapsed=%.1fs src=%s",
    dataset, trade_date, state, rows, elapsed, source_used,
)
```

`source_used` 必须记录 —— 同一数据集可能在不同日期命中不同源（东财失败退 tushare），
不记录就无法解释"为什么 3 月的行数和 4 月差这么多"。

### 7.2 任务审计字段

任务详情记录：

| 字段 | 用途 |
|---|---|
| `rows_written` | 与 `reader.count(dataset)` 交叉验证 |
| `failed_dates` | 允许用户判断这次采集是否可用于研究 |
| `source_used` | 每个日期实际命中的源（东财/tushare），同一数据集不同日期可能不同 |
| `elapsed` | 耗时，用于估算下次同规模任务 |

### 7.3 健康检查

页面顶部显示（对应 05 的 R6 陈旧风险）：

```
数据集 2 · 总行数 130 万 · 陈旧(>3天) 1 · 占用 52 MB
```

点击「陈旧」筛选出具体数据集，直接跳转到对应的重新采集入口。

---

## 8. 测试策略

| 层次 | 测什么 | 怎么测 |
|---|---|---|
| 单元 | 列名映射、单位换算、校验规则 | 纯函数，构造 DataFrame 断言 |
| 单元 | 卡片加载（缺失/字段不全/非法 YAML） | 构造临时 YAML |
| 单元 | DuckDB reader 的区间与列裁剪 | 造 3 个分区，断言只扫相关文件 |
| 集成 | `plan()` 的幂等（已有分区被跳过） | 造 3 个临时分区，跑 plan 断言 `skipped_dates=3` |
| 集成 | 写盘原子性 | 中途 kill，检查无残留 `.tmp-*` |
| 端到端 | 采 5 天 → `reader.read` 读回 → 字段/行数一致 | 见 04 §2 验收标准 |
| 回归 | 重复执行同一区间 → `rows_written=0` | 幂等验证 |

后端 venv 当前无 `pytest`（03 篇已记录），跑测试前需 `pip install pytest`，
或用 `python -m unittest` 组织（项目现有测试是 pytest 风格，建议补装）。

---

## 9. 已知实施陷阱

| 陷阱 | 表现 | 规避 |
|---|---|---|
| 空分区 | 目录存在但无 parquet，页面显示"有数据" | 空表不建分区；扫描时要求至少 1 个文件 |
| Windows 路径分隔符 | DuckDB glob 里混用 `\` 与 `/`，匹配失败 | 构造 glob 时统一 `as_posix()` |
| 卡片与 schema 漂移 | 按旧卡片写入，读出来缺列 | 写入前按卡片校验 + 定期漂移检测（08 §6） |
| `count(*)` 在 2000+ 分区上偏慢 | 首次打开页面 3–5 秒 | 缓存 + 惰性计算（详情页才算行数） |
| 时区 | `trade_date` 用 UTC 还是本地日期 | 一律用交易所当地日期字符串，不做时区转换 |
| 并发写同一分区 | 两个任务同一天 | 全局单 running job（§5） |
| 换仓后旧数据"消失" | 改了 `DATASET_ROOT`，页面空白 | 页面检测到根目录变更时提示"新目录为空，旧数据在 X" |

### 9.1 可配分区键必须四处贯通（实测 2026-11-28）

`partition.key` 是卡片能力（`02 §2.2` 之外的一个扩展），支持 `security_master` 用
`snapshot_date` 而非 `trade_date` 分区。但它**一次只改对了一半**，接入时才逐个暴露：

| # | 位置 | 症状 | 根因 |
|---|---|---|---|
| 1 | `run.py` 单日写入路径 | 任务报 `completed, 7869 rows`，仓库 `parts=0` | `partition_path(...)` 没传 `card.partition_key`，数据写进 `trade_date=` |
| 2 | `contract.py` 第 1 条 | 分区一致性检查对快照表永远失败 | 硬编码 `if "trade_date" in frame.columns` |
| 3 | `reader.read` 的 `codes` | `Binder Error: stock_code not found` | `clause = f"stock_code IN (...)"` |
| 4 | `_align_to_card` 的 `DATE` | `list_date` 声明 DATE 实际 VARCHAR | 含空值时 pandas 推断 object，DuckDB 存成 VARCHAR |

第 1 条最险：**任务显示成功**，因为写入本身没错，只是写到了 reader 不看的目录。
range 模式那行（`_run_range_chunk`）当时传了 `key`，所以只有单日路径漏了——
半对半错比全错更难发现。

第 4 条的规避只在**含空值时**才干预：

```python
parsed = pd.to_datetime(aligned[column.name], errors="coerce")
if parsed.isna().any():
    aligned[column.name] = parsed.dt.date.where(parsed.notna(), None)
```

全满的 DATE 列保持原样，否则会影响 `daily_kline.trade_date` 等既有数据集。

> 教训：新增一个"可配"能力时，要把所有硬编码该列名的地方列出来逐一改。
> 只改调用链上看得见的那处，剩下的会在**下一个使用该能力的卡片**上才炸。
