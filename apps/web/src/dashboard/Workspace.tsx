import { useEffect, useState, type ComponentProps } from "react";
import { ApiError, request, type Identity } from "../api";
import { barWidth, exact, headline } from "../dashboard";
import { useSalesLocale } from "../useSalesLocale";
import { Icon } from "../shell/ui";
import { DashboardPanel } from "./DashboardPanel";
import { available, boards, initialBoard, reportKey, sectionsFor, type Board, type Catalog, type Section } from "./boards";

/** A refresh with no answer by then counts as failed, so revoked figures never stay on screen. */
const REFRESH_TIMEOUT_MS = 20_000;

type Props = ComponentProps<typeof DashboardPanel> & { identity: Identity };

export function DashboardWorkspace(props: Props) {
  return <Workspace key={JSON.stringify([props.identity.tenant.id, props.identity.user_id, props.identity.policy_epoch])} {...props} />;
}

function Workspace({identity, ...sales}: Props) {
  const { token, onSessionEnded } = sales;
  const { ar, t, language, toggle } = useSalesLocale();
  const [data, setData] = useState<Catalog | null>(null);
  const [error, setError] = useState(false);
  const [chosen, setChosen] = useState<Board>();
  const [report, setReport] = useState("");
  const [targets, setTargets] = useState(false);
  const [version, setVersion] = useState(0);
  const refresh = () => setVersion(v => v + 1);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setError(false);
    setData(null);
    let pending = false;
    const read = async () => {
      if (pending || signal.aborted) return;
      pending = true;
      const attempt = new AbortController();
      const stop = () => attempt.abort();
      signal.addEventListener("abort", stop);
      const limit = window.setTimeout(stop, REFRESH_TIMEOUT_MS);
      try {
        const next = await request<Catalog>("/api/v1/dashboard/views", {signal: attempt.signal}, token);
        // A body cut off by the limit reads as null, not as an error.
        if (!next) throw new Error("no answer");
        if (!signal.aborted) { setData(next); setError(false); }
      } catch (err: unknown) {
        if (signal.aborted) return;
        setData(null);
        if (err instanceof ApiError && err.status === 401) onSessionEnded();
        else setError(true);
      } finally {
        window.clearTimeout(limit);
        signal.removeEventListener("abort", stop);
        pending = false;
      }
    };
    const refreshVisible = () => { if (!document.hidden) void read(); };
    void read();
    const timer = window.setInterval(refreshVisible, 60_000);
    document.addEventListener("visibilitychange", refreshVisible);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshVisible);
    };
  }, [token, onSessionEnded, version]);

  const board = data && initialBoard(data, identity.attributes.department, chosen);
  const languageButton = <button type="button" className="linklike small" lang={ar ? "en" : "ar"} onClick={toggle}>{ar ? "English" : "العربية"}</button>;
  if (!data || !board) return (
    <div {...language} className="eaios-dash page">
      <div className="dash-card dash-state" role="status">
        <h2>{t(error ? "Could not load dashboards" : data ? "No dashboards available for this account" : "Loading…")}</h2>
        {data || error ? <button type="button" className="btn sm" onClick={refresh}>{t("Try again")}</button> : null}
        {languageButton}
      </div>
    </div>
  );
  const options = available(data);
  const dual = board === "sales" && data.sales && sectionsFor(data,board).length > 0;
  return (
    <>
      {(options.length > 1 || dual) && (
        <nav {...language} className="board-nav" aria-label={t("Dashboard views")}>
          {options.map(k => (
            <button type="button" key={k} aria-current={board === k ? "page" : undefined}
              onClick={() => { if (board !== k) {setChosen(k); setTargets(false); refresh();} }}>
              {t(boards[k])}
            </button>
          ))}
          {dual && <select aria-label={t("Sales report")} className="dash-pill" value={targets ? "targets" : "actuals"}
            onChange={e => { setTargets(e.target.value === "targets"); refresh(); }}>
            <option value="actuals">{t("Sales overview")}</option>
            <option value="targets">{t("Sales reports")}</option>
          </select>}
        </nav>
      )}
      {board === "sales" && data.sales && !(dual && targets) ? <DashboardPanel {...sales} refreshedAt={data.fetched_at} /> : (
        <Department key={board} board={board} sections={sectionsFor(data,board)}
          tenant={identity.tenant.name} report={report} pick={key => {setReport(key); refresh();}} refresh={refresh} updated={data.fetched_at} />
      )}
    </>
  );
}

