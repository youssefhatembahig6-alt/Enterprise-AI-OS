import { useEffect, useRef, useState } from "react";
import { integrations, type DocsCheck } from "../integrations";
import { Preview } from "../IntegrationCards";

export function DocsComparison({ token, runId }: { token: string; runId: string }) {
  const [docs, setDocs] = useState<Awaited<ReturnType<typeof integrations.documents>>>();
  const [check, setCheck] = useState<DocsCheck>();
  const [message, setMessage] = useState("");
  const version = useRef(0);

  useEffect(() => {
    const hide = () => {
      if (!document.hidden) return;
      version.current++;
      setCheck(undefined);
      setDocs(undefined);
      setMessage("");
    };
    document.addEventListener("visibilitychange", hide);
    return () => {
      version.current++;
      document.removeEventListener("visibilitychange", hide);
    };
  }, [token]);

  async function load(id?: string) {
    const request = ++version.current;
    setCheck(undefined);
    setMessage(id ? "Checking the latest document…" : "Loading selected documents…");
    try {
      if (id) {
        const result = await integrations.compareDocument(token, runId, id);
        if (request === version.current) setCheck(result);
      } else {
        const files = await integrations.documents(token);
        if (request === version.current) setDocs(files);
      }
      if (request === version.current) setMessage("");
    } catch {
      if (request === version.current) setMessage("Check access to the brief and the selected file in Connectors → Business sources → Google Docs.");
    }
  }

  return <section aria-label="Google Docs comparison">
    <button type="button" className="btn sm" onClick={() => void load()}>Check against Google Docs</button>
    {docs && <p className="muted">{docs.length
      ? "Choose a forecast with the same project and period. This check is temporary and leaves the saved brief unchanged."
      : "Select a file in Connectors → Business sources → Google Docs using Preview."}</p>}
    {docs?.map(d => <button type="button" className="btn sm" key={d.source_id}
      onClick={() => void load(d.source_id)}>{d.label} · …{d.document.slice(-8)}</button>)}
    <p role="status">{message}</p>
    {check && <div>
      <strong>{check.fake && "Fake data · "}Forecast check · {new Date(check.checked_at).toLocaleString()}</strong>
      <p>{check.budget ? "Approved budget in this brief · " + check.budget : "No single approved budget in this brief."}</p>
      {check.calculations.length ? <ul>{check.calculations.map(c =>
        <li key={c.label}>{c.label} <small>· {check.evidence.find(e => e.id === c.inputs[0]?.ref)?.text}</small></li>
      )}</ul> : <p>Insufficient comparable costs. Check the table headings, totals and currency.</p>}
      <details><summary>Review document evidence</summary>
        <Preview result={{ ...check, provider: "google_docs", outcome: "ok", retry_after_seconds: null }}
          token={token} invalidate={() => {
            setCheck(undefined);
            setMessage("The source changed or access ended. Run the check again.");
          }} />
      </details>
    </div>}
  </section>;
}
