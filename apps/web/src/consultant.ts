/**
 * PR 1 AI Business Consultant: the decision brief a consultant run publishes
 * (docs/contracts/reports.md, "Consultant mode"), the structured input the composer may
 * send, and the recalculation call. Pure helpers, so they also run under node:test.
 */

export type InternalSource = "documents" | "policies" | "sales_reports";
/** Live business sources (PRs 3-6): read only when selected, with your own access. */
export type LiveSource = "google_docs" | "odoo" | "jira" | "slack" | "web_search";
export type ConsultantSource = InternalSource | LiveSource;

export const CONSULTANT_SOURCES: { key: InternalSource; label: string; labelAr: string }[] = [
  { key: "documents", label: "Company documents", labelAr: "مستندات الشركة" },
  { key: "policies", label: "Policies", labelAr: "السياسات" },
  { key: "sales_reports", label: "Verified sales reports", labelAr: "تقارير المبيعات الموثقة" },
];

export const LIVE_SOURCES: { key: LiveSource; label: string; labelAr: string; hint: string }[] = [
  { key: "google_docs", label: "Google Docs", labelAr: "مستندات Google", hint: "Your selected documents" },
  { key: "odoo", label: "Odoo", labelAr: "Odoo", hint: "Records you can access" },
  { key: "jira", label: "Jira Cloud", labelAr: "Jira", hint: "Project issues" },
  { key: "slack", label: "Slack", labelAr: "Slack", hint: "One channel, last 7 days" },
  { key: "web_search", label: "Web search", labelAr: "البحث على الويب", hint: "Only an approved query" },
];

/** Where a piece of brief evidence came from, in plain words. */
export function sourceLabel(source: string, ar: boolean): string {
  const live = LIVE_SOURCES.find((s) => s.key === source);
  if (live) return ar ? live.labelAr : live.label;
  const fixed: Record<string, [string, string]> = {
    document: ["Company document", "مستند الشركة"],
    policy: ["Policy", "سياسة"],
    sql_report: ["Verified sales report", "تقرير مبيعات موثق"],
    user_assumption: ["Your figure", "رقمك"],
  };
  const pair = fixed[source];
  return pair ? (ar ? pair[1] : pair[0]) : source.replace(/_/g, " ");
}

/** How a piece of evidence was obtained. Conversation and search results are signals, not proof. */
export function verificationLabel(v: Evidence["verification"], ar: boolean): string {
  const labels: Record<Evidence["verification"], [string, string]> = {
    exact_quote: ["exact quote", "اقتباس حرفي"],
    verified_query: ["verified query", "استعلام موثق"],
    user_supplied: ["your figure", "رقمك"],
    provider_record: ["live record, read with your access", "سجل مباشر بصلاحياتك"],
    conversation: ["conversation: a signal, not an approval", "محادثة: مؤشر وليست موافقة"],
    public_lead: ["public search result: page not read, not verified", "نتيجة بحث عامة: لم تُقرأ الصفحة ولم يُتحقق منها"],
  };
  const pair = labels[v] ?? [v, v];
  return ar ? pair[1] : pair[0];
}

export interface ConsultantInput {
  alternatives?: string[];
  constraints?: string[];
  horizon?: string;
  sources?: ConsultantSource[];
  /** PR 6: the exact public query the employee approved, and the server's single-use
   *  approval for it (spent by this question's one search). */
  web_query?: string;
  web_approval_id?: string;
}

/** A server-issued approval of one exact public web query. Editing the text voids it, and
 *  it expires (10 minutes) or is spent by one search. */
export interface WebApproval {
  query: string;
  approval_id: string;
  expires_at: string;
}

export const WEB_PROVIDER = { name: "Tavily", host: "api.tavily.com", creditsPerQuery: 1 } as const;

/** What the employee approves, word for word. */
export function webApprovalText(query: string): string {
  return `Sends exactly “${query.trim()}” to ${WEB_PROVIDER.name} (${WEB_PROVIDER.host}). ` +
    `Uses ${WEB_PROVIDER.creditsPerQuery} search credit of today’s budget. Nothing else from this chat, your documents or your sources is sent.`;
}

/** The approval still covers this exact text (trimmed, spaces collapsed) and has not expired. */
export function approvalCovers(
  approval: WebApproval | null,
  query: string,
  now: number = Date.now(),
): approval is WebApproval {
  const text = query.trim().split(/\s+/).join(" ");
  return (
    approval !== null &&
    approval.query === text &&
    text.length >= 3 &&
    Date.parse(approval.expires_at) > now
  );
}

