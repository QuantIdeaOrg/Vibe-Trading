# Local dataset warehouse

A self-collected Parquet warehouse under `~/.vibe-trading/datasets/local`, written
by the `local_ingest` package and readable both from the Web UI and from backtests.
Open **Data → Local datasets** (`/data`, then the *Local datasets* tab).

The warehouse exists so a backtest can run against data you already collected
instead of re-fetching it every run, and so whole-market panels (money flow, block
trades, daily bars) are available without a symbol universe.

## Where data lives

```
~/.vibe-trading/datasets/local/
  daily_kline/trade_date=2026-11-27/part-0000.parquet
  adj_factor/trade_date=2026-11-27/part-0000.parquet
  security_master/snapshot_date=2026-11-27/part-0000.parquet
  lockup_expiry/free_date=2026-11-30/part-0000.parquet
```

Each dataset is one directory of Hive-partitioned Parquet. The partition column is
declared per dataset, not fixed to `trade_date` — snapshot and event tables use their
own date column, and DuckDB derives it from the directory name, so the on-disk name
and the card must agree.

## Datasets

| Dataset | Grain | Partition | Source |
|---|---|---|---|
| `daily_kline` | symbol × day, raw OHLCV | `trade_date` | tushare |
| `adj_factor` | symbol × day, cumulative factor | `trade_date` | tushare |
| `moneyflow` | symbol × day, 16 buy/sell tiers | `trade_date` | tushare |
| `etf_daily` | ETF × day, raw OHLCV | `trade_date` | tushare |
| `fund_adj` | ETF × day, cumulative factor | `trade_date` | tushare |
| `dragon_tiger` | symbol × day × listing reason | `trade_date` | Eastmoney |
| `block_trades` | symbol × day × fill | `trade_date` | Eastmoney |
| `southbound` | channel × day | `trade_date` | Eastmoney |
| `security_master` | one security per snapshot | `snapshot_date` | tushare |
| `lockup_expiry` | symbol × release date | `free_date` | Eastmoney |

Every dataset is declared by a card (`agent/src/data_gateway/local_ingest/cards/*.yaml`)
that fixes the columns, dtypes, units and primary key. The card is the contract: a
write that disagrees with it is rejected before anything lands on disk.

## Collecting

### From the UI

**Data → Local datasets** shows each dataset's partitions, row count, coverage and
the partitions actually stored. Expanding a row reveals three things: what each
column means, whether every trading day has a partition, and real rows beside their
observed dtypes, so a mismatch between the card and the data is visible before it
becomes a wrong answer.

Pick a date range, preview the plan, then start. The plan reports how many trading
days are already present, how many would be fetched, and any blocker.

### From the API

```bash
# Estimate first — this never writes.
curl -X POST http://127.0.0.1:8899/data/local-ingest/plan \
  -H 'Content-Type: application/json' \
  -d '{"dataset": "daily_kline", "start_date": "2026-11-01", "end_date": "2026-11-27"}'

# Then create the job; poll /data/local-ingest/jobs/{id} for state.
curl -X POST http://127.0.0.1:8899/data/local-ingest/jobs \
  -H 'Content-Type: application/json' \
  -d '{"dataset": "daily_kline", "start_date": "2026-11-01", "end_date": "2026-11-27"}'
```

Jobs run sequentially in a background thread. A script that times out does **not**
mean the job stopped — poll `state` until it reaches `completed`, `partial`, `failed`
or `cancelled`.

### On a schedule

Two switches stack, because a scheduled callable cannot take parameters:

1. `VIBE_TRADING_LOCAL_INGEST_AUTO=1` — seed the job at all (off by default)
2. per-dataset enrollment in the `local_ingest_auto` table — which datasets it touches

Toggle enrollment from the *Scheduled* column in **Data → Local datasets**, or:

```bash
curl -X POST http://127.0.0.1:8899/data/local-datasets/daily_kline/auto \
  -H 'Content-Type: application/json' -d '{"enabled": true, "lookback_days": 3}'
```

The job is `system:local-ingest-daily`, weekdays 19:00 Asia/Shanghai. Each run
re-checks the last N days rather than only yesterday: partitions that already exist
are skipped without a request, and the overlap repairs a night that failed.

`lockup_expiry` is deliberately *not* suitable for the daily job — it is an event
table fetched one window at a time, so "yesterday" is not a meaningful increment.

