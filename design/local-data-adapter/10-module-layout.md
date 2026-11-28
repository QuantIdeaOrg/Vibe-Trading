# 10 · 采集器自治目录设计

> 09 篇的纪律 1 只给了目录树。本篇把它展开成**可直接实施**的模块设计：
> 每个文件的职责、对外接口、依赖方向、测试组织，以及一条可自动化的"自治性自检"。

---

## 1. 目标与三条硬约束

| 约束 | 含义 | 为什么 |
|---|---|---|
| **单一入口** | 包外只能 `from src.data_gateway.local_ingest import register_local_ingest_routes` | 09 §6 纪律 2，`api_server.py` 冲突面锁定 1 行 |
| **单向依赖** | 下层不得 import 上层，包内不得 import `src.agent.*` | 09 §6 纪律 3，保证可搬迁 |
| **契约先行** | 作业状态、错误分类、响应形状必须按 06/07/08 篇实现 | 09 §6 纪律 4，搬迁时只换传输层 |

---

## 2. 目录结构

```
agent/src/data_gateway/local_ingest/
├── __init__.py           # 唯一公开出口（只导出 2 个名字）
├── settings.py           # 读环境变量，产出不可变的 LocalIngestSettings
├── errors.py             # 错误分类枚举 + 判定函数
├── cards/                # 数据卡片（08 篇），每个数据集一个 YAML
│   ├── daily_kline.yaml
│   ├── adj_factor.yaml
│   ├── moneyflow.yaml
│   ├── dragon_tiger.yaml
│   ├── block_trades.yaml
│   ├── southbound.yaml
│   ├── lockup_expiry.yaml
│   ├── security_master.yaml
│   ├── etf_daily.yaml
│   └── fund_adj.yaml
├── cards.py              # 卡片加载 + 与实测 schema 比对
├── reader.py             # DuckDB 读自有仓（06 §1.2）
├── universe.py           # 由 list/delist 日期推导任意时点票池（03 §8）
├── contract.py           # 卡片 → 契约对象 + 03 §5 的 9 条校验
├── plan.py               # 预估：拆 chunk、跳过已有分区、收集 blockers
├── run.py                # 执行：取数 → 转换 → 校验 → 原子写
├── store.py              # SQLite 作业表读写
├── scheduling.py         # 定时谓词与 cron 派生（07 §2）
├── service.py            # 编排层：plan/jobs 的业务用例
├── routes.py             # FastAPI 路由注册
└── tests/                # 自包含测试，不依赖 agent 测试夹具
    ├── conftest.py       # 只在包内构造 tmp 仓 / fake loader
    ├── test_cards.py
    ├── test_reader.py
    ├── test_contract.py
    ├── test_plan.py
    ├── test_store.py
    ├── test_run.py
    └── test_boundary.py  # 自治性自检（§8）
```

### 预估行数

| 文件 | 行数 | 说明 |
|---|---|---|
| `settings.py` | ~60 | 环境变量 → dataclass，含校验与默认值 |
| `errors.py` | ~50 | 枚举 + `classify(exc) -> BlockerCode` |
| `cards.py` | ~90 | 加载 YAML + 校验形状 + 与实测 schema 比对 |
| `reader.py` | ~110 | DuckDB 查询 + 扫仓统计（分区数/行数/日期范围） |
| `contract.py` | ~120 | 卡片 → 契约 + 9 条校验（03 §5） |
| `plan.py` | ~110 | 拆 chunk + blockers |
| `run.py` | ~180 | 取数 + 原子写 + 失败记录 |
| `store.py` | ~130 | 两张表的 CRUD |
| `service.py` | ~90 | 用例编排 |
| `routes.py` | ~80 | 5 个路由 |
| `__init__.py` | ~10 | 只导出 |
| **合计** | **~1030** | 含测试约 1500 |

> 注意：`cards.py` 与 `reader.py` 都收在包内。它们只服务这一个功能，
> 独立成顶层文件没有收益，反而增加侵入点（09 §2）。

---

## 3. 依赖分层（单向，禁止回指）

```
        routes.py
            │  (只调用 service)
        service.py
            │
     ┌──────┴──────┐
  plan.py        run.py
     │              │
     └──────┬───────┘
       contract.py   store.py
            │
        catalog.py
            │
       settings.py / errors.py
            │
  ──────────┴──────────  包边界
       Vibe-Trading 公开接口：
       · backtest.loaders（取数）
       · data_gateway.history_router（可选）
       · providers.settings（配置读取）
```

### 允许 / 禁止的跨包依赖

