# 04 · 实施计划与优先级设计

---

## 1. 分期总览

| 期 | 主题 | 依赖 | 交付物 | 工作量 |
|---|---|---|---|---|
| **P1** | 采集落盘 | 无 | 页面触发 → 数据写进**自有仓** | 后端 350 + 前端 250 |
| **P2** | 本地可见 | P1 | `/data` 显示本地数据集与新鲜度 | 后端 150 + 前端 200 |
| **P3** | 增量与定时 | P1 | 水位记录 + 每日自动补数 | ~150 |
| **P4** | 本地读取 | P1–P3 | `local_dataset_loader` 接入回测 | ~200 |
| **P5** | 仓维护 | P1 | 归档 / 清理 / 重算统计（原「视图刷新」取消） | ~50 |

**P1 + P2 就能实现"页面设置 → 拉取到本地 → 下次看得见"。P4 才让回测真正走本地。**

---

## 2. P1 · 采集落盘

### 范围（限定两个数据集）

只做 `moneyflow`（个股资金流）与 `dragon_tiger`（龙虎榜），理由：

- 两者都是**日频、全市场、按日期一次拉完**（不是逐股 5839 次）
- 纯东财源，无 token 依赖，最稳定
- 单日数据量小（5000 行级），验证成本低
- 列结构简单，卡片容易写对

### 任务清单

| # | 任务 | 说明 |
|---|---|---|
| 1 | `local_ingest/cards/*.yaml` | 两个数据集的卡片（08 篇格式），定义列名/单位/语义 |
| 2 | `local_ingest/contract.py` | 卡片 → 契约对象；9 条校验函数 |
| 3 | `local_ingest/plan.py` | 按日期拆 chunk；扫自有仓判断已有分区；返回 blockers |
| 4 | `local_ingest/run.py` | 调 loaders 取数 → 按卡片转换 → 校验 → 原子写 |
| 5 | `local_ingest/store.py` | SQLite 作业表（`local_ingest_jobs` / `local_ingest_chunks`） |
| 6 | `local_ingest/reader.py` | DuckDB 读回（P1 阶段用于验收） |
| 7 | `local_ingest/routes.py` | plan / jobs / detail / cancel / resume |
| 8 | 前端 `LocalIngestPanel.tsx` | 数据集下拉 + 日期范围 + 预估 + 任务列表 |

> 前端交互形态见 `07-scheduling-and-ui.md` §3.4–§3.5；模块拆分见 `10-module-layout.md`。

### 验收标准

```
① 选 moneyflow + 2024-01-01~2024-01-31，创建任务
② 任务完成后：
   {DATASET_ROOT}/moneyflow/trade_date=2024-01-02/part-0000.parquet 存在
   文件列名与 cards/moneyflow.yaml 的 columns 完全一致
   行数 ≈ 当日 A 股数量（±5%）
③ 再次创建同一区间任务 → 全部 skipped_dates，不重复写
④ 调 reader.read('moneyflow', '2024-01-02', '2024-01-05')
   返回 DataFrame 且列齐全、trade_date 均在区间内
⑤ 抽 3 只股票，把落盘值与东财网页逐字段核对
```

### 明确不做（P1）

- 不采集行情类（复权口径未定，见 03 §4）
- 不做定时（P3）
- 不做"新增数据集"的 UI（先手工写卡片，P5 再考虑）

---

## 3. P2 · 本地可见

复用 `GET /data/local-datasets`（02 §5.1），新增一个 tab。

### 任务清单

| # | 任务 |
|---|---|
| 1 | `local_ingest/reader.py`：扫仓统计（分区数/行数/起止日期/字节），缓存 5 分钟 |
| 2 | `local_ingest/cards.py`：读卡片，与实测 schema 比对产出 `warnings` |
| 3 | `stale_days` 计算 |
| 4 | 前端「本地数据集」tab：汇总 + 表格 + 行展开（粒度/主键/口径/列/警告） |
| 5 | 陈旧告警：>3 天黄、>7 天红 |
| 6 | 「刷新」按钮（`?refresh=1` 绕缓存） |