/** Why the server refused an approval, in the employee's words. */
export function webRefusal(code: string | undefined): string {
  switch (code) {
    case "query_unsafe":
      return "Not sent: the query names the company, a customer or a person, or holds an amount, link, ID or confidential wording. Rephrase it as a general public question.";
    case "query_check_unavailable":
      return "Not sent: the query could not be checked against the company's private names. Try again later.";
    case "quota_exhausted":
      return "Not sent: today's web search budget is used up.";
    case "user_rate_limited":
      return "Not sent: you have reached this hour's web search limit.";
    case "approval_used":
      return "That approval was already used. Approve the query again.";
    case "query_not_approved":
      return "The approval no longer covers this text. Approve the query again.";
    default:
      return "The query could not be approved. Other sources are unaffected.";
  }
}

export type BriefStatus = "recommend" | "conditional" | "insufficient_evidence" | "clarify";
export type StatementKind =
  | "verified_fact"
  | "calculated"
  | "user_assumption"
  | "model_judgment"
  | "rule_judgment"
  | "missing";

export type Aspect = "advantage" | "disadvantage" | "uncertainty";
export type Feasibility = "feasible" | "infeasible" | "unknown";

export interface Statement {
  text: string;
  kind: StatementKind;
  evidence_ids: string[];
  calculation_ids: string[];
  /** Model points about one option: which side of the trade-off it is on. */
  aspect?: Aspect | null;
}

export interface CalcInput {
  label: string;
  value: string;
  unit: string;
  currency: string | null;
  /** An evidence id ("e3"), an assumption id ("a1"), or null for a fixed value such as
   *  the as-of date of a days-past-due calculation. */
  ref: string | null;
  shown: string;
}

export interface Calculation {
  id: string;
  kind: string;
  label: string;
  formula: string;
  inputs: CalcInput[];
  result: string;
  shown: string;
  unit: string;
  currency: string | null;
  rounding: string;
  notes: string[];
  refs: string[];
}

export interface Assumption {
  id: string;
  label: string;
  value: string;
  unit: string;
  currency: string | null;
  origin: string;
  change: string | null;
  kind: "user_assumption";
}

export interface BriefOption {
  name: string;
  feasible: boolean | null;
  /** Three states: unknown is never shown, or treated, as within the budget. */
  feasibility: Feasibility;
  reason: string | null;
  reason_calc: string | null;
  cost: string | null;
  cost_ref: string | null;
  tradeoffs: Statement[];
  preferred: boolean;
}

export interface Evidence {
  id: string;
  source_type: string;
  title: string;
  citation_id: string | null;
  quote: string | null;
  facts: Record<string, string>;
  effective_date: string | null;
  retrieved_at: string;
  authorization: string;
  completeness: string;
  freshness: "current" | "stale" | "unknown";
  verification: "exact_quote" | "verified_query" | "user_supplied" | "provider_record" | "conversation" | "public_lead";
  status: string;
  nature?: "target" | "actual" | "unknown";
}

/** A budget the brief used. Only the official one (or your figure when no official
 * budget was found) decides; a hypothetical one is a scenario. */
export interface Constraint {
  role: "official" | "assumption" | "hypothetical";
  label: string;
  shown: string;
  ref: string | null;
}

export type DecisionAction =
  | "select"
  | "compare"
  | "replan"
  | "unbudgeted"
  | "seek_approval"
  | "not_permitted"
  | "investigate"
  | "gather"
  | "facts_only";

/** What the question asked for. Only "choice" and "scenario" weigh options. */
export type BriefOperation =
  | "figure"
  | "ranking"
  | "comparison"
  | "policy_check"
  | "choice"
  | "explanation"
  | "scenario"
  | "source_summary"
  | "clarify";

export interface DecisionBrief {
  status: BriefStatus;
  objective: string;
  decision_type: string;
  /** Absent from older briefs, which then read as recommendations. */
  operation?: BriefOperation | null;
  also?: string[];
  as_of: string;
  language: "en" | "ar";
  recommendation: {
    text: string;
    kind: "model_judgment" | "rule_judgment";
    action?: DecisionAction | null;
    basis: string[];
    preferred_option: string | null;
  } | null;
  clarification: string | null;
  facts: Statement[];
  options: BriefOption[];
  calculations: Calculation[];
  financial_impact: string[];
  constraints?: Constraint[];
  scenarios?: Statement[];
  risks: Statement[];
  counterarguments: Statement[];
  assumptions: Assumption[];
  missing: string[];
  next_steps: Statement[];
  reconsider_if: Statement[];
  conflicts: { kind: string; text: string; evidence_ids: string[] }[];
  coverage: SourceCoverage[];
  evidence: Evidence[];
  authored_by: "model" | "rules";
  arabic: Record<string, string> | null;
}

