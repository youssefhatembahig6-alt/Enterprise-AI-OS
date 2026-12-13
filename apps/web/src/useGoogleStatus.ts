/** The Google connection status shared by the New Chat cards, the Sources picker and the
 * email dialog (ADR 0604), polled faster while something is changing. */
import { useCallback, useEffect, useRef, useState } from "react";
import { google, pollDelay, type GoogleStatus } from "./google";

/** Shared status for the cards and the Sources picker, polled while something changes. */
export function useGoogleStatus(token: string): {
  status: GoogleStatus | null;
  refresh: () => Promise<void>;
} {
  const [status, setStatus] = useState<GoogleStatus | null>(null);
  const timer = useRef<number | null>(null);
  const live = useRef(true);
  const refresh = useCallback(async () => {
    try {
      const next = await google.status(token);
      if (live.current) setStatus(next);
    } catch {
      // Status is informational: keep the last known state (an offline API shows elsewhere).
    }
  }, [token]);
  useEffect(() => {
    live.current = true;
    setStatus(null); // a new sign-in never shows the previous user's state
    void refresh();
    return () => {
      live.current = false;
      if (timer.current !== null) window.clearTimeout(timer.current);
    };
  }, [refresh]);
  useEffect(() => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void refresh(), pollDelay(status));
  }, [status, refresh]);
  return { status, refresh };
}