### 验收标准

```
① 页面显示已采集的数据集（P1 完成后应为 2 个）
② 未采集时显示空态：「尚无本地数据」+ 采集入口
③ 点击行展开能看到 grain / primary_key / caliber / columns（含单位与语义）
④ 实际 schema 与卡片不符时，该行显示 warning
⑤ 刷新按钮能在 5 秒内更新（行数走缓存）
```

---

## 4. P3 · 增量与定时

| 任务 | 说明 |
|---|---|
| 水位表 | 每数据集记录 `last_trade_date`，增量从次日开始 |
| 缺口检测 | 对比 `trade_calendar`（或工作日推算）与已有分区，找出缺失日 |
| 定时接入 | `VIBE_TRADING_ENABLE_SCHEDULER=1` + 每日 19:00 触发（避开 18:00–18:55 的 tushare 高峰） |
| 失败重试 | 单日失败 → 记入队列，次日重试一次 |

**注意**：仍建议排到 19:00 之后 —— 不是因为有 ztrade，而是 tushare 的分钟配额在
收盘后 18:00–19:00 是全社会高峰（各种工具都在拉），错峰能显著降低失败率。

> 具体接入机制见 `07-scheduling-and-ui.md` §2：定时走 `system_jobs.SystemJobSpec`
> + `registry` 白名单（零参执行体、参数从 `local_ingest_auto` 表读），
> 不自建调度循环。

---

## 5. P4 · 本地读取（优先级设计）

### 5.1 三处硬编码改动

```python
# registry.py:101-129
_loader_modules = [
    "backtest.loaders.tushare",
    ...
    "backtest.loaders.local_dataset_loader",   # ← 新增
]

# registry.py:36-38
VALID_SOURCES = {
    "tushare", ...
    "local_dataset",                            # ← 新增
}
```

第三处：`agent/backtest/loaders/local_dataset_loader.py`（新建，约 200 行）。

**源名用 `local_dataset` 而非 `local`**：`local:` 前缀已被现有 local loader 占用
（per-symbol 单文件映射），两者语义完全不同，混用会让人误以为是同一通道。

### 5.2 三层门控（关键设计）

loader 内部先判断"能不能服务这次请求"，不能就返回 `{}` 让位给下一个源。

```python
def fetch(self, codes, start_date, end_date, *, interval="1D", fields=None):
    # 门控 0：只服务日频
    if interval not in {"1D", "1d"}:
        return {}

    # 门控 1：本地是否覆盖请求的**两端**
    stats = self._stats()                        # 扫自有仓
    if stats.first is None or stats.latest is None:
        return {}
    if stats.first > start_date:                 # 头部：数据起点不能晚于请求起点
        logger.info("data starts %s, request starts %s", stats.first, start_date)
        return {}
    if stats.latest < end_date:                  # 尾部：数据终点不能早于请求终点
        logger.info("data ends %s, request needs %s", stats.latest, end_date)
        return {}

    # 门控 2：复权因子是否可用（行情类才需要）
    for code in codes:
        ohlcv = self._read_parquet(code, start_date, end_date)   # 读自有仓
        if ohlcv is None:
            continue
        factor = self._load_adj_factor(code)     # 自有仓的 adj_factor 数据集
        adjusted = apply_qfq(ohlcv, factor)      # cn_adjust.py:27
        if adjusted is None:
            logger.warning("local_dataset: no adj factor for %s, deferring", code)
            continue                             # 该标的让位，不影响其他
        result[code] = adjusted
    return result
```

**门控 1 必须检查两端——这是实测踩出来的坑**

首版只检查尾部（`latest < end_date`），在启用本地优先后立刻暴露：

