/**
 * Consultant integration cards on the Connectors page (ADR 1001): one row per provider,
 * each loaded and failing on its own. Test, connect (personal, fake mode until the live
 * consent PRs), preview one bounded read and disconnect. Retrieved text is shown as
 * untrusted evidence, never as instructions; web search sends only an approved query.
 */
import { useCallback, useEffect, useId, useState } from "react";
import { openConsent, preopen } from "./GoogleCards";
import { ApiError } from "./api";
import { BusinessLogo } from "./BusinessLogos";
import {
  approvedQueryDigest,
  cardView,
  integrations,
  type IntegrationsStatus,
  NAMES,
  outcomeText,
  previewBody,
  PROVIDERS,
  type Provider,
  type ReadResult,
  webSearchBody,
} from "./integrations";

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : "The request failed. Try again.";
}

export function Preview({ result, token, invalidate }: { result: Pick<ReadResult, "fake" | "provider" | "outcome" | "retry_after_seconds" | "evidence">; token:string; invalidate:()=>void }) {
  return <div className="integration-preview" role="region" aria-label={`${NAMES[result.provider]} preview`}>
    <p className="muted">{result.fake ? "Fake data · " : ""}{outcomeText(result)}</p>
    <ul>
      {result.evidence.slice(0, result.provider === "google_docs" ? undefined : 12).map(item => <li key={item.id}>
        <strong>{item.title}</strong>
        {item.source === "google_docs" && <button className="btn sm" type="button" onClick={async () => {
          const win = window.open("about:blank", "_blank");
          if (win) win.opener=null;
          try {
            const check=await integrations.recheck(token,item.id);
            if (check.state==="valid" && check.url?.startsWith("https://docs.google.com/document/d/")) {
              if (win) win.location.replace(check.url);
              else window.alert("Allow pop-ups to open the Google document.");
              return;
            }
          } catch { /* hide stale evidence */ }
          win?.close();
          invalidate();
        }}>{[item.locator.detail.tab,item.locator.detail.heading,"Open in Docs"].filter(Boolean).join(" · ")}</button>}
        {item.kind === "public_lead" ? <small> · Public lead (page not read)</small> : null}
        {item.kind === "conversation" ? <small> · Conversation, not approval</small> : null}
        {item.text ? <q dir="auto">{item.text}</q> : null}
        {Object.keys(item.facts).length ? <small dir="auto">{Object.entries(item.facts)
          .filter(([, v]) => v !== null && v !== "")
          .map(([k, v]) => `${k.replace(/_/g, " ")}: ${String(v)}`).join(" · ")}</small> : null}
      </li>)}
    </ul>
  </div>;
}