function Department({board, sections, tenant, refresh, updated, report, pick}: {
  report: string; pick: (key: string) => void;
  board: Board; sections: Section[]; tenant: string; refresh: () => void; updated: string;
}) {
  const { ar, language, t, toggle } = useSalesLocale();
  const section = sections.find(item => reportKey(item) === report) ?? sections[0];
  if (!section) return null;
  return (
    <div {...language} className="eaios-dash page board-page">
      <header className="dash-top">
        <div className="dash-title">
          <div className="dash-language">
            <h1>{t(boards[board])} · {t(section.title)}</h1>
            <button type="button" className="linklike small" lang={ar ? "en" : "ar"} onClick={toggle}>{ar ? "English" : "العربية"}</button>
          </div>
          <p><bdi>{tenant}</bdi> · <bdi>{t(section.period)}</bdi>{section.currency && <> · {section.currency}</>}
            {section.shared_live && <> · {t("Live summary")}</>}
            {" · "}{section.published_at
              ? <span className="board-snapshot">{t("Published snapshot")} · {new Date(section.published_at).toLocaleDateString(ar ? "ar" : "en", { dateStyle: "medium" })}</span>
              : <>{t("Updated")} {new Date(updated).toLocaleTimeString(ar ? "ar" : "en", {hour:"numeric",minute:"2-digit"})}</>}</p>
        </div>
        <div className="dash-controls">
          {sections.length > 1 && (
            <select aria-label={t("Report")} className="dash-pill" value={reportKey(section)} onChange={e => pick(e.target.value)}>
              {sections.map(item => <option key={reportKey(item)} value={reportKey(item)}>{t(item.title)} · {t(item.period)} {item.currency}
                {item.published_at ? " · " + t("Published snapshot") : item.shared_live ? " · " + t("Live summary") : ""}
              </option>)}
            </select>
          )}
          <button type="button" className="dash-pill round" aria-label={t("Read the figures again")} title={t("Read the figures again")} onClick={refresh}>
            <Icon k="redo" size={17} />
          </button>
        </div>
      </header>
      <Report key={reportKey(section)} section={section} />
    </div>
  );
}

function Report({section}: {section: Section}) {
  const { t } = useSalesLocale();
  const [metric, setMetric] = useState(section.chart[0] ?? 0);
  const [picked, setPicked] = useState<string | null>(null);
  // A refresh can change the ranking or roll a month out of the chart.
  const rowIndex = section.rows.findIndex(row => row[0] === picked);
  const selected = rowIndex < 0 ? null : rowIndex;
  const values = section.rows.map(r => r[metric] ?? "0");
  const numeric = section.chart.length > 0;
  const focus = selected ?? (section.columns[0] === "Month" ? section.rows.length - 1 : 0);
  const detail = numeric ? section.rows[focus] : undefined;
  return (
    <div className="dash-body">
      <dl className="dash-card dash-kpis">
        {Object.entries(section.metrics).map(([name,value]) => (
          <div key={name}>
            <dt>{t(name)}</dt>
            <dd className="v" dir="ltr" title={exact(value)}>{Number(value) >= 1000000 ? headline(value) : exact(value)}</dd>
            {Number(value) >= 1000000 && <dd className="note" dir="ltr">{exact(value)}</dd>}
          </div>
        ))}
      </dl>
      <div className={numeric ? "dash-row r1" : "dash-row"}>
        {numeric && <section className="dash-card">
          <div className="dash-ph">
            <div><h2>{t(section.columns[metric] ?? "")}</h2><p className="dash-note">{t("Select a bar to inspect its row")}</p></div>
            <span className="grow"/>
            <select aria-label={t("Chart measure")} className="dash-pill" value={metric} onChange={e=>setMetric(Number(e.target.value))}>
              {section.chart.map(i => <option value={i} key={i}>{t(section.columns[i] ?? "")}</option>)}
            </select>
          </div>
          <ul className="dash-bars">
            {section.rows.map(([label],i) => (
              <li key={i} className={selected !== null && selected !== i ? "dim" : ""}>
                <button type="button" aria-pressed={selected === i} onClick={() => setPicked(selected === i ? null : label ?? null)}>
                  <span>{t(label ?? "")}</span>
                  <span className="track" aria-hidden><span style={{inlineSize: barWidth(values[i] ?? "0",values)+"%"}} /></span>
                  <bdi className="v">{exact(values[i] ?? "")}</bdi>
                </button>
              </li>
            ))}
          </ul>
        </section>}
        <section className="dash-card board-detail">
          <h2>{t(detail?.[0] ?? "Scope and source")}</h2>
          {detail && <dl>{section.columns.slice(1).map((col,j) =>
            <div key={col}><dt>{t(col)}</dt><dd><bdi>{exact(detail[j+1] ?? "")}</bdi></dd></div>
          )}</dl>}
          <p dir="auto">{t(section.note)}</p>
          <details>
            <summary>{t("Source")} ({section.sources.length})</summary>
            <ul>{section.sources.map(s => <li key={s} dir="auto">{t(s)}</li>)}</ul>
          </details>
        </section>
      </div>
      <section className="dash-card">
        <h2>{t(section.title)}</h2>
        <div className="tw board-table" tabIndex={0} role="region" aria-label={t(section.title)}>
          <table className="dash-table">
            <thead><tr>{section.columns.map((c,i) => <th key={c} scope="col" className={i && numeric ? "n":""}>{t(c)}</th>)}</tr></thead>
            <tbody>{section.rows.map((row,i) => (
              <tr key={i} className={selected === i ? "board-highlight" : ""}>
                {row.map((cell,j) => <td key={j} className={j && numeric ? "n":""}><bdi>{j && numeric ? exact(cell) : t(cell)}</bdi></td>)}
              </tr>
            ))}</tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
