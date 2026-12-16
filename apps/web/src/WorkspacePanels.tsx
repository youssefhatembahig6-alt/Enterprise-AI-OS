import { useState, type FormEvent } from "react";
import { ApiError } from "./api";
import { calendarErrorState, call } from "./google";

export function WorkspaceLogo({ service }: { service: "calendar" | "sheets" }) {
  const calendar = service === "calendar";
  return <svg className="glogo" aria-hidden="true" viewBox="0 0 32 32">
    <rect x="3" y="2" width="26" height="28" rx="4" fill={calendar ? "#2468d8" : "#138555"} />
    {calendar ? <>
      <rect x="6" y="9" width="20" height="18" rx="2" fill="white" />
      <text x="16" y="23" textAnchor="middle" fontWeight="700" fontSize="14" fill="#2468d8">31</text>
    </> : <path d="M8 9H24V24H8ZM8 14H24M8 19H24M14 9V24" fill="none" stroke="white" strokeWidth="1.6" />}
  </svg>;
}

interface Analysis {
  range: string;
  source: string;
  read_at: string;
  records: number;
  note: string;
  rows: { group: string; currency: string; amount: string; actual: string | null; difference: string | null }[];
}
interface Draft {
  draft_id: string;
  organizer: string;
  event: { summary: string; description: string; attendees: { email: string }[];
    start: { dateTime: string }; end: { dateTime: string } };
}

const failure = (e: unknown) => e instanceof ApiError ? e.message : "Could not reach the server.";
const post = (body: unknown) => ({ method: "POST", body: JSON.stringify(body) });

export function SheetsPanel({ token }: { token: string }) {
  const [result, setResult] = useState<Analysis>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function analyze(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    const input = String(data.get("sheet")).trim();
    const id = input.match(/^https:\/\/docs\.google\.com\/spreadsheets\/d\/([\w-]+)/)?.[1] ?? input;
    setBusy(true); setError(""); setResult(undefined);
    try {
      setResult(await call<Analysis>(token, "/sheets/analyze", post({
        spreadsheet_id: id, tab: data.get("tab"), year: Number(data.get("year")), quarter: Number(data.get("quarter")),
      })));
    } catch (err) { setError(failure(err)); } finally { setBusy(false); }
  }
  return <form className="workspace-tools" onSubmit={e => void analyze(e)} onChange={() => setResult(undefined)}>
    <fieldset disabled={busy}>
      <label>Spreadsheet link or ID<input name="sheet" required placeholder="https://docs.google.com/spreadsheets/d/…" /></label>
      <div className="row wrap">
        <label>Tab<select name="tab"><option>Targets</option><option>Budgets</option></select></label>
        <label>Year<input name="year" required type="number" min="2000" max="2100" defaultValue="2026" /></label>
        <label>Quarter<select name="quarter" defaultValue="2">{[1,2,3,4].map(q => <option key={q} value={q}>Q{q}</option>)}</select></label>
      </div>
      <button className="btn p">{busy ? "Reading…" : result ? "Refresh from Sheets" : "Analyze quarter"}</button>
    </fieldset>
    {error && <p role="alert">{error}</p>}
    {result && <div aria-live="polite">
      <p>{result.note}</p>
      <div className="ws-table"><table><thead><tr><th>Group</th><th>Amount</th><th>Actual</th><th>Difference</th></tr></thead>
        <tbody>{result.rows.map(r => <tr key={r.group + r.currency}><td>{r.group} · {r.currency}</td><td>{r.amount}</td><td>{r.actual ?? "—"}</td><td>{r.difference ?? "—"}</td></tr>)}</tbody>
      </table></div>
      <small>{result.records} records · {result.range} · {new Date(result.read_at).toLocaleString()}<br/>Sheet ID {result.source}</small>
    </div>}
  </form>;
}

export function CalendarPanel({ token, guests }: { token: string; guests: string[] }) {
  const [draft, setDraft] = useState<Draft>();
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState("");
  const [uncertain, setUncertain] = useState(false);
  async function preview(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    setError(""); setBusy(true);
    try {
      setDraft(await call<Draft>(token, "/calendar/drafts", post({
        ...Object.fromEntries(data), guests: data.getAll("guests"), minutes: Number(data.get("minutes")),
      })));
    } catch (err) { setError(failure(err)); } finally { setBusy(false); }
  }
  function startOver() {
    setDraft(undefined);
    setUncertain(false);
    setSent(false);
    setError("");
  }
  async function approve(id: string) {
    setBusy(true); setError("");
    try {
      await call(token, "/calendar/drafts/" + id + (uncertain ? "/check" : "/approve"), { method: "POST" });
      setSent(true);
    } catch (err) {
      setError(failure(err));
      const state = calendarErrorState(uncertain, err instanceof ApiError ? err.status : undefined);
      setUncertain(state === "uncertain");
      if (state === "form") setDraft(undefined);
    } finally { setBusy(false); }
  }
  const event = draft?.event;
  return <div className="workspace-tools">
    <form hidden={!!draft} onSubmit={e => void preview(e)}>
      <fieldset disabled={busy}>
        <label>Meeting title<input required maxLength={150} name="summary" /></label>
        <label>Description<textarea name="description" maxLength={1000} /></label>
        <div className="row wrap">
          <label>Date in Cairo<input name="day" type="date" required /></label>
          <label>Earliest time<input name="earliest" type="time" required defaultValue="10:00" /></label>
          <label>Minutes<input type="number" required name="minutes" min="15" max="180" step="15" defaultValue="30" /></label>
        </div>
        {guests.length > 0 && <label>Guests · optional<select multiple name="guests">{guests.map(g => <option key={g}>{g}</option>)}</select></label>}
        <button className="btn p">{busy ? "Checking calendars…" : "Find a time and review"}</button>
      </fieldset>
    </form>
    {draft && event && <section>
      <h3>{event.summary}</h3>
      <p>{event.start.dateTime.slice(0,16).replace("T"," ")} – {event.end.dateTime.slice(11,16)} · Cairo</p>
      <p>Organizer · {draft.organizer}</p>
      <p>Guests · {event.attendees.map(a => a.email).join(", ") || "None"}</p>
      <p style={{whiteSpace:"pre-wrap"}}>{event.description}</p>
      {sent ? <p role="status">Event created in Google Calendar.</p> : <>
        {uncertain
          ? <small>Check delivery again or start over. Starting over will not cancel an invitation that was already sent.</small>
          : <small>Approval creates the event and notifies all guests. This proposal expires in 10 minutes.</small>}
        <div className="row end wrap">
          <button type="button" className="btn" disabled={busy} onClick={startOver}>
            {uncertain ? "Start over" : "Edit"}
          </button>
          <button type="button" className="btn p" disabled={busy} onClick={() => void approve(draft.draft_id)}>
            {busy ? "Checking…" : uncertain ? "Check delivery" : "Approve and schedule"}
          </button>
        </div>
      </>}
    </section>}
    {error && <p role="alert">{error}</p>}
  </div>;
}
