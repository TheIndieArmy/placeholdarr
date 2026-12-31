import { Fragment, useEffect, useState } from "react";
import type { Brand, ThemeMode } from "../brandTypes";
import { getBrandSemanticTokens } from "../brandSemanticTheme";
import type { ActiveSearchItem, ActiveSearchesResponse } from "../api/dashboard";
import type { ActivityRow, ScheduledTaskRow, TaskRunRow } from "../types/api";
import { ConfirmModal } from "../ConfirmModal";
import {
  TaskLiveDetailSections,
  TaskLiveProgress,
  type LiveDetailSection,
  type TaskLiveProgressModel,
} from "./TaskLiveProgress";
import {
  detailSectionPhaseKey,
  hydratePhaseMetrics,
  realArtLiveFallbackFromSummary,
  taskLiveFromApi,
} from "./taskLiveProgress";
import { formatNextRunClock, formatTaskDuration, formatTaskTrigger, timeAgo, timeUntil } from "./formatActivityTime";
import { TASK_KEYS_WITH_STOP_SUPPORT, TASK_STOP_CONFIRM_MESSAGE } from "./taskStopConfirm";

/** JSON string[] of visible task_keys, or omitted/`all` for every known task. */
const HISTORY_TASK_FILTER_STORAGE_KEY = "placeholdarr:tasks-history-filter";

const HISTORY_TASK_LABELS: Record<string, string> = {
  full_sync: "Full ARR sync",
  lite_sync: "Lite sync",
  calendar_sync: "Calendar sync",
  calendar_only: "Calendar only",
  collections_sync: "Collections sync",
  overlays_sync: "Overlay sync",
  watchlist_sync: "Watchlist sync",
  placeholder_refresh: "Placeholder refresh",
  art_refresh: "Art refresh",
  real_art_refresh: "Real library overlays",
};

const HISTORY_TASK_FILTER_PREFERRED = [
  "full_sync",
  "lite_sync",
  "calendar_sync",
  "collections_sync",
  "overlays_sync",
  "watchlist_sync",
  "placeholder_refresh",
  "art_refresh",
  "real_art_refresh",
] as const;

/** null = show all known tasks (default). */
function readHistoryVisibleKeys(): string[] | null {
  try {
    const raw = String(localStorage.getItem(HISTORY_TASK_FILTER_STORAGE_KEY) || "").trim();
    if (!raw || raw === "all") return null;
    const parsed = JSON.parse(raw) as unknown;
    if (Array.isArray(parsed)) {
      const keys = parsed.map((v) => String(v || "").trim()).filter(Boolean);
      if (!keys.length || keys.includes("all")) return null;
      return keys;
    }
    // Migrate prior single-select value.
    if (raw && raw !== "all") return [raw];
  } catch {
    /* ignore */
  }
  return null;
}

function writeHistoryVisibleKeys(keys: string[] | null): void {
  try {
    if (keys == null) {
      localStorage.setItem(HISTORY_TASK_FILTER_STORAGE_KEY, "all");
      return;
    }
    localStorage.setItem(HISTORY_TASK_FILTER_STORAGE_KEY, JSON.stringify(keys));
  } catch {
    /* ignore quota / private mode */
  }
}

type StripAccent = { hex: string; text: string; icon: string; hoverHex: string };

function taskRunProgressSections(progress: ActivityRow["progress"] | undefined): Array<any> {
  if (!progress) return [];
  const inner = (progress as any).progress;
  let sections: Array<any> = [];
  if (inner && Array.isArray(inner.sections)) sections = inner.sections;
  else if (Array.isArray((progress as any).sections)) sections = (progress as any).sections;
  // Hide follow-up phases that were never requested (legacy full-sync rows).
  return sections.filter((section) => !isUnrequestedFollowUpSection(section));
}

