import { useSalesLocale } from "../useSalesLocale";
/**
 * Sales overview (docs/contracts/dashboard.md): the figures of the verified sales data this
 * account may read, for one period, region and currency. The server chooses the default
 * period, checks access on every request and sends one consistent snapshot; this page only
 * shows it. It is mounted while it is open, so nothing is kept after leaving, signing out or
 * losing access; the chosen filters live in ChatPage for the session.
 */
import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import {
  askedFilters,
  dashboard,
  dayText,
  problemOf,
  shortPeriod,
  shownFilters,
  viewOf,
  type DashboardView,
  type Filters,
  type Problem,
  type SalesDashboard,
} from "../dashboard";
import { limitNote } from "../questionLimit";
import { isArabic } from "../shell/text";
import { useToast } from "../shell/toast";
import { Icon } from "../shell/ui";
import { DetailsDialog, EvidenceDialog } from "./Dialogs";
import { CurrencyFilter, DateFilter, RegionFilter } from "./Filters";
import { BreakdownPanel, InsightPanel, Metrics, TopPanel } from "./parts";
import { SalesChart } from "./SalesChart";

export function DashboardPanel({
  refreshedAt,
  token,
  filters,
  onFilters,
  draft,
  onDraft,
  sendable,
  onAsk,
  onInvestigate,
  onSessionEnded,
  picker,
}: {
  refreshedAt?: string;
  token: string;
  filters: Filters;
  onFilters: (f: Filters) => void;
  draft: string;
  onDraft: (text: string) => void;
  /** False while the model is offline: the figures stay, only questions wait. */
  sendable: boolean;
  onAsk: (question: string, view: DashboardView) => void;
  onInvestigate: (question: string, view: DashboardView) => void;
  onSessionEnded: () => void;
  picker: ReactNode;
}) {
  const { ar, language, toggle, t } = useSalesLocale();
  const toast = useToast();
  const [data, setData] = useState<SalesDashboard | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [busy, setBusy] = useState(true);
  const [tries, setTries] = useState(0);
  const [open, setOpen] = useState<"details" | "evidence" | null>(null);
  const [exporting, setExporting] = useState(false);

  // Any refusal drops the figures on screen (a refused filter can mean its data is no
  // longer readable); a failed request only says so.
  const onProblem = useCallback(
    (p: Problem) => {
      if (p.kind === "session") onSessionEnded();
      if (p.kind !== "unavailable") {
        setData(null);
        setOpen(null);
      }
      setProblem(p);
    },
    [onSessionEnded],
  );

  useEffect(() => {
    const controller = new AbortController(); // a newer choice cancels the one before it
    setBusy(true);
    setProblem(null);
    dashboard.overview(token, filters, controller.signal).then(
      (d) => {
        if (controller.signal.aborted) return;
        setData(d);
        setBusy(false);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setBusy(false);
        onProblem(problemOf(err));
      },
    );
    return () => controller.abort();
  }, [token, filters, tries, onProblem, refreshedAt]);

  const scope = data?.scope ?? null;
  const shown = useMemo(() => (scope ? shownFilters(scope) : filters), [scope, filters]);
  const asked = scope ? askedFilters(scope) : filters;
  const view = data ? viewOf(data) : null;
  const current = scope ? t(shortPeriod(scope.period, scope.comparison)) : "";
  const against = scope?.comparison ? t(shortPeriod(scope.comparison, scope.period)) : null;
  const restricted = problem?.kind === "restricted" || problem?.kind === "off";

  const change = (next: Partial<Filters>) => onFilters({ ...asked, ...next });

  const exportCsv = async () => {
    setExporting(true);
    try {
      const { blob, filename } = await dashboard.exportCsv(token, shown, scope?.partial);
      const href = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = href;
      link.download = filename;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(href), 10_000);
      toast(t("Sales overview exported"));
    } catch (err) {
      const p = problemOf(err);
      // Refused filters may be those of an earlier view; the page's own reads judge the
      // present one. Lost access always clears the page.
      if (p.kind === "unavailable" || p.kind === "filter") toast(`Not exported: ${p.message}`);
      else onProblem(p);
    } finally {
      setExporting(false);
    }
  };

  const ready = data?.status === "ready" || data?.status === "empty";
  return (
    <div {...language} className="eaios-dash page" aria-busy={busy}>
      <header className="dash-top">
        <div className="dash-title">
          <div className="dash-language"><h1>{t("Sales overview")}</h1><button type="button" className="linklike small" lang={ar ? "en" : "ar"} onClick={toggle}>{ar ? "English" : "العربية"}</button></div>
          {data ? (
            <p>
              <span>{data.tenant}</span>
              <span className="slash">/</span>
              <span className="dot">{t(scope?.region?.label ?? "All regions")}</span>
              <span className="dot">
                {t("Updated")}{" "}
                <time dateTime={data.fetched_at} title={new Date(data.fetched_at).toLocaleString()}>
                  {new Date(data.fetched_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}
                </time>
              </span>
              {data.coverage ? (
                <span className="dot" title={t(data.coverage.message)}>
                  {t("Data to")} {t(dayText(data.coverage.last))}
                </span>
              ) : null}
            </p>
          ) : (
            <p role="status">{restricted ? t("Limited by your access") : busy ? t("Loading…") : t("Not loaded")}</p>
          )}
        </div>
        {data ? (
          <div className="dash-controls" role="group" aria-label={t("Filters")}>
            {data.options.regions.length || scope?.region ? (
              <RegionFilter regions={data.options.regions} value={scope?.region ?? null} onChange={(region) => change({ region: region ?? undefined })} />
            ) : null}
            {data.options.currencies.length > 1 && scope ? (
              <CurrencyFilter currencies={data.options.currencies} value={scope.currency} onChange={(currency) => change({ currency })} />
            ) : null}
            <DateFilter period={scope?.period ?? null} months={data.options.months} coverage={data.coverage} onChange={(start, end) => change({ start, end })} />
            <button type="button" className="dash-pill round" aria-label={t("Read the figures again")} title={t("Read the figures again")} disabled={busy} onClick={() => setTries((t) => t + 1)}>
              <Icon k="redo" size={17} />
            </button>
            <button type="button" className="dash-pill round" aria-label={t("Export this view as CSV")} title={t("Export this view as CSV")} disabled={!ready || exporting} aria-busy={exporting} onClick={() => void exportCsv()}>
              <Icon k="download" size={17} />
            </button>
          </div>
        ) : null}
      </header>

      {restricted ? (
        <div className="dash-card dash-state">
          <Icon k="lock" size={22} />
          <h2>{problem.kind === "off" ? t("Sales reports are turned off") : t("You do not have access to sales figures")}</h2>
          <p>
            {problem.kind === "off"
              ? t("The sales reports pack is not enabled for your organization.")
              : t("Ask an administrator if you need them. The rest of the assistant works as before.")}
          </p>
        </div>
      ) : problem ? (
        <div className="dash-alert" role="alert">
          <span>{t(problem.message)}</span>
          {problem.kind === "filter" ? (
            <button type="button" className="btn sm" onClick={() => onFilters({})}>
              {t("Use the default period")}
            </button>
          ) : (
            <button type="button" className="btn sm" onClick={() => setTries((t) => t + 1)}>
              {t("Try again")}
            </button>
          )}
        </div>
      ) : null}

      {!data && !problem ? <Skeleton /> : null}
      {data && !restricted ? (
        <div className={`dash-body${busy ? " stale" : ""}`}>
          {data.message ? (
            <p className="dash-alert quiet" role="status">
              <span>{t(data.message)}</span>
              {data.status !== "ready" && data.status !== "no_data" && Object.keys(filters).length ? (
                <button type="button" className="btn sm" onClick={() => onFilters({})}>
                  {t("Use the default period")}
                </button>
              ) : null}
            </p>
          ) : null}
          {scope?.partial ? (
            <p className="dash-alert quiet">
              <span>
                {ar ? "الفترة جزئية. تغطي الأرقام " : "Partial period: figures cover "}{t(scope.period.label)}
                {scope.asked ? ar ? ` من الفترة المطلوبة ${t(scope.asked.label)}` : ` of the ${scope.asked.label} you asked for` : ""}.
              </span>
            </p>
          ) : null}
          {data.notices.map((n) => (
            <p key={n} className="dash-alert quiet">
              <span>{t(n)}</span>
            </p>
          ))}
          {scope && data.metrics.length ? <Metrics metrics={data.metrics} currency={scope.currency} against={against} /> : null}
          {scope && !scope.comparison && scope.comparison_reason && data.metrics.length ? <p className="dash-note">{t(scope.comparison_reason)}</p> : null}
          {scope && (data.series || data.breakdown) ? (
            <div className="dash-row r1">
              {data.series ? (
                <section className="dash-card" aria-label={data.series.title}>
                  <SalesChart series={data.series} currency={scope.currency} current={current} previous={against} />
                </section>
              ) : null}
              {data.breakdown ? (
                <section className="dash-card" aria-label={data.breakdown.title}>
                  <BreakdownPanel data={data.breakdown} currency={scope.currency} region={scope.region?.value ?? null} onRegion={(r) => change({ region: r ?? undefined })} />
                </section>
              ) : null}
            </div>
          ) : null}
          {scope && data.table ? (
            <div className="dash-row r2">
              <section className="dash-card" aria-label={data.table.title}>
                <TopPanel table={data.table} currency={scope.currency} against={against} onAll={() => setOpen("details")} />
              </section>
              <section className="dash-card" aria-label={t("Data insight")}>
                <InsightPanel
                  insight={data.insight}
                  source="Company sales data"
                  onEvidence={() => setOpen("evidence")}
                  onInvestigate={(q) => view && onInvestigate(q, view)}
                />
              </section>
            </div>
          ) : null}
        </div>
      ) : null}
      {data && view && ready ? (
        <AskBar draft={draft} onDraft={onDraft} sendable={sendable} disabled={busy || Boolean(problem)} onAsk={(q) => onAsk(q, view)} picker={picker} />
      ) : null}

      {open === "details" && data?.table && view ? (
        <DetailsDialog
          key={JSON.stringify([view, data.table.kind])} // another period or list starts empty
          token={token}
          filters={shown}
          view={view}
          kind={data.table.kind}
          title={data.table.kind === "products" ? t("All products") : t("All sales days")}
          against={against}
          onClose={() => setOpen(null)}
          onProblem={onProblem}
        />
      ) : null}
      {open === "evidence" && view ? (
        <EvidenceDialog key={JSON.stringify(view)} token={token} filters={shown} view={view} onClose={() => setOpen(null)} onProblem={onProblem} />
      ) : null}
    </div>
  );
}

