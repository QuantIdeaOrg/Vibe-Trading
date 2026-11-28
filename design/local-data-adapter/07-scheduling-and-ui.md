# 07 · 定时更新与前端采集入口

> 04 篇的 P1/P3 只写了"页面触发"和"接 scheduler"，本篇把两条路径的**具体实现机制**
> 补全：定时更新走已有的 system job 底座，一键拉取复制 `data history` 的交互。

---

## 1. 两种触发机制必须分开

| 维度 | 一键拉取 | 定时更新 |
|---|---|---|
| 触发者 | 用户点按钮 | cron |
| 参数 | **任意数据集 + 任意区间** | **零参**，从配置表读 |
| 后端落点 | `POST /data/local-ingest/jobs` | `system:local_ingest_daily` |
| 状态存储 | 自建 `local_ingest_jobs` 表 | `scheduled_research` store |
| 前端入口 | `/data` → 「本地数据集」tab | `/scheduled`（只读查看） |
| 失败处理 | 用户可见、可手动重试 | 执行器自动重试 + `last_error` |
| 工作量 | ~350 行 | ~80 行 |

**不要合并**：一键拉取需要参数与即时反馈；定时更新需要固定 cron 与自动重试。
用一个接口兼顾，结果是既不能传参、也不能可靠重试。

---

## 2. 定时更新：复用 system job 底座

### 2.1 项目已有的调度能力

| 组件 | 文件 | 提供什么 |
|---|---|---|
| 触发语法 | `agent/src/scheduling/triggers.py` | **5 字段 cron** + interval-ms + IANA 时区（含 DST gap-skip） |
| 调度内核 | `agent/src/scheduling/kernel.py` | `SchedulerKernel` tick loop + 指数退避 + 可注入时钟 |
| 执行体白名单 | `agent/src/scheduling/registry.py:189` | `_INTERNAL_CALLABLES`，当前仅 2 项 |
| 系统任务 | `agent/src/scheduling/system_jobs.py` | `SystemJobSpec` + `ensure_system_jobs` 启动幂等 seed |

当前白名单（`registry.py:189-192`）：

```python
_INTERNAL_CALLABLES: dict[str, InternalRunnable] = {
    "memory.consolidate": _memory_consolidate,
    "br_data.run_sync": _br_data_run_sync,
}
```

### 2.2 `br_data.run_sync` 是同款先例

巴西官方数据的每日同步，19 行代码完成全部接线：

```159:177:agent/src/scheduling/registry.py
def _br_data_run_sync() -> None:
    """Run one Brazilian official-dataset sync (deferred domain import)."""
    from src.br_data.sync import run_sync

    report = run_sync()
    failed = sorted(
        name for name, outcome in report.items()
        if isinstance(outcome, dict) and "error" in outcome
    )
    if failed:
        raise RuntimeError(f"Brazilian dataset sync failed for: {', '.join(failed)}")
```

三个要点，必须照抄：

1. **延迟导入**（`from ... import` 写在函数体内）——避免模块加载期把整个数据层拉起来
2. **零参**——执行器不传任何东西
3. **失败必须抛异常**——否则执行器认为成功，不会进入重试预算

### 2.3 接入 local_ingest

**第一步：加 wrapper**

```python
# agent/src/scheduling/registry.py

def _local_ingest_run_daily() -> None:
    """Run one daily incremental ingest into the local dataset store (deferred import).

    Backs the ``local_ingest.run_daily`` key: the dataset set and lookback window
    come from the ``local_ingest_auto`` config table, never from job arguments
    (internal callables are zero-arg by contract).
    """
    from src.data_gateway.local_ingest import run_daily_incremental

    report = run_daily_incremental()
    failed = sorted(
        row["dataset"] for row in report
        if row.get("state") in {"failed", "partial"}
    )
    if failed:
        raise RuntimeError(f"local ingest failed for: {', '.join(failed)}")

_INTERNAL_CALLABLES["local_ingest.run_daily"] = _local_ingest_run_daily
```

**第二步：声明 SystemJobSpec**