```
请求 : 2024-01-02 ~ 2026-11-27（约 700 个交易日）
返回 : 242 行，2025-11-28 ~ 2026-11-27
```

一年数据冒充三年窗口，**回测不报错、日志不告警**，策略会在三分之一的时间窗上
跑出看似正常的收益曲线。这比"没用上本地数据"严重得多。

修复后：

| 请求 | 修复前 | 修复后 |
|---|---|---|
| 2025-11-28 ~ 2026-11-27 | 242 行（本地） | 242 行（本地） |
| 2024-01-02 ~ 2026-11-27 | **242 行（截断）** | **703 行**（降级远程） |

> **为什么这个缺陷值得单独记一笔**：它在 loader 排在链尾时**不可达**——前面的
> `tencent` 先应答了。只有把 `local_dataset` 提到链首，失败模式才成为可能。
> 也就是说，**"启用配置"这个动作本身就是一次测试**。

项目在 `history_router` 里早有同类立场：

```290:291:agent/src/data_gateway/history_router.py
        # A recent tail must not pass as an old requested window. This bound
        # catches truncation; it is deliberately NOT a calendar-completeness proof.
```

但"尾部"只在口语上覆盖全部——代码里必须把头部一起查。

**为什么门控 2 必须存在**：`apply_qfq` 的哲学是「因子缺失就丢弃标的，绝不回退原始价」：

```267:276:agent/backtest/loaders/tushare.py
        if adjusted is None:
            # Returning the raw frame here is what produced the defect: ...
            logger.warning(
                "tushare: no usable adjustment factors for %s — dropping the "
                "symbol rather than backtesting it on unadjusted prices",
                code,
            )
```

**为什么 loader 可以内存复权、存储层不行**：

| 层 | 复权时机 | 受未来除权影响？ |
|---|---|---|
| loader（内存） | 每次请求实时计算 | ✅ 自动使用当前最新因子，永远正确 |
| 存储层（Parquet） | 落盘时算一次 | ❌ 下次除权后全部失效（03 §4.3） |

所以「自有仓存原始价 + loader 内存复权」是正确分工，
**不要试图把复权结果持久化**。

### 5.3 优先级配置

```dotenv
# ─── 自有仓（可改，默认 ~/.vibe-trading/datasets/local）──
VIBE_TRADING_LOCAL_DATASET_ROOT=
VIBE_TRADING_LOCAL_DATASET_MAX_STALE_DAYS=0     # 0 = 必须覆盖到请求 end

# ─── 优先级：必须是 FALLBACK_CHAINS 的完整排列 ──────
MARKET_DATA_ORDER_A_SHARE=local_dataset,tencent,eastmoney,baostock,yahoo,akshare,tushare,local
```

**约束：值必须是默认链的排列，不能增删源**

实测把 7 个源写成 8 个（漏了 `yahoo` 或漏了 `local_dataset`）会被直接拒绝：

```
Ignoring invalid MARKET_DATA_ORDER_A_SHARE='local_dataset,tencent,...':
value must be a permutation of the default chain
['tencent', 'eastmoney', 'baostock', 'yahoo', 'akshare', 'tushare', 'local_dataset', 'local']
```

这意味着**新源必须先进入 `FALLBACK_CHAINS`，才能被 env 重排**。这是个好设计——
防止配置引用一个不存在的源却静默失效。

**默认链里的位置：倒数第二，而非链首**

```python
"tushare",
"local_dataset",   # ← 这里
"local",
```

理由：**增加一个源不应该改变默认安装的行为**。放在 `tencent` 之后意味着不配置
`MARKET_DATA_ORDER_A_SHARE` 时仍走远程，只有用户显式配置才提升。

若放链首，所有现存回测会在升级后自动改用本地数据——而本地通常只覆盖最近几年，
升级即成为一次静默的行为变更。

`local` 留在最后：它是"用户自己映射的 per-symbol Parquet 文件"，与"自采仓"
是完全不同的契约，不应相邻。

