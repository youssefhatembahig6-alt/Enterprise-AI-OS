import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { api, ApiError, type Identity } from "./api";
import { desktop, type SavedAccount, type SavedAccounts, type SavedSignIn } from "./desktop";
import { initials } from "./shell/initials";

export interface Session {
  token: string; // memory only
  identity: Identity;
}

const SAVED_ERRORS: Record<Extract<SavedSignIn, { ok: false }>["code"], string> = {
  invalid_credentials: "The saved password no longer works. Enter the password again.",
  rate_limited: "Too many failed attempts. Please wait and try again.",
  unreadable: "The saved password could not be opened. Enter the password again.",
  unreachable: "Could not reach the API.",
};

/** Sign-in (prototype #signin .sbox). In the desktop app, accounts can also be remembered on
 * this computer: the main process keeps their passwords encrypted and signs in with them
 * (ADR 0503); they are listed as the prototype's account buttons. */
export function SignInForm({
  disabled,
  onSignedIn,
  status,
  notice,
}: {
  disabled: boolean;
  onSignedIn: (s: Session) => void;
  status?: ReactNode;
  notice?: string | null;
}) {
  const bridge = desktop();
  const [tenant, setTenant] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<SavedAccounts | null>(null);
  // Off until chosen once; then on, so that several accounts are quick to add.
  const [choice, setChoice] = useState<boolean | null>(null);
  const remember = Boolean(saved?.available) && (choice ?? Boolean(saved?.accounts.length));

  useEffect(() => {
    let current = true;
    void bridge?.savedAccounts().then(
      (value) => { if (current) setSaved(value); },
      () => undefined, // sign-in works without it
    );
    return () => { current = false; };
  }, [bridge]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const account = { tenant: tenant.trim(), email: email.trim() };
      const { access_token } = await api.login(account.tenant, account.email, password);
      const identity = await api.me(access_token);
      if (bridge && remember) {
        // A failure here must not stop a correct sign-in; the account is then not listed.
        await bridge.saveAccount({ ...account, name: identity.display_name }, password).catch(() => undefined);
      }
      setPassword("");
      onSignedIn({ token: access_token, identity });
    } catch (err) {
      if (err instanceof ApiError) {
        setError(
          err.code === "rate_limited"
            ? "Too many failed attempts. Please wait and try again."
            : err.code === "invalid_credentials"
              ? "Sign-in failed. Check your organization, email and password."
              : err.message,
        );
      } else {
        setError("Could not reach the API.");
      }
    } finally {
      setBusy(false);
    }
  };

  const signInSaved = async (account: SavedAccount) => {
    if (!bridge) return;
    setBusy(true);
    setError(null);
    try {
      const result = await bridge.signInSaved(account.id);
      if (result.ok) {
        onSignedIn({ token: result.token, identity: await api.me(result.token) });
        return;
      }
      setError(SAVED_ERRORS[result.code]);
      if (result.code === "invalid_credentials" || result.code === "unreadable") {
        setTenant(account.tenant);
        setEmail(account.email);
        setPassword("");
      }
    } catch {
      setError("Could not reach the API.");
    } finally {
      setBusy(false);
    }
  };

  const forget = async (account: SavedAccount) => {
    try {
      if (bridge) setSaved(await bridge.forgetAccount(account.id));
    } catch {
      setError("The saved account could not be removed. Try again.");
    }
  };

  return (
    <div className="sbox">
      <span className="logo big" aria-hidden>
        N
      </span>
      <h1>Sign in to NileTech Assistant</h1>
      <p className="muted">Use your organization account. Your access is loaded from the server, never from the browser.</p>
      {notice ? (
        <p className="snotice" role="status">
          {notice}
        </p>
      ) : null}
      {saved?.accounts.length ? (
        <div className="saved" role="group" aria-label="Saved accounts">
          <p className="muted small">Saved on this computer. Choose an account to sign in:</p>
          {saved.accounts.map((account) => (
            <div key={account.id} className="acct-row">
              <button type="button" className="acct" disabled={disabled || busy} onClick={() => void signInSaved(account)}>
                <span className="avatar">{initials(account.name)}</span>
                <span className="who">
                  <b>{account.name}</b>
                  <small>
                    {account.email} · {account.tenant}
                  </small>
                </span>
              </button>
              <button
                type="button"
                className="ib forget"
                disabled={busy}
                title="Remove from this computer"
                aria-label={`Forget ${account.email}`}
                onClick={() => void forget(account)}
              >
                ×
              </button>
            </div>
          ))}
        </div>
      ) : null}
      <form className="sform" onSubmit={(e) => void submit(e)} noValidate>
        <label className="l" htmlFor="tenant">
          Organization
        </label>
        <input id="tenant" className="f" autoComplete="organization" placeholder="organization-slug" value={tenant}
          onChange={(e) => setTenant(e.target.value)} required />
        <label className="l" htmlFor="email">
          Email
        </label>
        <input id="email" className="f" type="email" autoComplete="username" value={email}
          onChange={(e) => setEmail(e.target.value)} required />
        <label className="l" htmlFor="password">
          Password
        </label>
        <input id="password" className="f" type="password" autoComplete="current-password" value={password}
          onChange={(e) => setPassword(e.target.value)} required />
        {saved?.available ? (
          <label className="remember">
            <input type="checkbox" checked={remember} onChange={(e) => setChoice(e.target.checked)} />
            Remember this account on this computer
          </label>
        ) : saved ? (
          <p className="muted small">Passwords cannot be saved here: this computer has no unlocked password storage.</p>
        ) : null}
        {error ? (
          <p className="alert" role="alert">
            {error}
          </p>
        ) : null}
        <button type="submit" className="btn p wide" disabled={disabled || busy || !tenant || !email || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
      {status ? <div className="sstatus">{status}</div> : null}
    </div>
  );
}
