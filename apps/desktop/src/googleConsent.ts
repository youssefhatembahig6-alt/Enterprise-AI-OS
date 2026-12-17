/**
 * ADR 0604: the desktop app opens Google's consent page in the system browser, never in
 * the app's own window. Only Google's consent endpoint over HTTPS is allowed, or the
 * local fake Google (development only) on localhost / 127.0.0.1. Consultant PR 4 adds
 * Atlassian's consent page for personal Jira Cloud (read-only scopes). The callback goes to the
 * API server, not to this app, so nothing comes back through this path.
 */

const GOOGLE_CONSENT = "https://accounts.google.com/o/oauth2/v2/auth";
const ATLASSIAN_CONSENT = "https://auth.atlassian.com/authorize";

export function consentUrlAllowed(raw: unknown, allowFake: boolean): string | null {
  if (typeof raw !== "string" || raw.length > 8192) return null;
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.username || url.password || url.hash) return null;
  const base = `${url.protocol}//${url.host}${url.pathname}`;
  if (base === GOOGLE_CONSENT || base === ATLASSIAN_CONSENT) return url.toString();
  const local = url.protocol === "http:" && (url.hostname === "localhost" || url.hostname === "127.0.0.1");
  if (allowFake && local && url.pathname === "/o/oauth2/v2/auth") return url.toString();
  return null;
}
