import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api, ApiError, type Identity } from "./api";
import { desktop } from "./desktop";
import googleLogo from "./google-logo.png";

export interface Session {
  token: string;
  identity: Identity;
}

// A five-minute login binding survives Google navigation. Session tokens stay in memory.
const PROOF = "niletech.signin.proof";
const DENIED = "Sign-in failed or expired. Try again with an approved NileTech Google account.";

function message(err: unknown): string {
  return err instanceof ApiError ? err.message : "Could not complete Google sign-in. Please try again.";
}

export function SignInForm({
  disabled, onSignedIn, status, notice,
}: {
  disabled: boolean;
  onSignedIn: (s: Session) => void;
  status?: ReactNode;
  notice?: string | null;
}) {
  const bridge = desktop();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [proof, setProof] = useState("");
  const [code, setCode] = useState("");

  const finish = useCallback(async (binding: string, ticket: string) => {
    setBusy(true);
    setError(null);
    try {
      const { access_token } = await api.googleFinish(binding, ticket);
      onSignedIn({ token: access_token, identity: await api.me(access_token) });
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }, [onSignedIn]);

  useEffect(() => {
    if (bridge || !location.hash.startsWith("#google=")) return;
    const ticket = location.hash.slice("#google=".length);
    history.replaceState(null, "", location.pathname);
    try {
      const binding = window.sessionStorage.getItem(PROOF);
      window.sessionStorage.removeItem(PROOF);
      if (binding && /^[A-Za-z0-9_-]{22}$/.test(ticket)) {
        void finish(binding, ticket);
        return;
      }
    } catch { /* Browser storage disabled. */ }
    setError(DENIED);
  }, [bridge, finish]);

  async function start() {
    setError(null);
    setBusy(true);
    try {
      const login = await api.googleStart(Boolean(bridge));
      const url = new URL(login.url);
      if (url.origin !== "https://accounts.google.com" || url.pathname !== "/o/oauth2/v2/auth") {
        throw new Error("Unexpected sign-in address");
      }
      if (bridge) {
        if (!await bridge.openGoogleConsent?.(url.href)) throw new Error("Browser unavailable");
        setProof(login.proof);
      } else {
        window.sessionStorage.setItem(PROOF, login.proof);
        location.assign(url.href);
        return;
      }
    } catch (err) {
      setError(message(err));
    }
    setBusy(false);
  }

  return (
    <div className="sbox">
      <span className="logo big" aria-hidden>N</span>
      <h1>Sign in to NileTech Assistant</h1>
      <p className="muted">{proof
        ? "Finish signing in with Google in your browser. Paste the one-time code below within two minutes."
        : "Use your approved NileTech Google account."}</p>
      {notice ? <p className="snotice" role="status">{notice}</p> : null}
      {error ? <p className="alert" role="alert">{error}</p> : null}
      {proof ? (
        <form className="sform" onSubmit={(e) => { e.preventDefault(); void finish(proof, code.trim()); }}>
          <label className="l" htmlFor="handoff">One-time code</label>
          <input id="handoff" className="f" autoComplete="off" spellCheck={false} value={code}
            onChange={(e) => setCode(e.target.value)} />
          <button className="btn p wide" disabled={disabled || busy || !/^[A-Za-z0-9_-]{22}$/.test(code.trim())}>
            {busy ? "Signing in…" : "Finish sign-in"}
          </button>
          <button type="button" className="btn wide" disabled={busy}
            onClick={() => { setProof(""); setCode(""); setError(null); }}>Start over</button>
        </form>
      ) : (
        <div className="sform">
          <button type="button" className="btn p wide" disabled={disabled || busy} onClick={() => void start()}>
            <img className="google-signin-logo" src={googleLogo} alt="" width={24} height={24} />
            {busy ? "Signing in…" : "Continue with Google"}
          </button>
        </div>
      )}
      {status ? <div className="sstatus">{status}</div> : null}
    </div>
  );
}
