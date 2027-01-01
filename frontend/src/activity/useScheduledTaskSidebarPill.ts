import { useEffect, useMemo, useRef, useState } from "react";
import type { TaskLiveProgressModel } from "./TaskLiveProgress";
import { realArtLiveFallbackFromSummary, taskLiveFromApi } from "./taskLiveProgress";
import {
  SIDEBAR_TASK_DONE_FADE_MS,
  SIDEBAR_TASK_DONE_VISIBLE_MS,
} from "./sidebarTaskPillTiming";
import type { TaskRunRow } from "../types/api";

export function findWorkingTaskRunForSidebarPill(
  taskRuns: TaskRunRow[] | undefined,
): TaskRunRow | undefined {
  return (taskRuns || []).find((run) => {
    if (String(run.status || "").toUpperCase() !== "WORKING") return false;
    if (run.live) return true;
    return (
      String(run.task_key || "").trim().toLowerCase() === "real_art_refresh" &&
      Boolean(run.real_art)
    );
  });
}

export function liveModelForTaskRun(run: TaskRunRow): TaskLiveProgressModel | null {
  return (
    taskLiveFromApi(run.live) ??
    realArtLiveFallbackFromSummary(String(run.task_key || ""), run.real_art)
  );
}

function terminalOutcome(status: string): "done" | "failed" | null {
  const st = String(status || "").toUpperCase();
  if (st === "DONE" || st === "SKIPPED") return "done";
  if (st === "FAILED" || st === "STOPPED") return "failed";
  return null;
}

function completionLiveModel(
  run: TaskRunRow,
  snapshot: TaskLiveProgressModel | null,
  outcome: "done" | "failed",
): TaskLiveProgressModel | null {
  const model = liveModelForTaskRun(run) ?? snapshot;
  if (!model) return null;
  if (outcome === "done") {
    const total = model.unitsTotal > 0 ? model.unitsTotal : Math.max(model.unitsDone, 1);
    return {
      ...model,
      overallPct: 100,
      unitsDone: total,
      unitsTotal: total,
      stage: "done",
      stageLabel: "Done",
    };
  }
  return {
    ...model,
    stage: "failed",
    stageLabel: stLabelForTerminal(run),
  };
}

function stLabelForTerminal(run: TaskRunRow): string {
  const st = String(run.status || "").toUpperCase();
  if (st === "STOPPED") return "Stopped";
  if (st === "FAILED") return "Failed";
  return "Done";
}

type CompletionPin = {
  run: TaskRunRow;
  liveModel: TaskLiveProgressModel;
  phase: "done" | "failed";
  fading: boolean;
};

export type ScheduledTaskSidebarPillState = {
  isVisible: boolean;
  run: TaskRunRow | null;
  liveModel: TaskLiveProgressModel | null;
  phase: "working" | "done" | "failed" | null;
  fading: boolean;
};

const IDLE_PILL: ScheduledTaskSidebarPillState = {
  isVisible: false,
  run: null,
  liveModel: null,
  phase: null,
  fading: false,
};

export function useScheduledTaskSidebarPill(
  taskRuns: TaskRunRow[] | undefined,
): ScheduledTaskSidebarPillState {
  const workingRun = useMemo(() => findWorkingTaskRunForSidebarPill(taskRuns), [taskRuns]);
  const workingLive = useMemo(
    () => (workingRun ? liveModelForTaskRun(workingRun) : null),
    [workingRun],
  );

  const [completion, setCompletion] = useState<CompletionPin | null>(null);
  const lastWorkingIdRef = useRef<number | null>(null);
  const lastLiveSnapshotRef = useRef<TaskLiveProgressModel | null>(null);
  const completionRunIdRef = useRef<number | null>(null);

  useEffect(() => {
    if (workingRun) {
      lastWorkingIdRef.current = workingRun.id;
      if (workingLive) {
        lastLiveSnapshotRef.current = workingLive;
      }
      setCompletion(null);
      completionRunIdRef.current = null;
      return;
    }

    const pendingId = lastWorkingIdRef.current;
    if (pendingId == null) return;
    if (completionRunIdRef.current === pendingId) return;

    const terminal = (taskRuns || []).find((row) => row.id === pendingId);
    if (!terminal) return;

    const outcome = terminalOutcome(String(terminal.status || ""));
    if (!outcome) return;

    const liveModel = completionLiveModel(terminal, lastLiveSnapshotRef.current, outcome);
    if (!liveModel) {
      lastWorkingIdRef.current = null;
      return;
    }

    lastWorkingIdRef.current = null;
    completionRunIdRef.current = pendingId;
    setCompletion({ run: terminal, liveModel, phase: outcome, fading: false });

    const fadeTimer = window.setTimeout(() => {
      setCompletion((prev) => (prev && prev.run.id === pendingId ? { ...prev, fading: true } : prev));
    }, SIDEBAR_TASK_DONE_VISIBLE_MS);
    const clearTimer = window.setTimeout(() => {
      setCompletion((prev) => (prev && prev.run.id === pendingId ? null : prev));
      completionRunIdRef.current = null;
    }, SIDEBAR_TASK_DONE_VISIBLE_MS + SIDEBAR_TASK_DONE_FADE_MS);

    return () => {
      window.clearTimeout(fadeTimer);
      window.clearTimeout(clearTimer);
    };
  }, [workingRun, workingLive, taskRuns]);

  if (workingRun && workingLive) {
    return {
      isVisible: true,
      run: workingRun,
      liveModel: workingLive,
      phase: "working",
      fading: false,
    };
  }

  if (completion) {
    return {
      isVisible: true,
      run: completion.run,
      liveModel: completion.liveModel,
      phase: completion.phase,
      fading: completion.fading,
    };
  }

  return IDLE_PILL;
}