# 09 · 仓库边界：采集器该不该独立成仓

> 问题：是否应把「数据采集与管理」拆成独立仓库，Vibe-Trading 只管配置与接口？
>
> 结论：**现在不拆，但按"可拆"的纪律组织代码**。触发拆仓的条件写在 §5。

---

## 1. 拆仓解决的是「变更隔离」，不是架构美学

判断依据只有一条：**侵入点数量**，而不是代码行数。

代码写在独立文件里，无论多少行都不会与 upstream 冲突；只有**修改已有文件**才产生冲突。

---

## 2. 侵入点量化

按 02/07 篇的设计，Vibe-Trading 侧的改动可以分为两类：

### 新增文件（零冲突）

| 文件 | 行数 |
|---|---|
| `agent/src/data_gateway/local_ingest/`（整个包） | ~600 |
| `agent/src/api/local_data_routes.py` | ~80 |
| `frontend/src/components/settings/LocalIngestPanel.tsx` | ~250 |

### 修改已有文件（有冲突风险）

| 文件 | 改动 | 阶段 | 冲突面 |
|---|---|---|---|
| `agent/src/api/api_server.py` | 注册路由 | P1 | ~2 行 |
| `frontend/src/pages/DataCatalog.tsx` | 加 tab | P2 | 追加块 |
| `agent/.env.example` | 配置注释 | P1 | ~6 行 |
| `agent/backtest/loaders/registry.py` | `_loader_modules` + `VALID_SOURCES` | **P4** | ~2 行 |
| `frontend/src/i18n/locales/*.json` | 新增 key | P2 | 新增块（不改旧 key） |

**P1–P3 侵入 3 处，P4 再加 2 处，合计 5 处。**

### 拆仓能省多少

| 方案 | Vibe-Trading 侵入点 | 省下的 |
|---|---|---|
| A. 全放 Vibe-Trading | 5 | — |
| B. 采集器独立仓 | 3 | `registry.py` 的 2 行 |
| C. 采集器并入 ztrade | 2 | 同上 + `api_server.py` |

**拆仓只省 2 行冲突，代价是多一个部署单元**（进程/端口/健康检查/跨进程日志）。
采集器本身已是零外部依赖的单进程实现（v0.8 移除了子进程协议），再加一层 HTTP
服务纯属增加部署负担。

---

## 3. 真正的障碍：取数逻辑的归属

| 资产 | 位置 | 搬走的代价 |
|---|---|---|
| 28 个 loader + 回退链 | `agent/backtest/loaders/` | 移植，且会分叉两份 |
| `eastmoney_client.py`（限流/错误识别/重试） | `agent/backtest/loaders/` | 同上，这是最成熟的实现 |
| 数据源凭据 | `agent/.env` | 复制一份，两份凭据必然漂移 |

如果采集器搬到 ztrade：

- ztrade 现有的 `sources/akshare.py` 是 **1 QPS 全局桶**，批量拉东财 datacenter 会被限
- 要恢复性能就得把 `eastmoney_client.py` 移植过去 → 两份实现并行维护
- 或者反向 `import` Vibe-Trading → **反向依赖，比现状更糟**

**取数逻辑留在 Vibe-Trading 是当前的合理状态**：它是最成熟的部分，且采集器与回测共用同一套
源配置（`MARKET_DATA_ORDER_*`）。

---

## 4. 方案对比

| 维度 | A. 全放 Vibe-Trading | B. 独立仓 | C. 并入 ztrade |
|---|---|---|---|
| 侵入点 | 5 | 3 | 2 |
| 取数逻辑 | **直接复用** | 移植或反向依赖 | 移植（性能退化） |
| 新增部署单元 | 0 | +1 服务 | 0（但依赖 Prefect） |
| 调试链路 | 单进程，断点直达 | 跨进程 | 跨进程 + Prefect |
| 数据说明归属 | 需透传 ztrade（08 §2） | 同 A | **天然统一** |
| 第二消费方复用 | 不能 | **能** | 能 |

**采用 A**，理由见 §2 与 §3。

---

## 5. 什么时候真的该拆

出现以下**任一**信号时再拆，否则维持单仓：

