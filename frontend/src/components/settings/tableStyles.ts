/**
 * Shared table styling for the data surfaces.
 *
 * Mirrors the RunDetail convention: rounded-xl card, uppercase micro-headers,
 * and logical (`ps`/`pe`) padding so RTL locales align correctly.
 */
export const cell = "py-2 ps-4 pr-4 align-top";
export const head = "py-2 ps-4 pr-4";
export const tableWrap = "overflow-x-auto rounded-xl border border-border/60 bg-card shadow-sm";
export const tableHeadRow =
  "border-b bg-muted/40 text-left text-[11px] uppercase tracking-wide text-muted-foreground [&_th]:font-medium";
export const tableBodyRow = "border-b last:border-0 hover:bg-muted/40";
export const primaryButton =
  "inline-flex items-center justify-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-70";
export const secondaryButton =
  "rounded-md border px-3 py-2 text-sm hover:bg-muted disabled:opacity-50";
export const inputClass = "w-full rounded-md border bg-background px-3 py-2 text-sm";
