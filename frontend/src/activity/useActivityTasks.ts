import { useCallback, useEffect, useRef, useState } from "react";
import { getStats } from "../api/dashboard";
import { getTasksHistory, getTasksScheduled, getTasksStatus } from "../api/tasks";
import {
  TAB_HIDDEN_POLL_MS,
  TAB_IDLE_POLL_MS,
  TASKS_ACTIVE_POLL_MS,
  TASKS_IDLE_STATUS_POLL_MS,
} from "../dashboard/pollIntervals";
import type { ScheduledTaskRow, StatsResponse, TaskRunRow, TaskRunStatusResponse } from "../types/api";

/** Start/finish/idle only. Live seq is polled separately and must not full-refetch. */
function taskLifecycleFingerprint(status: TaskRunStatusResponse): string {
  if (!status.working || !status.run) {
    return "idle";
  }
  const run = status.run;
  return `${run.id}:${run.status}:${run.ended_at ?? ""}`;
}

function statusWorkingRuns(status: TaskRunStatusResponse): TaskRunRow[] {
  if (!status.working) {
    return [];
  }
  if (Array.isArray(status.working_runs) && status.working_runs.length > 0) {
    return status.working_runs;
  }
  return status.run ? [status.run] : [];
}

function taskLiveFingerprint(status: TaskRunStatusResponse): string {
  const runs = statusWorkingRuns(status);
  if (!runs.length) {
    return "idle";
  }
  const livePart = runs
    .map((run) => {
      const liveSeq = run.live && typeof run.live.seq === "number" ? run.live.seq : 0;
      return `${run.id}:live${liveSeq}`;
    })
    .join("|");
  return `${taskLifecycleFingerprint(status)}:${livePart}`;
}

function mergeWorkingRun(history: TaskRunRow[], run: TaskRunRow): TaskRunRow[] {
  const idx = history.findIndex((row) => row.id === run.id);
  if (idx < 0) {
    return [run, ...history];
  }
  if (history[idx] === run) {
    return history;
  }
  const next = history.slice();
  next[idx] = run;
  return next;
}

function mergeWorkingRuns(history: TaskRunRow[], runs: TaskRunRow[]): TaskRunRow[] {
  let next = history;
  for (const run of runs) {
    next = mergeWorkingRun(next, run);
  }
  return next;
}