/** Drop phase cards already represented by expandable live phase metrics. */
function sectionsNotCoveredByLive(sections: Array<any>, live: TaskLiveProgressModel | null): Array<any> {
  if (!live) return sections;
  const kind = String(live.kind || "").toLowerCase();
  const coveredKeys = new Set<string>();
  for (const phase of live.phases || []) {
    const key = String(phase.key || "").trim().toLowerCase();
    if (!key) continue;
    // Only hide the legacy card when the live phase already carries the counts.
    if ((phase.metrics?.length ?? 0) > 0) coveredKeys.add(key);
  }
  // Art determining/updating bars on a full_sync run cover the legacy art_refresh card.
  if (coveredKeys.has("determining") || coveredKeys.has("updating")) {
    coveredKeys.add("art_refresh");
  }
  return sections.filter((section) => {
    const rawKey = String(section?.key || "")
      .trim()
      .toLowerCase()
      .replace(/\s+/g, "_");
    const rawName = String(section?.name || "");
    // Prefer the stored phase key first. detailSectionPhaseKey("determination") maps to
    // art's "determining", which would wrongly keep a full/lite sync determination footer.
    const mappedFromName = detailSectionPhaseKey(rawName);
    const mappedFromKey = rawKey ? detailSectionPhaseKey(rawKey) : null;
    if (rawKey && coveredKeys.has(rawKey)) return false;
    if (mappedFromName && coveredKeys.has(mappedFromName)) return false;
    if (mappedFromKey && coveredKeys.has(mappedFromKey)) return false;
    if (kind === "art_refresh" && (rawKey === "art_refresh" || mappedFromName === "art_refresh")) return false;
    if (kind === "metadata_refresh" && (rawKey === "metadata_refresh" || mappedFromName === "metadata_refresh")) {
      return false;
    }
    return true;
  });
}

function legacySectionToLiveDetail(section: any): LiveDetailSection {
  const statusRaw = String(section?.status || "pending").toLowerCase();
  const status = (["working", "done", "pending", "failed"].includes(statusRaw)
    ? statusRaw
    : "pending") as LiveDetailSection["status"];
  const metrics = Array.isArray(section?.metrics) ? section.metrics : [];
  return {
    name: String(section?.name || section?.key || "Step"),
    status,
    metrics: metrics.map((metric: any) => ({
      label: String(metric?.label || "Metric"),
      value: (metric?.value ?? "--") as string | number,
    })),
  };
}

function isUnrequestedFollowUpSection(section: any): boolean {
  const name = String(section?.name || "").trim().toLowerCase();
  if (name !== "art refresh" && name !== "metadata refresh") return false;
  const status = String(section?.status || "").trim().toLowerCase();
  if (status !== "skipped") return false;
  const metrics = Array.isArray(section?.metrics) ? section.metrics : [];
  return metrics.some((m: any) => {
    const label = String(m?.label || "").trim().toLowerCase();
    const value = String(m?.value ?? "").trim().toLowerCase();
    return label === "reason" && value === "not_requested";
  });
}

function statusClass(status: string | null | undefined, semantic: { success: string; danger: string; accentIce: string; fgMuted: string }) {
  const t = String(status || "").toUpperCase();
  if (t === "DONE") return semantic.success;
  if (t === "FAILED") return semantic.danger;
  if (t === "STOPPED" || t === "SKIPPED") return "#d97706";
  if (t === "WORKING") return semantic.accentIce;
  return semantic.fgMuted;
}

function showRunErrorMessage(run: { status?: string | null; error_message?: string | null }): string | null {
  const msg = String(run.error_message || "").trim();
  if (!msg) return null;
  const status = String(run.status || "").toLowerCase();
  const reason = msg.toLowerCase();
  // Status badge already says STOPPED; do not repeat a plain user-stop reason.
  if (status === "stopped" && (reason === "stopped_by_user" || reason === "abandoned_manually")) {
    return null;
  }
  // Keep interrupted_by_restart (and other stop reasons) visible under STOPPED.
  return msg;
}

