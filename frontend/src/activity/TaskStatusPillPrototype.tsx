import { useEffect, useId, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ConfirmModal } from "../ConfirmModal";
import type { ThemeMode } from "../brandTypes";
import { TaskLiveProgress, type TaskLiveProgressModel } from "./TaskLiveProgress";
import { SIDEBAR_TASK_DONE_FADE_MS } from "./sidebarTaskPillTiming";
import {
  type ScheduledTaskSidebarPillState,
} from "./useScheduledTaskSidebarPill";
import { TASK_KEYS_WITH_STOP_SUPPORT, TASK_STOP_CONFIRM_MESSAGE } from "./taskStopConfirm";

/**
 * Sidebar task progress: collapsed pill (label + stage + counts + bar) expands upward.
 * Only renders while a WORKING run has ``summary.live``.
 */

function MinimizedTaskPill(props: {
  model: TaskLiveProgressModel;
  isStudioGlass: boolean;
  onClick: () => void;
  phase: ScheduledTaskSidebarPillState["phase"];
  /** Icon-only rail for a collapsed sidebar. */
  compact?: boolean;
}) {
  const glass = props.isStudioGlass;
  const track = glass ? "bg-[#2a3340]" : "bg-slate-200";
  const fill = glass ? "bg-sky-400" : "bg-sky-600";
  const fillDone = glass ? "bg-emerald-400" : "bg-emerald-600";
  const fillFailed = glass ? "bg-amber-400" : "bg-amber-600";
  const pct = Math.max(0, Math.min(100, props.model.overallPct));
  const muted = glass ? "text-slate-400" : "text-slate-600";
  const fg = glass ? "text-slate-100" : "text-slate-900";
  const queued = String(props.model.stage || "").toLowerCase() === "queued";
  const done = props.phase === "done" || pct >= 100;
  const failed = props.phase === "failed";
  const barFill = failed ? fillFailed : queued ? track : done ? fillDone : fill;
  const stageText = failed ? props.model.stageLabel || "Failed" : queued ? "Queued" : props.model.stageLabel;
  const countsText = queued
    ? props.model.unitsTotal > 0
      ? `0% · 0/${props.model.unitsTotal}`
      : "Waiting for a worker"
    : `${props.model.overallPct}% · ${props.model.unitsDone}/${props.model.unitsTotal}`;
  const title = queued
    ? `${props.model.label}: queued`
    : failed
      ? `${props.model.label}: ${stageText}`
      : done
        ? `${props.model.label}: done`
        : `${props.model.label}: ${props.model.overallPct}%`;
  const iconName = failed ? "error" : done ? "check_circle" : queued ? "schedule" : "progress_activity";
  const iconClass = failed
    ? glass
      ? "text-amber-400"
      : "text-amber-600"
    : done
      ? glass
        ? "text-emerald-400"
        : "text-emerald-600"
      : queued
        ? glass
          ? "text-slate-400"
          : "text-slate-500"
        : `animate-spin ${glass ? "text-sky-400" : "text-sky-600"}`;

  if (props.compact) {
    const ringColor = failed
      ? glass
        ? "#fbbf24"
        : "#d97706"
      : queued
        ? glass
          ? "#64748b"
          : "#94a3b8"
        : done
          ? glass
            ? "#34d399"
            : "#059669"
          : glass
            ? "#38bdf8"
            : "#0284c7";
    const ringSweep = (failed || done ? 100 : queued ? 0 : pct) * 3.6;
    const ring = `conic-gradient(${ringColor} ${ringSweep}deg, ${glass ? "#2a3340" : "#e2e8f0"} 0deg)`;
    return (
      <button
        type="button"
        onClick={props.onClick}
        aria-expanded={false}
        title={title}
        className={`mx-auto flex h-11 w-11 items-center justify-center rounded-xl border transition-colors ${
          glass
            ? "border-[#424753]/55 bg-[#1e2430]/90 text-slate-200 hover:border-sky-500/40 hover:bg-[#252e3a]"
            : "border-[#c5d0de] bg-white/90 text-slate-700 hover:border-sky-500/50 hover:bg-white"
        }`}
      >
        <span
          className="relative flex h-8 w-8 items-center justify-center rounded-full"
          style={{ background: ring }}
          aria-hidden
        >
          <span
            className={`flex h-6 w-6 items-center justify-center rounded-full ${
              glass ? "bg-[#1e2430]" : "bg-white"
            }`}
          >
            <span className={`material-symbols-outlined ${iconClass}`} style={{ fontSize: 16 }}>
              {iconName}
            </span>
          </span>
        </span>
      </button>
    );
  }

  return (
    <button
      type="button"
      onClick={props.onClick}
      aria-expanded={false}
      title={queued ? "Show queued task" : "Show task progress"}
      className={`w-full rounded-lg border px-3 py-2.5 text-left transition-colors ${
        glass
          ? "border-[#424753]/55 bg-[#1e2430]/90 text-slate-200 hover:border-sky-500/40 hover:bg-[#252e3a]"
          : "border-[#c5d0de] bg-white/90 text-slate-700 hover:border-sky-500/50 hover:bg-white"
      }`}
    >
      <div className="flex items-start gap-2">
        <span className={`material-symbols-outlined mt-0.5 shrink-0 ${iconClass}`} style={{ fontSize: 16 }}>
          {iconName}
        </span>
        <span className="min-w-0 flex-1">
          <span className={`block font-headline text-[12px] uppercase tracking-wider ${fg}`}>
            {props.model.label}
          </span>
          {stageText ? (
            <span className={`mt-0.5 block font-headline text-[11px] uppercase tracking-wider ${muted}`}>
              {stageText}
            </span>
          ) : null}
          <span className={`mt-0.5 block tabular-nums text-[11px] ${muted}`}>{countsText}</span>
          <div className={`mt-2 h-1.5 w-full overflow-hidden rounded-full ${track}`}>
            <div
              className={`h-full rounded-full transition-[width] duration-500 ease-out ${barFill}`}
              style={{ width: queued ? "0%" : `${pct}%` }}
            />
          </div>
        </span>
      </div>
    </button>
  );
}