| 方向 | 是否允许 | 说明 |
|---|---|---|
| `local_ingest → backtest.loaders` | ✅ | 公开 loader 接口，采集的核心取数通道 |
| `local_ingest → providers.settings` | ✅ | 读 `.env` 的标准方式 |
| `local_ingest → data_gateway.history_router` | ✅ | 复用 `fetch_bars`（带回退链） |
| `local_ingest → src.agent.*` | ❌ | 智能体内部，搬迁时会带出一整片依赖 |
| `local_ingest → src.tools.*` | ❌ | 工具层是"取数 + 计算"混合体，不适合采集复用 |
| `local_ingest → frontend` | ❌ | 显然 |

**为什么禁 `src.tools.*`**：那些工具返回的是**给模型看的摘要**（带文案、带格式化），
而不是可入库的原始行。采集要的是 DataFrame，走 `loaders` 更直接。

---

## 4. 各模块接口

### 4.1 `settings.py`

```python
@dataclass(frozen=True)
class LocalIngestSettings:
    dataset_root: Path          # 默认 ~/.vibe-trading/datasets/local
    db_path: Path               # 默认 ~/.vibe-trading/local_ingest.db
    cards_dir: Path             # 包内 cards/
    max_dates: int = 2000
    final_only: bool = True
    card_ttl: int = 300

    @property
    def blockers(self) -> list[dict]:
        """仓不可写（无权限 / 盘满）时给出可直接展示的原因。"""
        ...

def load_settings() -> LocalIngestSettings: ...
```

**要点**：`frozen=True` + 两个派生属性，调用方不再自己做配置校验。

### 4.2 `errors.py`

```python
class BlockerCode(str, Enum):
    NOT_CONFIGURED = "not_configured"
    NOT_REGISTERED = "not_registered"
    COLUMNS_MISMATCH = "columns_mismatch"
    PRICE_CALIBER = "price_caliber"
    TOO_MANY_DATES = "too_many_dates"
    JOB_RUNNING = "job_running"

class ChunkError(str, Enum):
    RATE_LIMIT = "rate_limit"      # 可重试
    NETWORK = "network"            # 可重试
    AUTH = "auth"                  # 致命
    CONTRACT = "contract"          # 致命
    DISK = "disk"                  # 致命
    EMPTY = "empty"                # 跳过，不算失败

def classify(exc: BaseException) -> ChunkError: ...
def is_retryable(err: ChunkError) -> bool: ...
```

**要点**：`classify` 是唯一判定处，`run.py` 不自己 `if "429" in str(e)`。

### 4.3 `cards.py` + `reader.py`

```python
# ---- cards.py ----
@dataclass(frozen=True)
class ColumnSpec:
    name: str
    dtype: str
    unit: str
    nullable: bool
    semantics: str

@dataclass(frozen=True)
class DatasetCard:
    name: str
    title: str
    grain: str
    primary_key: list[str]
    time: dict
    caliber: dict
    columns: list[ColumnSpec]
    pit: dict | None
    freshness: dict | None

def load(name: str) -> DatasetCard | None:
    """读 cards/<name>.yaml；不存在返回 None。"""

def load_all() -> list[DatasetCard]: ...

def diff_against_schema(card: DatasetCard, actual: list[ColumnSpec]) -> list[dict]:
    """卡片与实际 schema 的差异，作为 warnings 返回（08 §6）。"""

# ---- reader.py ----
def read(dataset, start=None, end=None, *, columns=None, limit=None) -> pd.DataFrame: ...
def stats(dataset: str) -> DatasetStats:
    """分区数 / 行数 / 起止 / 字节；行数走 count(*) + 缓存。"""
def count(dataset: str) -> int: ...
def latest(dataset: str) -> str | None: ...
def datasets() -> list[str]:
    """扫仓得到已采集的数据集名。"""
```

**要点**：

- `cards.py` 只做"读取 + 比对"，不做业务判断
- `reader.py` 是**唯一** `import duckdb` 的地方，其他模块不允许直接连 DuckDB
- `stats()` 的行数必须缓存（`count(*)` 在 2000+ 分区上要 1–3 秒）
- 卡片缺失不阻塞读取——数据仍可查，只是没有语义说明（06 §1.3 的降级）

### 4.4 `contract.py`

```python
def build_contract(card: DatasetCard) -> ColumnContract: ...

def check_columns(df: pd.DataFrame, contract: ColumnContract) -> list[Violation]: ...

def validate_rows(
    df: pd.DataFrame, *, contract: ColumnContract, trade_date: str
) -> list[Violation]:
    """执行 03 §5 的 9 条校验，返回违规列表（空 = 通过）。"""

def is_blocking(violations: list[Violation]) -> bool:
    """区分 fatal（拒绝写）与 warning（记日志后写）。"""
```