### 5.4 实际行为矩阵

实测环境：仓覆盖 `2024-01-02 ~ 2026-11-27`（703 个交易日），链首为 `local_dataset`。

| 请求 | 走哪个源 | 原因 | HTTP 实测 |
|---|---|---|---|
| `2024-01-02 ~ 2026-11-27` | **local_dataset** | 两端都在范围内 | 703 行 / **125 ms** |
| `2025-11-28 ~ 2026-11-27` | **local_dataset** | 同上 | 242 行 / 218 ms |
| `2023-01-02 ~ 2023-12-29` | tencent | 门控 1 头部拒绝（仓起点更晚） | 242 行 / **704 ms** |
| 请求到今天（仓差 1 天） | tencent | 门控 1 尾部拒绝 | — |
| 本地有价但缺 `adj_factor` | tencent | 门控 2 拒绝 | — |
| `interval="1H"` | tencent | 门控 0 拒绝（只采日频） | — |

**耗时对比值得注意**：本地 125 ms vs 远程 704 ms，约 5.6 倍。3 年请求比 1 年还快，
是因为后者那次是冷缓存——DuckDB 的分区裁剪没有因为分区数增加而变慢。

### 5.5 P4 实测验收（2026-11-28）

**复权精度**（本地 `close × adj_factor / adj_factor(latest)` vs tushare 官方 `qfq`）

| 股票 | 匹配行数 | 最大绝对误差 |
|---|---|---|
| `000001.SZ` | 703/703 | **0.004959 元** |
| `600519.SH` | 703/703 | **0.004989 元** |

误差来自官方保留两位小数，跨多个除权日仍然成立。

**与腾讯源对比**（同区间、同股票、都是前复权）

| 股票 | 收盘价最大相对差 | 成交量最大相对差 |
|---|---|---|
| `000001.SZ` | 0.0089% | 0.0089% |
| `600519.SH` | 0.0004% | 0.0028% |
| `300750.SZ` | 0.0025% | 0.0028% |

差异在**万分之一量级**，是两家各自的小数位舍入。结论：本地数据可替代远程源。

**一个实现契约**（`apply_qfq` 的入参）

```python
def apply_qfq(df: pd.DataFrame, factor: pd.DataFrame | None) -> pd.DataFrame | None
```

- `df` 必须**以交易日为索引**（`DatetimeIndex`），列含 `open/high/low/close`（`volume` 可选）
- `factor` 必须含 `trade_date` 与 `adj_factor` 两列 —— 自有仓的 `adj_factor` 数据集正好是这个形状，可直接传
- 返回 `None` 表示因子不可用，调用方必须丢弃该标的
| 美股 / 加密 | 原链 | 本仓暂未采集这些市场 |
| 回测显式 `source: "tushare"` | tushare | 显式指定优先于链 |

### 5.6 P4 的阻塞项

**复权因子必须自采**（不再有外部的 `stock_adj_factor` 表可借）：

| 选项 | 说明 | 建议 |
|---|---|---|
| 采 `adj_factor` 为独立数据集 | tushare `adj_factor` 支持按日一次拉全市场 | ✅ **推荐** |
| 直接落复权价 | 违反 03 §4（前复权不可持久化） | ❌ |
| 只做非行情数据集 | 完全绕开因子问题（P1 范围即是如此） | 可作为 P4 前的过渡 |

**结论**：要采行情就必须一并采 `adj_factor`，且两者必须在同一批次完成——
否则会出现"有价格没因子"的半成品状态，loader 门控 2 会让它整体让位。

---

## 6. P5 · 仓维护

自有仓没有"视图"概念（DuckDB 直接扫目录），原「采集后触发 lake build」环节**取消**。

P5 改为数据仓的维护能力：