export function useActivityTasks(opts: {
  enabled: boolean;
  /** When false, background refreshes skip the dashboard chrome spinner (sidebar live progress). */
  chromeOnRefresh?: boolean;
  onSuccess?: () => void;
  onError?: (message: string) => void;
  onRefreshing?: (refreshing: boolean) => void;
}) {
  const [stats, setStats] = useState<StatsResponse | null>(null);
  const [scheduledTasks, setScheduledTasks] = useState<ScheduledTaskRow[]>([]);
  const [taskHistory, setTaskHistory] = useState<TaskRunRow[]>([]);
  const [tasksLoading, setTasksLoading] = useState(false);

  const lifecycleFingerprintRef = useRef("idle");
  const liveFingerprintRef = useRef("idle");
  const workingRef = useRef(false);
  const lastIdleHistoryAtRef = useRef(0);
  const chromeOnRefreshRef = useRef(Boolean(opts.chromeOnRefresh));
  const onSuccessRef = useRef(opts.onSuccess);
  const onErrorRef = useRef(opts.onError);
  const onRefreshingRef = useRef(opts.onRefreshing);
  /** Wake the poll loop onto the 1s active cadence (SSE / Run click / status probe). */
  const pokeActivePollRef = useRef<() => void>(() => {});

  useEffect(() => {
    chromeOnRefreshRef.current = Boolean(opts.chromeOnRefresh);
    onSuccessRef.current = opts.onSuccess;
    onErrorRef.current = opts.onError;
    onRefreshingRef.current = opts.onRefreshing;
  }, [opts.chromeOnRefresh, opts.onError, opts.onRefreshing, opts.onSuccess]);

  const refreshTasks = useCallback(async (options?: { showLoading?: boolean; showChrome?: boolean }) => {
    const showLoading = options?.showLoading ?? false;
    const showChrome = options?.showChrome ?? false;
    if (showLoading) {
      setTasksLoading(true);
    }
    if (showChrome) {
      onRefreshingRef.current?.(true);
    }

    try {
      const [payload, sched, hist] = await Promise.all([getStats(), getTasksScheduled(), getTasksHistory(30)]);
      setStats(payload);
      setScheduledTasks(sched.tasks || []);
      setTaskHistory(hist || []);
      onSuccessRef.current?.();
      if ((hist || []).some((row) => String(row.status || "").toUpperCase() === "WORKING")) {
        workingRef.current = true;
        pokeActivePollRef.current();
      }
    } catch (err) {
      onErrorRef.current?.(err instanceof Error ? err.message : "Tasks refresh failed");
      throw err;
    } finally {
      if (showLoading) {
        setTasksLoading(false);
      }
      if (showChrome) {
        onRefreshingRef.current?.(false);
      }
    }
  }, []);

  /**
   * Patch the working run from /api/tasks/status.
   * Used by the active poll and SSE lifecycle handlers.
   */
  const refreshWorkingLive = useCallback(async () => {
    try {
      const status = await getTasksStatus();
      workingRef.current = status.working;
      const lifecycle = taskLifecycleFingerprint(status);
      const live = taskLiveFingerprint(status);
      const lifecycleChanged = lifecycle !== lifecycleFingerprintRef.current;
      const liveChanged = live !== liveFingerprintRef.current;
      lifecycleFingerprintRef.current = lifecycle;
      liveFingerprintRef.current = live;

      const workingRuns = statusWorkingRuns(status);
      if (!status.working || !workingRuns.length) {
        if (lifecycleChanged) {
          await refreshTasks({ showChrome: chromeOnRefreshRef.current });
        }
        return;
      }

      // Critical: SSE / Run only hit this once per lifecycle. Without waking the
      // poll loop, idle stays on the 60s timer and mid-phase live never patches
      // until a full page reload (which schedules 1s because status is already working).
      pokeActivePollRef.current();

      if (lifecycleChanged) {
        await refreshTasks({ showChrome: chromeOnRefreshRef.current });
        // History can lag the status payload; re-apply live after the full reload.
        setTaskHistory((prev) => mergeWorkingRuns(prev, workingRuns));
        return;
      }

      if (liveChanged) {
        setTaskHistory((prev) => mergeWorkingRuns(prev, workingRuns));
      }
    } catch (err) {
      onErrorRef.current?.(err instanceof Error ? err.message : "Tasks live refresh failed");
    }
  }, [refreshTasks]);

  useEffect(() => {
    const onPoke = () => {
      pokeActivePollRef.current();
      void (async () => {
        await refreshWorkingLive();
        await refreshTasks();
      })();
    };
    window.addEventListener("placeholdarr:tasks-poke", onPoke);
    return () => window.removeEventListener("placeholdarr:tasks-poke", onPoke);
  }, [refreshWorkingLive, refreshTasks]);

  useEffect(() => {
    if (!opts.enabled) return;

    let stopped = false;
    let timeoutId = 0;

    const schedule = (delayMs: number) => {
      window.clearTimeout(timeoutId);
      timeoutId = window.setTimeout(() => {
        void tick();
      }, delayMs);
    };

    pokeActivePollRef.current = () => {
      if (stopped) return;
      window.clearTimeout(timeoutId);
      schedule(0);
    };

    const tick = async () => {
      if (stopped) return;
      const hidden = typeof document !== "undefined" && document.visibilityState !== "visible";
      if (hidden) {
        schedule(TAB_HIDDEN_POLL_MS);
        return;
      }

      let nextDelay = TASKS_IDLE_STATUS_POLL_MS;
      try {
        const status = await getTasksStatus();
        if (stopped) return;

        const lifecycle = taskLifecycleFingerprint(status);
        const live = taskLiveFingerprint(status);
        const lifecycleChanged = lifecycle !== lifecycleFingerprintRef.current;
        const liveChanged = live !== liveFingerprintRef.current;
        lifecycleFingerprintRef.current = lifecycle;
        liveFingerprintRef.current = live;
        workingRef.current = status.working;

        if (status.working) {
          const workingRuns = statusWorkingRuns(status);
          if (lifecycleChanged) {
            await refreshTasks({ showChrome: chromeOnRefreshRef.current });
            if (workingRuns.length) {
              setTaskHistory((prev) => mergeWorkingRuns(prev, workingRuns));
            }
          } else if (liveChanged && workingRuns.length) {
            setTaskHistory((prev) => mergeWorkingRuns(prev, workingRuns));
          }
          nextDelay = TASKS_ACTIVE_POLL_MS;
        } else {
          // Cheap status every 5s while idle; full history on lifecycle edges or every 60s.
          const dueHistory =
            lifecycleChanged ||
            Date.now() - lastIdleHistoryAtRef.current >= TAB_IDLE_POLL_MS;
          if (dueHistory) {
            await refreshTasks({
              showChrome: chromeOnRefreshRef.current,
            });
            lastIdleHistoryAtRef.current = Date.now();
          }
          nextDelay = TASKS_IDLE_STATUS_POLL_MS;
        }
      } catch (err) {
        if (!stopped) {
          onErrorRef.current?.(err instanceof Error ? err.message : "Tasks refresh failed");
        }
        nextDelay = TAB_IDLE_POLL_MS;
      } finally {
        if (!stopped) {
          schedule(nextDelay);
        }
      }
    };

    void refreshTasks({
      showLoading: chromeOnRefreshRef.current,
      showChrome: chromeOnRefreshRef.current,
    }).then(async () => {
      if (stopped) return;
      try {
        const status = await getTasksStatus();
        if (stopped) return;
        workingRef.current = status.working;
        lifecycleFingerprintRef.current = taskLifecycleFingerprint(status);
        liveFingerprintRef.current = taskLiveFingerprint(status);
        const bootRuns = statusWorkingRuns(status);
        if (status.working && bootRuns.length) {
          setTaskHistory((prev) => mergeWorkingRuns(prev, bootRuns));
        }
        schedule(status.working ? TASKS_ACTIVE_POLL_MS : TASKS_IDLE_STATUS_POLL_MS);
      } catch {
        schedule(TAB_IDLE_POLL_MS);
      }
    });

    const onVisibility = () => {
      window.clearTimeout(timeoutId);
      if (stopped) return;
      if (typeof document !== "undefined" && document.visibilityState === "visible") {
        void tick();
      } else {
        schedule(TAB_HIDDEN_POLL_MS);
      }
    };

    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      stopped = true;
      pokeActivePollRef.current = () => {};
      document.removeEventListener("visibilitychange", onVisibility);
      window.clearTimeout(timeoutId);
    };
  }, [opts.enabled, refreshTasks]);

  return {
    stats,
    scheduledTasks,
    taskHistory,
    tasksLoading,
    refreshTasks,
    refreshWorkingLive,
  };
}