```python
# agent/src/scheduling/system_jobs.py 的 spec 列表

SystemJobSpec(
    job_id="system:local-ingest-daily",
    internal_callable="local_ingest.run_daily",
    schedule=local_ingest_daily_cron,      # 来自配置类，非硬编码
    enabled_predicate=local_ingest_auto_enabled,
    timezone="Asia/Shanghai",
)
```

> ⚠ **不要写成 `lambda: _env_flag("VIBE_TRADING_LOCAL_INGEST_AUTO")`。**
> 项目不把 dotenv 注入 `os.environ`，任何读环境变量字面量的谓词都恒为假，
> 任务永远不会播种，而 UI 只会安静显示 `scheduler_enabled: false`。
> 两个谓词都定义在 `local_ingest/scheduling.py`，内部走
> `get_env_config().data.*`。完整原因见 `06 §6.2.1`。

`ensure_system_jobs` 在 `api_server` lifespan 中、执行器 `start()` 之前运行，
所以第一条 tick 就能看到这条任务。

### 2.4 零参限制的解法：配置表

执行体拿不到参数，因此"更新哪些数据集、回补几天"必须从存储读：

```sql
CREATE TABLE IF NOT EXISTS local_ingest_auto (
  dataset       TEXT PRIMARY KEY,
  enabled       INTEGER NOT NULL DEFAULT 1,
  lookback_days INTEGER NOT NULL DEFAULT 3,   -- 每次补最近 N 天，重跑幂等
  updated_at    TEXT NOT NULL
);
```

页面上每个数据集一个开关 + 一个「回补天数」输入框，改的是这张表；job 本身不动。

**为什么默认回补 3 天而不是 1 天**：数据源存在 T+1/T+2 补录（尤其龙虎榜、两融），
只补昨天会永久漏掉迟到的数据。3 天窗口配合幂等跳过，成本很低。

### 2.5 生命周期（由 `ensure_system_jobs` 自动管理）

| 场景 | 行为 |
|---|---|
| 首次启动 | 种下 `system:local_ingest_daily` |
| 手动从 store 删除 | 下次启动**重新种回**（repair-replay） |
| 用户改了 `executor_kind` / `internal_callable` | **强制纠正**（spec-owned 字段） |
| 用户改了 `schedule` 且语法合法 | **保留**（schedule trust boundary = 本地信任） |
| 用户改了 `schedule` 但语法非法 | 修复为 spec 默认值 |
| 环境变量关闭 | 状态置 `CANCELLED`，不再到期；重新开启后回 `PENDING` |
| 连续失败达上限 | 转 `FAILED`；下次启动时重置重试预算（仅 enabled 时） |

### 2.6 白捡的能力

| 能力 | 来源 |
|---|---|
| 失败自动重试 + 连续失败转 FAILED | 执行器自带 `consecutive_failures` / `failure_kind` |
| `/scheduled` 页面查看执行历史与 `last_error` | 复用现有 UI |
| 用户不可删改（防误操作） | `SAFE_JOB_ID_RE` 拒绝 `:`，system id 无法经 API 创建/删除 |
| 双重开关 | `VIBE_TRADING_ENABLE_SCHEDULER` + `VIBE_TRADING_LOCAL_INGEST_AUTO` |
| 到期控制 | `ScheduledResearchJob.end_at` |

---

## 3. 一键拉取：复制 `data history` 的交互

### 3.1 项目已有的同形状实现

`data history` 已经是一套完整的"下载任务"系统（`agent/src/data_gateway/history_api.py`）：

```
POST /data/history/plan            → 估算 chunks / 配额
POST /data/history/create          → 建 job
POST /data/history/run/{id}        → 启动
GET  /data/history/jobs/{id}       → 进度
GET  /data/history/jobs/{id}/rows  → 分页预览真实行
PUT  /data/history/jobs/{id}/pin   → 固定（免配额清理）
DELETE /data/history/jobs/{id}
```

表结构（`history_store.py:52-56`）：