export function IntegrationCards({ token }: { token: string }) {
  const heading = useId();
  const [status, setStatus] = useState<IntegrationsStatus | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [busy, setBusy] = useState<Provider | null>(null);
  const [errors, setErrors] = useState<Partial<Record<Provider, string>>>({});
  const [results, setResults] = useState<Partial<Record<Provider, ReadResult>>>({});
  const [docs, setDocs] = useState<Awaited<ReturnType<typeof integrations.documents>>>([]);
  const [waiting,setWaiting]=useState(false);
  const [docLabel, setDocLabel] = useState("");
  const [docInput, setDocInput] = useState("");
  const [query, setQuery] = useState("");
  const [approved, setApproved] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const current=await integrations.status(token);
      setStatus(current);
      const connected=current.providers.google_docs?.state==="connected";
      if(connected) setWaiting(false);
      setDocs(connected ? await integrations.documents(token) : []);
      setLoadFailed(false);
    } catch {
      setLoadFailed(true);
    }
  }, [token]);
  useEffect(() => { void refresh(); }, [refresh]);

  useEffect(()=>{
    if(!waiting)return;
    const timer=setInterval(()=>void refresh(),3000);
    const stop=setTimeout(()=>setWaiting(false),600000);
    return ()=>{clearInterval(timer);clearTimeout(stop)};
  },[waiting,refresh]);
  const run = async (provider: Provider, what: () => Promise<unknown>) => {
    setBusy(provider);
    setErrors(e => ({ ...e, [provider]: undefined }));
    try {
      await what();
      await refresh();
    } catch (e) {
      setErrors(prev => ({ ...prev, [provider]: message(e) }));
    } finally {
      setBusy(null);
    }
  };

  const preview = (provider: Provider) => run(provider, async () => {
    let body: Record<string, unknown>;
    if (provider === "web_search") {
      if (approved === null || approved !== query.trim()) throw new ApiError(400, { code: "approve", message: "Approve the exact query first.", request_id: null });
      body = webSearchBody(query, await approvedQueryDigest(query));
      setApproved(null); // one query per approval
    } else if (provider === "google_docs") {
      setResults(r=>({...r,google_docs:undefined}));
      const selected=await integrations.selectDocument(token,docInput.trim(),docLabel.trim() || "Selected document");
      body={...previewBody(provider,docInput),source_ids:[selected.source_id]};
    } else {
      body = previewBody(provider);
    }
    const result = await integrations.preview(token, provider, body);
    setResults(r => ({ ...r, [provider]: result }));
  });

  if (loadFailed && !status) {
    return <section className="integrations" aria-labelledby={heading}>
      <h2 id={heading}>Business sources</h2>
      <p role="alert">Could not load these connectors. Other connectors are unaffected. <button type="button" className="btn sm" onClick={() => void refresh()}>Retry</button></p>
    </section>;
  }

  return <section className="integrations" aria-labelledby={heading}>
    <h2 id={heading}>Business sources {status?.fake ? <span className="chip warn">Fake providers · development</span> : null}</h2>
    {PROVIDERS.map(provider => {
      const s = status?.providers[provider];
      const view = status ? cardView(s) : { label: "Checking…", tone: "muted" as const, detail: "", actions: [] };
      const result = results[provider];
      return <div key={provider} className="connector-row integration-row" data-provider={provider}>
        <BusinessLogo provider={provider} />
        <div className="grow">
          <strong>{NAMES[provider]}</strong>
          <small className={view.tone}>{view.label}{view.detail ? ` · ${view.detail}` : ""}</small>
          {provider==="google_docs" && view.actions.includes("connect") && !s?.fake && <p className="muted">
            Google grants read-only access to all Docs you can open. This app reads only the files you select. Use the same Google account you signed in with.
            {waiting && " Waiting for Google consent…"}
          </p>}
          {provider==="google_docs" && docs.map(doc=><div key={doc.source_id}>
            <button type="button" className="btn sm" onClick={()=>{setDocInput(doc.document); setDocLabel(doc.label);}}>{doc.label} · …{doc.document.slice(-8)}</button>
            <button type="button" className="btn sm" disabled={!!busy} onClick={()=>void run(provider,async()=>{
              await integrations.removeDocument(token,doc.source_id);
              setDocInput("");setDocLabel("");setResults(r=>({...r,google_docs:undefined}));
            })}>Remove</button>
          </div>)}
          {provider === "google_docs" && view.actions.includes("preview") ? <label className="integration-input">
            <span>Document link or ID</span>
            <input value={docInput} onChange={e => setDocInput(e.target.value)} placeholder="https://docs.google.com/document/d/…" />
          </label> : null}
          {provider === "google_docs" && view.actions.includes("preview") && <label className="integration-input">
            <span>Label (optional)</span>
            <input value={docLabel} maxLength={80} onChange={e => setDocLabel(e.target.value)} placeholder="Riyadh Expansion Forecast" />
          </label>}
          {provider === "web_search" && view.actions.includes("preview") ? <div className="integration-input">
            <label><span>Public query (no company names, people or amounts)</span>
              <input value={query} onChange={e => { setQuery(e.target.value); setApproved(null); }} maxLength={200} />
            </label>
            {query.trim().length >= 3 && approved !== query.trim() ? <p className="muted">
              Sends exactly “{query.trim()}” to Brave Search (api.search.brave.com). Uses 1 of today’s searches.
              <button type="button" className="btn sm" onClick={() => setApproved(query.trim())}>Approve this query</button>
            </p> : null}
          </div> : null}
          {errors[provider] ? <p role="alert">{errors[provider]}</p> : null}
          {result ? <Preview result={result} token={token} invalidate={()=>{
            setResults(r=>({...r,google_docs:undefined}));
            setErrors(e=>({...e,google_docs:"Access or content changed. Preview the document again."}));
          }} /> : null}
        </div>
        {s?.can_manage && typeof s.tenant_enabled === "boolean" ? <button type="button" role="switch" className="connector-toggle"
          aria-checked={s.tenant_enabled} aria-label={`${NAMES[provider]} for this workspace`} disabled={busy !== null}
          title={s.tenant_enabled ? "On for this workspace" : "Off for this workspace"}
          onClick={() => {
            const next = !s.tenant_enabled;
            if (!next && !window.confirm(`Turn off ${NAMES[provider]} for everyone? Reads stop at once and its evidence must be checked again.`)) return;
            if (!next) setResults(r => ({ ...r, [provider]: undefined }));
            void run(provider, () => integrations.setSwitch(token, provider, next));
          }} /> : null}
        {view.actions.map(action => <button key={action} type="button" className="btn sm" disabled={busy !== null || (action === "preview" && provider === "web_search" && approved !== query.trim())}
          onClick={() => {
            if (action === "test") void run(provider, () => integrations.test(token, provider));
            if (action === "connect" && (provider === "google_docs" || provider === "jira")) void run(provider,async()=>{
              const win = provider==="google_docs" && !s?.fake ? preopen():null;
              try {
                const response=await integrations.start(token,provider);
                if(response.authorization_url){
                  if(await openConsent(response.authorization_url,false,win)!=="opened")throw new Error("Cannot open Google consent.");
                  setWaiting(true);
                }
              }catch(error){win?.close();throw error;}
            });
            if (action === "preview") void preview(provider);
            if (action === "disconnect" && window.confirm(`Disconnect ${NAMES[provider]}? Answers that used it will need to be checked again.`)) {
              setResults(r => ({ ...r, [provider]: undefined }));
              void run(provider, () => integrations.disconnect(token, provider));
            }
          }}>
          {action === "test" ? "Test" : action === "connect" ? "Connect" : action === "preview" ? "Preview" : "Disconnect"}
        </button>)}
      </div>;
    })}
  </section>;
}