### 4.5 `plan.py`

```python
@dataclass(frozen=True)
class Chunk:
    trade_date: str
    exists: bool        # 分区已存在 → 可跳过

@dataclass(frozen=True)
class Plan:
    dataset: str
    chunks: list[Chunk]
    skipped_dates: list[str]
    estimated_rows: int
    writable: bool
    blockers: list[dict]

def build_plan(
    dataset: str, start: str, end: str, *, force: bool = False
) -> Plan: ...
```

### 4.6 `run.py`

```python
@dataclass
class RunReport:
    job_id: str
    dataset: str
    state: str                 # completed | partial | failed
    rows_written: int
    done_dates: list[str]
    failed_dates: dict[str, str]
    elapsed: float

def execute(job_id: str, plan: Plan) -> RunReport:
    """执行一个已创建的 job（逐 chunk 串行）。"""

def run_daily_incremental() -> list[RunReport]:
    """system job 入口（07 §2.3）。零参，数据集集合从 local_ingest_auto 表读。"""
```

**要点**：
- `run_daily_incremental` 是**唯一被 `registry.py` 引用的函数**，签名必须是零参
- `execute` 内部用 `store` 记录每个 chunk 的状态，中途崩溃可 `resume`
- 失败必须**聚合后抛出**（07 §5 的坑），而不是 return 一个含失败的 report 就完事

### 4.7 `store.py`

```python
class IngestStore:
    def __init__(self, db_path: Path) -> None: ...
    def create_job(self, plan: Plan, *, schedule: str = "manual") -> str: ...
    def get_job(self, job_id: str) -> JobRow | None: ...
    def list_jobs(self, *, limit: int = 50) -> list[JobRow]: ...
    def update_chunk(self, job_id: str, date: str, **fields) -> None: ...
    def claim_running(self) -> str | None: ...
    def mark_job(self, job_id: str, **fields) -> None: ...
    def auto_config(self) -> list[AutoRow]: ...
    def set_auto(self, dataset: str, *, enabled: bool, lookback_days: int) -> None: ...
```

表结构见 06 §2。**职责边界**：`store` 只管持久化，不做业务判断。

### 4.8 `routes.py`

```python
def register_local_ingest_routes(app: FastAPI) -> None:
    """挂载 /data/local-ingest/* 与 /data/local-catalog。

    与项目其他路由一致：通过 host.require_auth 复用鉴权依赖。
    """
```

**要点**：`register_*` 模式与 `research_artifact_routes.py` 完全一致，
所以 `api_server.py` 里那行看起来不像外来物。

---

## 5. `__init__.py` 的导出面（只有 2 个名字）

```python
"""Local data ingest: pull remote datasets into the ztrade lake.

Public surface is deliberately two names. Everything else is internal and may
be reorganised without notice — keep external imports limited to this module
so the package stays movable (see design/local-data-adapter/09 §6).
"""

from .routes import register_local_ingest_routes
from .settings import load_settings

__all__ = ["register_local_ingest_routes", "load_settings"]
```

**为什么连 `run_daily_incremental` 都不导出**：它只被 `scheduling/registry.py`
的 wrapper 通过**函数体内延迟导入**使用：

```python
def _local_ingest_run_daily() -> None:
    from src.data_gateway.local_ingest.run import run_daily_incremental
    ...
```

这看起来绕，但保证了 `local_ingest` 的公开面极小。

---

## 6. 一次采集的调用时序

```
HTTP  POST /data/local-ingest/plan
  routes.plan()
    → service.plan(dataset, start, end, force)
        → settings.load_settings()          # 未配置 → blockers
        → cards.load(dataset)               # 读 YAML + 缓存
        → contract.build_contract(card)
        → plan.build_plan(...)              # 拆 chunk + 扫已有分区
    ← Plan(writable, blockers, estimated_rows)

HTTP  POST /data/local-ingest/jobs
  routes.create()
    → service.create_job(plan, schedule)
        → store.create_job(plan)            # 写 jobs + chunks(pending)
    ← job_id

后台  execute(job_id, plan)
    for chunk in plan.chunks:
        if chunk.exists and not force:  store.update_chunk(skipped); continue
        df = loaders.fetch(...)                     # 复用公开 loader
        violations = contract.validate_rows(df, ...)
        if contract.is_blocking(violations): store.update_chunk(failed); continue
        atomic_write(lake_root/dataset/trade_date=.../part-0000.parquet)
        store.update_chunk(done, rows_written=len(df))
    store.mark_job(completed | partial)
    # 无 lake build 环节：DuckDB 直接扫目录，写完即可读
```