export function TaskStatusPillPrototype(props: {
  isStudioGlass: boolean;
  themeMode: ThemeMode;
  accentHex: string;
  /** From ``useScheduledTaskSidebarPill`` (working + done fade). */
  pill: ScheduledTaskSidebarPillState;
  onStopRun: (runId: number) => Promise<void> | void;
  /** Collapsed sidebar rail: icon ring only until expanded detail is opened. */
  compact?: boolean;
}) {
  const glass = props.isStudioGlass;
  const navigate = useNavigate();
  const [expanded, setExpanded] = useState(false);
  const [stopConfirmOpen, setStopConfirmOpen] = useState(false);
  const [stopPending, setStopPending] = useState(false);
  const [stopError, setStopError] = useState<string | null>(null);
  const panelId = useId();

  const { run: displayRun, liveModel, phase, fading } = props.pill;

  const canStop = Boolean(
    phase === "working" &&
      displayRun &&
      String(displayRun.trigger || "").trim().toLowerCase() !== "startup" &&
      TASK_KEYS_WITH_STOP_SUPPORT.has(String(displayRun.task_key || "").trim().toLowerCase()),
  );

  useEffect(() => {
    if (!liveModel) {
      setExpanded(false);
      setStopConfirmOpen(false);
      setStopError(null);
    }
  }, [liveModel]);

  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setExpanded(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expanded]);

  if (!props.pill.isVisible || !liveModel || !displayRun) return null;

  const queued = String(liveModel.stage || "").toLowerCase() === "queued";
  const headerLabel =
    phase === "done"
      ? "Complete"
      : phase === "failed"
        ? "Stopped"
        : queued
          ? "Queued"
          : "In progress";
  const panelShell = glass
    ? "border-[#424753]/50 bg-[#141a24] text-slate-100"
    : "border-[#c5d0de] bg-[#eef3f8] text-slate-900";

  const goToTasks = () => {
    setExpanded(false);
    navigate("/activity/tasks");
  };

  const compact = Boolean(props.compact);
  const fadeMs = SIDEBAR_TASK_DONE_FADE_MS;

  return (
    <div
      className={`relative w-full shrink-0 pb-2 transition-opacity ease-out ${compact ? "px-2" : "px-4"} ${
        fading ? "opacity-0" : "opacity-100"
      }`}
      style={{ transitionDuration: `${fadeMs}ms` }}
    >
      {!expanded ? (
        <MinimizedTaskPill
          model={liveModel}
          isStudioGlass={glass}
          compact={compact}
          phase={phase}
          onClick={() => setExpanded(true)}
        />
      ) : (
        <div
          id={panelId}
          className={`flex min-w-0 flex-col overflow-hidden rounded-xl border p-3 transition-all duration-300 ease-out ${
            compact
              ? "absolute bottom-2 left-2 z-40 max-h-[min(68vh,30rem)] w-64 shadow-2xl"
              : "max-h-[min(52vh,26rem)]"
          } ${panelShell}`}
        >
          <div className="mb-2.5 flex shrink-0 items-start justify-between gap-2">
            <p className="text-[10px] font-headline uppercase tracking-widest opacity-50">{headerLabel}</p>
            <button
              type="button"
              onClick={() => setExpanded(false)}
              className={`rounded-md p-1 ${glass ? "text-slate-400 hover:bg-white/10 hover:text-white" : "text-slate-500 hover:bg-black/5 hover:text-slate-800"}`}
              aria-label="Collapse task progress"
            >
              <span className="material-symbols-outlined" style={{ fontSize: 18 }}>
                close
              </span>
            </button>
          </div>
          <div className="task-live-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain">
            <TaskLiveProgress model={liveModel} density="compact" isStudioGlass={glass} showFullDetails />
          </div>
          <div className="mt-3 flex shrink-0 flex-col gap-2">
            {canStop ? (
              <button
                type="button"
                onClick={() => {
                  setStopError(null);
                  setStopConfirmOpen(true);
                }}
                className={`inline-flex w-full items-center justify-center gap-1.5 rounded-lg border px-3 py-2 text-[12px] font-headline uppercase tracking-wider transition-colors ${
                  glass
                    ? "border-rose-500/45 text-rose-300 hover:bg-rose-500/10 hover:text-rose-200"
                    : "border-rose-400/70 text-rose-700 hover:bg-rose-50 hover:text-rose-800"
                }`}
              >
                Stop task
              </button>
            ) : null}
            <button
              type="button"
              onClick={goToTasks}
              className={`inline-flex w-full items-center justify-center gap-1.5 rounded-lg border px-3 py-2 text-[12px] font-headline uppercase tracking-wider transition-colors ${
                glass
                  ? "border-[#424753]/55 text-slate-300 hover:border-sky-500/40 hover:bg-white/5 hover:text-white"
                  : "border-[#c5d0de] text-slate-600 hover:border-sky-500/50 hover:bg-white hover:text-slate-900"
              }`}
            >
              Open in Tasks
              <span className="material-symbols-outlined" style={{ fontSize: 16 }}>
                arrow_forward
              </span>
            </button>
          </div>
        </div>
      )}
      {stopConfirmOpen ? (
        <ConfirmModal
          title="Stop this task?"
          message={TASK_STOP_CONFIRM_MESSAGE}
          error={stopError}
          confirmLabel={stopPending ? "Stopping…" : "Stop task"}
          cancelLabel="Keep running"
          accentHex={props.accentHex}
          themeMode={props.themeMode}
          onCancel={() => {
            if (stopPending) return;
            setStopConfirmOpen(false);
            setStopError(null);
          }}
          onConfirm={() => {
            if (stopPending) return;
            setStopPending(true);
            setStopError(null);
            void Promise.resolve(props.onStopRun(displayRun.id))
              .then(() => {
                setStopConfirmOpen(false);
                setStopError(null);
                setExpanded(false);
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
