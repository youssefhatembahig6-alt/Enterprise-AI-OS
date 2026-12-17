/**
 * Consultant integration cards on the Connectors page (ADR 1001): one row per provider,
 * each loaded and failing on its own. Test, connect (personal Google Docs and Jira open
 * the provider's own consent page), choose a Jira site, approve Jira accounts (operators),
 * preview one bounded read and disconnect. Retrieved text is shown as
 * untrusted evidence, never as instructions; web search sends only an approved query.
 */
import { useCallback, useEffect, useId, useState } from "react";
import { openConsent, preopen } from "./GoogleCards";
import { ApiError } from "./api";
import { admin, type AdminUser } from "./admin";
import { approvalCovers, webApprovalText, webRefusal, type WebApproval } from "./consultant";
import { BusinessLogo } from "./BusinessLogos";
import {
  cardView,
  integrations,
  type AdminOverview,
  type IntegrationsStatus,
  NAMES,
  odooTotalText,
  outcomeText,
  previewBody,
  slackMemberId,
  PROVIDERS,
  type Provider,
  type ReadResult,
  webSearchBody,
} from "./integrations";

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : "The request failed. Try again.";
}

export function Preview({ result, token, invalidate }: { result: Pick<ReadResult, "fake" | "provider" | "outcome" | "retry_after_seconds" | "evidence" | "summary">; token:string; invalidate:()=>void }) {
  return <div className="integration-preview" role="region" aria-label={`${NAMES[result.provider]} preview`}>
    <p className="muted">{result.fake ? "Fake data · " : ""}{outcomeText(result)}{result.evidence[0] ? ` · Retrieved ${new Date(result.evidence[0].observed_at).toLocaleString()}` : ""}</p>
    {result.provider === "odoo" && result.summary?.length ? <ul className="integration-totals" aria-label="Totals by currency">
      {result.summary.map(t => <li key={t.document + t.currency}><strong>{odooTotalText(t)}</strong></li>)}
      <li className="muted">Totals are per currency and never converted. Open amounts are receivables, not revenue or cash.</li>
    </ul> : null}
    {result.provider === "odoo" && result.outcome === "truncated" ? <p role="note" className="warn">Partial result: no totals are shown.</p> : null}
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
        {item.kind === "public_lead" ? <small> · Public lead, not verified (page not read) · {String(item.facts.domain ?? "")} · {item.facts.published ? `published ${String(item.facts.published)}` : "publication date not stated"} · retrieved {new Date(item.observed_at).toLocaleString()}</small> : null}
        {item.kind === "public_lead" && item.locator.url?.startsWith("https://") ? <a href={item.locator.url} target="_blank" rel="noopener noreferrer nofollow" referrerPolicy="no-referrer">{item.locator.url}</a> : null}
        {item.kind === "conversation" ? <small> · Conversation, not approval{item.facts.edited ? " · edited" : ""}</small> : null}
        {item.source === "slack" && item.locator.url?.startsWith("https://") && /^https:\/\/[a-z0-9-]+\.slack\.com\/archives\//.test(item.locator.url) ? <button className="btn sm" type="button" onClick={async()=>{
          const win = window.open("about:blank", "_blank");
          if (win) win.opener = null;
          try {
            const check = await integrations.recheck(token, item.id);
            if (check.state === "valid" && check.url && /^https:\/\/[a-z0-9-]+\.slack\.com\/archives\//.test(check.url)) { win?.location.replace(check.url); return; }
          } catch { /* closed below */ }
          win?.close();
          window.alert("This message can no longer be opened from here.");
        }}>Open in Slack</button> : null}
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
  const [waiting,setWaiting]=useState<Provider|null>(null);
  const [site,setSite]=useState("");
  const [overview,setOverview]=useState<AdminOverview|null>(null);
  const [people,setPeople]=useState<AdminUser[]>([]);
  const [slackUser,setSlackUser]=useState("");
  const [slackMember,setSlackMember]=useState("");
  const [docLabel, setDocLabel] = useState("");
  const [docInput, setDocInput] = useState("");
  const [query, setQuery] = useState("");
  const [odooOp, setOdooOp] = useState<"odoo.read_invoices" | "odoo.read_sales_orders">("odoo.read_invoices");
  // A server-issued, single-use approval (purpose "preview") of exactly this text.
  const [approved, setApproved] = useState<WebApproval | null>(null);
  const approve = () => run("web_search", async () => {
    try {
      const a = await integrations.approveWeb(token, query, "preview");
      setApproved({ query: a.query, approval_id: a.approval_id, expires_at: a.expires_at });
    } catch (e) {
      throw new ApiError(e instanceof ApiError ? e.status : 400, {
        code: e instanceof ApiError ? e.code : "approve",
        message: webRefusal(e instanceof ApiError ? e.code : undefined),
        request_id: null,
      });
    }
  });

  const refresh = useCallback(async () => {
    try {
      const current=await integrations.status(token);
      setStatus(current);
      const connected=current.providers.google_docs?.state==="connected";
      setWaiting(w=>w && current.providers[w]?.state==="connected" ? null : w);
      setDocs(connected ? await integrations.documents(token) : []);
      // Operators see Jira accounts waiting for approval (never anyone's token).
      const manage = (["jira","slack"] as const).some(p=>current.providers[p]?.can_manage && current.providers[p]?.tenant_enabled);
      setOverview(manage ? await integrations.adminOverview(token).catch(()=>null) : null);
      if (current.providers.slack?.can_manage && current.providers.slack.tenant_enabled)
        setPeople(await admin.users(token).then(u=>u.filter(x=>x.status==="active")).catch(()=>[]));
      setLoadFailed(false);
    } catch {
      setLoadFailed(true);
    }
  }, [token]);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    const ops = status?.providers.odoo?.operations;
    if (ops && !ops["odoo.read_invoices"] && ops["odoo.read_sales_orders"]) setOdooOp("odoo.read_sales_orders");
  }, [status]);

  useEffect(()=>{
    if(!waiting)return;
    const timer=setInterval(()=>void refresh(),3000);
    const stop=setTimeout(()=>setWaiting(null),600000);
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
      if (!approvalCovers(approved, query)) throw new ApiError(400, { code: "approve", message: "Approve the exact query first.", request_id: null });
      body = webSearchBody(approved);
      setApproved(null); // one query per approval: the server has spent it
    } else if (provider === "google_docs") {
      setResults(r=>({...r,google_docs:undefined}));
      const selected=await integrations.selectDocument(token,docInput.trim(),docLabel.trim() || "Selected document");
      body={...previewBody(provider,docInput),source_ids:[selected.source_id]};
    } else if (provider === "odoo") {
      body = previewBody(provider, odooOp);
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
            {waiting==="google_docs" && " Waiting for Google consent…"}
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
          {provider==="jira" && view.actions.includes("connect") && !s?.fake && <p className="muted">
            Connect your own Atlassian account. Read-only access: issues, due dates, statuses and blocker links. An administrator approves the account before it is read.
            {waiting==="jira" && " Waiting for Atlassian consent…"}
          </p>}
          {provider==="jira" && s?.sites && s.sites.available.length>0 && s.state==="connected" ? <div className="integration-input">
            <label><span>Jira site</span>
              <select value={site || s.sites.selected || ""} onChange={e=>setSite(e.target.value)}>
                {!s.sites.selected && <option value="">Choose a site…</option>}
                {s.sites.available.map(o=><option key={o.cloud_id} value={o.cloud_id}>{o.name ?? o.site_url} · {o.site_url.replace("https://","")}</option>)}
              </select>
            </label>
            {site && site!==s.sites.selected ? <button type="button" className="btn sm" disabled={!!busy} onClick={()=>void run(provider,async()=>{
              await integrations.selectJiraSite(token,site);
              setSite("");setResults(r=>({...r,jira:undefined}));
            })}>Use this site</button> : null}
            {s.sites.selected && site && site!==s.sites.selected ? <p className="muted">Changing the site ends earlier Jira citations.</p> : null}
          </div> : null}
          {provider==="jira" && overview && (overview.jira_pending.length>0 || overview.jira_mappings.length>0) ? <div className="integration-input" role="group" aria-label="Jira account approvals">
            <span>Jira account approvals</span>
            <ul>
              {overview.jira_pending.map(p=><li key={"p"+p.user_id}>
                <span dir="auto">{p.email} · {p.account ?? "Atlassian account"} · <code>{p.external_user_id}</code></span>
                {" "}<button type="button" className="btn sm" disabled={!!busy} onClick={()=>void run(provider,()=>integrations.approveJira(token,p.user_id,p.external_user_id))}>Approve</button>
              </li>)}
              {overview.jira_mappings.map(m=><li key={"m"+m.user_id}>
                <span dir="auto">{m.email} · approved <code>{m.external_user_id}</code></span>
                {" "}<button type="button" className="btn sm" disabled={!!busy} onClick={()=>{
                  if(window.confirm(`Remove the Jira approval for ${m.email}? Their Jira reads stop at once.`)) void run(provider,()=>integrations.removeJiraApproval(token,m.user_id));
                }}>Remove</button>
              </li>)}
            </ul>
          </div> : null}
          {provider==="slack" && overview && s?.can_manage && s.tenant_enabled ? <div className="integration-input" role="group" aria-label="Slack account links">
            <span>Slack account links (read only the allowlisted channel)</span>
            <ul>
              {overview.slack_mappings.map(m=><li key={m.user_id}>
                <span dir="auto">{m.email} · <code>{m.external_user_id}</code></span>
                {" "}<button type="button" className="btn sm" disabled={!!busy} onClick={()=>{
                  if(window.confirm(`Unlink Slack for ${m.email}? Their Slack reads stop at once.`)) void run(provider,()=>integrations.unmapSlack(token,m.user_id));
                }}>Unlink</button>
              </li>)}
            </ul>
            <label><span>Employee</span>
              <select value={slackUser} onChange={e=>setSlackUser(e.target.value)}>
                <option value="">Choose…</option>
                {people.map(p=><option key={p.user_id} value={p.user_id}>{p.display_name} · {p.email}</option>)}
              </select>
            </label>
            <label><span>Slack member ID</span>
              <input value={slackMember} onChange={e=>setSlackMember(e.target.value)} placeholder="U0123ABCD" maxLength={13} aria-invalid={slackMember!=="" && !slackMemberId(slackMember)} />
            </label>
            <button type="button" className="btn sm" disabled={!!busy || !slackUser || !slackMemberId(slackMember)} onClick={()=>void run(provider,async()=>{
              await integrations.mapSlack(token,slackUser,slackMemberId(slackMember) ?? "");
              setSlackUser("");setSlackMember("");
            })}>Link</button>
            <p className="muted">Slack checks before every read that this member is active, not a guest, and still in the channel.</p>
          </div> : null}
          {provider === "odoo" && view.actions.includes("preview") ? <label className="integration-input">
            <span>Preview</span>
            <select value={odooOp} onChange={e => setOdooOp(e.target.value as typeof odooOp)}>
              {s?.operations["odoo.read_invoices"] ? <option value="odoo.read_invoices">Posted customer invoices and refunds (last 12 months)</option> : null}
              {s?.operations["odoo.read_sales_orders"] ? <option value="odoo.read_sales_orders">Confirmed sales orders (last 12 months)</option> : null}
            </select>
          </label> : null}
          {provider === "web_search" && view.actions.includes("preview") ? <div className="integration-input">
            <label><span>Public query (no company names, people or amounts)</span>
              <input value={query} onChange={e => { setQuery(e.target.value); setApproved(null); }} maxLength={200} />
            </label>
            {query.trim().length >= 3 && !approvalCovers(approved, query) ? <p className="muted">
              {webApprovalText(query)}
              <button type="button" className="btn sm" disabled={busy !== null} onClick={() => void approve()}>{busy === "web_search" ? "Checking…" : "Approve this query"}</button>
            </p> : null}
            {approvalCovers(approved, query) ? <small role="status">Approved for one search (expires in 10 minutes). <button type="button" className="btn sm" onClick={() => setApproved(null)}>Withdraw</button></small> : null}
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
        {view.actions.map(action => <button key={action} type="button" className="btn sm" disabled={busy !== null || (action === "preview" && provider === "web_search" && !approvalCovers(approved, query))}
          onClick={() => {
            if (action === "test") void run(provider, () => integrations.test(token, provider));
            if (action === "connect" && (provider === "google_docs" || provider === "jira")) void run(provider,async()=>{
              const win = !s?.fake ? preopen():null;
              try {
                const response=await integrations.start(token,provider);
                if(response.authorization_url){
                  if(await openConsent(response.authorization_url,false,win)!=="opened")throw new Error("Cannot open the consent page. Allow pop-ups and try again.");
                  setWaiting(provider);
                }else{
                  win?.close();
                }
              }catch(error){win?.close();throw error;}
            });
            if (action === "preview") void preview(provider);
            if (action === "disconnect" && window.confirm(`Disconnect ${NAMES[provider]}? Answers that used it will need to be checked again.`)) {
              setResults(r => ({ ...r, [provider]: undefined }));
              void run(provider, () => integrations.disconnect(token, provider));
            }
          }}>
          {action === "test" ? "Test" : action === "connect" ? (s?.state === "expired" ? "Reconnect" : "Connect") : action === "preview" ? "Preview" : "Disconnect"}
        </button>)}
      </div>;
    })}
  </section>;
}