const STATUS: Record<BriefStatus, { en: string; ar: string; tone: "ok" | "warn" | "crit" | "acc" }> = {
  recommend: { en: "Recommendation", ar: "توصية", tone: "ok" },
  conditional: { en: "Conditional recommendation", ar: "توصية مشروطة", tone: "warn" },
  insufficient_evidence: { en: "Insufficient evidence", ar: "الأدلة غير كافية", tone: "crit" },
  clarify: { en: "Needs one detail", ar: "يحتاج إلى توضيح", tone: "acc" },
};

export function statusLabel(status: BriefStatus, ar = false): { text: string; tone: string } {
  const s = STATUS[status];
  return { text: ar ? s.ar : s.en, tone: s.tone };
}

const FACTUAL: readonly (BriefOperation | null | undefined)[] = [
  "figure",
  "ranking",
  "comparison",
  "explanation",
  "source_summary",
];

/** The badge of a whole brief. A total, a ranking or a summary is an answer, not a
 * "conditional recommendation", and a policy no rule settles is unresolved. */
export function briefLabel(
  brief: Pick<DecisionBrief, "status" | "operation" | "recommendation">,
  ar = false,
): { text: string; tone: string } {
  if (brief.status === "conditional") {
    if (FACTUAL.includes(brief.operation)) return { text: ar ? "النتائج" : "Findings", tone: "acc" };
    if (brief.operation === "policy_check" && brief.recommendation?.action === "facts_only")
      return { text: ar ? "غير محسوم" : "Unresolved", tone: "warn" };
  }
  return statusLabel(brief.status, ar);
}

const KINDS: Record<StatementKind, { en: string; ar: string }> = {
  verified_fact: { en: "Verified fact", ar: "حقيقة موثقة" },
  calculated: { en: "Calculated", ar: "محسوب" },
  user_assumption: { en: "Your assumption", ar: "افتراضك" },
  model_judgment: { en: "AI judgment", ar: "تقدير الذكاء الاصطناعي" },
  rule_judgment: { en: "Rule-based judgment", ar: "تقدير وفق القواعد" },
  missing: { en: "Missing", ar: "ناقص" },
};

/** The badge of a statement. Only an exact quote or a verified query is "Verified fact";
 * a recommendation never is. */
export function kindLabel(kind: StatementKind, ar = false): string {
  return ar ? KINDS[kind].ar : KINDS[kind].en;
}

/** A sentence of the brief in Arabic when the server attached a checked translation for
 * that path, otherwise the English sentence. Quotes of documents are never translated. */
export function localized(brief: DecisionBrief, path: (string | number)[], english: string): string {
  if (!brief.arabic) return english;
  return brief.arabic[path.join("/")] ?? english;
}

const FEASIBILITY: Record<Feasibility, { en: string; ar: string; tone: string }> = {
  feasible: { en: "Within budget", ar: "ضمن الميزانية", tone: "ok" },
  infeasible: { en: "Over budget", ar: "يتجاوز الميزانية", tone: "crit" },
  unknown: { en: "Not known", ar: "غير معروف", tone: "warn" },
};

/** An option's budget state. Older briefs carry only ``feasible``. */
export function feasibilityOf(o: Pick<BriefOption, "feasible"> & { feasibility?: Feasibility }): Feasibility {
  if (o.feasibility) return o.feasibility;
  return o.feasible === null ? "unknown" : o.feasible ? "feasible" : "infeasible";
}

export function feasibilityLabel(f: Feasibility, ar = false): { text: string; tone: string } {
  const v = FEASIBILITY[f];
  return { text: ar ? v.ar : v.en, tone: v.tone };
}

const ASPECTS: Record<Aspect, { en: string; ar: string }> = {
  advantage: { en: "Advantage", ar: "ميزة" },
  disadvantage: { en: "Disadvantage", ar: "عيب" },
  uncertainty: { en: "Uncertain", ar: "غير مؤكد" },
};

const AUTHORITY: Record<string, { en: string; ar: string }> = {
  proposed: { en: "proposed, not approved", ar: "مقترح، غير معتمد" },
  pending: { en: "awaiting approval", ar: "بانتظار الاعتماد" },
  draft: { en: "draft", ar: "مسودة" },
  rejected: { en: "rejected", ar: "مرفوض" },
  cancelled: { en: "cancelled", ar: "ملغى" },
  revoked: { en: "revoked or withdrawn", ar: "أُلغي اعتماده" },
  superseded: { en: "superseded", ar: "حلّ محله غيره" },
};

