import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { ChevronDown, ChevronRight, Search } from "lucide-react";

import { api, type ActionInfo, type SkillInfo } from "@/lib/api";

/**
 * Order the loader's categories by how an analyst thinks, not alphabetically.
 *
 * `research`/`risk-analysis` sit outside `SkillsLoader._CATEGORY_ORDER`, so any
 * unknown key falls through to the tail rather than disappearing.
 */
const CATEGORY_ORDER = [
  "analysis",
  "strategy",
  "tool",
  "asset-class",
  "data-source",
  "flow",
  "crypto",
  "research",
  "risk-analysis",
  "other",
];

interface Props {
  /** Called with a ready-to-send prompt when an entry is picked. */
  onPick: (prompt: string) => void;
}

interface Group {
  category: string;
  items: SkillInfo[];
}

/**
 * Browse what the system can do, in two sections rather than one.
 *
 * `/actions` and `/skills` describe different things — ten executable tools
 * versus ninety documents the model reads — and the first version merged them
 * into one 100-entry list under a single heading. That number was misleading:
 * only ten of the hundred could actually be run. It also forced the actions,
 * which answer "what can you do for me", to compete with a list nine times
 * their length for the reader's attention.
 *
 * The split follows the difference in size and intent: actions render flat
 * because there are ten and the point is to see them all at once; skills
 * collapse by category because ninety of them is a wall, not an overview. One
 * search box filters both, since a reader looking for "factor" does not care
 * which side of the line it falls on.
 */