## Making backtests read it

`local_dataset` is a normal source in the A-share chain. By default it sits
last-but-one, so a default install still fetches from Tencent. To prefer it:

```dotenv
MARKET_DATA_ORDER_A_SHARE=local_dataset,tencent,eastmoney,baostock,yahoo,akshare,tushare,local
```

The value **must be a permutation** of `FALLBACK_CHAINS["a_share"]`. Adding or
dropping a single name invalidates the whole override — it is ignored with a logged
warning and the default order applies. That is why a new source has to exist in the
chain before it can be promoted by configuration.

The loader answers only when it can serve the *whole* request, and defers otherwise:

| Gate | Defers when |
|---|---|
| coverage | the newest partition is older than the requested end — returning "up to 11-27" for a request ending 11-28 would silently truncate |
| adjustment | a symbol has no `adj_factor`; it is dropped rather than served at raw prices |
| frequency | `interval` is not daily; daily bars cannot synthesise intraday |

Deferral means the next source in the chain answers, so a gap in local data costs a
network call, never a short series.

## Guarantees

**Prices are stored raw.** Forward adjustment happens on the read side
(`close × adj_factor / latest_factor`), never on disk. A persisted qfq series
invalidates itself on the next ex-rights date without raising anything.

**Prices and factors are collected together.** `daily_kline` declares
`requires: [adj_factor]`, and planning refuses to start when the factor dataset does
not already cover the same range. The "has prices, no factors" half-state is
unreachable rather than merely discouraged.

**Units come from the card and are checked.** `amount` is 千元 for tushare and 元 for
Eastmoney; `vol` is 手. A self-check compares `amount × unit` against `close × vol × 100`
on every write, so a wrong unit fails loudly instead of quietly scaling every factor.

**Derived columns are derived, not trusted.** `moneyflow.main_net` is computed from
the sixteen tier columns. The upstream `net_mf_amount` is not stored: against the
lg+elg definition it matches on 15 of 5,581 rows, has the opposite sign for some
symbols, and is zero for every Beijing listing.

**Event tables report gaps as not applicable.** A missing trading day in
`lockup_expiry` means nothing was released, not that collection failed.

## Checking completeness

```bash
curl http://127.0.0.1:8899/data/local-datasets/daily_kline/gaps
```

```json
{"expected": 703, "present": 703, "coverage": 1.0, "missing_count": 0}
```

The range defaults to *first partition … today*, not *… newest partition*: a dataset
that silently stopped updating would otherwise look complete, because its newest
partition is also the end of the range being checked. Today's session is excluded
while it is still open.

## Asking which securities existed on a day

`security_master` stores `list_date` and `delist_date`, which is enough to derive the
universe of any past day without accumulating snapshots:

```python
from src.data_gateway.local_ingest.universe import universe_at

universe_at("2024-06-28", etf_only=False)   # stocks listed that day
universe_at("2024-06-28", etf_only=True)    # ETFs listed that day
```

Verified against the stored bars: reconstructing 2024-06-28 yields 5,363 codes against
5,338 actually quoted, overlapping on 5,337. Using a *current* universe to replay an
old window would systematically select companies that survived.

## Configuration

```dotenv
VIBE_TRADING_LOCAL_DATASET_ROOT=              # default ~/.vibe-trading/datasets/local
VIBE_TRADING_LOCAL_INGEST_DB=                 # default ~/.vibe-trading/local_ingest.db
VIBE_TRADING_LOCAL_DATASET_MAX_STALE_DAYS=0   # 0 = must reach the requested end
VIBE_TRADING_LOCAL_INGEST_MAX_DATES=2000      # per-job trading-day cap
VIBE_TRADING_LOCAL_INGEST_AUTO=0              # seed the daily job
VIBE_TRADING_LOCAL_INGEST_CRON=0 19 * * 1-5   # first seed only
```

Both ingest switches must live in the dotenv file that actually gets loaded. Startup
reads exactly one file — the first existing of `~/.vibe-trading/.env`, `agent/.env`,
`$CWD/.env` — and never merges them, so a value written to `agent/.env` is ignored
when `~/.vibe-trading/.env` exists.

## Design notes

The full design record — why this warehouse instead of ZTrade, the contract rules,
the four adjustment invariants, the RD-Agent integration analysis — lives in
`design/`. The commit messages carry the reasoning behind each fix, including the
defects that only appeared against real data.