function ActiveSearchesSection(props: {
  snapshot: ActiveSearchesResponse;
  semantic: ReturnType<typeof getBrandSemanticTokens>;
  isLight: boolean;
  panelBorder: string;
  panelBg: string;
}) {
  const { snapshot, semantic, isLight, panelBorder, panelBg } = props;
  const items: ActiveSearchItem[] = Array.isArray(snapshot.items) ? snapshot.items : [];
  const monitoring = Boolean(snapshot.active);

  return (
    <div className="rounded-xl border overflow-hidden mb-6" style={{ borderColor: panelBorder, backgroundColor: panelBg }}>
      <div className="px-4 py-3 border-b" style={{ borderColor: isLight ? semantic.border : "rgba(66,71,83,0.3)" }}>
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-[20px] font-bold font-headline" style={{ color: isLight ? semantic.fg : "#fff" }}>
            Active searches
          </h2>
        </div>
        <p className="text-[13px] mt-0.5" style={{ color: semantic.fgMuted }}>
          Titles Placeholdarr is watching after a playback search, not the full Radarr/Sonarr queue.
        </p>
      </div>
      {!monitoring ? (
        <div className="px-4 py-6 text-[14px]" style={{ color: semantic.fgSubtle }}>
          No titles being monitored
        </div>
      ) : items.length === 0 ? (
        <div className="px-4 py-4 text-[14px]" style={{ color: semantic.fgMuted }}>
          {snapshot.details}
        </div>
      ) : (
        <ul className="divide-y" style={{ borderColor: isLight ? semantic.border : "rgba(66,71,83,0.15)" }}>
          {items.map((it, idx) => {
            const title = String(it.title || "—");
            const subtitle = String(it.subtitle || "").trim();
            const line = String(it.line || "—");
            const inst = String(it.instance || "").trim();
            return (
              <li key={`${title}-${subtitle}-${idx}`} className="px-4 py-3 flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="font-medium truncate" style={{ color: semantic.fg }}>
                    {title}
                    {subtitle ? <span style={{ color: semantic.fgMuted }}> · {subtitle}</span> : null}
                  </div>
                  <p className="text-[13px] mt-0.5" style={{ color: semantic.fgMuted }}>
                    {line}
                    {inst ? ` · ${inst}` : ""}
                  </p>
                </div>
                {it.arr_percent != null && Number.isFinite(Number(it.arr_percent)) ? (
                  <div
                    className="shrink-0 text-[12px] font-headline uppercase tracking-wider tabular-nums"
                    style={{ color: semantic.accentIce }}
                  >
                    {Math.round(Number(it.arr_percent))}%
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
      {monitoring && snapshot.started_at ? (
        <div
          className="px-4 py-2 text-[12px] border-t"
          style={{ borderColor: isLight ? semantic.border : "rgba(66,71,83,0.2)", color: semantic.fgSubtle }}
        >
          Monitoring since {timeAgo(snapshot.started_at)}
        </div>
      ) : null}
    </div>
  );
}

export function TasksPanel(props: {
  scheduled: ScheduledTaskRow[];
  history: TaskRunRow[];
  brand: Brand;
  themeMode: ThemeMode;
  accent: StripAccent;
  activeSearches: ActiveSearchesResponse;
  onRequestRun: (kind: "full" | "lite" | "calendar") => void;
  onRunCollections: () => Promise<void> | void;
  onRunOverlays?: () => Promise<void> | void;
  onRunWatchlist?: () => Promise<void> | void;
  onRequestRefresh: () => Promise<void> | void;
  onStopRun: (runId: number) => Promise<void> | void;
}) {
  const semantic = getBrandSemanticTokens(props.brand, props.themeMode, props.accent);
  const isLight = props.themeMode === "light";
  const [historyExpanded, setHistoryExpanded] = useState<Record<string, boolean>>({});
  /** null = all tasks visible; otherwise only listed task_keys. */
  const [historyVisibleKeys, setHistoryVisibleKeys] = useState<string[] | null>(() => readHistoryVisibleKeys());
  const [stopConfirmRunId, setStopConfirmRunId] = useState<number | null>(null);
  const [stopPending, setStopPending] = useState(false);
  const [stopError, setStopError] = useState<string | null>(null);
  const panelBorder = isLight ? semantic.border : "rgba(66,71,83,0.4)";
  const panelBg = isLight ? semantic.surfacePanel : "#171c22";

  const historyFilterByKey = new Map<string, string>();
  for (const task of props.scheduled) {
    const key = String(task.task_key || "").trim();
    if (!key) continue;
    historyFilterByKey.set(key, String(task.label || HISTORY_TASK_LABELS[key] || key));
  }
  for (const run of props.history) {
    const key = String(run.task_key || "").trim();
    if (!key || historyFilterByKey.has(key)) continue;
    // Fixed label per task type. A run's own label can vary (an art-only placeholder_refresh run is
    // labeled "Art refresh"), which made two chips read the same.
    historyFilterByKey.set(key, String(HISTORY_TASK_LABELS[key] || run.task_label || key));
  }
  const historyFilterKeys = [
    ...HISTORY_TASK_FILTER_PREFERRED.filter((k) => historyFilterByKey.has(k)),
    ...[...historyFilterByKey.keys()].filter((k) => !(HISTORY_TASK_FILTER_PREFERRED as readonly string[]).includes(k)).sort(),
  ];
  const historyVisibleSet =
    historyVisibleKeys == null ? null : new Set(historyVisibleKeys.map((k) => k.toLowerCase()));
  const filteredHistory = (() => {
    if (historyVisibleSet == null) return props.history;
    const visible = props.history.filter((run) =>
      historyVisibleSet.has(String(run.task_key || "").trim().toLowerCase()),
    );
    // Keep WORKING rows visible even when the saved history filter predates that task_key
    // (e.g. calendar Art refresh follow-up while Collections is also selected).
    const visibleIds = new Set(visible.map((run) => run.id));
    const workingHidden = props.history.filter(
      (run) =>
        String(run.status || "").toUpperCase() === "WORKING" && !visibleIds.has(run.id),
    );
    return workingHidden.length ? [...workingHidden, ...visible] : visible;
  })();
  const allHistoryFiltersOn =
    historyVisibleSet == null || historyFilterKeys.every((k) => historyVisibleSet.has(k.toLowerCase()));

  const toggleHistoryTask = (taskKey: string) => {
    const key = String(taskKey || "").trim();
    if (!key) return;
    setHistoryVisibleKeys((prev) => {
      const known = historyFilterKeys;
      if (prev == null) {
        // Turning one off from "all": keep every other known task.
        return known.filter((k) => k !== key);
      }
      const set = new Set(prev);
      if (set.has(key)) set.delete(key);
      else set.add(key);
      const next = known.filter((k) => set.has(k));
      // Collapse back to "all" when every known task is on.
      if (next.length === known.length) return null;
      return next;
    });
  };

  const setAllHistoryTasks = (on: boolean) => {
    setHistoryVisibleKeys(on ? null : []);
  };

  useEffect(() => {
    writeHistoryVisibleKeys(historyVisibleKeys);
  }, [historyVisibleKeys]);

  useEffect(() => {
    setHistoryExpanded((prev) => {
      const next = { ...prev };
      for (const run of filteredHistory) {
        const key = `task-run-${run.id}`;
        const live =
          taskLiveFromApi(run.live) ??
          realArtLiveFallbackFromSummary(String(run.task_key || ""), run.real_art);
        const leftover = sectionsNotCoveredByLive(taskRunProgressSections(run.progress), live);
        const hasProgress = leftover.length > 0 || Boolean(live?.phases?.length);
        if (!hasProgress) continue;
        if (String(run.status).toUpperCase() === "WORKING" && next[key] === undefined) {
          next[key] = true;
        }
      }
      return next;
    });
  }, [filteredHistory]);

  return (
    <div>
      <ActiveSearchesSection
        snapshot={props.activeSearches}
        semantic={semantic}
        isLight={isLight}
        panelBorder={panelBorder}
        panelBg={panelBg}
      />

      <div className="rounded-xl border overflow-hidden mb-6" style={{ borderColor: panelBorder, backgroundColor: panelBg }}>
        <div className="px-4 py-3 border-b" style={{ borderColor: isLight ? semantic.border : "rgba(66,71,83,0.3)" }}>
          <h2 className="text-[20px] font-bold font-headline" style={{ color: isLight ? semantic.fg : "#fff" }}>
            Scheduled
          </h2>
          <p className="text-[13px] mt-0.5" style={{ color: semantic.fgMuted }}>
            Recurring maintenance. Use the buttons below to run actions now.
          </p>
        </div>
        <div className="px-4 py-3 border-b flex flex-wrap gap-2" style={{ borderColor: isLight ? semantic.border : "rgba(66,71,83,0.2)" }}>
          <button
            type="button"
            onClick={() => props.onRequestRefresh()}
            className="px-3 py-1.5 rounded-lg border text-[12px] uppercase tracking-wider"
            style={{ borderColor: semantic.border, color: semantic.fg }}
          >
            Refresh placeholder metadata
          </button>
        </div>
        <div className="overflow-x-auto">
          <table className="min-w-[640px] w-full">
            <thead>
              <tr className="border-b" style={{ borderColor: isLight ? semantic.border : "rgba(66,71,83,0.2)" }}>
                {["Name", "Interval", "Last execution", "Last duration", "Next execution", ""].map((h) => (
                  <th
                    key={h}
                    className="px-3 py-2 text-left text-[12px] font-headline uppercase tracking-widest font-normal"
                    style={{ color: semantic.fgSubtle }}
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {props.scheduled.map((task) => (
                <tr key={task.task_key} className="border-b last:border-0" style={{ borderColor: isLight ? semantic.border : "rgba(66,71,83,0.15)" }}>
                  <td className="px-3 py-3 text-[15px] font-medium" style={{ color: semantic.fg }}>
                    {task.label}
                    {task.task_key === "lite_sync" ? (
                      <p className="text-[12px] font-normal mt-0.5 max-w-md" style={{ color: semantic.fgSubtle }}>
                        ARR catalog diff and scoped placeholder updates for changed titles.
                      </p>
                    ) : null}
                    {task.task_key === "calendar_sync" ? (
                      <p className="text-[12px] font-normal mt-0.5 max-w-md" style={{ color: semantic.fgSubtle }}>
                        Release date refresh, Coming Soon / countdown status, and stale Coming Soon / New Ep. poster
                        rebakes.
                      </p>
                    ) : null}
                    {task.task_key === "watchlist_sync" ? (
                      <p className="text-[12px] font-normal mt-0.5 max-w-md" style={{ color: semantic.fgSubtle }}>
                        RSS is checked about every 10 seconds and only people who changed are fetched. If friends
                        RSS is missing, a ~5-minute API poll still updates everyone else. Full reconcile catches
                        removals and Home-only profiles. Optionally auto-add new titles to Arr.
                      </p>
                    ) : null}
                    {task.task_key === "overlays_sync" ? (
                      <p className="text-[12px] font-normal mt-0.5 max-w-md" style={{ color: semantic.fgSubtle }}>
                        Runs enabled overlays that have libraries attached. Plan lists how many run vs excluded
                        (disabled or no libraries). Placeholder and real phases list each overlay; expand one for
                        library counts and scan or queue details. Use Run now on the Overlays page for a single overlay.
                      </p>
                    ) : null}
                  </td>
                  <td className="px-3 py-3 text-[14px]" style={{ color: semantic.fgMuted }}>
                    {task.interval_label}
                  </td>
                  <td className="px-3 py-3 text-[14px] whitespace-nowrap" style={{ color: semantic.fgMuted }}>
                    {task.last_run ? timeAgo(task.last_run) : "--"}
                    {task.last_status ? (
                      <span className="ml-2 text-[11px] uppercase" style={{ color: statusClass(task.last_status, semantic) }}>
                        {task.last_status}
                      </span>
                    ) : null}
                  </td>
                  <td className="px-3 py-3 text-[14px] font-mono" style={{ color: semantic.fgMuted }}>
                    {formatTaskDuration(task.last_duration_seconds)}
                  </td>
                  <td className="px-3 py-3 text-[14px] whitespace-nowrap" style={{ color: semantic.fgMuted }}>
                    {task.running ? (
                      <span style={{ color: semantic.accentIce }}>Running now</span>
                    ) : task.next_run ? (
                      <span className="block">
                        <span>{timeUntil(task.next_run)}</span>
                        <span className="block text-[12px] mt-0.5" style={{ color: semantic.fgSubtle }}>
                          {formatNextRunClock(task.next_run, {
                            timeZone: task.timezone,
                            clockFormat: task.clock_format,
                          })}
                        </span>
                      </span>
                    ) : task.enabled ? (
                      "--"
                    ) : (
                      "Disabled"
                    )}
                  </td>
                  <td className="px-3 py-3 text-right">
                    <button
                      type="button"
                      disabled={!task.enabled || task.running}
                      onClick={() => {
                        if (task.task_key === "collections_sync") {
                          void props.onRunCollections();
                          return;
                        }
                        if (task.task_key === "overlays_sync") {
                          void props.onRunOverlays?.();
                          return;
                        }
                        if (task.task_key === "watchlist_sync") {
                          void props.onRunWatchlist?.();
                          return;
                        }
                        if (task.task_key === "full_sync") {
                          props.onRequestRun("full");
                          return;
                        }
                        if (task.task_key === "calendar_sync") {
                          props.onRequestRun("calendar");
                          return;
                        }
                        props.onRequestRun("lite");
                      }}
                      className="inline-flex items-center justify-center w-9 h-9 rounded-lg border disabled:opacity-40"
                      style={{ borderColor: semantic.border, color: semantic.fgMuted }}
                      title="Run now"
                    >
                      <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                        refresh
                      </span>
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="rounded-xl border mb-6 overflow-hidden" style={{ borderColor: panelBorder, backgroundColor: panelBg }}>
        <div className="px-4 py-3 border-b space-y-3" style={{ borderColor: isLight ? semantic.border : "rgba(66,71,83,0.3)" }}>
          <div className="min-w-0">
            <h2 className="text-[20px] font-bold font-headline" style={{ color: isLight ? semantic.fg : "#fff" }}>
              Maintenance runs
            </h2>
            <p className="text-[13px] mt-0.5" style={{ color: semantic.fgMuted }}>
              Scheduled, manual, and startup. Expand a row for phase detail.
            </p>
          </div>
          {historyFilterKeys.length ? (
            <div className="flex flex-wrap gap-2" role="group" aria-label="Show maintenance run types">
              <button
                type="button"
                onClick={() => setAllHistoryTasks(!allHistoryFiltersOn)}
                className="px-2.5 py-1 rounded-lg border text-[12px] font-headline uppercase tracking-wider"
                style={
                  allHistoryFiltersOn
                    ? {
                        borderColor: props.accent.hex,
                        backgroundColor: `${props.accent.hex}22`,
                        color: isLight ? semantic.fg : "#fff",
                      }
                    : {
                        borderColor: semantic.border,
                        color: semantic.fgMuted,
                      }
                }
                aria-pressed={allHistoryFiltersOn}
              >
                All
              </button>
              {historyFilterKeys.map((key) => {
                const on =
                  historyVisibleSet == null || historyVisibleSet.has(key.toLowerCase());
                const label = historyFilterByKey.get(key) || HISTORY_TASK_LABELS[key] || key;
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => toggleHistoryTask(key)}
                    className="px-2.5 py-1 rounded-lg border text-[12px]"
                    style={
                      on
                        ? {
                            borderColor: props.accent.hex,
                            backgroundColor: `${props.accent.hex}22`,
                            color: isLight ? semantic.fg : "#fff",
                          }
                        : {
                            borderColor: semantic.border,
                            color: semantic.fgMuted,
                          }
                    }
                    aria-pressed={on}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
          ) : null}
        </div>
        {!props.history.length ? (
          <div className="p-10 text-center" style={{ color: semantic.fgSubtle }}>
            No task history yet.
          </div>
        ) : !filteredHistory.length ? (
          <div className="p-10 text-center" style={{ color: semantic.fgSubtle }}>
            No runs for the selected tasks in the loaded history.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-[640px] w-full">
              <thead>
                <tr className="border-b" style={{ borderColor: isLight ? semantic.border : "rgba(66,71,83,0.2)" }}>
                  {["Name", "Trigger", "Started", "Ended", "Duration", "Status", ""].map((h) => (
                    <th
                      key={h || "actions"}
                      className="px-3 py-2 text-left text-[12px] font-headline uppercase tracking-widest font-normal"
                      style={{ color: semantic.fgSubtle }}
                    >
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {filteredHistory.map((run) => {
                  const rowKey = `task-run-${run.id}`;
                  const sections = taskRunProgressSections(run.progress);
                  const rawLive =
                    taskLiveFromApi(run.live) ??
                    realArtLiveFallbackFromSummary(String(run.task_key || ""), run.real_art);
                  const liveModel =
                    rawLive && rawLive.phases?.length
                      ? {
                          ...rawLive,
                          phases: hydratePhaseMetrics(rawLive.phases, sections),
                        }
                      : rawLive;
                  const leftoverSections = sectionsNotCoveredByLive(sections, liveModel);
                  const leftoverDetails = leftoverSections.map(legacySectionToLiveDetail);
                  const hasProgress =
                    leftoverDetails.length > 0 || Boolean(liveModel?.phases?.length);
                  const isExpanded = !!historyExpanded[rowKey];
                  const isWorking = String(run.status || "").toUpperCase() === "WORKING";
                  const canStop =
                    isWorking &&
                    String(run.trigger || "").trim().toLowerCase() !== "startup" &&
                    TASK_KEYS_WITH_STOP_SUPPORT.has(String(run.task_key || "").trim().toLowerCase());
                  const errorLine = showRunErrorMessage(run);
                  const mainRowBg = isLight ? semantic.surfacePanel : "#1e2430";
                  const expandRowBg = isLight ? semantic.surfaceMuted : "#12161c";
                  return (
                    <Fragment key={run.id}>
                      <tr
                        className="border-b"
                        style={{
                          borderColor: isLight ? semantic.border : "rgba(66,71,83,0.15)",
                          backgroundColor: mainRowBg,
                        }}
                      >
                        <td className="px-3 py-2 text-[14px]" style={{ color: semantic.fg }}>
                          <div className="flex items-start gap-2">
                            {hasProgress ? (
                              <button
                                type="button"
                                onClick={() => setHistoryExpanded((prev) => ({ ...prev, [rowKey]: !prev[rowKey] }))}
                                aria-label={isExpanded ? "Collapse details" : "Expand details"}
                              >
                                <span className="material-symbols-outlined" style={{ fontSize: 16, color: semantic.fgMuted }}>
                                  {isExpanded ? "expand_less" : "expand_more"}
                                </span>
                              </button>
                            ) : (
                              <span className="w-4" />
                            )}
                            <span>{run.task_label}</span>
                          </div>
                        </td>
                        <td className="px-3 py-2 text-[14px]" style={{ color: semantic.fgMuted }}>
                          {formatTaskTrigger(run.trigger)}
                        </td>
                        <td className="px-3 py-2 text-[14px] whitespace-nowrap" style={{ color: semantic.fgMuted }}>
                          {timeAgo(run.started_at)}
                        </td>
                        <td className="px-3 py-2 text-[14px] whitespace-nowrap" style={{ color: semantic.fgMuted }}>
                          {run.ended_at ? timeAgo(run.ended_at) : "--"}
                        </td>
                        <td className="px-3 py-2 text-[14px] font-mono" style={{ color: semantic.fgMuted }}>
                          {formatTaskDuration(run.duration_seconds)}
                        </td>
                        <td className="px-3 py-2">
                          <span className="text-[12px] font-headline uppercase tracking-wider" style={{ color: statusClass(run.status, semantic) }}>
                            {run.status}
                          </span>
                          {errorLine ? (
                            <p className="text-[11px] mt-0.5" style={{ color: semantic.danger }}>
                              {errorLine}
                            </p>
                          ) : null}
                        </td>
                        <td className="px-3 py-2 text-right">
                          {canStop ? (
                            <button
                              type="button"
                              onClick={() => {
                                setStopError(null);
                                setStopConfirmRunId(run.id);
                              }}
                              className="px-2.5 py-1 rounded-lg border text-[11px] font-headline uppercase tracking-wider"
                              style={{ borderColor: semantic.danger, color: semantic.danger }}
                            >
                              Stop
                            </button>
                          ) : null}
                        </td>
                      </tr>
                      {hasProgress && isExpanded ? (
                        <tr>
                          <td colSpan={7} className="px-4 py-3" style={{ backgroundColor: expandRowBg }}>
                            <div className="space-y-3">
                              {liveModel ? (
                                <TaskLiveProgress
                                  model={liveModel}
                                  density="comfortable"
                                  isStudioGlass={!isLight}
                                  showFullDetails
                                />
                              ) : null}
                              {leftoverDetails.length ? (
                                <TaskLiveDetailSections
                                  sections={leftoverDetails}
                                  density="comfortable"
                                  isStudioGlass={!isLight}
                                />
                              ) : null}
                            </div>
                          </td>
                        </tr>
                      ) : null}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {stopConfirmRunId != null ? (
        <ConfirmModal
          title="Stop this task?"
          message={TASK_STOP_CONFIRM_MESSAGE}
          error={stopError}
          confirmLabel={stopPending ? "Stopping…" : "Stop task"}
          cancelLabel="Keep running"
          accentHex={props.accent.hex}
          themeMode={props.themeMode}
          onCancel={() => {
            if (stopPending) return;
            setStopConfirmRunId(null);
            setStopError(null);
          }}
          onConfirm={() => {
            if (stopPending || stopConfirmRunId == null) return;
            setStopPending(true);
            setStopError(null);
            void Promise.resolve(props.onStopRun(stopConfirmRunId))
              .then(() => {
                setStopConfirmRunId(null);
                setStopError(null);
              })
              .catch((e) => {
                setStopError(e instanceof Error ? e.message : "Failed to stop task");
              })
              .finally(() => {
                setStopPending(false);
              });
          }}
        />
      ) : null}
    </div>
  );
}
