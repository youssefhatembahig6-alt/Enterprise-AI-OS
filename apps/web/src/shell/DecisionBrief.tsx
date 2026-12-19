/**
 * PR 1: the decision brief of a consultant run, in the order the contract fixes:
 * recommendation, objective, supporting facts, alternatives, financial impact, risks,
 * counterarguments, assumptions (editable, then recalculated on the server), missing
 * information, next steps, what would change the recommendation, evidence.
 *
 * Every line carries its kind: a verified fact is an exact quote or a verified query, a
 * calculation shows its inputs and formula, an assumption is the employee's own figure and
 * a recommendation is always labelled as judgment.
 */

import { desktop } from "../desktop";
import { linkMessage, type LinkResult } from "../evidenceLink";
import { useState, type ReactNode } from "react";

import {
  aspectLabel,
  authorityNote,
  citationFor,
  inputSourceText,
  constraintRole,
  feasibilityLabel,
  feasibilityOf,
  kindLabel,
  localized,
  parseAmount,
  sourceLabel,
  statusLabel,
  verificationLabel,
  type DecisionBrief as Brief,
  type Statement,
} from "../consultant";

export function DecisionBrief({
  brief,
  originalQuestion,
  cite,
  ar,
  onRecalculate,
  openEvidence,
}: {
  brief: Brief;
  originalQuestion?: string;
  /** Re-check one live connector record with the server before its link opens. */
  openEvidence?: (id: string, provider: string) => Promise<LinkResult>;
  /** A citation button for a citation id (opens the exact passage in the sources panel). */
  cite: (citationId: string) => ReactNode;
  ar: boolean;
  /** Re-run with changed assumptions; absent on a replayed or unpublished brief. */
  onRecalculate?: (changes: { id: string; value: string }[]) => Promise<string | null>;
}) {
  const [feedback, setFeedback] = useState<Record<string, string>>({});
  const arabic = Boolean(brief.arabic);
  const t = (path: (string | number)[], english: string) => localized(brief, path, english);
  const status = statusLabel(brief.status, ar);
  const refs = (s: Statement) =>
    s.evidence_ids.map((id) => {
      const c = citationFor(brief, id);
      return c ? <span key={id}>{cite(c)}</span> : null;
    });
  const line = (key: string | (string | number)[], s: Statement, i: number) => (
    <li key={`${String(key)}-${i}`}>
      <span className={`kind k-${s.kind}`}>{kindLabel(s.kind, ar)}</span>{" "}
      {s.aspect ? <span className="chip small">{aspectLabel(s.aspect, ar)}</span> : null}{" "}
      <span dir={s.kind === "verified_fact" ? "auto" : undefined}>
        {s.kind === "verified_fact" ? s.text : t([...(Array.isArray(key) ? key : [key]), i, "text"], s.text)}
      </span>{" "}
      {refs(s)}
    </li>
  );
  const section = (title: string, titleAr: string, body: ReactNode, show = true) =>
    show ? (
      <section className="db-sec">
        <h4>{ar ? titleAr : title}</h4>
        {body}
      </section>
    ) : null;

  if (brief.status === "clarify") {
    return (
      <div className="decision-brief" dir={ar ? "rtl" : "ltr"}>
        <div className="db-head">
          <span className={`chip ${status.tone}`}>{status.text}</span>
        </div>
        <p dir="auto">{t(["clarification"], brief.clarification ?? "")}</p>
      </div>
    );
  }

  return (
    <div className="decision-brief" dir={ar && arabic ? "rtl" : "ltr"}>
      <div className="db-head">
        <span className={`chip ${status.tone}`}>{status.text}</span>
        {brief.recommendation ? (
          <span className="chip" title={ar ? "التوصية تقدير وليست حقيقة موثقة" : "A recommendation is judgment, never a verified fact"}>
            {kindLabel(brief.recommendation.kind, ar)}
          </span>
        ) : null}
        <span className="muted small">{ar ? `حتى ${brief.as_of}` : `As of ${brief.as_of}`}</span>
      </div>

      {brief.recommendation ? (
        <p className="db-rec" dir="auto">
          {t(["recommendation", "text"], brief.recommendation.text)}
        </p>
      ) : null}
      <p className="muted small" dir="auto">
        <b>{ar ? "الهدف: " : "Objective: "}</b>
        {t(["objective"], originalQuestion ?? brief.objective)}
      </p>

      {section("Supporting facts", "الحقائق الداعمة",
        <ul className="db-list">{brief.facts.map((s, i) => line("facts", s, i))}</ul>,
        brief.facts.length > 0)}

      {section("Alternatives", "البدائل",
        <div className="tw">
          <table className="db-table">
            <thead>
              <tr>
                <th>{ar ? "البديل" : "Option"}</th>
                <th>{ar ? "التكلفة" : "Cost"}</th>
                <th>{ar ? "الميزانية" : "Budget"}</th>
                <th>{ar ? "السبب" : "Why"}</th>
              </tr>
            </thead>
            <tbody>
              {brief.options.map((o, i) => {
                const f = feasibilityLabel(feasibilityOf(o), ar);
                return (
                  <tr key={o.name} className={o.preferred ? "pref" : undefined} aria-current={o.preferred || undefined}>
                    <td dir="auto">
                      {t(["options", i, "name"], o.name)}
                      {o.preferred ? <span className="chip ok small">{ar ? "المفضل" : "Preferred"}</span> : null}
                    </td>
                    <td className="n" dir="ltr">{o.cost ?? "—"}</td>
                    <td><span className={`chip small ${f.tone}`}>{f.text}</span></td>
                    <td dir="auto">{o.reason ? t(["options", i, "reason"], o.reason) : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>,
        brief.options.length > 0)}

      {brief.options.some((o) => o.tradeoffs.length > 0)
        ? section("Trade-offs by option", "المزايا والعيوب لكل بديل",
            <div className="db-tradeoffs">
              {brief.options.map((o, i) =>
                o.tradeoffs.length ? (
                  <div key={o.name}>
                    <h5 dir="auto">{t(["options", i, "name"], o.name)}</h5>
                    <ul className="db-list">{o.tradeoffs.map((s, j) => line(["options", i, "tradeoffs"], s, j))}</ul>
                  </div>
                ) : null,
              )}
            </div>)
        : null}

      {section("Budgets", "الميزانيات",
        <ul className="db-list">
          {(brief.constraints ?? []).map((c) => {
            const cid = c.ref ? citationFor(brief, c.ref) : null;
            return (
              <li key={c.role}>
                <span className={`chip small ${c.role === "hypothetical" ? "warn" : "ok"}`}>{constraintRole(c.role, ar)}</span>{" "}
                <span dir="ltr">{c.shown}</span> {cid ? cite(cid) : null}
              </li>
            );
          })}
        </ul>,
        (brief.constraints ?? []).length > 0)}

      {section("Scenarios (not the company's budget)", "سيناريوهات (ليست ميزانية الشركة)",
        <ul className="db-list">{(brief.scenarios ?? []).map((s, i) => line("scenarios", s, i))}</ul>,
        (brief.scenarios ?? []).length > 0)}

      {section("Calculations", "الحسابات",
        <ul className="db-list">
          {brief.calculations.map((c, i) => (
            <li key={c.id}>
              <details>
                <summary>
                  <span className="kind k-calculated">{kindLabel("calculated", ar)}</span>{" "}
                  {t(["calculations", i, "label"], c.label)}
                  {c.notes.includes("scenario") ? (
                    <span className="muted small"> · {ar ? "سيناريو فقط" : "scenario only"}</span>
                  ) : null}
                </summary>
                <div className="db-calc" dir="ltr">
                  <div><b>Formula:</b> <code>{c.formula}</code></div>
                  <ul>
                    {c.inputs.map((input) => {
                      const cid = citationFor(brief, input.ref);
                      return (
                        <li key={input.label + (input.ref ?? "")}>
                          {input.label}: {input.shown}{" "}
                          <span className="muted small">({inputSourceText(input.ref)})</span>{" "}
                          {cid ? cite(cid) : null}
                        </li>
                      );
                    })}
                  </ul>
                  <div><b>Result:</b> {c.shown}</div>
                  <div className="muted small">Rounding: {c.rounding}</div>
                  {c.notes.map((n) => (
                    <div key={n} className="muted small">{n}</div>
                  ))}
                </div>
              </details>
            </li>
          ))}
        </ul>,
        brief.calculations.length > 0)}

      {section("Risks and limitations", "المخاطر والقيود",
        <ul className="db-list">{brief.risks.map((s, i) => line("risks", s, i))}</ul>,
        brief.risks.length > 0)}
      {section("Counterarguments", "الحجج المضادة",
        <ul className="db-list">{brief.counterarguments.map((s, i) => line("counterarguments", s, i))}</ul>,
        brief.counterarguments.length > 0)}
      {section("Conflicts in the evidence", "تعارضات في الأدلة",
        <ul className="db-list">
          {brief.conflicts.map((c, i) => (
            <li key={i}>{t(["conflicts", i, "text"], c.text)}</li>
          ))}
        </ul>,
        brief.conflicts.length > 0)}

      {section("Your assumptions", "افتراضاتك",
        <Assumptions brief={brief} ar={ar} onRecalculate={onRecalculate} />,
        brief.assumptions.length > 0)}

      {section("Missing information", "المعلومات الناقصة",
        <ul className="db-list">
          {brief.missing.map((m, i) => (
            <li key={i}>
              <span className="kind k-missing">{kindLabel("missing", ar)}</span> {t(["missing", i], m)}
            </li>
          ))}
        </ul>,
        brief.missing.length > 0)}
      {section("Next steps", "الخطوات التالية",
        <ul className="db-list">{brief.next_steps.map((s, i) => line("next_steps", s, i))}</ul>,
        brief.next_steps.length > 0)}
      {section("What would change this recommendation", "ما الذي قد يغيّر هذه التوصية",
        <ul className="db-list">{brief.reconsider_if.map((s, i) => line("reconsider_if", s, i))}</ul>,
        brief.reconsider_if.length > 0)}

      {section("Evidence", "الأدلة",
        <details>
          <summary>
            {ar ? `${brief.evidence.length} عنصر` : `${brief.evidence.length} item${brief.evidence.length === 1 ? "" : "s"}`}
            {" · "}
            {brief.coverage
              .filter((c) => c.state !== "not_requested")
              .map((c) => `${c.source.replace("_", " ")}: ${c.state}`)
              .join(", ")}
          </summary>
          <ul className="db-list db-evidence" dir="ltr">
            {brief.evidence.map((e) => (
              <li key={e.id}>
                <b>{e.id}</b> {e.title}
                {e.citation_id ? <> {cite(e.citation_id)}</> : null}
                {e.facts?.integration_evidence && openEvidence ? (
                  <>
                    <button type="button" className="btn sm" onClick={async () => {
                      const result = await openEvidence(e.facts.integration_evidence ?? "", e.source_type);
                      setFeedback(prev => ({ ...prev, [e.id]: linkMessage(result, ar) }));
                    }}>
                      {e.source_type === "odoo" ? (ar ? "تحقق من السجل" : "Check record")
                        : e.source_type === "web_search" && desktop() ? (ar ? "نسخ الرابط" : "Copy public link")
                        : (ar ? "تحقق وافتح" : "Check and open")}
                    </button>
                    <span role="status">{feedback[e.id]}</span>
                  </>
                ) : null}
                <span className="muted small">
                  {" "}
                  · {sourceLabel(e.source_type, ar)} · {verificationLabel(e.verification, ar)}
                  {e.completeness === "partial" ? (ar ? " · جزئي" : " · partial read") : ""}
                  {e.effective_date ? ` · effective ${e.effective_date}` : ""}
                  {e.freshness === "stale" ? " · stale" : ""}
                  {e.nature === "target" ? " · target, not an achieved result" : ""}
                  {authorityNote(e.status, ar) ? ` · ${authorityNote(e.status, ar)}` : ""}
                </span>
                {e.quote ? <blockquote dir="auto">{e.quote}</blockquote> : null}
              </li>
            ))}
          </ul>
        </details>)}

      {arabic ? (
        <p className="muted small" dir="rtl" lang="ar">
          ترجمة آلية لنص التحليل. الاقتباسات تبقى بلغتها الأصلية وهي المرجع.
        </p>
      ) : null}
      <p className="muted small">
        {ar
          ? "استشاري للقراءة فقط: لا يرسل رسائل ولا يغيّر السجلات ولا يعتمد أي قرار."
          : "Advisory and read-only: it sends nothing, changes no records and approves nothing."}
      </p>
    </div>
  );
}

function Assumptions({
  brief,
  ar,
  onRecalculate,
}: {
  brief: Brief;
  ar: boolean;
  onRecalculate?: (changes: { id: string; value: string }[]) => Promise<string | null>;
}) {
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const changed = brief.assumptions
    .filter((a) => values[a.id] !== undefined && values[a.id] !== a.value)
    .map((a) => ({ id: a.id, value: parseAmount(values[a.id] ?? "") }));
  const invalid = changed.some((c) => c.value === null);
  const submit = async () => {
    if (!onRecalculate || invalid || !changed.length) return;
    setBusy(true);
    setError(null);
    const failure = await onRecalculate(changed as { id: string; value: string }[]);
    setBusy(false);
    if (failure) setError(failure);
    else setValues({});
  };
  return (
    <form
      className="db-assume"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <ul className="db-list">
        {brief.assumptions.map((a, i) => (
          <li key={a.id}>
            <span className="kind k-user_assumption">{kindLabel("user_assumption", ar)}</span>{" "}
            <label htmlFor={`as-${a.id}`} dir="auto">{localized(brief, ["assumptions", i, "label"], a.label)}</label>
            {onRecalculate ? (
              <input
                id={`as-${a.id}`}
                inputMode="decimal"
                dir="ltr"
                value={values[a.id] ?? a.value}
                aria-invalid={values[a.id] !== undefined && parseAmount(values[a.id] ?? "") === null}
                onChange={(e) => setValues((v) => ({ ...v, [a.id]: e.target.value }))}
              />
            ) : (
              <span dir="ltr"> {a.value}</span>
            )}{" "}
            {a.currency ? <span className="muted small">{a.currency}</span> : null}
          </li>
        ))}
      </ul>
      {onRecalculate ? (
        <button type="submit" className="db-recalc" disabled={busy || invalid || !changed.length}>
          {busy ? (ar ? "جارٍ إعادة الحساب…" : "Recalculating…") : ar ? "إعادة الحساب" : "Recalculate"}
        </button>
      ) : null}
      {invalid ? <span className="muted small" role="alert"> {ar ? "أدخل رقمًا صحيحًا." : "Enter a number."}</span> : null}
      {error ? <span className="muted small" role="alert"> {error}</span> : null}
    </form>
  );
}
