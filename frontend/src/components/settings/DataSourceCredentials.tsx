import { useEffect, useState, type FormEvent } from "react";
import { Database, KeyRound, Loader2, Save } from "lucide-react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import {
  api,
  gildataFeatures,
  isAuthRequiredError,
  type DataSourceSettings,
  type GildataFeature,
} from "@/lib/api";

const fieldClass =
  "w-full rounded-md border bg-background px-3 py-2 text-sm outline-none transition focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:cursor-not-allowed disabled:opacity-60";
const labelClass = "text-sm font-medium";
const hintClass = "text-xs text-muted-foreground";

/**
 * Data-source credential form (Tushare / Gildata / BaoStock status).
 *
 * Extracted from the Settings page so the Data Catalog owns every data-related
 * surface: credentials → capabilities → source priority → download → preview.
 */
export function DataSourceCredentials() {
  const { t } = useTranslation();
  const isDesktop = window.vibeDesktop?.isDesktop === true;
  const [dataSettings, setDataSettings] = useState<DataSourceSettings | null>(null);
  const [tushareToken, setTushareToken] = useState("");
  const [clearTushareToken, setClearTushareToken] = useState(false);
  const [gildataToken, setGildataToken] = useState("");
  const [clearGildataToken, setClearGildataToken] = useState(false);
  const [features, setFeatures] = useState<GildataFeature[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let alive = true;
    api
      .getDataSourceSettings()
      .then((value) => {
        if (!alive) return;
        setDataSettings(value);
        setFeatures(value.gildata_features ?? []);
      })
      .catch((error) => {
        if (!alive) return;
        const message = error instanceof Error ? error.message : t("settings.unknownError", { defaultValue: "Unknown error" });
        if (isAuthRequiredError(error)) {
          toast.error(message);
        } else {
          toast.error(t("settings.loadDataSourceSettingsFailed", { message }));
        }
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [t]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    try {
      const desktop = window.vibeDesktop;
      const updated = await api.updateDataSourceSettings({
        tushare_token: isDesktop ? undefined : tushareToken.trim() || undefined,
        clear_tushare_token: isDesktop ? false : clearTushareToken,
        gildata_features: features,
        gildata_token: isDesktop ? undefined : gildataToken.trim() || undefined,
        clear_gildata_token: isDesktop ? false : clearGildataToken,
      });
      if (desktop && (tushareToken.trim() || clearTushareToken)) {
        await desktop.setCredential("TUSHARE_TOKEN", clearTushareToken ? null : tushareToken.trim());
      }
      if (desktop && (gildataToken.trim() || clearGildataToken)) {
        await desktop.setCredential("GILDATA_TOKEN", clearGildataToken ? null : gildataToken.trim());
      }
      setDataSettings(updated);
      setTushareToken("");
      setClearTushareToken(false);
      setGildataToken("");
      setClearGildataToken(false);
      toast.success(t("settings.dataSourceSettingsSaved"));
      if (desktop && (tushareToken.trim() || clearTushareToken || gildataToken.trim() || clearGildataToken)) {
        toast.info(t("settings.desktopCredentialRestarting"));
        await desktop.restartBackend();
      }
    } catch (error) {
      toast.error(
        t("settings.saveDataSourceSettingsFailed", {
          message: error instanceof Error ? error.message : t("settings.unknownError", { defaultValue: "Unknown error" }),
        }),
      );
    } finally {
      setSaving(false);
    }
  };

  if (loading || !dataSettings) {
    return (
      <section className="rounded-lg border bg-card p-5 shadow-sm">
        <span className="flex items-center text-sm text-muted-foreground">
          <Loader2 className="me-2 h-4 w-4 animate-spin" />
          {t("settings.loading")}
        </span>
      </section>
    );
  }

  const tushareStatus = dataSettings.tushare_token_configured
    ? t("settings.configured")
    : t("settings.keepCurrentToken");
  const gildataStatus = dataSettings.gildata_token_configured
    ? t("settings.configured")
    : t("settings.keepCurrentToken");

  return (
    <form onSubmit={submit} className="rounded-lg border bg-card p-5 shadow-sm">
      <div className="mb-5 space-y-1">
        <div className="flex items-center gap-2">
          <Database className="h-4 w-4 text-primary" />
          <h2 className="text-base font-semibold">{t("settings.dataSourceSettings")}</h2>
        </div>
        <p className="text-sm text-muted-foreground">{t("settings.dataSourceSettingsDesc")}</p>
      </div>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1.1fr)_minmax(280px,0.9fr)]">
        <div className="grid gap-4">
          <label className="grid gap-2">
            <span className={labelClass}>{t("settings.tushareToken")}</span>
            <div className="relative">
              <KeyRound className="pointer-events-none absolute start-3 top-2.5 h-4 w-4 text-muted-foreground" />
              <input
                type="password"
                value={tushareToken}
                onChange={(event) => setTushareToken(event.target.value)}
                className={`${fieldClass} ps-9`}
                placeholder={tushareStatus}
                autoComplete="current-password"
                disabled={clearTushareToken}
              />
            </div>
            <div className="flex items-start justify-between gap-3">
              <span className={hintClass}>
                {t("settings.tushareTokenDesc", {
                  defaultValue:
                    "Used for China A-share, futures, fund, and macro data. If unset, the project falls back to AKShare where available.",
                })}
              </span>
              <label className="flex shrink-0 items-center gap-2 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  checked={clearTushareToken}
                  onChange={(event) => {
                    setClearTushareToken(event.target.checked);
                    if (event.target.checked) setTushareToken("");
                  }}
                  className="h-3.5 w-3.5 accent-primary"
                />
                {t("settings.clearTushareToken")}
              </label>
            </div>
          </label>

          <label className="grid gap-2">
            <span className={labelClass}>{t("settings.gildataToken")}</span>
            <div className="relative">
              <KeyRound className="pointer-events-none absolute start-3 top-2.5 h-4 w-4 text-muted-foreground" />
              <input
                type="password"
                value={gildataToken}
                onChange={(event) => setGildataToken(event.target.value)}
                className={`${fieldClass} ps-9`}
                placeholder={gildataStatus}
                autoComplete="current-password"
                disabled={clearGildataToken}
              />
            </div>
            <div className="flex items-start justify-between gap-3">
              <span className={hintClass}>
                {t("settings.gildataTokenDesc", {
                  defaultValue: "Optional Gildata data credentials.",
                })}
              </span>
              <label className="flex shrink-0 items-center gap-2 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  checked={clearGildataToken}
                  onChange={(event) => {
                    setClearGildataToken(event.target.checked);
                    if (event.target.checked) setGildataToken("");
                  }}
                  className="h-3.5 w-3.5 accent-primary"
                />
                {t("settings.clearGildataToken")}
              </label>
            </div>
          </label>
        </div>

        <div className="grid gap-4">
          <fieldset id="gildata-settings" disabled={saving} className="grid gap-2 rounded-md border p-3">
            <legend className="px-1 text-sm font-medium">{t("gildata.features")}</legend>
            <p className="text-sm text-muted-foreground">{t("gildata.optInHelp")}</p>
            {gildataFeatures.map((feature) => (
              <label key={feature} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={features.includes(feature)}
                  onChange={(event) =>
                    setFeatures(
                      event.target.checked ? [...features, feature] : features.filter((item) => item !== feature),
                    )
                  }
                />
                {t(`gildata.${feature}`)}
              </label>
            ))}
          </fieldset>
          <div className="rounded-md border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
            <span className="font-medium text-foreground">{t("settings.saved")}: </span>
            <span className="break-all font-mono">{dataSettings.env_path}</span>
          </div>

          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center justify-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-70"
          >
            {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
            {saving ? t("settings.saving") : t("settings.saveDataSourceSettings")}
          </button>
        </div>
      </div>

      <div className="mt-5 rounded-md border bg-muted/20 p-4">
        <div className="mb-3 flex items-center justify-between gap-3">
          <span className="text-sm font-medium">{t("settings.baostock")}</span>
          <span
            className={`rounded-full px-2 py-0.5 text-xs ${
              dataSettings.baostock_supported ? "bg-success/10 text-success" : "bg-warning/10 text-warning"
            }`}
          >
            {dataSettings.baostock_supported ? t("settings.loaderAvailable") : t("settings.noProjectLoader")}
          </span>
        </div>
        <div className="space-y-2 text-sm text-muted-foreground">
          <p>{dataSettings.baostock_message}</p>
          <p>
            {dataSettings.baostock_installed
              ? t("settings.pythonPackageInstalled")
              : t("settings.pythonPackageNotInstalled")}
          </p>
        </div>
      </div>
    </form>
  );
}