| 任务 | 说明 |
|---|---|
| 归档 | 把旧日期分区移到 `_archive/`（reader 默认跳过该前缀） |
| 清理 | 按数据集 / 日期范围删除分区（需二次确认） |
| 重算统计 | 行数 / 字节缓存失效后重建 |
| 一致性检查 | 抽样比对卡片与实测 schema（08 §6） |
| 卡片新增 | 页面从模板生成新数据集卡片，替代手工写 YAML |

**为什么归档而不是直接删**：横截面研究常用"最近 N 年"窗口，更早的数据可以移出
热路径但不必销毁——移入 `_archive/` 后 reader 不再扫描，查询速度不受影响。

---

## 7. 里程碑与依赖

```
P1 ──┬── P2（可视化）
     ├── P3（定时）
     └── P5（仓维护）
            P4 依赖 P1+P3（要有足够数据才能验证门控）
```

**建议顺序**：P1 → P2 → P3 → P4 → P5

理由：P2 让数据可见（立刻确认 P1 成功），P3 定时让数据保持新鲜，
P4 接回测（风险最高，需要足够数据验证门控），P5 维护能力最后补。

---

## 8. 每期结束的回归检查

| 检查 | 命令 |
|---|---|
| 前端构建 | `npm run build`（tsc + vite） |
| 前端测试 | `npx vitest run`（关注 ResearchArtifacts / DataCatalog 相关） |
| 后端导入 | `python -c "import src.data_gateway.local_ingest"` |
| 端点存活 | `curl /data/local-datasets` |
| 数据正确性 | `python -c "from src.data_gateway.local_ingest.reader import read; print(read('moneyflow','2024-01-02','2024-01-05'))"` |
| 幂等性 | 重复执行同一区间，确认 `skipped_dates` 全命中 |
| git 干净 | `git status` 只含预期文件 |

---

## 9. 回滚与降级

采集功能是**增量能力**，任何一步失败都不应影响现有回测与数据读取。逐层设计退出点：

| 层级 | 回滚方式 | 影响面 |
|---|---|---|
| **配置** | 注释掉 `VIBE_TRADING_LOCAL_DATASET_ROOT` | 回到默认路径；页面显示空仓，其他 tab 不受影响 |
| **端点** | 路由未注册 / 404 | 前端「本地数据集」tab 显示空态 |
| **采集器** | 停用 scheduler 条目 | 已落盘数据仍可被 reader 读取 |
| **已落盘数据** | 按日期删除分区目录 | 只影响本仓；reader 自动跳过缺失日期 |
| **loader（P4）** | 从 `MARKET_DATA_ORDER_*` 去掉 `local_dataset` | 回退到原链路，回测行为恢复 |
| **loader 代码（P4）** | 回滚 commit | 需同时回滚 `VALID_SOURCES`，否则回归测试红 |

**关键约定：任何一层回滚都只影响本仓，不波及任何外部系统。** 这是"完全自包含"
这一决策的直接收益——没有别人的数据会被误伤。

### 单项降级顺序（采集失败时）

```
本地读（local_dataset_loader）
   ↓ 失败（门控 1/2 拒绝）
远程源链（tencent → eastmoney → …）
   ↓ 失败（限流/网络）
抛错给回测（现有行为，不新增兜底）
```

**不要**在采集器内部做"失败后回退到远程拉取并立即返回"——那会让采集任务变成
一个慢速的实时取数器，既失去了本地化的意义，又掩盖了失败。

### 数据回滚的具体操作

```powershell
# 删除某数据集的一个日期分区
Remove-Item -Recurse "$env:USERPROFILE\.vibe-trading\datasets\local\moneyflow\trade_date=2024-01-02"

# 或整体删除某数据集
Remove-Item -Recurse "$env:USERPROFILE\.vibe-trading\datasets\local\moneyflow"
```

删除后**无需任何额外步骤**——没有视图要重建，reader 下次查询自然跳过。
这是自建仓相比"写入外部数据湖"的一个实际便利。