```sql
CREATE TABLE jobs(id TEXT PRIMARY KEY, spec TEXT, state TEXT, created REAL,
                  accessed REAL, pinned INTEGER DEFAULT 0, cancel INTEGER DEFAULT 0,
                  reserved INTEGER DEFAULT 0, error TEXT);
CREATE TABLE chunks(job TEXT, idx INTEGER, symbol TEXT, start TEXT, end TEXT,
                    state TEXT DEFAULT 'pending', rows INTEGER, bytes INTEGER,
                    digest TEXT, meta TEXT, error TEXT, PRIMARY KEY(job,idx));
```

**注意它的粒度是 per-symbol**（`chunks.symbol`），而本地采集是 per-date。
这是两者唯一的实质差异。

### 3.2 新端点

```
POST /data/local-ingest/plan     → { chunks, skipped_dates, estimated_rows, writable, blockers }
POST /data/local-ingest/jobs     → { job_id, state: "queued" }
GET  /data/local-ingest/jobs     → 任务列表
GET  /data/local-ingest/jobs/{id}
POST /data/local-ingest/jobs/{id}/cancel
POST /data/local-ingest/jobs/{id}/resume
```

作业表见 06 §2（`local_ingest_jobs` / `local_ingest_chunks`）。

### 3.3 `plan` 的 blockers 是关键

在用户点「开始」**之前**就告诉他会不会失败：

```json
{
  "dataset": "moneyflow",
  "chunks": 244,
  "skipped_dates": 60,
  "estimated_rows": 1300000,
  "writable": false,
  "blockers": [
    { "code": "columns_mismatch", "detail": "moneyflow 缺列 net_mf_amount" },
    { "code": "card_missing", "detail": "cards/moneyflow.yaml 不存在" }
  ]
}
```

blocker 枚举（与 04 §2 的验收标准对应）：

| code | 触发条件 | 能否绕过 |
|---|---|---|
| `root_missing` | 数据仓目录不存在或不可写 | 改配置 / 建目录 |
| `card_missing` | `cards/<dataset>.yaml` 不存在 | 从模板生成卡片 |
| `columns_mismatch` | 采集字段与卡片的 `columns` 对不上 | 修映射或卡片 |
| `price_caliber` | 行情类且未解决原始价来源（03 §4） | 换源或放弃 |
| `too_many_dates` | 超过 `MAX_DATES`（默认 2000） | 缩小范围 |
| `job_running` | 已有 running 任务 | 等待或取消 |

### 3.4 前端 UI 形态

```
┌─ 本地数据采集 ──────────────────────────────────────┐
│ 数据集   [moneyflow ▾]        ← /data/local-catalog  │
│ 区间     [2024-01-01] ~ [2024-12-31]                │
│ 已存在   ▓▓▓▓░░░░░░  60 天已下载，将跳过             │
│ 预计     244 天 · 约 130 万行 · 约 8 分钟            │
│ ✅ 无阻塞项                                          │
│                              [ 开始拉取 ]            │
└─────────────────────────────────────────────────────┘

任务
┌─────────────────────────────────────────────────────┐
│ moneyflow 2024-01-01~12-31  ▓▓▓▓▓▓▓░░░ 180/244      │
│   成功 176 · 跳过 60 · 失败 4        [取消] [重试失败]│
└─────────────────────────────────────────────────────┘
```

**「跳过 60」必须显示** —— 让用户知道这次没有重复下载，而不是怀疑"为什么这么快就完成"。

### 3.5 前端实现要点

| 项 | 做法 |
|---|---|
| 组件来源 | 复制 `HistoryStorageSettings.tsx` 的表单 + 列表结构 |
| 数据集下拉 | `GET /data/local-catalog` 的 `datasets`，只列 `exists=true` 且无 blocker 的 |
| 区间默认值 | 起始 = 本地最新分区次日；结束 = 昨天（`FINAL_ONLY` 语义） |
| 进度轮询 | 5 秒，与 `HistoryStorageSettings` 一致；任务结束后停止 |
| 行预览 | 复用 Tab 4 的表格组件（读 `reader.read` 的返回） |

---

## 4. 实施清单

### 定时（约 80 行）