---

## 7. 测试组织（自包含）

| 文件 | 测什么 | 依赖 |
|---|---|---|
| `test_cards.py` | YAML 加载：正常 / 缺字段 / 非法类型 / 文件不存在 | 构造临时 YAML |
| `test_reader.py` | 区间与列裁剪、空仓、分区损坏 | 造 tmp 仓，断言只扫相关文件 |
| `test_contract.py` | 9 条校验各一条正例 + 一条反例 | 构造 DataFrame |
| `test_plan.py` | chunk 拆分、已有分区跳过、`too_many_dates`、blockers 聚合 | `tmp_path` 造假 lake |
| `test_store.py` | 建 job / 断点续传 / 状态机流转 / auto 配置 CRUD | `tmp_path` 下 SQLite |
| `test_run.py` | 原子写、失败不中断、空数据不建分区 | monkeypatch loader |
| `test_boundary.py` | 自治性（§8） | 静态扫描源码 |

**关键**：`tests/conftest.py` 只构造包内需要的假对象（tmp lake、fake loader），
**不 import `agent/tests/` 的任何夹具**。这样搬迁时测试跟着走。

---

## 8. 自治性自检（可自动化）

`test_boundary.py` 用静态分析断言三条纪律，防止日后被无意破坏：

```python
"""Guard the package boundary documented in design/local-data-adapter/09 §6."""

import ast
import pathlib

PKG = pathlib.Path(__file__).resolve().parents[1]
FORBIDDEN_ROOTS = ("src.agent", "src.tools", "frontend")

def _imports(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names

def test_no_forbidden_imports():
    for path in PKG.rglob("*.py"):
        if "tests" in path.parts:
            continue
        for name in _imports(path):
            assert not name.startswith(FORBIDDEN_ROOTS), f"{path.name} imports {name}"

def test_public_surface_is_two_names():
    from src.data_gateway import local_ingest
    assert set(local_ingest.__all__) == {"register_local_ingest_routes", "load_settings"}
```

**这条测试的价值**：它把 09 篇的"纪律"变成 CI 可执行的东西。没有它，
半年后某次"顺手 import 一下 agent 的工具"就会让搬迁成本翻倍。

---

## 9. 与 02 篇的差异说明

| 02 §6 原设计 | 本篇调整 | 原因 |
|---|---|---|
| `cards.py` / `reader.py`（曾拟作顶层文件） | 全部收进 `local_ingest/` 包 | 只服务本功能，独立成顶层文件增加侵入点 |
| `local_contract.py`（顶层） | 收进 `local_ingest/contract.py` | 同上 |
| `local_data_routes.py`（顶层） | 收进 `local_ingest/routes.py` | 保持"唯一注册点" |
| 未提 `settings.py` / `errors.py` / `service.py` | 新增 | 拆分配置读取与错误判定，避免 `run.py` 膨胀 |

**净效果**：顶层新增文件从 3 个降为 0 个，`api_server.py` 的改动仍是 1 行。

---

## 10. 搬迁预演（验证设计是否真的可拆）

假设触发 09 §5 的某个信号，搬迁动作：

```powershell
# 1. 整个包搬走（无代码修改）
Move-Item agent/src/data_gateway/local_ingest/* vibe-data-bridge/

# 2. 加一层 CLI（新仓，~40 行）
vibe-data ingest run --dataset moneyflow --start 2024-01-01 --end 2024-12-31

# 3. Vibe-Trading 侧改 1 个文件：routes.py 里把直接调用换成 CLI/HTTP 调用
```

**唯一需要处理的**是 `backtest.loaders` 依赖 —— 见 09 §7 的两条出路
（抽 `vibe-datafeed` 包 / vendored 副本）。

除这处外，包内没有任何对 `src.agent.*` 的引用，所以搬迁不需要"理依赖"。

---

## 11. 一句话总结

**自治目录的判据不是"文件放在一起"，而是三条可验证的约束**：

1. 包外只依赖 2 个导出名 → 用 `__all__` 断言
2. 包内不 import `src.agent.*` / `src.tools.*` → 用 AST 扫描断言
3. 契约（状态/错误/响应形状）写在 06–08 篇而非代码里 → 搬迁时只换传输层

前两条已经写成可跑的测试（§8），第三条靠评审时对照文档。