function Skeleton() {
  const { t } = useSalesLocale();
  return (
    <div className="dash-skel" role="status" aria-label={t("Loading the sales overview")}>
      <div className="dash-card k" />
      <div className="dash-row r1">
        <div className="dash-card c" />
        <div className="dash-card c" />
      </div>
      <div className="dash-row r2">
        <div className="dash-card t" />
        <div className="dash-card t" />
      </div>
    </div>
  );
}

/** One line: the question goes to a new chat limited to the view above it. */
function AskBar({
  draft,
  onDraft,
  sendable,
  disabled,
  onAsk,
  picker,
}: {
  draft: string;
  onDraft: (text: string) => void;
  sendable: boolean;
  disabled: boolean;
  onAsk: (question: string) => void;
  picker: ReactNode;
}) {
  const { t } = useSalesLocale();
  const limit = limitNote(draft);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (draft.trim() && sendable && !disabled && !limit?.over) onAsk(draft);
  };
  return (
    <div className="dash-ask">
      <form onSubmit={submit}>
        {picker}
        <input
          value={draft}
          dir={isArabic(draft) ? "rtl" : "auto"}
          placeholder={t("Ask about this data…")}
          aria-label={t("Ask about this data")}
          autoComplete="off"
          aria-invalid={limit?.over || undefined}
          onChange={(e) => onDraft(e.target.value)}
        />
        <button type="submit" className="send" aria-label={t("Ask")} title={t("Ask")} disabled={!draft.trim() || !sendable || disabled || limit?.over}>
          <Icon k="send" size={19} />
        </button>
      </form>
      {limit ? <p className={`dash-note${limit.over ? " crit" : ""}`}>{limit.text}</p> : null}
      {!sendable ? (
        <p className="dash-note" role="status">
          {t("Questions need the model, which is not connected. The figures above do not use it.")}
        </p>
      ) : null}
    </div>
  );
}
