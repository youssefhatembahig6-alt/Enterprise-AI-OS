/** Status of the live business sources, shared by the connector popover and the Consultant
 * menu. A reply that a newer request or another account has overtaken is dropped. */
import { useCallback, useEffect, useRef, useState } from "react";
import { integrations, type IntegrationsStatus } from "./integrations";

export function useIntegrationsStatus(token: string) {
  const [status, setStatus] = useState<IntegrationsStatus | null>(null);
  const [state, setState] = useState<"idle" | "loading" | "ready" | "failed">("idle");
  const seq = useRef(0);
  const refresh = useCallback(() => {
    const mine = ++seq.current;
    setState("loading");
    integrations.status(token).then(
      (next) => {
        if (mine !== seq.current) return;
        setStatus(next);
        setState("ready");
      },
      () => {
        if (mine !== seq.current) return;
        setStatus(null); // unknown is never shown as connected
        setState("failed");
      },
    );
  }, [token]);
  useEffect(() => {
    const counter = seq;
    setStatus(null);
    setState("idle");
    return () => {
      counter.current++;
    };
  }, [token]);
  return { status, state, refresh };
}
