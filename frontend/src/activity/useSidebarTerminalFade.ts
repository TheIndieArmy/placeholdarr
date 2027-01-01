import { useEffect, useState } from "react";
import {
  SIDEBAR_TASK_DONE_FADE_MS,
  SIDEBAR_TASK_DONE_VISIBLE_MS,
} from "./sidebarTaskPillTiming";

/**
 * After a terminal sidebar state (success/error/done), hold visible then fade out.
 * Calls ``onDismiss`` after the fade completes.
 */
export function useSidebarTerminalFade(
  active: boolean,
  onDismiss: () => void,
): boolean {
  const [fading, setFading] = useState(false);

  useEffect(() => {
    if (!active) {
      setFading(false);
      return;
    }
    setFading(false);
    const fadeTimer = window.setTimeout(() => setFading(true), SIDEBAR_TASK_DONE_VISIBLE_MS);
    const clearTimer = window.setTimeout(() => {
      setFading(false);
      onDismiss();
    }, SIDEBAR_TASK_DONE_VISIBLE_MS + SIDEBAR_TASK_DONE_FADE_MS);
    return () => {
      window.clearTimeout(fadeTimer);
      window.clearTimeout(clearTimer);
    };
  }, [active, onDismiss]);

  return fading;
}