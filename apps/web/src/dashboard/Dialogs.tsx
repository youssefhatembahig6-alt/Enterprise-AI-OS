import { useSalesLocale } from "../useSalesLocale";
/** View all (sorted and paged by the server) and the evidence behind the figures. Both are
 * read when they open, under the caller's access at that moment. */
import { useEffect, useState } from "react";
import {
  dashboard,
  dayText,
  exact,
  metricText,
  nextSort,
  problemOf,
  rangeText,
  viewText,
  type DashboardView,
  type Details,
  type Evidence,
  type Filters,
  type Problem,
  type TableKind,
} from "../dashboard";
import { Icon, Modal } from "../shell/ui";
import { RowsTable } from "./parts";

function Head({ title, view, onClose }: { title: string; view: DashboardView; onClose: () => void }) {
  const { t } = useSalesLocale();
  return (
    <div className="dash-dh">
      <div>
        <h2>{title}</h2>
        <p className="muted small">{t(viewText(view))}</p>
      </div>
      <button type="button" className="dash-x" aria-label={t("Close")} onClick={onClose}>
        <Icon k="x" size={18} />
      </button>
    </div>
  );
}

export function DetailsDialog({
  token,
  filters,
  view,
  kind,
  title,
  against,
  onClose,
  onProblem,
}: {
  token: string;
  filters: Filters;
  view: DashboardView;
  kind: TableKind;
  title: string;
  against: string | null;
  onClose: () => void;
  /** Access was lost: the page must drop its figures too. */
  onProblem: (p: Problem) => void;
}) {
  const { language, t } = useSalesLocale();
  const [by, setBy] = useState<{ sort: string; order: "asc" | "desc" }>({ sort: "net_sales", order: "desc" });
  const [page, setPage] = useState(1);
  const [data, setData] = useState<Details | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [busy, setBusy] = useState(true);
  const [tries, setTries] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setBusy(true);
    setProblem(null);
    dashboard.details(token, filters, { kind, ...by, page }, controller.signal).then(
      (d) => {
        if (controller.signal.aborted) return;
        setData(d);
        setBusy(false);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        const p = problemOf(err);
        setBusy(false);
        setProblem(p);
        if (p.kind !== "unavailable") {
          setData(null);
          onProblem(p);
        }
      },
    );
    return () => controller.abort();
  }, [token, filters, kind, by, page, tries, onProblem]);
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  return (
    <Modal label={title} onClose={onClose} wide>
      <div {...language} className="eaios-dash" aria-busy={busy}>
        <Head title={title} view={view} onClose={onClose} />
        {problem ? (
          <p className="dash-note crit" role="alert">
            {t(problem.message)}{" "}
            {problem.kind === "unavailable" ? (
              <button type="button" className="linklike" onClick={() => setTries((t) => t + 1)}>
                {t("Try again")}
              </button>
            ) : null}
          </p>
        ) : null}
        {data ? (
          <RowsTable
            kind={kind}
            products={data.products}
            days={data.days}
            currency={data.scope.currency}
            against={against}
            sort={by}
            onSort={(key) => {
              setBy((now) => nextSort(now, key));
              setPage(1);
            }}
            label={title}
          />
        ) : !problem ? (
          <p className="muted" role="status">
            {t("Loading…")}
          </p>
        ) : null}
        {data ? (
          <div className="dash-pages">
            <span className="muted small" role="status">
              {data.total === 0
                ? t("No rows")
                : `${(data.page - 1) * data.page_size + 1}–${Math.min(data.total, data.page * data.page_size)} of ${exact(String(data.total))}`}
            </span>
            <span className="grow" />
            <button type="button" className="btn sm" disabled={busy || page <= 1} onClick={() => setPage((p) => p - 1)}>
              {t("Previous")}
            </button>
            <button type="button" className="btn sm" disabled={busy || page >= pages} onClick={() => setPage((p) => p + 1)}>
              {t("Next")}
            </button>
          </div>
        ) : null}
      </div>
    </Modal>
  );
}

