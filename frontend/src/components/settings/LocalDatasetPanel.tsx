import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ChevronDown, ChevronRight, RefreshCw } from "lucide-react";

import {
  api,
  type LocalDatasetGaps,
  type LocalDatasetRow,
  type LocalDatasetSample,
  type LocalDatasetsResponse,
  type LocalIngestJob,
  type LocalIngestPlan,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import {
  cell,
  head,
  inputClass,
  primaryButton,
  secondaryButton,
  tableBodyRow,
  tableHeadRow,
  tableWrap,
} from "./tableStyles";

const POLL_MS = 3000;
const STALE_WARN_DAYS = 3;
const STALE_BAD_DAYS = 7;

function formatBytes(bytes: number): string {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${value.toFixed(value >= 10 || index === 0 ? 0 : 1)} ${units[index]}`;
}

function formatCount(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : value.toLocaleString();
}

function isoDaysAgo(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() - days);
  return date.toISOString().slice(0, 10);
}

/** Render one previewed cell. ``∅`` marks NULL explicitly: the card may say
 *  "NULL = 未披露", which is different from zero and must not look like it. */
function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "∅";
  if (typeof value === "number") {
    return Number.isInteger(value) ? value.toLocaleString() : String(value);
  }
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

function staleClass(days: number | null): string {
  if (days === null) return "text-muted-foreground";
  if (days >= STALE_BAD_DAYS) return "font-medium text-destructive";
  if (days >= STALE_WARN_DAYS) return "font-medium text-amber-600 dark:text-amber-500";
  return "text-muted-foreground";
}

export function LocalDatasetPanel() {
  const { t } = useTranslation();

  const [data, setData] = useState<LocalDatasetsResponse | null>(null);
  const [jobs, setJobs] = useState<LocalIngestJob[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  // Ingest form
  const [dataset, setDataset] = useState("");
  const [startDate, setStartDate] = useState(() => isoDaysAgo(7));
  const [endDate, setEndDate] = useState(() => isoDaysAgo(1));
  const [force, setForce] = useState(false);
  const [plan, setPlan] = useState<LocalIngestPlan | null>(null);
  const [planning, setPlanning] = useState(false);
  const [starting, setStarting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [autoNotice, setAutoNotice] = useState<string | null>(null);

  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const running = useMemo(() => jobs.find((job) => job.state === "running" || job.state === "queued"), [jobs]);

  const load = useCallback(async (refresh = false) => {
    setError(null);
    try {
      const [datasets, jobList] = await Promise.all([
        api.localDatasets(refresh),
        api.localIngestJobs(20),
      ]);
      setData(datasets);
      setJobs(jobList.jobs);
      setDataset((current) => current || datasets.datasets[0]?.name || "");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // Poll while a job is in flight, plus once after it settles so counters settle.
  useEffect(() => {
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
    if (!running) return;
    timer.current = setTimeout(() => {
      void load();
    }, POLL_MS);
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [running, jobs, load]);

  async function estimate() {
    if (!dataset) return;
    setPlanning(true);
    setActionError(null);
    try {
      setPlan(await api.planLocalIngest({ dataset, start_date: startDate, end_date: endDate, force }));
    } catch (reason) {
      setActionError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setPlanning(false);
    }
  }

  async function start() {
    if (!dataset) return;
    setStarting(true);
    setActionError(null);
    try {
      await api.createLocalIngest({ dataset, start_date: startDate, end_date: endDate, force });
      setPlan(null);
      await load(true);
    } catch (reason) {
      setActionError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setStarting(false);
    }
  }

  async function cancel(jobId: string) {
    setActionError(null);
    try {
      await api.cancelLocalIngest(jobId);
      await load();
    } catch (reason) {
      setActionError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  async function toggleAuto(name: string, enabled: boolean) {
    setActionError(null);
    setAutoNotice(null);
    try {
      const result = await api.setLocalDatasetAuto(name, enabled);
      // This switch records per-dataset intent only; the scheduler flag decides
      // whether the job exists at all, so say so instead of leaving it inert.
      if (enabled && !result.scheduler_enabled) {
        setAutoNotice(t("dataCatalog.local.autoNeedsFlag"));
      }
      await load(true);
    } catch (reason) {
      setActionError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  if (loading) {
    return <p className="text-sm text-muted-foreground">{t("dataCatalog.local.loading")}</p>;
  }

  const rows = data?.datasets ?? [];
  const summary = data?.summary;

  return (
    <div className="space-y-6">
      {/* Warehouse header */}
      <section className="rounded-xl border border-border/60 bg-card p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-lg font-medium">{t("dataCatalog.local.title")}</h2>
            <p className="mt-1 break-all font-mono text-xs text-muted-foreground">{data?.root}</p>
            {data?.root_error ? (
              <p className="mt-2 text-sm text-destructive">{data.root_error}</p>
            ) : null}
          </div>
          <button type="button" className={secondaryButton} onClick={() => void load(true)}>
            <RefreshCw className="me-2 inline h-4 w-4" />
            {t("dataCatalog.local.refresh")}
          </button>
        </div>

        <dl className="mt-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
          <div>
            <dt className="text-xs uppercase tracking-wide text-muted-foreground">
              {t("dataCatalog.local.statDatasets")}
            </dt>
            <dd className="mt-1 text-lg font-medium">{summary?.datasets ?? 0}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wide text-muted-foreground">
              {t("dataCatalog.local.statRows")}
            </dt>
            <dd className="mt-1 text-lg font-medium">{formatCount(summary?.rows)}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wide text-muted-foreground">
              {t("dataCatalog.local.statSize")}
            </dt>
            <dd className="mt-1 text-lg font-medium">{formatBytes(summary?.bytes ?? 0)}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wide text-muted-foreground">
              {t("dataCatalog.local.statStale")}
            </dt>
            <dd className={cn("mt-1 text-lg font-medium", (summary?.stale ?? 0) > 0 && "text-amber-600")}>
              {summary?.stale ?? 0}
            </dd>
          </div>
        </dl>
      </section>

      {error ? <p className="text-sm text-destructive">{error}</p> : null}

      {/* Dataset table */}
      <section className="space-y-3">
        <h2 className="text-lg font-medium">{t("dataCatalog.local.datasets")}</h2>
        <div className={tableWrap}>
          <table className="w-full text-sm">
            <thead>
              <tr className={tableHeadRow}>
                <th className={head}>{t("dataCatalog.local.dataset")}</th>
                <th className={head}>{t("dataCatalog.local.partitions")}</th>
                <th className={head}>{t("dataCatalog.local.rows")}</th>
                <th className={head}>{t("dataCatalog.local.size")}</th>
                <th className={head}>{t("dataCatalog.local.range")}</th>
                <th className={head}>{t("dataCatalog.local.stale")}</th>
                <th className={head}>{t("dataCatalog.local.auto")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 ? (
                <tr>
                  <td className={cell} colSpan={7}>
                    <span className="text-muted-foreground">{t("dataCatalog.local.empty")}</span>
                  </td>
                </tr>
              ) : (
                rows.map((row) => (
                  <DatasetRow
                    key={row.name}
                    row={row}
                    expanded={expanded === row.name}
                    onToggle={() => setExpanded(expanded === row.name ? null : row.name)}
                    onToggleAuto={() => void toggleAuto(row.name, !row.auto.enabled)}
                  />
                ))
              )}
            </tbody>
          </table>
        </div>
        {autoNotice ? (
          <p className="text-xs text-amber-600 dark:text-amber-500">{autoNotice}</p>
        ) : null}
      </section>

      {/* Ingest form */}
      <section className="space-y-3">
        <h2 className="text-lg font-medium">{t("dataCatalog.local.ingestTitle")}</h2>
        <div className="rounded-xl border border-border/60 bg-card p-5 shadow-sm">
          <div className="grid gap-3 sm:grid-cols-4">
            <label className="text-sm">
              <span className="text-muted-foreground">{t("dataCatalog.local.dataset")}</span>
              <select
                className={cn(inputClass, "mt-1")}
                value={dataset}
                onChange={(event) => {
                  setDataset(event.target.value);
                  setPlan(null);
                }}
              >
                {rows.map((row) => (
                  <option key={row.name} value={row.name}>
                    {row.title} ({row.name})
                  </option>
                ))}
              </select>
            </label>
            <label className="text-sm">
              <span className="text-muted-foreground">{t("dataCatalog.local.startDate")}</span>
              <input
                type="date"
                className={cn(inputClass, "mt-1")}
                value={startDate}
                onChange={(event) => {
                  setStartDate(event.target.value);
                  setPlan(null);
                }}
              />
            </label>
            <label className="text-sm">
              <span className="text-muted-foreground">{t("dataCatalog.local.endDate")}</span>
              <input
                type="date"
                className={cn(inputClass, "mt-1")}
                value={endDate}
                onChange={(event) => {
                  setEndDate(event.target.value);
                  setPlan(null);
                }}
              />
            </label>
            <label className="flex items-end gap-2 pb-2 text-sm">
              <input type="checkbox" checked={force} onChange={(event) => setForce(event.target.checked)} />
              <span className="text-muted-foreground">{t("dataCatalog.local.force")}</span>
            </label>
          </div>

          <div className="mt-4 flex flex-wrap items-center gap-2">
            <button
              type="button"
              className={secondaryButton}
              onClick={() => void estimate()}
              disabled={!dataset || planning}
            >
              {planning ? t("dataCatalog.local.planning") : t("dataCatalog.local.estimate")}
            </button>
            <button
              type="button"
              className={primaryButton}
              onClick={() => void start()}
              disabled={!dataset || starting || Boolean(running) || (plan !== null && !plan.writable)}
            >
              {starting ? t("dataCatalog.local.starting") : t("dataCatalog.local.start")}
            </button>
            {running ? (
              <span className="text-xs text-muted-foreground">
                {t("dataCatalog.local.busy", { job: running.job_id })}
              </span>
            ) : null}
          </div>

          {plan ? (
            <div className="mt-4 space-y-2 rounded-lg bg-muted/40 p-3 text-sm">
              <p>
                {t("dataCatalog.local.planSummary", {
                  chunks: plan.chunks,
                  skipped: plan.skipped_dates,
                  pending: plan.pending_dates,
                })}
              </p>
              {plan.blockers.length > 0 ? (
                <ul className="space-y-1">
                  {plan.blockers.map((blocker) => (
                    <li key={blocker.code} className="text-destructive">
                      [{blocker.code}] {blocker.detail}
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}

          {actionError ? <p className="mt-3 text-sm text-destructive">{actionError}</p> : null}
        </div>
      </section>

      {/* Jobs */}
      <section className="space-y-3">
        <h2 className="text-lg font-medium">{t("dataCatalog.local.jobs")}</h2>
        <div className={tableWrap}>
          <table className="w-full text-sm">
            <thead>
              <tr className={tableHeadRow}>
                <th className={head}>{t("dataCatalog.local.jobId")}</th>
                <th className={head}>{t("dataCatalog.local.dataset")}</th>
                <th className={head}>{t("dataCatalog.local.state")}</th>
                <th className={head}>{t("dataCatalog.local.progress")}</th>
                <th className={head}>{t("dataCatalog.local.rows")}</th>
                <th className={head}>{t("dataCatalog.local.actions")}</th>
              </tr>
            </thead>
            <tbody>
              {jobs.length === 0 ? (
                <tr>
                  <td className={cell} colSpan={6}>
                    <span className="text-muted-foreground">{t("dataCatalog.local.noJobs")}</span>
                  </td>
                </tr>
              ) : (
                jobs.map((job) => (
                  <tr key={job.job_id} className={tableBodyRow}>
                    <td className={cn(cell, "font-mono text-xs")}>{job.job_id}</td>
                    <td className={cell}>{job.dataset}</td>
                    <td className={cell}>
                      <span className={stateClass(job.state)}>{job.state}</span>
                      {job.error ? (
                        <p className="mt-1 max-w-md text-xs text-destructive">{job.error}</p>
                      ) : null}
                    </td>
                    <td className={cell}>
                      {job.done_chunks}/{job.total_chunks}
                      {job.skipped_chunks ? ` · ${job.skipped_chunks} skipped` : ""}
                      {job.failed_chunks ? ` · ${job.failed_chunks} failed` : ""}
                    </td>
                    <td className={cell}>{formatCount(job.rows_written)}</td>
                    <td className={cell}>
                      {job.state === "running" || job.state === "queued" ? (
                        <button
                          type="button"
                          className="text-xs text-destructive underline"
                          onClick={() => void cancel(job.job_id)}
                        >
                          {t("dataCatalog.local.cancel")}
                        </button>
                      ) : (
                        <span className="text-xs text-muted-foreground">—</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function stateClass(state: string): string {
  if (state === "completed") return "text-emerald-600 dark:text-emerald-500";
  if (state === "partial") return "text-amber-600 dark:text-amber-500";
  if (state === "failed") return "text-destructive";
  if (state === "running") return "font-medium text-primary";
  return "text-muted-foreground";
}

function DatasetRow({
  row,
  expanded,
  onToggle,
  onToggleAuto,
}: {
  row: LocalDatasetRow;
  expanded: boolean;
  onToggle: () => void;
  onToggleAuto: () => void;
}) {
  const { t } = useTranslation();
  const Icon = expanded ? ChevronDown : ChevronRight;

  const [sample, setSample] = useState<LocalDatasetSample | null>(null);
  const [sampleError, setSampleError] = useState<string | null>(null);
  const [sampleLoading, setSampleLoading] = useState(false);
  const [gaps, setGaps] = useState<LocalDatasetGaps | null>(null);
  const [gapsError, setGapsError] = useState<string | null>(null);

  // Load once per expansion: the preview runs a duckdb query and the gap scan
  // walks the exchange calendar, so neither should fire for collapsed rows.
  useEffect(() => {
    if (!expanded || !row.exists) return;
    if (sample && gaps) return;
    if (sampleLoading) return;
    setSampleLoading(true);
    setSampleError(null);
    void Promise.allSettled([
      api.localDatasetSample(row.name, 10),
      api.localDatasetGaps(row.name),
    ])
      .then(([sampleResult, gapsResult]) => {
        if (sampleResult.status === "fulfilled") {
          setSample(sampleResult.value);
        } else {
          const reason = sampleResult.reason;
          setSampleError(reason instanceof Error ? reason.message : String(reason));
        }
        if (gapsResult.status === "fulfilled") {
          setGaps(gapsResult.value);
        } else {
          // Surface it: a silently missing block reads as "no gaps", which is the
          // most dangerous possible interpretation.
          const reason = gapsResult.reason;
          setGapsError(reason instanceof Error ? reason.message : String(reason));
        }
      })
      .finally(() => setSampleLoading(false));
  }, [expanded, row.exists, row.name, sample, gaps, sampleLoading]);

  return (
    <>
      <tr className={cn(tableBodyRow, "cursor-pointer")} onClick={onToggle}>
        <td className={cell}>
          <span className="flex items-center gap-2">
            <Icon className="h-4 w-4 text-muted-foreground" aria-hidden />
            <span className="font-medium">{row.title}</span>
            <span className="font-mono text-xs text-muted-foreground">{row.name}</span>
          </span>
          {row.warnings.length > 0 ? (
            <span className="ms-6 mt-1 block text-xs text-amber-600">
              {t("dataCatalog.local.warnCount", { count: row.warnings.length })}
            </span>
          ) : null}
        </td>
        <td className={cell}>{row.exists ? row.partitions : t("dataCatalog.local.never")}</td>
        <td className={cell}>{formatCount(row.rows)}</td>
        <td className={cell}>{formatBytes(row.bytes)}</td>
        <td className={cell}>
          {row.first_date && row.latest ? `${row.first_date} ~ ${row.latest}` : "—"}
        </td>
        <td className={cn(cell, staleClass(row.stale_days))}>
          {row.stale_days === null ? "—" : `${row.stale_days}d`}
        </td>
        <td className={cell}>
          <button
            type="button"
            onClick={(event) => {
              // The row itself toggles expansion; this must not also collapse it.
              event.stopPropagation();
              onToggleAuto();
            }}
            className={cn(
              "rounded px-2 py-0.5 text-xs",
              row.auto.enabled
                ? "bg-primary/10 font-medium text-primary"
                : "text-muted-foreground hover:bg-muted/60",
            )}
            title={t("dataCatalog.local.autoHint", { days: row.auto.lookback_days })}
          >
            {row.auto.enabled ? t("dataCatalog.local.autoOn") : t("dataCatalog.local.autoOff")}
          </button>
        </td>
      </tr>
      {expanded ? (
        <tr className={tableBodyRow}>
          <td className={cell} colSpan={7}>
            <div className="space-y-3 py-1">
              {row.grain ? (
                <p className="text-sm">
                  <span className="text-muted-foreground">{t("dataCatalog.local.grain")}: </span>
                  {row.grain}
                </p>
              ) : null}
              {row.primary_key.length > 0 ? (
                <p className="text-sm">
                  <span className="text-muted-foreground">{t("dataCatalog.local.primaryKey")}: </span>
                  <span className="font-mono text-xs">{row.primary_key.join(" + ")}</span>
                </p>
              ) : null}
              {row.caliber ? (
                <p className="text-sm">
                  <span className="text-muted-foreground">{t("dataCatalog.local.caliber")}: </span>
                  <span className="font-mono text-xs">
                    {Object.entries(row.caliber)
                      .map(([key, value]) => `${key}=${value}`)
                      .join(" · ")}
                  </span>
                </p>
              ) : null}
              {row.warnings.length > 0 ? (
                <ul className="space-y-1 text-xs text-amber-600">
                  {row.warnings.map((warning) => (
                    <li key={warning.code}>
                      [{warning.code}] {warning.detail}
                    </li>
                  ))}
                </ul>
              ) : null}
              {row.columns.length > 0 ? (
                <div className="overflow-x-auto rounded-lg border border-border/60">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className={tableHeadRow}>
                        <th className={head}>{t("dataCatalog.local.column")}</th>
                        <th className={head}>{t("dataCatalog.local.dtype")}</th>
                        <th className={head}>{t("dataCatalog.local.unit")}</th>
                        <th className={head}>{t("dataCatalog.local.nullable")}</th>
                        <th className={head}>{t("dataCatalog.local.semantics")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {row.columns.map((column) => (
                        <tr key={column.name} className={tableBodyRow}>
                          <td className={cn(cell, "font-mono")}>{column.name}</td>
                          <td className={cell}>{column.dtype}</td>
                          <td className={cell}>{column.unit}</td>
                          <td className={cell}>{column.nullable ? "✓" : "—"}</td>
                          <td className={cell}>{column.semantics}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">{t("dataCatalog.local.noCard")}</p>
              )}

              {row.exists ? (
                <div className="space-y-2 border-t border-border/60 pt-3">
                  {gaps ? (
                    <div className="space-y-1">
                      {/* Left-aligned on purpose: justify-between pushed this
                          status off-screen once the 14-column preview table
                          widened the parent cell past the viewport. */}
                      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                        <h3 className="shrink-0 text-sm font-medium">
                          {t("dataCatalog.local.gaps")}
                        </h3>
                        <span
                          className={cn(
                            "text-xs",
                            gaps.missing_count === 0
                              ? "text-emerald-600 dark:text-emerald-500"
                              : "text-amber-600 dark:text-amber-500",
                          )}
                        >
                          {gaps.missing_count === 0
                            ? `✓ ${t("dataCatalog.local.gapsNone", { expected: gaps.expected })}`
                            : `⚠ ${t("dataCatalog.local.gapsFound", {
                                count: gaps.missing_count,
                                coverage: Math.round(gaps.coverage * 100),
                              })}`}
                        </span>
                      </div>
                      {gaps.missing_dates.length > 0 ? (
                        <p className="break-all font-mono text-xs text-muted-foreground">
                          {gaps.missing_dates.join(", ")}
                        </p>
                      ) : null}
                    </div>
                  ) : gapsError ? (
                    <p className="text-xs text-destructive">
                      {t("dataCatalog.local.gapsFailed")}: {gapsError}
                    </p>
                  ) : null}

                  <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                    <h3 className="shrink-0 text-sm font-medium">
                      {t("dataCatalog.local.preview")}
                    </h3>
                    {sample ? (
                      <span className="text-xs text-muted-foreground">
                        {t("dataCatalog.local.previewCaption", {
                          date: sample.trade_date,
                          count: sample.row_count,
                        })}
                      </span>
                    ) : null}
                  </div>

                  {sampleLoading ? (
                    <p className="text-xs text-muted-foreground">
                      {t("dataCatalog.local.previewLoading")}
                    </p>
                  ) : sampleError ? (
                    <p className="text-xs text-destructive">{sampleError}</p>
                  ) : sample && sample.rows.length > 0 ? (
                    <>
                      {sample.undeclared_columns.length > 0 ? (
                        <p className="text-xs text-amber-600">
                          {t("dataCatalog.local.previewUndeclared", {
                            columns: sample.undeclared_columns.join(", "),
                          })}
                        </p>
                      ) : null}
                      <div className="overflow-x-auto rounded-lg border border-border/60">
                        <table className="text-xs">
                          <thead>
                            <tr className={tableHeadRow}>
                              {sample.columns.map((column) => {
                                const drifted =
                                  column.declared_dtype !== null &&
                                  column.actual_dtype !== null &&
                                  column.declared_dtype.toUpperCase() !==
                                    column.actual_dtype.toUpperCase();
                                return (
                                  <th
                                    key={column.name}
                                    className={cn(head, "whitespace-nowrap align-bottom")}
                                    title={`${column.unit} · ${column.semantics}`}
                                  >
                                    <span className="block font-mono normal-case">
                                      {column.name}
                                    </span>
                                    <span
                                      className={cn(
                                        "block font-normal",
                                        drifted
                                          ? "text-destructive"
                                          : "text-muted-foreground",
                                      )}
                                    >
                                      {column.actual_dtype ?? "—"}
                                      {drifted ? ` ≠ ${column.declared_dtype}` : ""}
                                    </span>
                                  </th>
                                );
                              })}
                            </tr>
                          </thead>
                          <tbody>
                            {sample.rows.map((record, index) => (
                              <tr key={index} className={tableBodyRow}>
                                {sample.columns.map((column) => {
                                  const text = formatCell(record[column.name]);
                                  return (
                                    <td
                                      key={column.name}
                                      className={cn(cell, "max-w-[200px] truncate font-mono")}
                                      title={text}
                                    >
                                      {text}
                                    </td>
                                  );
                                })}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      {t("dataCatalog.local.previewEmpty")}
                    </p>
                  )}
                </div>
              ) : null}
            </div>
          </td>
        </tr>
      ) : null}
    </>
  );
}