export function SkillCatalog({ onPick }: Props) {
  const { t, i18n } = useTranslation();
  // Prefer the Chinese blurb when the UI is Chinese. Most skill descriptions are
  // English-only, so this is a per-entry fallback rather than a global switch.
  const preferZh = i18n.language?.toLowerCase().startsWith("zh") ?? false;
  const [skills, setSkills] = useState<SkillInfo[] | null>(null);
  const [actions, setActions] = useState<ActionInfo[]>([]);
  const [failed, setFailed] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  useEffect(() => {
    let cancelled = false;
    // Both are conveniences. A failure in either must not hide the section
    // entirely, so each falls back to an empty list and only a total failure
    // hides it.
    Promise.all([
      api.listSkills().catch(() => [] as SkillInfo[]),
      api.listActions().catch(() => [] as ActionInfo[]),
    ])
      .then(([skillList, actionList]) => {
        if (cancelled) return;
        if (skillList.length === 0 && actionList.length === 0) {
          setFailed(true);
          return;
        }
        setSkills(skillList);
        setActions(actionList);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const needle = query.trim().toLowerCase();

  const visibleActions = useMemo(() => {
    if (!needle) return actions;
    return actions.filter(
      (action) =>
        action.name.toLowerCase().includes(needle) ||
        action.label_zh.toLowerCase().includes(needle) ||
        action.description.toLowerCase().includes(needle),
    );
  }, [actions, needle]);

  const groups = useMemo<Group[]>(() => {
    if (!skills) return [];
    const matched = needle
      ? skills.filter(
          (skill) =>
            skill.name.toLowerCase().includes(needle) ||
            skill.description.toLowerCase().includes(needle) ||
            (skill.description_zh ?? "").toLowerCase().includes(needle),
        )
      : skills;

    const buckets = new Map<string, SkillInfo[]>();
    for (const skill of matched) {
      const key = skill.category || "other";
      const bucket = buckets.get(key) ?? [];
      bucket.push(skill);
      buckets.set(key, bucket);
    }

    const known = CATEGORY_ORDER.filter((key) => buckets.has(key));
    const unknown = [...buckets.keys()].filter((key) => !CATEGORY_ORDER.includes(key));
    return [...known, ...unknown].map((category) => ({
      category,
      items: buckets.get(category)!,
    }));
  }, [skills, needle]);

  if (failed) return null;

  if (!skills) {
    return (
      <section className="mt-8" aria-busy="true">
        <div className="h-4 w-40 animate-pulse rounded bg-muted/60" />
        <div className="mt-3 space-y-1.5">
          {[0, 1, 2].map((row) => (
            <div key={row} className="h-9 animate-pulse rounded-lg bg-muted/40" />
          ))}
        </div>
      </section>
    );
  }

  const actionTitle = (action: ActionInfo) =>
    preferZh && action.label_zh ? `${action.label_zh} · ${action.name}` : action.name;

  return (
    <>
      {/* Actions first: they answer "what can you do", which is the question a
          reader arrives with. Only ten, so they render flat — collapsing them
          would hide the shortest and most useful list on the page. */}
      {visibleActions.length > 0 && (
        <section aria-labelledby="action-catalog-heading" className="mt-8">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h2
              id="action-catalog-heading"
              className="text-xs font-semibold uppercase tracking-[0.16em] text-muted-foreground"
            >
              {t("welcome.actions.title")} · {visibleActions.length}
            </h2>
            <label className="relative flex items-center">
              <Search
                className="pointer-events-none absolute start-2.5 h-3.5 w-3.5 text-muted-foreground/70"
                aria-hidden="true"
              />
              <input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={t("welcome.skills.searchPlaceholder")}
                aria-label={t("welcome.skills.searchAria")}
                className="w-48 rounded-md border border-border/70 bg-background/70 py-1.5 ps-8 pe-2 text-xs outline-none transition-colors placeholder:text-muted-foreground/60 focus-visible:border-primary/50 focus-visible:ring-2 focus-visible:ring-primary/30"
              />
            </label>
          </div>

          <ul className="space-y-1.5">
            {visibleActions.map((action) => (
              <li key={action.name}>
                <button
                  type="button"
                  onClick={() => onPick(t("welcome.skills.pickPrompt", { name: action.name }))}
                  className="w-full rounded-lg border border-border/70 bg-card/60 px-3 py-2 text-start transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                >
                  <div className="text-sm font-medium text-foreground">{actionTitle(action)}</div>
                  <div className="mt-0.5 line-clamp-2 text-xs leading-5 text-muted-foreground">
                    {action.description}
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* Skills second, groupable and collapsed: ninety entries at a median of
          181 characters is 18,000 characters, which is a wall rather than an
          overview. Opening one category at a time keeps this section scannable. */}
      <section aria-labelledby="skill-catalog-heading" className="mt-8">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2
            id="skill-catalog-heading"
            className="text-xs font-semibold uppercase tracking-[0.16em] text-muted-foreground"
          >
            {t("welcome.knowledge.title")} ·{" "}
            {groups.reduce((total, group) => total + group.items.length, 0)}
          </h2>
        </div>

        {groups.length === 0 ? (
          <p className="rounded-lg border border-border/60 bg-card/50 px-3 py-4 text-xs text-muted-foreground">
            {t("welcome.skills.noMatch", { query: query.trim() })}
          </p>
        ) : (
          <div className="space-y-1.5">
            {groups.map(({ category, items }) => {
              const open = Boolean(needle) || expanded === category;
              return (
                <div
                  key={category}
                  className="overflow-hidden rounded-lg border border-border/70 bg-card/60"
                >
                  <button
                    type="button"
                    aria-expanded={open}
                    onClick={() => setExpanded(open && !needle ? null : category)}
                    className="flex w-full items-center justify-between gap-2 px-3 py-2 text-start transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                  >
                    <span className="flex items-center gap-2 text-sm font-medium">
                      {open ? (
                        <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                      )}
                      {t(`welcome.skills.category.${category}`, { defaultValue: category })}
                    </span>
                    <span className="text-xs tabular-nums text-muted-foreground">{items.length}</span>
                  </button>

                  {open && (
                    <ul className="divide-y divide-border/40 border-t border-border/60">
                      {items.map((skill) => (
                        <li key={skill.name}>
                          <button
                            type="button"
                            onClick={() => onPick(t("welcome.skills.pickPrompt", { name: skill.name }))}
                            className="w-full px-3 py-2 text-start transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                          >
                            <div className="text-sm font-medium text-foreground">{skill.name}</div>
                            <div className="mt-0.5 line-clamp-2 text-xs leading-5 text-muted-foreground">
                              {preferZh && skill.description_zh ? skill.description_zh : skill.description}
                            </div>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>
    </>
  );
}