export function EvidenceDialog({
  token,
  filters,
  view,
  onClose,
  onProblem,
}: {
  token: string;
  filters: Filters;
  view: DashboardView;
  onClose: () => void;
  onProblem: (p: Problem) => void;
}) {
  const { language, t } = useSalesLocale();
  const [data, setData] = useState<Evidence | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [tries, setTries] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setProblem(null);
    dashboard.evidence(token, filters, controller.signal).then(
      (d) => {
        if (!controller.signal.aborted) setData(d);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        const p = problemOf(err);
        setProblem(p);
        if (p.kind !== "unavailable") onProblem(p);
      },
    );
    return () => controller.abort();
  }, [token, filters, tries, onProblem]);
  return (
    <Modal label={t("Evidence for this view")} onClose={onClose} wide>
      <div {...language} className="eaios-dash" aria-busy={!data && !problem}>
        <Head title={t("Evidence for this view")} view={view} onClose={onClose} />
        {problem ? (
          <p className="dash-note crit" role="alert">
            {t(problem.message)}{" "}
            {problem.kind === "unavailable" ? (
              <button type="button" className="linklike" onClick={() => setTries((t) => t + 1)}>
                {t("Try again")}
              </button>
            ) : null}
          </p>
        ) : !data ? (
          <p className="muted" role="status">
            {t("Reading the evidence again…")}
          </p>
        ) : (
          <EvidenceBody data={data} />
        )}
      </div>
    </Modal>
  );
}

function EvidenceBody({ data }: { data: Evidence }) {
  const { t } = useSalesLocale();
  const { scope } = data;
  const rows: [string, string][] = [
    ["Source", data.source.name],
    ["Measured", data.source.basis],
    ["Period", rangeText(scope.period.start, scope.period.end)],
    ["Compared with", scope.comparison ? rangeText(scope.comparison.start, scope.comparison.end) : (scope.comparison_reason ?? "Nothing")],
    ["Region", scope.region?.label ?? t("All regions")],
    ["Currency", scope.currency],
    ["Data covers", `${dayText(data.coverage.first)} to ${t(dayText(data.coverage.last))}`],
    ...(data.source.uploads.length ? ([["Uploaded files in this period", data.source.uploads.join(", ")]] as [string, string][]) : []),
    ["Read at", new Date(data.fetched_at).toLocaleString()],
  ];
  return (
    <div className="dash-ev">
      {data.insight ? (
        <section>
          <h3>{t(data.insight.headline)}</h3>
          <p>{t(data.insight.text)}</p>
          <table>
            <tbody>
              {data.insight.figures.map((f) => (
                <tr key={f.label}>
                  <td>{t(f.label)}</td>
                  <td className="n">{f.value}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">{t(data.insight.method)}</p>
        </section>
      ) : null}
      <section>
        <h3>{t("Figures")}</h3>
        <table>
          <thead>
            <tr>
              <th scope="col">{t("Figure")}</th>
              <th scope="col" className="n">{t("This period")}</th>
              <th scope="col" className="n">{t("Comparison")}</th>
            </tr>
          </thead>
          <tbody>
            {data.figures.map((m) => (
              <tr key={m.key}>
                <td>{t(m.label)}</td>
                <td className="n">{metricText(m, scope.currency).full}</td>
                <td className="n">{metricText({ ...m, value: m.change.previous }, scope.currency).full}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section>
        <h3>{t("Scope and source")}</h3>
        <dl>
          {rows.map(([k, v]) => (
            <div key={k}>
              <dt>{t(k)}</dt>
              <dd dir="auto">{k === "Uploaded files in this period" ? v : t(v)}</dd>
            </div>
          ))}
        </dl>
      </section>
      <section>
        <h3>{t("Checks")}</h3>
        <ul>
          {data.checks.map((c) => (
            <li key={c.name}>
              <b className={c.passed ? "ok" : "crit"}>{c.passed ? "✓" : "✕"}</b> {t(c.name)}
              <small className="muted"> {t(c.detail)}</small>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h3>{t("Definitions")}</h3>
        <ul>
          {data.definitions.map((d) => (
            <li key={d}>{t(d)}</li>
          ))}
        </ul>
      </section>
      <details>
        <summary>{t("Queries")} ({data.queries.length})</summary>
        {data.queries.map((q) => (
          <div key={q.name}>
            <p className="small">
              <b>{q.name}</b> <span className="muted">· {q.row_count} rows</span>
            </p>
            <pre dir="ltr">{q.sql}</pre>
          </div>
        ))}
      </details>
    </div>
  );
}
