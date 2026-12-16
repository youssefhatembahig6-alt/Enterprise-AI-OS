/** Google status shared by the New Chat cards, Sources picker and email dialog. */
import { useCallback, useEffect, useRef, useState } from "react";
import { google, pollDelay, type GoogleStatus } from "./google";

export function useGoogleStatus(token: string) {
  const [status, setStatus] = useState<GoogleStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const active = useRef<(() => Promise<void>) | null>(null);
  const refresh = useCallback(async () => { await active.current?.(); }, []);

  useEffect(() => {
    let request: AbortController | null = null;
    let timer: number | undefined;
    // A manual refresh supersedes any in-flight poll, including its scheduled retry.
    async function poll() {
      window.clearTimeout(timer);
      request?.abort();
      const controller = new AbortController();
      request = controller;
      let delay = pollDelay(null);
      const timeout = window.setTimeout(() => controller.abort(), 15000);
      try {
        const next = await google.status(token, controller.signal);
        if (request !== controller) return;
        setStatus(next);
        setFailed(false);
        delay = pollDelay(next);
      } catch {
        if (request === controller) setFailed(true);
      } finally {
        window.clearTimeout(timeout);
        if (request === controller) timer = window.setTimeout(() => void poll(), delay);
      }
    }

    setStatus(null);
    setFailed(false);
    active.current = poll;
    void poll();
    return () => {
      active.current = null;
      window.clearTimeout(timer);
      request?.abort();
      request = null;
    };
  }, [token]);
  return { status, refresh, failed };
}