/** A note for evidence whose own status gives no authority; "" when approved or unknown. */
export function authorityNote(status: string, ar = false): string {
  const a = AUTHORITY[status];
  return a ? (ar ? a.ar : a.en) : "";
}

export function aspectLabel(a: Aspect, ar = false): string {
  return ar ? ASPECTS[a].ar : ASPECTS[a].en;
}

const ROLES: Record<Constraint["role"], { en: string; ar: string }> = {
  official: { en: "Used for the decision", ar: "مستخدمة في القرار" },
  assumption: { en: "Your figure, used for the decision", ar: "رقمك، مستخدم في القرار" },
  hypothetical: { en: "Scenario only, not the company's budget", ar: "سيناريو فقط، وليست ميزانية الشركة" },
};

export function constraintRole(role: Constraint["role"], ar = false): string {
  return ar ? ROLES[role].ar : ROLES[role].en;
}

export function citationFor(brief: DecisionBrief, evidenceId: string | null): string | null {
  if (!evidenceId) return null;
  return brief.evidence.find((e) => e.id === evidenceId)?.citation_id ?? null;
}

/** Where a calculation input comes from, as shown beside it. */
export function inputSourceText(ref: string | null, ar = false): string {
  if (!ref) return ar ? "قيمة ثابتة" : "fixed value";
  if (ref.startsWith("a")) return `${ar ? "افتراضك" : "your assumption"} ${ref}`;
  return `${ar ? "دليل" : "evidence"} ${ref}`;
}

/** The numbers a recalculation changes, as the server expects them: plain decimals. */
export function parseAmount(text: string): string | null {
  const cleaned = text.replace(/[,\s]/g, "").replace(/^(USD|EGP|SAR|AED|EUR|GBP)/i, "");
  const m = /^(-?\d+(?:\.\d+)?)([kKmM])?$/.exec(cleaned);
  if (!m || m[1] === undefined) return null;
  const [whole = "0", frac = ""] = m[1].split(".");
  const scale = m[2] ? (m[2].toLowerCase() === "k" ? 3 : 6) : 0;
  if (!scale) return frac ? `${whole}.${frac}` : whole;
  const digits = (frac + "0".repeat(scale)).slice(0, scale);
  const rest = frac.length > scale ? `.${frac.slice(scale)}` : "";
  return `${BigInt(whole + digits).toString()}${rest}`;
}

/** The progress labels the server sends, for the step list's translation. */
export const PROGRESS_AR: Record<string, string> = {
  "Understanding your business decision": "فهم قرارك التجاري",
  "Checking company policies": "مراجعة سياسات الشركة",
  "Retrieving authorized evidence": "جمع الأدلة المسموح بها",
  "Comparing alternatives": "مقارنة البدائل",
  "Calculating financial impact": "حساب الأثر المالي",
  "Reviewing risks": "مراجعة المخاطر",
  "Preparing your recommendation": "إعداد توصيتك",
};

interface SourceCoverage {
  source: string;
  state: string;
  odoo_scope?: "orders" | "invoices" | "orders_and_invoices" | null;
}

export function coverageLabel(c: SourceCoverage, ar: boolean): string {
  // Historical briefs have no scope. Never infer it from the current user's grants.
  if (c.source !== "odoo" || !c.odoo_scope) return `${c.source.replace("_", " ")}: ${c.state}`;
  const scope = {
    orders: ar ? "أوامر البيع فقط" : "sales orders only",
    invoices: ar ? "الفواتير والإشعارات الدائنة فقط" : "invoices and refunds only",
    orders_and_invoices: ar ? "أوامر البيع والفواتير والإشعارات الدائنة" : "sales orders, invoices and refunds",
  }[c.odoo_scope];
  const states: Record<string, string> = {
    complete: "مكتملة", partial: "جزئية", none: "لا توجد سجلات", unavailable: "غير متاحة",
  };
  return `Odoo (${scope}): ${ar ? states[c.state] ?? c.state : c.state}`;
}

/** The selected sources this person can really use now: company sources always, a live one
 * only while it is connected and allowed. An empty list means the question cannot be sent:
 * another source is never used in its place. */
export function usableSources(
  selected: readonly ConsultantSource[],
  live: Partial<Record<LiveSource, boolean>>,
): ConsultantSource[] {
  return selected.filter((k) => !LIVE_SOURCES.some((s) => s.key === k) || live[k as LiveSource]);
}

export const NO_CONSULTANT_SOURCE = "Choose at least one source for the Consultant. Nothing is used in its place.";