| # | 文件 | 改动 |
|---|---|---|
| 1 | `agent/src/data_gateway/local_ingest.py` | 新增 `run_daily_incremental()`（零参，读 `local_ingest_auto`） |
| 2 | `agent/src/scheduling/registry.py` | 加 wrapper + 注册键 `local_ingest.run_daily` |
| 3 | `agent/src/scheduling/system_jobs.py` | 加 `SystemJobSpec`（cron `0 19 * * 1-5`） |
| 4 | `agent/.env` | `VIBE_TRADING_LOCAL_INGEST_AUTO=1` |
| 5 | 前端「本地数据集」tab | 每行一个开关 + 回补天数 |

### 一键拉取（约 350 行）

| # | 文件 | 改动 |
|---|---|---|
| 1 | `local_ingest.py` | `plan()` / `create_job()` / `run_chunk()` |
| 2 | `local_data_routes.py` | 5 个路由 + 作业表 |
| 3 | `LocalIngestPanel.tsx` | 照抄 `HistoryStorageSettings` 结构 |
| 4 | `DataCatalog.tsx` | 第 6 个 tab 接入 |

### 建议顺序

```
1. 一键拉取（350 行）          用户可控，可立即验证数据正确性
2. 跑通 3 个月 + 人工核对
3. 定时更新（80 行）           此时 callable 逻辑已验证，只加 cron 外壳
```

**反过来先做定时是危险的**：定时任务会在无人看管时写盘，列映射若有 bug，
几天后才发现 60 天数据全错。先手动跑通是必要的前置。

---

## 5. 八个必须知道的坑

| 坑 | 说明 |
|---|---|
| **cron 只有 5 字段** | 分 时 日 月 周，没有秒字段 |
| **零参 callable** | 参数只能走配置表；给 `internal_callable` 传参不被支持 |
| **失败必须抛异常** | 像 `br_data` 那样聚合成一次 `RuntimeError`，静默返回会让执行器误判成功 |
| **`system:` id 不可经 API 创建** | `SAFE_JOB_ID_RE` 拒绝 `:`，这是保护机制 |
| **schedule 手工修改会被保留** | 只修复**非法**值；本地篡改不视为安全边界 |
| **错峰** | tushare 配额高峰在 18:00–19:00，本采集排 19:00 之后 |
| **脚本超时 ≠ 任务结束** | 任务跑在后台线程；轮询脚本超时返回后任务仍在继续 |
| **进度看 `job.state`，不看瞬时快照** | 见下 |

### 5.1 「脚本超时 ≠ 任务结束」的实测

补 `moneyflow` 到 3 年时，监控脚本设了 150 秒超时。超时返回后我立刻查仓库：

```
moneyflow: parts=699  rows=3,620,795
daily_kline: parts=703                       ← 差 4 天，以为丢了数据
```

差点当成缺陷去排查。实际再查一次 job 详情：

```
job ing_...9c356c73  state=completed  done=461  failed=0  skipped=242  rows=2,357,490
```

任务在脚本超时**之后**又跑完了剩下 4 天。699 是中途快照。

**判据**：任何"任务好像没跑完"的判断，必须先看 `job.state` 是不是终态
（`completed` / `partial` / `failed` / `cancelled`），而不是据某次仓库统计下结论。

### 5.2 轮询的正确写法

```python
for _ in range(N):
    time.sleep(10)
    job = get(f"/data/local-ingest/jobs/{job_id}")
    if job["state"] in {"completed", "partial", "failed", "cancelled"}:
        break            # 终态才算结束
```

不要用「done_chunks 不再变化」或「仓库行数不再增长」当作结束条件——
采集是串行的，某个慢请求期间这些数字本来就不动。

---

## 6. 与 04 篇的对应关系

| 04 篇 | 本篇补充 |
|---|---|
| P1「页面触发采集」 | §3 的端点设计与前端形态 |
| P3「增量与定时」 | §2 的 system job 接入与配置表 |
| 04 §5「P4 本地读取」 | 无变化，仍需 `local_dataset_loader` |

**本篇不改变任何前序结论**，只是把"接 scheduler""页面上做"这两个动作落到具体机制上。
