/**
 * The current bearer token of a session, in memory only (ADR 0101).
 *
 * Renewal gives a new token for the same session. Components keep the token they got at
 * sign-in as the session's name; every request sends the newest one. So a renewal reloads
 * nothing, and a chat answer that is still streaming keeps working.
 */

const latest = new Map<string, string>();

export function bearer(token: string): string {
  return `Bearer ${latest.get(token) ?? token}`;
}

export function setRenewed(token: string, next: string): void {
  latest.set(token, next);
}

export function forgetToken(token: string): void {
  latest.delete(token);
}

const RETRY_MS = 30_000;
const LONGEST_MS = 5 * 60_000;

/** Renew at half of the remaining time, and at least every 5 minutes: a computer clock that
 * differs from the server's must not push the renewal past the expiry. */
export function renewDelay(expiresAt: string, now: number): number {
  const half = (Date.parse(expiresAt) - now) / 2;
  return Number.isFinite(half) ? Math.min(LONGEST_MS, Math.max(RETRY_MS, half)) : RETRY_MS;
}

export type RenewResult = { kind: "renewed"; expiresAt: string } | { kind: "ended" } | { kind: "failed" };

/** Keep one session going until ``stop``. A failed attempt (API restarting, network) is
 * repeated; only the server's refusal ends the session. */
export function keepSession(expiresAt: string, renew: () => Promise<RenewResult>, onEnded: () => void): () => void {
  let stopped = false;
  let timer: ReturnType<typeof setTimeout>;
  const schedule = (ms: number) => {
    timer = setTimeout(() => {
      void renew().then((result) => {
        if (stopped) return;
        if (result.kind === "ended") onEnded();
        else schedule(result.kind === "renewed" ? renewDelay(result.expiresAt, Date.now()) : RETRY_MS);
      });
    }, ms);
  };
  schedule(renewDelay(expiresAt, Date.now()));
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}