| 信号 | 判据 | 当前状态 |
|---|---|---|
| **第二个消费方出现** | 除 Vibe-Trading 外，还有程序要调这个采集器 | ❌ 无 |
| **需要独立发布节奏** | 采集器需比主项目更频繁地单独发版（数据源变更频繁） | ❌ 无 |
| **upstream 冲突实际发生** | `git pull` 时 `local_ingest` 相关文件开始冲突 | ❌ 未发生 |
| **采集器膨胀** | 采集逻辑超过约 2000 行，或覆盖 >10 个数据集 | ❌ 未开始 |

**关键**：等到冲突真的发生再拆，成本并不比现在拆高——因为契约已经文档化（06/07 篇），
搬迁只是换传输层，不重写逻辑。

---

## 6. 为拆而准备的四条纪律（现在就要遵守）

这四条不是为拆仓服务，它们本身就能降低维护成本；拆仓只是顺带变容易。

### 纪律 1：采集器完全自治目录

```
agent/src/data_gateway/local_ingest/
├── __init__.py          # 唯一的公开入口
├── catalog.py           # 读 ztrade describe（08 篇）
├── contract.py          # 列映射 + 校验（03 篇）
├── plan.py              # 预估 + blockers（07 §3.3）
├── run.py               # 执行 + 原子写
├── store.py             # SQLite 作业表（06 §2）
└── tests/               # 自包含，不依赖 agent 测试夹具
```

对外只暴露 `local_ingest` 包名。将来搬迁 = `Move-Item` 整个目录。

> 逐模块的职责、接口签名、依赖分层与边界自检见 `10-module-layout.md`。

### 纪律 2：唯一注册点

```python
# agent/src/api/api_server.py —— 永远只有这一行
from src.data_gateway.local_ingest.routes import register_local_ingest_routes
register_local_ingest_routes(app)
```

**不要在 `api_server.py` 里写任何采集逻辑**，否则冲突面会从 1 行扩展到几十行。

### 纪律 3：依赖白名单

| 允许依赖 | 不允许依赖 |
|---|---|
| `src.backtest.loaders`（公开 loader 接口） | `src.agent.loop` 的内部 |
| `src.data_gateway.history_router`（公开取数） | 前端组件 |
| `src.config` / `src.providers.settings`（配置读取） | `src.tools.*` 的具体实现 |

依赖面越小，将来抽包越容易。

### 纪律 4：契约先于实现

06 篇（作业表/状态机/错误分类）、07 篇（端点/前端形态）、08 篇（数据说明）已经把
契约写死。实现必须按契约来，**不能因为"单进程里方便"就绕过协议**。

比如：不要因为同进程就直接读全局变量传参——那会让将来拆仓时无处下手。

---

## 7. 拆仓时的迁移路线（预演）

假设将来触发拆仓，改动范围：

```
新仓 vibe-data-bridge/
  ├── Move agent/src/data_gateway/local_ingest/ → 根目录
  ├── 加 CLI：vibe-data ingest run --dataset X --start Y --end Z
  ├── 加 HTTP：POST /ingest（可选）
  └── 依赖：backtest.loaders（作为 pip 依赖或 vendored 副本）← 这是唯一难点

Vibe-Trading 侧改 1 个文件：
  local_data_routes.py：直接调用 → CLI/HTTP 调用
```

**唯一难点是取数逻辑的依赖**。两条出路：

| 出路 | 说明 | 何时选 |
|---|---|---|
| 把取数逻辑抽成 `vibe-datafeed` 包，两边都依赖 | 最干净，但是"三仓" | 采集器被多个项目使用时 |
| 采集器 vendored 一份 loader | 简单，但两份实现 | 只服务 Vibe-Trading 时（即现状，不拆） |

---

## 8. 一句话结论

**不要因为"架构看起来更清晰"就拆仓。** 拆仓的唯一正当理由是变更隔离，
而当前侵入点只有 5 处（P1–P3 仅 3 处），省下的冲突远小于多一个部署单元的代价。

真正该做的是：**把采集器写成自治目录 + 唯一注册点 + 契约先行**。
这样即使将来拆，也是一个 `Move-Item` 加一个转发函数，而不是重构。
