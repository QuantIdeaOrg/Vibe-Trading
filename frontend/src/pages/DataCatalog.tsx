import { useEffect, useMemo, useState } from "react";
import type { TFunction } from "i18next";
import { Database } from "lucide-react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import {
  api,
  type BarsResult,
  type GatewayCapabilities,
  type HistoryJob,
  type HistoryRows,
} from "@/lib/api";
import { DataSourceCredentials } from "@/components/settings/DataSourceCredentials";
import { HistoryStorageSettings } from "@/components/settings/HistoryStorageSettings";
import { LocalDatasetPanel } from "@/components/settings/LocalDatasetPanel";
import { SourcePrioritySettings } from "@/components/settings/SourcePrioritySettings";

const field = "rounded-md border bg-background px-3 py-2 text-sm min-w-0";
const button = "rounded-md border px-3 py-2 text-sm hover:bg-muted disabled:opacity-50";
const primaryButton =
  "inline-flex items-center justify-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-70";
const cell = "py-2 ps-4 pr-4 align-top";
const head = "py-2 ps-4 pr-4";
const tableWrap = "overflow-x-auto rounded-xl border border-border/60 bg-card shadow-sm";
const tableHeadRow =
  "border-b bg-muted/40 text-left text-[11px] uppercase tracking-wide text-muted-foreground [&_th]:font-medium";
const tableBodyRow = "border-b last:border-0 hover:bg-muted/40";

type Tab = "credentials" | "matrix" | "local" | "priority" | "download" | "preview";

const FALLBACK_INTERVALS = ["1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M"];

function marketLabel(market: string, t: TFunction): string {
  const key = `settings.sourcePriority.markets.${market}`;
  const translated = t(key as never);
  return translated === key ? market : translated;
}

function cellValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") return Number.isFinite(value) ? String(Number(value.toFixed(6))) : "—";
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function RowsTable({ rows }: { rows: Array<Record<string, unknown>> }) {
  const { t } = useTranslation();
  const columns = useMemo(() => {
    const seen: string[] = [];
    for (const row of rows) {
      for (const key of Object.keys(row)) if (!seen.includes(key)) seen.push(key);
      if (seen.length >= 12) break;
    }
    return seen.slice(0, 12);
  }, [rows]);

  if (!rows.length) {
    return <p className="text-sm text-muted-foreground">{t("dataCatalog.preview.empty")}</p>;
  }

  return (
    <div className={tableWrap}>
      <table className="w-full text-xs tabular-nums">
        <thead>
          <tr className={tableHeadRow}>
            {columns.map((column) => (
              <th key={column} className={head}>
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index} className={tableBodyRow}>
              {columns.map((column) => (
                <td key={column} className={cell}>
                  {cellValue(row[column])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CapabilityMatrix() {
  const { t } = useTranslation();
  const [caps, setCaps] = useState<GatewayCapabilities | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    api
      .dataCapabilities()
      .then((value) => {
        if (alive) setCaps(value);
      })
      .catch((e) => {
        if (alive) setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  if (loading) return <p className="text-sm text-muted-foreground">{t("dataCatalog.loading")}</p>;
  if (error) return <p role="alert" className="text-sm text-destructive">{error}</p>;
  if (!caps) return null;

  const sources = caps.history_datasets.sources ?? [];
  const chains = caps.historical_bars?.markets ?? {};
  const authorised = sources.filter((row) => row.requires_auth);
  const free = sources.filter((row) => !row.requires_auth);

  return (
    <div className="space-y-6">
      <div className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-border/60 bg-card p-5 shadow-sm">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">{t("dataCatalog.matrix.sources")}</p>
          <p className="mt-1 text-2xl font-medium tabular-nums">{sources.length}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {t("dataCatalog.matrix.freeOnly", { free: free.length, keyed: authorised.length })}
          </p>
        </div>
        <div className="rounded-xl border border-border/60 bg-card p-5 shadow-sm">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">{t("dataCatalog.matrix.markets")}</p>
          <p className="mt-1 text-2xl font-medium tabular-nums">{caps.history_datasets.markets.length}</p>
          <p className="mt-1 text-xs text-muted-foreground">{t("dataCatalog.matrix.marketsHint")}</p>
        </div>
        <div className="rounded-xl border border-border/60 bg-card p-5 shadow-sm">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">{t("dataCatalog.matrix.intervals")}</p>
          <p className="mt-1 text-2xl font-medium tabular-nums">{(caps.history_datasets.intervals ?? []).length}</p>
          <p className="mt-1 text-xs text-muted-foreground">{(caps.history_datasets.intervals ?? []).join(" · ")}</p>
        </div>
      </div>

      <div className="space-y-2">
        <h2 className="text-lg font-medium">{t("dataCatalog.matrix.tableTitle")}</h2>
        <p className="text-xs text-muted-foreground">{t("dataCatalog.matrix.tableHint")}</p>
        <div className={tableWrap}>
          <table className="w-full text-sm">
            <thead>
              <tr className={tableHeadRow}>
                <th className={head}>{t("dataCatalog.matrix.source")}</th>
                <th className={head}>{t("dataCatalog.matrix.coveredMarkets")}</th>
                <th className={head}>{t("dataCatalog.matrix.supportedIntervals")}</th>
                <th className={head}>{t("dataCatalog.matrix.credentials")}</th>
              </tr>
            </thead>
            <tbody>
              {sources.map((row) => (
                <tr key={row.source} className={tableBodyRow}>
                  <td className={`${cell} font-medium`}>{row.source}</td>
                  <td className={cell}>
                    {(row.markets ?? []).map((market) => marketLabel(market, t)).join(" · ") || "—"}
                  </td>
                  <td className={cell}>
                    {row.intervals && row.intervals.length > 0 ? (
                      <span className="tabular-nums">{row.intervals.join(" · ")}</span>
                    ) : (
                      <span className="text-muted-foreground">{t("dataCatalog.matrix.intervalUnknown")}</span>
                    )}
                  </td>
                  <td className={cell}>
                    {row.requires_auth ? (
                      <span className="text-amber-600 dark:text-amber-400">{t("dataCatalog.matrix.keyRequired")}</span>
                    ) : (
                      <span className="text-emerald-600 dark:text-emerald-400">{t("dataCatalog.matrix.noKey")}</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-xs text-muted-foreground">{t("dataCatalog.matrix.channelCaveat")}</p>
      </div>

      <div className="space-y-2">
        <h2 className="text-lg font-medium">{t("dataCatalog.matrix.chainTitle")}</h2>
        <p className="text-xs text-muted-foreground">{t("dataCatalog.matrix.chainHint")}</p>
        <div className={tableWrap}>
          <table className="w-full text-sm">
            <thead>
              <tr className={tableHeadRow}>
                <th className={head}>{t("dataCatalog.matrix.market")}</th>
                <th className={head}>{t("dataCatalog.matrix.chain")}</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(chains).map(([market, list]) => (
                <tr key={market} className={tableBodyRow}>
                  <td className={`${cell} font-medium`}>{marketLabel(market, t)}</td>
                  <td className={`${cell} tabular-nums text-muted-foreground`}>
                    {(list ?? []).join(" → ") || "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function DownloadAndRows() {
  const { t } = useTranslation();
  const [jobs, setJobs] = useState<HistoryJob[]>([]);
  const [selected, setSelected] = useState("");
  const [offset, setOffset] = useState(0);
  const [rowsResult, setRowsResult] = useState<HistoryRows | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const limit = 50;
  const readable = jobs.filter((job) => job.state === "complete" || job.state === "downloaded");

  useEffect(() => {
    let alive = true;
    api
      .historyJobs()
      .then((list) => {
        if (!alive) return;
        setJobs(list);
        const first = list.find((job) => job.state === "complete" || job.state === "downloaded");
        if (first) setSelected(first.id);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  const load = async (nextOffset: number) => {
    if (!selected) return;
    setBusy(true);
    setError("");
    try {
      setRowsResult(await api.historyRows(selected, nextOffset, limit));
      setOffset(nextOffset);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <HistoryStorageSettings />
      <section className="space-y-3 rounded-xl border bg-card p-6">
        <div>
          <h2 className="text-lg font-medium">{t("dataCatalog.rows.title")}</h2>
          <p className="mt-1 text-sm text-muted-foreground">{t("dataCatalog.rows.description")}</p>
        </div>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        {readable.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("dataCatalog.rows.noJob")}</p>
        ) : (
          <>
            <div className="flex flex-wrap items-end gap-3">
              <label className="grid gap-1 text-sm">
                {t("dataCatalog.rows.job")}
                <select className={field} value={selected} onChange={(e) => setSelected(e.target.value)}>
                  {readable.map((job) => (
                    <option key={job.id} value={job.id}>
                      {job.id} · {job.rows ?? 0} {t("dataCatalog.rows.unit")}
                    </option>
                  ))}
                </select>
              </label>
              <button className={primaryButton} disabled={busy || !selected} onClick={() => void load(0)}>
                {t("dataCatalog.rows.read")}
              </button>
              <button
                className={button}
                disabled={busy || !rowsResult || offset === 0}
                onClick={() => void load(Math.max(0, offset - limit))}
              >
                {t("dataCatalog.rows.prev")}
              </button>
              <button
                className={button}
                disabled={busy || !rowsResult || (rowsResult.rows?.length ?? 0) < limit}
                onClick={() => void load(offset + limit)}
              >
                {t("dataCatalog.rows.next")}
              </button>
            </div>
            {rowsResult && (
              <>
                <p className="text-xs text-muted-foreground tabular-nums">
                  {t("dataCatalog.rows.showing", { offset: offset + 1, count: rowsResult.rows?.length ?? 0 })}
                </p>
                <RowsTable rows={rowsResult.rows ?? []} />
                {rowsResult.provenance && (
                  <details className="text-sm">
                    <summary className="cursor-pointer text-muted-foreground">
                      {t("dataCatalog.rows.provenance")}
                    </summary>
                    <div className="mt-2 space-y-2">
                      {Object.entries(rowsResult.provenance).map(([symbol, metas]) => (
                        <div key={symbol} className="rounded-lg border p-3">
                          <p className="font-medium">{symbol}</p>
                          <ul className="mt-1 space-y-1 text-xs text-muted-foreground">
                            {(metas ?? []).map((meta, index) => (
                              <li key={index} className="tabular-nums">
                                {Object.entries(meta)
                                  .map(([key, value]) => `${key}=${cellValue(value)}`)
                                  .join(" · ")}
                              </li>
                            ))}
                          </ul>
                        </div>
                      ))}
                    </div>
                  </details>
                )}
              </>
            )}
          </>
        )}
      </section>
    </div>
  );
}

function BarsPreview() {
  const { t } = useTranslation();
  const [caps, setCaps] = useState<GatewayCapabilities | null>(null);
  const [codes, setCodes] = useState("000001.SZ");
  const [start, setStart] = useState("2024-01-01");
  const [end, setEnd] = useState("2024-03-31");
  const [interval, setIntervalValue] = useState("1D");
  const [source, setSource] = useState("auto");
  const [result, setResult] = useState<BarsResult | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    api
      .dataCapabilities()
      .then((value) => {
        if (alive) setCaps(value);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  const run = async () => {
    const parsed = codes.split(/[\s,]+/).filter(Boolean);
    if (!parsed.length) {
      setError(t("dataCatalog.preview.needSymbol"));
      return;
    }
    setBusy(true);
    setError("");
    try {
      setResult(await api.fetchBars({
        codes: parsed.slice(0, 4),
        start_date: start,
        end_date: end,
        interval,
        source,
        max_rows: 60,
      }));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setResult(null);
    } finally {
      setBusy(false);
    }
  };

  const symbols = result?.data
    ? Object.keys(result.data).filter((key) => !key.startsWith("_"))
    : [];
  const provenance = result?.data?._provenance as
    | Record<string, Record<string, unknown>>
    | undefined;

  return (
    <section className="space-y-5 rounded-xl border bg-card p-6">
      <div>
        <h2 className="text-lg font-medium">{t("dataCatalog.preview.title")}</h2>
        <p className="mt-1 text-sm text-muted-foreground">{t("dataCatalog.preview.description")}</p>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <label className="grid gap-1 text-sm">
          {t("dataCatalog.preview.symbols")}
          <input className={field} value={codes} onChange={(e) => setCodes(e.target.value)} />
        </label>
        <label className="grid gap-1 text-sm">
          {t("dataCatalog.preview.start")}
          <input type="date" className={field} value={start} onChange={(e) => setStart(e.target.value)} />
        </label>
        <label className="grid gap-1 text-sm">
          {t("dataCatalog.preview.end")}
          <input type="date" className={field} value={end} onChange={(e) => setEnd(e.target.value)} />
        </label>
        <label className="grid gap-1 text-sm">
          {t("dataCatalog.preview.interval")}
          <select className={field} value={interval} onChange={(e) => setIntervalValue(e.target.value)}>
            {(caps?.history_datasets.intervals ?? FALLBACK_INTERVALS).map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
        <label className="grid gap-1 text-sm">
          {t("dataCatalog.preview.source")}
          <select className={field} value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="auto">{t("dataCatalog.preview.auto")}</option>
            {(caps?.history_datasets.sources ?? []).map((row) => (
              <option key={row.source} value={row.source}>
                {row.source}
                {row.requires_auth ? ` · ${t("dataCatalog.matrix.keyRequired")}` : ""}
              </option>
            ))}
          </select>
        </label>
        <button className={primaryButton} disabled={busy} onClick={() => void run()}>
          {busy ? t("dataCatalog.preview.running") : t("dataCatalog.preview.fetch")}
        </button>
      </div>

      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}

      {result && (
        <div className="space-y-3">
          {result.ok ? (
            <p className="text-sm text-emerald-600 dark:text-emerald-400">{t("dataCatalog.preview.ok")}</p>
          ) : (
            <p role="alert" className="text-sm text-destructive">
              {result.error ?? t("dataCatalog.preview.failed")}
              {result.retry_after_seconds ? ` · ${t("dataCatalog.preview.retry", { seconds: result.retry_after_seconds })}` : ""}
            </p>
          )}

          {symbols.map((symbol) => {
            const rows = (result.data?.[symbol] as Array<Record<string, unknown>> | undefined) ?? [];
            const meta = provenance?.[symbol];
            return (
              <div key={symbol} className="space-y-2">
                <h3 className="text-sm font-medium">
                  {symbol}
                  <span className="ml-2 text-xs font-normal text-muted-foreground tabular-nums">
                    {t("dataCatalog.preview.barCount", { count: rows.length })}
                  </span>
                </h3>
                {meta && (
                  <p className="text-xs text-muted-foreground tabular-nums">
                    {Object.entries(meta)
                      .map(([key, value]) => `${key}=${cellValue(value)}`)
                      .join(" · ")}
                  </p>
                )}
                <RowsTable rows={rows} />
              </div>
            );
          })}

          {symbols.length === 0 && result.ok && (
            <p className="text-sm text-muted-foreground">{t("dataCatalog.preview.empty")}</p>
          )}
        </div>
      )}
    </section>
  );
}

export function DataCatalog() {
  const { t } = useTranslation();
  const [tab, setTab] = useState<Tab>("matrix");

  const tabs: Array<{ id: Tab; label: string }> = [
    { id: "credentials", label: t("dataCatalog.tabs.credentials") },
    { id: "matrix", label: t("dataCatalog.tabs.matrix") },
    { id: "local", label: t("dataCatalog.tabs.local") },
    { id: "priority", label: t("dataCatalog.tabs.priority") },
    { id: "download", label: t("dataCatalog.tabs.download") },
    { id: "preview", label: t("dataCatalog.tabs.preview") },
  ];

  return (
    <div className="mx-auto max-w-7xl space-y-6 p-6 lg:p-8">
      <header className="border-b pb-6">
        <h1 className="flex items-center gap-3 text-2xl font-semibold">
          <Database className="h-6 w-6 text-primary" aria-hidden />
          {t("dataCatalog.title")}
        </h1>
        <p className="mt-2 max-w-3xl text-sm text-muted-foreground">{t("dataCatalog.description")}</p>
      </header>

      <div role="tablist" aria-label={t("dataCatalog.title")} className="flex flex-wrap items-center gap-1">
        {tabs.map((item) => (
          <button
            key={item.id}
            role="tab"
            aria-selected={item.id === tab}
            onClick={() => setTab(item.id)}
            className={cn(
              "flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm transition-colors",
              item.id === tab
                ? "bg-primary/10 font-medium text-primary"
                : "text-muted-foreground hover:bg-muted/60",
            )}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === "credentials" && <DataSourceCredentials />}
      {tab === "matrix" && <CapabilityMatrix />}
      {tab === "local" && <LocalDatasetPanel />}
      {tab === "priority" && <SourcePrioritySettings />}
      {tab === "download" && <DownloadAndRows />}
      {tab === "preview" && <BarsPreview />}
    </div>
  );
}
