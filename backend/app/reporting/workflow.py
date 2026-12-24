"""LangGraph report workflow: router -> SQL -> execution -> report -> verification.

    prepare -> route -> generate_sql -> check_sql -> execute -> persist_evidence
            -> draft_report -> verify_report -> publish -> finish

  A comparison runs the SQL part once per period. A comparison, an average or "is that
  right?" skips the drafted summary: its sentences are calculated from the verified rows
  (``app.reporting.asked``).

* The graph is plain code (the orchestrator); the model only drafts router labels,
  SQL and narrative sentences. Access context comes from PostgreSQL, never the model.
* Before verification only ``status`` events are written. Content (``token`` and
  ``citation``) is written only inside the publication transaction.
* SQL drafts get at most ``REPORT_MAX_REPAIRS`` (<= 2) repairs after the first draft;
  so do narrative drafts. Exhausted SQL repairs abstain. A narrative that cannot be
  verified is withheld and only the deterministically verified table is published,
  labelled accordingly. Rejected drafts are never stored in events or results.
* Authorization (``dataset.query``) is re-evaluated at start, before execution, when
  persisting evidence and inside the publication transaction, which holds a share
  lock on the tenant policy epoch (ADR 0203).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from sqlalchemy import Engine, text

from app.chat.arabic import calculated_summary, period_unavailable, sales_summary, with_arabic
from app.chat.understanding import read_question
from app.config import ModelMode, Settings
from app.db.engine import tenant_transaction
from app.reporting import analysis as an
from app.reporting import coverage as cov
from app.reporting import requirements as req
from app.reporting import snapshot, store
from app.reporting.access import authorize_dataset
from app.reporting.analysis_prompts import (
    CHECK_MAX_TOKENS,
    PLAN_MAX_TOKENS,
    SUMMARY_MAX_TOKENS,
    check_messages,
    plan_messages,
    summary_messages,
)
from app.reporting.asked import Claim, Form, Section, calculated_sentences, read_fixed
from app.reporting.claims import check_sentences
from app.reporting.contracts import (
    ABSTENTION_MESSAGES,
    COLUMN_LABELS,
    ERROR_MESSAGES,
    OUTPUT_COLUMNS,
    STEP_LABELS,
    TERMINAL_STATUSES,
    AbstentionCode,
    ErrorCode,
    EventType,
    Outcome,
    Period,
    ReportProfile,
    RunStatus,
    SalesReportIntent,
    Step,
    VerificationLabel,
)
from app.reporting.dashboard_question import (
    OutsideView,
    ViewLimit,
    limit_plan,
    simple_view_question,
    view_needs,
)
from app.reporting.executor import QueryError, QueryResult, ReportExecutor
from app.reporting.model_client import (
    FAKE_LABEL,
    CancelToken,
    GatewayBusy,
    InferenceCancelled,
    ModelClient,
    ModelError,
)
from app.reporting.prompts import (
    PROMPT_VERSION,
    MalformedOutput,
    format_money,
    parse_route,
    parse_sentences,
    parse_sql,
    premise,
    report_messages,
    router_messages,
    sql_messages,
)
from app.reporting.provenance import needs_other_source
from app.reporting.router import (
    day_period,
    has_undated_days,
    has_unsupported_relative,
    latest_period,
    names_time,
    route,
    span,
    unsupported_reason,
)
from app.reporting.semantics import QuerySemantics, SemanticVerifier, check_probe
from app.reporting.sql_guard import SqlRejected, ValidatedSql, validate_sql
from app.repositories.audit import record_audit_event
from app.tenancy.config import pack_enabled

logger = logging.getLogger("eaios.reports")

SUPPORTED_REPORT = "sales.fulfilled"
VIEW_MESSAGE = (
    "I can't answer that from this dashboard view. I can split, rank or compare its net sales, "
    "orders, customers and units. Remove the dashboard context to ask about anything else."
)
UNNAMED_CUSTOMERS = (
    "Some orders in this period come from an uploaded file that does not name customers, so a "
    "customer figure would be incomplete. Ask about net sales, orders or days instead.",
    "بعض طلبات هذه الفترة لا تتضمن أسماء العملاء، لذلك لن يكون رقم العملاء مكتملًا. "
    "اسأل عن صافي المبيعات أو الطلبات أو الأيام.",
)
INCOMPLETE_LINES = (
    "Product details are missing or incomplete for some orders in this period. "
    "Try sales by day or choose a period with complete product lines.",
    "تفاصيل المنتجات غير متوفرة أو غير مكتملة لبعض الطلبات في هذه الفترة. "
    "اسأل عن المبيعات حسب اليوم أو اختر فترة تتوفر فيها تفاصيل المنتجات.",
)
UNPLACED_ORDERS = (
    "Some orders in this period come from an uploaded file that does not record a region, so a "
    "figure for one region would be incomplete. Ask about all regions instead.",
    "بعض طلبات هذه الفترة لا تتضمن المنطقة، لذلك لن يكون رقم منطقة واحدة مكتملًا. "
    "اسأل عن كل المناطق بدلًا من ذلك.",
)
VIEW_MESSAGE_AR = (
    "لا يمكن الإجابة عن هذا السؤال من عرض لوحة المبيعات الحالي. "
    "أزل سياق لوحة المبيعات للسؤال عن بيانات أخرى."
)
SQL_MAX_TOKENS = 400
REPORT_MAX_TOKENS = 400
ROUTER_MAX_TOKENS = 20

Terminal = dict[str, Any]


class RunState(TypedDict, total=False):
    run_id: UUID
    tenant_id: UUID
    user_id: UUID
    question: str
    inference_mode: str
    profile: ReportProfile
    intent: SalesReportIntent
    form: Form
    claim: Claim | None
    waiting: list[SalesReportIntent]  # periods still to query
    sections: list[Section]  # one per period, with its verified row
    dataset: dict[str, Any]
    sql_attempt: int
    sql_feedback: list[str]
    model_sql: str
    validated: ValidatedSql
    semantics: QuerySemantics
    result: QueryResult
    probe: dict[str, Any]
    row: dict[str, Any]
    report_attempt: int
    report_feedback: list[str]
    sentences: list[dict[str, Any]]
    narrative_status: str
    checker_scores: list[float]
    terminal: Terminal | None
    stage: str
    # A planned analysis (app.reporting.analysis); "fallback" means the fixed questions
    # answer instead.
    planning: bool
    fallback: bool
    fallback_reason: str
    plan: an.Plan | None
    plan_attempt: int
    group_limit: int  # how many groups may be read when they are not all shown in a table
    plan_feedback: list[str]
    vocab: an.Vocab
    analysis: dict[str, Any]
    facts: list[an.Fact]
    summary_attempt: int
    summary_feedback: list[str]
    summary: list[str]
    summary_cites: list[list[tuple[int, str]]]
    # What the question names (app.reporting.requirements) and what the published plan
    # leaves out of it; "ruled" marks a plan written by the rules after no model plan passed.
    needs: req.Needs
    unmet: list[str]
    ruled: bool
    # A plain total ("Sales of 2026", "Total sales") planned over the covered days.
    total_ask: cov.TotalAsk | None
    zero: bool  # a verified zero: the covered period records no matching orders
    view: ViewLimit | None  # asked from the sales dashboard: the answer stays inside it
    trend: bool  # one span split by time: the fixed trend answer (an.trend_facts)


class _Cancelled(Exception):
    pass


@dataclass
class WorkflowDeps:
    app_engine: Engine
    executor: ReportExecutor | None
    model: ModelClient
    settings: Settings
    # Test hook: called with the node name before each node runs.
    before_node: Callable[[str, RunState], None] | None = None
    # Today's date (tests fix it): a report never includes a day after today.
    today: Callable[[], date] | None = None


def _day(value: date) -> str:
    return f"{value.day} {value:%B %Y}"


def _scale(value: Any) -> int:
    exponent = Decimal(str(value)).as_tuple().exponent
    return -exponent if isinstance(exponent, int) and exponent < 0 else 0


def _money_display(currency: str, value: Any) -> str:
    return f"{currency} {format_money(str(value))}"


class ReportWorkflow:
    def __init__(self, deps: WorkflowDeps) -> None:
        self.deps = deps
        self.max_drafts = 1 + deps.settings.report_max_repairs
        self._cancel_tokens: dict[UUID, CancelToken] = {}
        self._stats: dict[UUID, dict[str, Any]] = {}
        self.graph = self._build()

    # -- graph ---------------------------------------------------------------------

    def _build(self) -> Any:
        graph: StateGraph[RunState] = StateGraph(RunState)
        nodes: dict[str, Callable[[RunState], dict[str, Any]]] = {
            "prepare": self.prepare,
            "route": self.route,
            "plan": self.plan,
            "check_plan": self.check_plan,
            "analyse": self.analyse,
            "summarise": self.summarise,
            "generate_sql": self.generate_sql,
            "check_sql": self.check_sql,
            "execute": self.execute,
            "persist_evidence": self.persist_evidence,
            "draft_report": self.draft_report,
            "verify_report": self.verify_report,
            "publish": self.publish,
            "finish": self.finish,
        }
        for name, fn in nodes.items():
            graph.add_node(name, self._wrap(name, fn))  # type: ignore[call-overload]
        graph.add_edge(START, "prepare")
        graph.add_conditional_edges("prepare", self._next_or_finish("route"))
        graph.add_conditional_edges("route", self._after_route)
        graph.add_conditional_edges("plan", self._after_planning_step("check_plan"))
        graph.add_conditional_edges("check_plan", self._after_planning_step("analyse"))
        graph.add_conditional_edges("analyse", self._after_planning_step("summarise"))
        graph.add_conditional_edges("summarise", self._after_summary)
        graph.add_conditional_edges("generate_sql", self._after_sql_draft)
        graph.add_conditional_edges("check_sql", self._after_sql_check)
        graph.add_conditional_edges("execute", self._after_execute)
        graph.add_conditional_edges("persist_evidence", self._after_evidence)
        graph.add_conditional_edges("draft_report", self._after_report_draft)
        graph.add_conditional_edges("verify_report", self._after_report_check)
        graph.add_edge("publish", "finish")
        graph.add_edge("finish", END)
        return graph.compile()

    @staticmethod
    def _next_or_finish(nxt: str) -> Callable[[RunState], str]:
        def choose(state: RunState) -> str:
            return "finish" if state.get("terminal") else nxt

        return choose

    @staticmethod
    def _after_route(state: RunState) -> str:
        if state.get("terminal"):
            return "finish"
        if state.get("planning") and state.get("plan") is not None:
            return "check_plan"  # a plain total: planned by the rules over the covered days
        return "plan" if state.get("planning") else "generate_sql"

    @staticmethod
    def _after_planning_step(nxt: str) -> Callable[[RunState], str]:
        def choose(state: RunState) -> str:
            if state.get("terminal"):
                return "finish"
            if not state.get("planning"):
                return "route"  # no plan passed: the fixed questions answer
            if state.get("plan_feedback"):
                return "plan"
            if nxt == "summarise" and not state.get("analysis"):
                return "analyse"  # the rules' plan replaced one whose query failed
            return nxt

        return choose

    def _after_summary(self, state: RunState) -> str:
        if state.get("terminal"):
            return "finish"
        if state.get("summary_feedback") and state.get("summary_attempt", 0) < self.max_drafts:
            return "summarise"
        return "publish"

    def _sql_retry(self, state: RunState) -> str:
        if state.get("terminal"):
            return "finish"
        if state.get("sql_feedback"):
            return "generate_sql" if state.get("sql_attempt", 0) < self.max_drafts else "finish"
        return ""

    def _after_sql_draft(self, state: RunState) -> str:
        return self._sql_retry(state) or "check_sql"

    def _after_sql_check(self, state: RunState) -> str:
        return self._sql_retry(state) or "execute"

    def _after_execute(self, state: RunState) -> str:
        return self._sql_retry(state) or "persist_evidence"

    def _after_evidence(self, state: RunState) -> str:
        if state.get("terminal"):
            return "finish"
        if len(state["sections"]) < 1 + len(state.get("waiting", [])):
            return "generate_sql"
        return "draft_report" if state.get("form", "total") == "total" else "publish"

    def _after_report_draft(self, state: RunState) -> str:
        if state.get("terminal"):
            return "finish"
        if state.get("narrative_status"):  # withheld (model busy, or it or the checker down)
            return "publish"
        if state.get("report_feedback"):
            return "draft_report" if state.get("report_attempt", 0) < self.max_drafts else "publish"
        return "verify_report"

    def _after_report_check(self, state: RunState) -> str:
        if state.get("terminal"):
            return "finish"
        if state.get("report_feedback") and not state.get("narrative_status"):
            return "draft_report" if state.get("report_attempt", 0) < self.max_drafts else "publish"
        return "publish"

    def _wrap(
        self, name: str, fn: Callable[[Any], dict[str, Any]]
    ) -> Callable[[Any], dict[str, Any]]:
        def node(state: RunState) -> dict[str, Any]:
            if self.deps.before_node is not None:
                self.deps.before_node(name, state)
            if name != "finish" and state.get("terminal"):
                return {}
            started = time.monotonic()
            try:
                if name not in ("finish",):
                    self._check_cancel(state)
                update = fn(state)
            except (_Cancelled, InferenceCancelled):
                update = {"terminal": {"kind": "cancel", "code": ErrorCode.CANCELLED}}
            except ModelError as exc:
                logger.warning(
                    "model_error",
                    extra={"stage": name, "code": exc.code, "detail": exc.detail[:80]},
                )
                self._stat(state, "model_errors", f"{name}:{exc.code}")
                busy = isinstance(exc, GatewayBusy)
                update = {
                    "terminal": {
                        "kind": "fail",
                        "code": ErrorCode.MODEL_BUSY if busy else ErrorCode.MODEL_UNAVAILABLE,
                        "private": exc.code,
                    }
                }
            except Exception:
                logger.exception("report_node_failed", extra={"stage": name})
                update = {"terminal": {"kind": "fail", "code": ErrorCode.INTERNAL}}
            self._timing(state, name, time.monotonic() - started)
            return update

        # LangGraph derives a node's input schema from its first parameter's annotation.
        # Drop it so every node receives the graph's own state schema (RunState here,
        # the document workflow's DocState in its subclass).
        node.__annotations__.pop("state", None)
        return node

    # -- helpers -------------------------------------------------------------------

    def _tx(self, state: Any) -> Any:
        return tenant_transaction(self.deps.app_engine, state["tenant_id"], state["user_id"])

    def _stats_for(self, state: Any) -> dict[str, Any]:
        stats = self._stats.setdefault(state["run_id"], {"timings": {}, "rejections": []})
        token = self._cancel_tokens.get(state["run_id"])
        if token is not None and token.busy_rejected:
            # The refusals and the waiting of the whole question, also from before its run
            # existed. ``model_calls`` holds only the calls the model answered.
            stats["model_busy"] = token.busy_stats()
        return stats

    def _stat(self, state: Any, key: str, value: Any) -> None:
        self._stats_for(state).setdefault(key, []).append(value)

    def _timing(self, state: Any, name: str, seconds: float) -> None:
        timings = self._stats_for(state)["timings"]
        timings[name] = round(timings.get(name, 0.0) + seconds, 3)

    def _show_waiting(self, state: Any, waiting: bool) -> None:
        """Tells the employee that the model is busy, and when it took the request. Also keeps
        what the question has waited on its run, in case this worker dies and another takes
        the run over. A run never fails because any of this could not be written."""

        try:
            self._status(state, Step.MODEL_WAIT, "waiting" if waiting else "completed")
            with self._tx(state) as conn:
                run = store.lock_run(conn, state["run_id"])
                if run is not None and run.status not in TERMINAL_STATUSES:
                    stats = {**run.stats, "model_busy": self._token(state).busy_stats()}
                    store.update_run(conn, run.id, stats=stats)
        except Exception:
            logger.warning("model_wait_notice_failed", exc_info=True)

    def _check_cancel(self, state: Any) -> None:
        token = self._cancel_tokens.get(state["run_id"])
        if token is not None and token.cancelled:
            raise _Cancelled
        with self._tx(state) as conn:
            if store.cancel_requested(conn, state["run_id"]):
                if token is not None:
                    token.cancel()
                raise _Cancelled

    def _status(self, state: Any, step: Step, phase: str, **extra: Any) -> None:
        payload: dict[str, Any] = {
            "step": step.value,
            "state": phase,
            "label": STEP_LABELS[step],
            "inference": state.get("inference_mode", self.deps.model.mode.value),
            **extra,
        }
        if payload["inference"] == ModelMode.FAKE.value:
            payload["inference_label"] = FAKE_LABEL
        with self._tx(state) as conn:
            store.append_event(conn, state["run_id"], state["tenant_id"], EventType.STATUS, payload)

    def _audit(self, conn: Any, state: Any, **fields: Any) -> None:
        record_audit_event(
            conn,
            request_id=None,
            tenant_id=state["tenant_id"],
            user_id=state["user_id"],
            **fields,
        )

    # -- nodes ---------------------------------------------------------------------

    def prepare(self, state: RunState) -> dict[str, Any]:
        with self._tx(state) as conn:
            run = store.load_run(conn, state["run_id"])
            if run is None or run.status in TERMINAL_STATUSES:
                return {"terminal": {"kind": "noop"}}
            store.update_run(conn, run.id, status=RunStatus.RUNNING)
            if not pack_enabled(conn, "report"):
                return {"terminal": self._disabled("start")}
            profile = store.load_profile(conn, SUPPORTED_REPORT)
            if profile is None:
                return {"terminal": self._abstain(AbstentionCode.NO_ACCESSIBLE_DATA, "no_profile")}
            store.update_run(
                conn, run.id, resource_id=profile.resource_id, report_key=profile.report_key
            )
            saved_view = store.dashboard_view(conn, run.id)
            decision = authorize_dataset(conn, state["user_id"], profile.resource_id)
            self._audit(
                conn,
                state,
                event_type="report.authorize",
                action="dataset.query",
                resource_id=profile.resource_id,
                decision="allow" if decision.allowed else "deny",
                reason=decision.reason.value,
                details={"run_id": str(run.id), "stage": "start"},
            )
            # The caller's coverage: uploads they may not read are never in their totals.
            dataset = store.dataset_info(conn, state["user_id"])
            if dataset is not None:
                dataset["data_end"] = dataset["reference_date"]
                dataset["reference_date"] = cov.cutoff(dataset["reference_date"], self._today())
        self._status(state, Step.AUTHORIZATION, "completed")
        if not decision.allowed:
            return {
                "terminal": self._abstain(AbstentionCode.NO_ACCESSIBLE_DATA, decision.reason.value)
            }
        if dataset is None:
            return {"terminal": self._abstain(AbstentionCode.NO_ACCESSIBLE_DATA, "no_dataset")}
        stats = self._stats_for(state)
        stats["model"] = self.deps.model.describe()
        stats["prompt_version"] = PROMPT_VERSION
        stats["profile_version"] = profile.version
        return {
            "profile": profile,
            "dataset": dataset,
            "sql_attempt": 0,
            "report_attempt": 0,
            "view": ViewLimit.from_record(saved_view) if saved_view else None,
        }

    def _direct_plan(self, state: RunState, planned: an.Plan) -> dict[str, Any]:
        self._stats_for(state)["plan"] = planned.describe()
        self._status(state, Step.PLANNING, "completed", label=planned.describe())
        return {
            "planning": True,
            "plan": planned,
            "plan_attempt": 1,
            "ruled": True,
            "plan_feedback": [],
            "unmet": [],
            "analysis": None,
        }

    def _snapshot_route(self, state: RunState, reference: date) -> dict[str, Any] | None:
        question = state["question"]
        if extreme := snapshot.month_extreme(question):
            direction, year = extreme
            first = state["dataset"].get("first_date")
            if not first or not self.deps.executor:
                return {"terminal": self._abstain(AbstentionCode.NO_ACCESSIBLE_DATA, "no_sales")}
            period = day_period(first, reference)
            if year:
                whole_year = an.read_period(str(year))
                if not whole_year or whole_year.end < first or whole_year.start > reference:
                    return None  # the planner states which periods the data holds
                period = whole_year
                if whole_year.start < first or whole_year.end > reference:
                    period = day_period(
                        max(first, whole_year.start), min(reference, whole_year.end)
                    )
            return self._direct_plan(
                state,
                an.Plan(
                    measures=("net_sales",),
                    dims=("month",),
                    periods=(period,),
                    filters=(),
                    statuses=("FULFILLED",),
                    source="orders",
                    top=1,
                    order=direction,
                    chart="table",
                ),
            )
        if snapshot.FAMILY_RANK.search(question):
            return {
                "terminal": self._abstain(
                    AbstentionCode.UNSUPPORTED_REQUEST, "family_ranking_requires_record"
                )
            }
        if snapshot.FISCAL.search(question):
            first = state["dataset"].get("first_date")
            if (
                first
                and not state.get("fallback")
                and self.deps.executor is not None
                and (annual := snapshot.fiscal_total(question, first, reference))
            ):
                return self._direct_plan(state, annual)
            if (
                first
                and not state.get("fallback")
                and self.deps.executor is not None
                and snapshot.fiscal_span(question, first, reference) is not None
            ):
                return None
            terminal = self._abstain(AbstentionCode.CLARIFICATION_NEEDED, "fiscal_scope")
            terminal["messages"] = (
                "For a fiscal total, specify fulfilled net sales and all 12 covered months "
                "with start and end years.",
                "حدد صافي المبيعات المنفذة وفترة السنة المالية كاملة بشهر وسنة البداية والنهاية.",
            )
            return {"terminal": terminal}
        if reason := snapshot.limitation(question):
            terminal = self._abstain(AbstentionCode.CLARIFICATION_NEEDED, "missing_evidence")
            terminal["messages"] = reason
            return {"terminal": terminal}
        territory = snapshot.TERRITORY.fullmatch(question.strip())
        if territory or (snapshot.CATALOGUE.search(question) and "sales" in question.lower()):
            first_day = state["dataset"].get("first_date")
            if first_day and self.deps.executor is not None and not state.get("fallback"):
                planner = snapshot.territory_plan if territory else snapshot.catalogue_plan
                catalogue = planner(question, first_day, reference, self._vocab(state, []))
                if catalogue:
                    return self._direct_plan(state, catalogue)
            if territory:
                return {
                    "terminal": self._abstain(
                        AbstentionCode.CLARIFICATION_NEEDED, "unknown_territory"
                    )
                }
            terminal = self._abstain(AbstentionCode.CLARIFICATION_NEEDED, "catalogue_scope")
            terminal["messages"] = (
                "Specify net sales for one exact SKU or one product family and a covered period.",
                "حدد رمز منتج واحد أو عائلة منتجات وفترة متاحة لحساب صافي المبيعات.",
            )
            return {"terminal": terminal}
        if snapshot.receivables(question):
            dataset = state["dataset"]
            as_of = dataset.get("invoice_snapshot", reference)
            first = dataset.get("first_date")
            if (
                first
                and as_of <= reference
                and self.deps.executor is not None
                and not state.get("fallback")
                and (invoice := snapshot.invoice_plan(question, first, as_of))
            ):
                return self._direct_plan(state, invoice)
            terminal = self._abstain(AbstentionCode.CLARIFICATION_NEEDED, "aging_scope")
            terminal["messages"] = (
                f"Invoice status as of {as_of.day} {as_of:%B %Y}. "
                "Ask for overdue or outstanding totals, optionally by issue quarter. "
                "Historical balances require payment history.",
                "حدد الفواتير المتأخرة في التاريخ المرجعي. الأرصدة السابقة تتطلب سجل المدفوعات.",
            )
            return {"terminal": terminal}
        return None

    def route(self, state: RunState) -> dict[str, Any]:
        profile = state["profile"]
        reference: date = state["dataset"]["reference_date"]
        if req.is_order_identity_question(state["question"]):
            return {
                "terminal": self._abstain(
                    AbstentionCode.UNSUPPORTED_REQUEST, "individual_order_identity"
                )
            }
        if needs_other_source(state["question"]):
            terminal = self._abstain(AbstentionCode.UNSUPPORTED_REQUEST, "unread_source")
            terminal["messages"] = (
                "I did not read the requested external source. I cannot verify its figures "
                "or compare them with the order register. For the register's own figure, ask "
                "for net sales in that period.",
                "لم أقرأ المصدر الخارجي المطلوب ولا يمكنني مقارنة أرقامه بسجل الطلبات.",
            )
            return {"terminal": terminal}
        if direct := self._snapshot_route(state, reference):
            return direct
        fixed = read_fixed(state["question"])
        if req.asks_sales_reps(state["question"]):
            terminal = self._abstain(AbstentionCode.UNSUPPORTED_REQUEST, "no_sales_rep_field")
            terminal["messages"] = (SALES_REP_MESSAGE, SALES_REP_MESSAGE_AR)
            return {"terminal": terminal}
        if req.asks_margin(state["question"]):
            terminal = self._abstain(AbstentionCode.UNSUPPORTED_REQUEST, "no_cost_field")
            terminal["messages"] = (MARGIN_MESSAGE, MARGIN_MESSAGE_AR)
            return {"terminal": terminal}
        if has_undated_days(state["question"]) or has_unsupported_relative(state["question"]):
            return {
                "terminal": self._abstain(
                    AbstentionCode.CLARIFICATION_NEEDED, "undated_or_unsupported_period"
                )
            }
        if (view := state.get("view")) is not None:
            if self.deps.settings.report_planner and self.deps.executor is not None:
                # Short, explicit date ranges often cost multiple failed model drafts.
                # Only skip inference for a complete, validated in-window rule plan.
                if view.window.days < 28 and simple_view_question(state["question"], view):
                    direct = self._view_plan(state, "short_period")
                    if direct.get("plan") is not None and not direct.get("unmet"):
                        return direct
                return {"planning": True, "plan_attempt": 0, "plan": None}
            return self._view_plan(state, "planner_off")
        if (
            not state.get("fallback")
            and self.deps.executor is not None
            and (ask := cov.read_total_ask(state["question"])) is not None
        ):
            # "Sales of 2026", "Total sales": planned by the rules over the covered days,
            # with or without the model planner (no model call is needed).
            return self._total_plan(state, ask)
        if (
            self.deps.settings.report_planner
            and not state.get("fallback")
            and self.deps.executor is not None
            # "Were sales over 80 million?": the fixed question checks the claim exactly.
            and not (fixed is not None and fixed.form == "check")
        ):
            return {"planning": True, "plan_attempt": 0, "plan": None}
        decision = route(state["question"], profile, reference)
        self._stats_for(state)["route"] = {"kind": decision.kind, "reason": decision.reason}
        if decision.kind == "clarify":
            return {"terminal": self._abstain(AbstentionCode.CLARIFICATION_NEEDED, decision.reason)}
        if decision.kind == "unsupported":
            return {"terminal": self._abstain(AbstentionCode.UNSUPPORTED_REQUEST, decision.reason)}
        if decision.intent is None:
            return {"terminal": self._abstain(AbstentionCode.CLARIFICATION_NEEDED, "no_intent")}
        if decision.kind == "ask_model":
            if self.deps.model.mode is ModelMode.GATEWAY:
                self._stats_for(state)["served_models"] = self.deps.model.served_models(
                    self._token(state)
                ).summary()
            answer = self.deps.model.chat(
                router_messages(state["question"]),
                purpose="router",
                max_tokens=ROUTER_MAX_TOKENS,
                cancel=self._token(state),
            )
            try:
                label = parse_route(answer.text)
            except MalformedOutput as exc:
                return {"terminal": self._abstain(AbstentionCode.UNSUPPORTED_REQUEST, exc.code)}
            if label != "sales_report":
                return {
                    "terminal": self._abstain(AbstentionCode.UNSUPPORTED_REQUEST, "model_router")
                }
        intents = [decision.intent, *([decision.compared] if decision.compared else [])]
        for intent in intents:
            if (late := self._unavailable(state, intent.period)) is not None:
                return {"terminal": late}
        label = STEP_LABELS[Step.ROUTING]
        periods = " and ".join(i.period.label for i in intents)
        if decision.relative:
            label += f": {periods} (sales data up to {_day(reference)})"
        self._status(state, Step.ROUTING, "completed", period=periods, label=label)
        return {
            "intent": intents[0],
            "waiting": intents[1:],
            "sections": [],
            "form": decision.form,
            "claim": decision.claim,
        }

    def _incomplete_lines(self, state: RunState, planned: an.Plan) -> bool:
        if planned.source != "lines":
            return False
        sql = validate_sql(an.line_coverage_sql(planned))
        row = self._query(state, sql.deparsed).rows[0]
        return bool(row[1] or row[2])

    def _unnamed_customers(self, state: RunState, planned: an.Plan) -> bool:
        """Whether a dashboard question about customers meets orders that name none (uploaded
        files keep them under one placeholder, which is never reported as a customer)."""

        if "customers" not in planned.measures:
            return False
        sql = validate_sql(an.customer_names_sql(planned))
        return int(self._query(state, sql.deparsed).rows[0][1] or 0) > 0

    def _unplaced_orders(self, state: RunState, planned: an.Plan) -> bool:
        """Whether a dashboard question about one region meets orders that record none: their
        region would read as zero sales ("Europe fell by 100%")."""

        if not {"region", "country"} & {dim for dim, _values in planned.filters}:
            return False
        everywhere = an.replace_plan(
            planned,
            source="orders",
            measures=("orders",),
            dims=(),
            filters=(("region", ("UNSPECIFIED",)),),
        )
        sql = validate_sql(an.customer_names_sql(everywhere))
        return int(self._query(state, sql.deparsed).rows[0][0] or 0) > 0

    def _view_plan(self, state: RunState, why: str, reason: str = "") -> dict[str, Any]:
        """A dashboard question without a model plan: the rules plan it, or it is refused.
        Never the fixed questions, which report the whole company."""

        if self.deps.executor is None:
            return {"terminal": {"kind": "fail", "code": ErrorCode.REPORTS_UNAVAILABLE}}
        vocab = state.get("vocab") or self._vocab(state, [])
        needs = state.get("needs") or req.read_needs(state["question"], vocab)
        asked = None if state.get("ruled") else view_needs(state["question"], needs)
        if asked is not None and (ruled := self._rule_plan(state, asked, vocab)) is not None:
            return ruled
        terminal = self._abstain(AbstentionCode.UNSUPPORTED_REQUEST, f"view_unplanned:{why}")
        terminal["messages"] = (
            an.unanswered_message(reason, _named_parts(needs)) if reason else VIEW_MESSAGE,
            VIEW_MESSAGE_AR,
        )
        return {"terminal": terminal, "planning": False, "plan": None, "plan_feedback": []}

    def _today(self) -> date:
        return self.deps.today() if self.deps.today is not None else date.today()

    def _total_plan(self, state: RunState, ask: cov.TotalAsk) -> dict[str, Any]:
        """A plain company total, planned by the rules over the days the data covers:
        a year partly covered is answered for its covered days (labelled partial, with the
        exact dates and the cutoff) unless complete full-year actuals were asked for; no
        year means every covered day."""

        dataset = state["dataset"]
        first: date | None = dataset.get("first_date")
        last: date = dataset["reference_date"]
        if ask.year is None:
            whole = cov.all_data(first, last) if first is not None else None
            if whole is None:
                return {"terminal": self._abstain(AbstentionCode.NO_ACCESSIBLE_DATA, "no_days")}
            covered = cov.Coverage(whole, whole, ())
        else:
            covered = cov.cover(cov.year_period(ask.year), first, last)
            if covered.covered is None:
                terminal = self._abstain(AbstentionCode.PERIOD_UNAVAILABLE, "year_not_covered")
                terminal["messages"] = cov.uncovered_message(covered.asked, first, last)
                return {"terminal": terminal}
            if covered.partial and ask.full_year:
                terminal = self._abstain(AbstentionCode.PERIOD_UNAVAILABLE, "full_year_partial")
                terminal["messages"] = cov.full_year_message(ask.year, covered.covered, last)
                return {"terminal": terminal}
        assert covered.covered is not None  # noqa: S101 - checked above
        days = covered.covered
        vocab = self._vocab(state, [])
        raw = {
            "measures": ["net_sales"],
            "group_by": [],
            "periods": {"one": f"{days.start.isoformat()} to {days.end.isoformat()}"},
            "filters": {},
            "sort": None,
            "top": None,
            "chart": None,
        }
        try:
            planned = an.read_plan(
                json.dumps(raw), state["question"], vocab, state["profile"].included_statuses
            )
        except (an.PlanRejected, an.PlanUnsupported) as exc:  # pragma: no cover - fixed text
            self._stat(state, "rejections", f"total_plan:{str(exc)[:80]}")
            return {"planning": True, "plan_attempt": 0, "plan": None}
        if covered.uncovered:
            planned = an.replace_plan(planned, uncovered=covered.uncovered)
        self._stats_for(state)["plan"] = planned.describe()
        self._stats_for(state)["rule_plan"] = "total"
        self._status(
            state,
            Step.PLANNING,
            "completed",
            label=f"{STEP_LABELS[Step.PLANNING]} by rules: {planned.describe()}",
        )
        return {
            "planning": True,
            "fallback": False,
            "plan": planned,
            "plan_attempt": 1,
            "plan_feedback": [],
            "ruled": True,
            "needs": req.read_needs(state["question"], vocab),
            "unmet": [],
            "vocab": vocab,
            "analysis": None,
            "total_ask": ask,
        }

    def _covered(self, state: RunState, planned: an.Plan) -> bool:
        """Whether the data holds every day of the plan's periods in full."""

        first: date | None = state["dataset"].get("first_date")
        last: date = state["dataset"]["reference_date"]
        return all((first is None or p.start >= first) and p.end <= last for p in planned.periods)

    def _currencies(self, state: RunState, planned: an.Plan) -> list[tuple[str, int]]:
        """The currencies of the orders in the plan's periods (with how many orders)."""

        if planned.invoice_snapshot:
            sql = validate_sql(
                "SELECT i.currency AS currency, count(*) AS orders"  # noqa: S608
                f" FROM {an._from(planned)} WHERE {an._where(planned)} GROUP BY i.currency"
            )
            return [(str(r[0]), int(r[1])) for r in self._query(state, sql.deparsed).rows]
        days = " OR ".join(
            f"(o.order_date BETWEEN DATE '{p.start.isoformat()}' AND DATE '{p.end.isoformat()}')"
            for p in planned.periods
        )
        sql = validate_sql(
            "SELECT o.currency AS currency, count(*) AS orders"  # noqa: S608 - dates only
            f" FROM reporting.sales_orders o WHERE {days} GROUP BY o.currency ORDER BY 1"
        )
        rows = self._query(state, sql.deparsed).rows
        return [(str(r[0]), int(r[1])) for r in rows]

    def _empty_months(
        self, state: RunState, period: Period, currency: str | None = None
    ) -> list[str]:
        """Months inside ``period`` with no order at all (any status): possible gaps."""

        only = f" AND o.currency = '{currency}'" if currency and currency.isalpha() else ""
        sql = validate_sql(
            "SELECT date_trunc('month', o.order_date)::date AS month, count(*) AS orders"  # noqa: S608
            f" FROM reporting.sales_orders o WHERE o.order_date BETWEEN"
            f" DATE '{period.start.isoformat()}' AND DATE '{period.end.isoformat()}'{only}"
            " GROUP BY 1 ORDER BY 1"
        )
        seen = {str(r[0])[:7] for r in self._query(state, sql.deparsed).rows}
        out, day = [], period.start.replace(day=1)
        while day <= period.end:
            if day.strftime("%Y-%m") not in seen:
                out.append(f"{day:%B %Y}")
            day = (day + timedelta(days=32)).replace(day=1)
        return out

    def _record_sources(self, conn: Any, state: RunState) -> Any:
        """Record the uploaded files whose orders this result may include, after checking
        the caller may still read each one (publication boundary). A denial is returned."""

        planned = state.get("plan")
        ran = planned is not None and state.get("analysis")
        return self._record_uploads(conn, state, planned.periods if planned and ran else None)

    def _record_uploads(self, conn: Any, state: Any, periods: Iterable[Period] | None) -> Any:
        """``periods``: those the figures cover, or None for every readable upload."""

        uploads = state["dataset"].get("uploads") or []
        if periods is not None:
            periods = list(periods)
            used = [
                u
                for u in uploads
                if any(u["start"] <= p.end and p.start <= u["end"] for p in periods)
            ]
        else:
            used = list(uploads)  # the fixed questions: every readable upload, conservatively
        from app.documents.access import can_read  # noqa: PLC0415 - avoid an import cycle

        for upload in used:
            decision = can_read(conn, state["user_id"], upload["document_id"])
            if not decision.allowed:
                return decision
        store.record_sources(
            conn, state["run_id"], state["tenant_id"], [u["document_id"] for u in used]
        )
        return None

    def _unavailable(self, state: RunState, period: Period) -> Terminal | None:
        """The refusal for a period the data does not hold in full, naming one that it does."""

        reference: date = state["dataset"]["reference_date"]
        first: date | None = state["dataset"].get("first_date")
        early = first is not None and period.start < (
            first if period.kind == "days" else first.replace(day=1)
        )
        if not early and period.end <= reference:
            return None
        available: Period | None = None
        if period.kind == "days":  # the days of it that the data holds
            start = max(period.start, first) if first else period.start
            end = min(period.end, reference)
            available = day_period(start, end) if start <= end else None
        elif period.kind == "range":  # the part of it that the data holds
            end = min(period.end, latest_period("month", reference).end)
            start = max(period.start, first.replace(day=1)) if first else period.start
            available = span((start.year, start.month), (end.year, end.month))
        part = available is not None
        if available is None:
            available = latest_period("month" if period.kind == "month" else "quarter", reference)
        private = "before_first_order" if early else "after_reference_date"
        terminal = self._abstain(AbstentionCode.PERIOD_UNAVAILABLE, private)
        since = f"from {_day(first)} " if early and first else ""
        whole = f"latest full {available.kind}"
        kind = "part that is complete" if part else whole
        terminal["messages"] = (
            f"Sales data is available {since}up to {_day(reference)}, so I can't report "
            f"{period.label}{'' if early else ' yet'}. The {kind} is {available.label}: try "
            f"\u201cWhat were fulfilled sales in {available.label}?\u201d",
            period_unavailable(
                period, available, reference, since=first if early else None, part=part
            ),
        )
        return terminal

    def _token(self, state: Any) -> CancelToken:
        return self._cancel_tokens.setdefault(state["run_id"], CancelToken())

    def _repair(self, state: RunState, stage: str, codes: list[str]) -> dict[str, Any]:
        for code in codes:
            self._stat(state, "rejections", f"{stage}:{code}")
        attempt = int(
            state.get("sql_attempt", 0) if stage == "sql" else state.get("report_attempt", 0)
        )
        key = "sql_feedback" if stage == "sql" else "report_feedback"
        if attempt >= self.max_drafts and stage == "sql":
            return {
                key: codes,
                "terminal": self._abstain(
                    AbstentionCode.VERIFICATION_FAILED, f"sql_repairs_exhausted:{codes[0]}"
                ),
            }
        return {key: codes}

    def generate_sql(self, state: RunState) -> dict[str, Any]:
        attempt = state.get("sql_attempt", 0) + 1
        if attempt > 1:
            self._status(
                state,
                Step.SQL_GENERATION,
                "retrying",
                attempt=attempt,
                max_attempts=self.max_drafts,
            )
        elif self.deps.model.mode is ModelMode.GATEWAY and "served_models" not in self._stats_for(
            state
        ):
            self._stats_for(state)["served_models"] = self.deps.model.served_models(
                self._token(state)
            ).summary()
        answer = self.deps.model.chat(
            sql_messages(state["intent"], state["profile"], state.get("sql_feedback")),
            purpose="sql",
            max_tokens=SQL_MAX_TOKENS,
            cancel=self._token(state),
        )
        self._stat(
            state,
            "model_calls",
            {
                "purpose": "sql",
                "seconds": round(answer.total_seconds, 3),
                "ttft": answer.ttft_seconds,
                "tokens": answer.completion_tokens,
            },
        )
        update: dict[str, Any] = {"sql_attempt": attempt}
        try:
            if answer.finish_reason == "length":
                raise MalformedOutput("truncated_output")
            update["model_sql"] = parse_sql(answer.text)
            update["sql_feedback"] = []
        except MalformedOutput as exc:
            retry_state: RunState = {**state, "sql_attempt": attempt}
            update.update(self._repair(retry_state, "sql", [f"malformed_output_{exc.code}"]))
            return update
        self._status(state, Step.SQL_GENERATION, "completed", attempt=attempt)
        return update

    def check_sql(self, state: RunState) -> dict[str, Any]:
        try:
            validated = validate_sql(state["model_sql"])
        except SqlRejected as exc:
            return self._repair(state, "sql", [f"sql_{exc.code}"])
        semantics = SemanticVerifier(state["profile"], state["intent"]).verify(validated)
        if not semantics.ok:
            return self._repair(state, "sql", semantics.failures)
        self._status(state, Step.SQL_VALIDATION, "completed")
        return {"validated": validated, "semantics": semantics, "sql_feedback": []}

    def execute(self, state: RunState) -> dict[str, Any]:
        executor = self.deps.executor
        if executor is None:
            return {"terminal": {"kind": "fail", "code": ErrorCode.REPORTS_UNAVAILABLE}}
        with self._tx(state) as conn:
            decision = authorize_dataset(conn, state["user_id"], state["profile"].resource_id)
        if not decision.allowed:
            return {"terminal": self._revoked(decision.reason.value, "before_execution")}
        semantics = state["semantics"]
        if semantics.probe_sql is None:
            return self._repair(state, "sql", ["unverifiable_structure"])
        try:
            probe = executor.execute(
                tenant_id=state["tenant_id"],
                user_id=state["user_id"],
                run_id=state["run_id"],
                sql=semantics.probe_sql,
            )
            if len(probe.rows) != 1:
                return self._repair(state, "sql", ["unverifiable_structure"])
            probe_row = probe.row_dicts()[0]
            check_probe(probe_row, state["profile"], semantics)
            if not semantics.ok:
                return self._repair(state, "sql", semantics.failures)
            result = executor.execute(
                tenant_id=state["tenant_id"],
                user_id=state["user_id"],
                run_id=state["run_id"],
                sql=state["validated"].deparsed,
            )
        except QueryError as exc:
            return self._repair(state, "sql", [f"query_{exc.code}"])
        self._status(state, Step.QUERY_EXECUTION, "completed")
        names = [c["name"] for c in result.columns]
        if len(result.rows) != 1 or sorted(names) != sorted(OUTPUT_COLUMNS):
            return self._repair(state, "sql", ["wrong_output_columns"])
        row = result.row_dicts()[0]
        types = {c["name"]: c["type"] for c in result.columns}
        if types["order_count"] != "integer" or any(
            types[c] != "decimal" for c in OUTPUT_COLUMNS if c != "order_count"
        ):
            return self._repair(state, "sql", ["wrong_output_types"])
        if row["order_count"] == 0:
            return {
                "terminal": self._abstain(AbstentionCode.NO_ACCESSIBLE_DATA, "no_matching_rows")
            }
        if row["order_count"] != int(probe_row["distinct_orders"]):
            return self._repair(state, "sql", ["join_fan_out"])
        if any(row[c] is None for c in OUTPUT_COLUMNS):
            return self._repair(state, "sql", ["null_aggregate"])
        net, tax, gross = (Decimal(row[c]) for c in ("net_sales", "tax_amount", "gross_sales"))
        if net + tax != gross:
            return {
                "terminal": self._abstain(
                    AbstentionCode.VERIFICATION_FAILED, "arithmetic_inconsistent"
                )
            }
        # Sums of numeric(14,2) amounts keep exactly two decimals. Any other scale means
        # the value was cast or rounded somewhere, so it cannot be presented as exact.
        if any(_scale(row[c]) != 2 for c in ("net_sales", "tax_amount", "gross_sales")):
            return self._repair(state, "sql", ["value_changing_cast"])
        self._status(state, Step.QUERY_VERIFICATION, "completed")
        return {"result": result, "row": row, "probe": probe_row, "sql_feedback": []}

    def persist_evidence(self, state: RunState) -> dict[str, Any]:
        profile, dataset = state["profile"], state["dataset"]
        with self._tx(state) as conn:
            decision = authorize_dataset(conn, state["user_id"], profile.resource_id)
            if not decision.allowed:
                return {"terminal": self._revoked(decision.reason.value, "evidence")}
            epoch = conn.execute(text("SELECT policy_epoch FROM tenants")).scalar_one()
            semantics = {
                "report": state["intent"].describe(),
                "profile_version": profile.version,
                "verified": state["semantics"].as_record(),
                "join_probe": state["probe"],
            }
            evidence_id, digest = store.insert_evidence(
                conn,
                tenant_id=state["tenant_id"],
                run_id=state["run_id"],
                owner_user_id=state["user_id"],
                resource_id=profile.resource_id,
                report_key=profile.report_key,
                model_sql=state["validated"].original,
                result=state["result"],
                semantics=semantics,
                dataset_fingerprint=f"{dataset['dataset']}:{dataset['fingerprint']}",
                policy_epoch=int(epoch),
            )
            self._audit(
                conn,
                state,
                event_type="report.query",
                action="dataset.query",
                resource_id=profile.resource_id,
                decision="allow",
                reason="query_executed",
                details={
                    "run_id": str(state["run_id"]),
                    "evidence_id": str(evidence_id),
                    "row_count": len(state["result"].rows),
                    "policy_epoch": int(epoch),
                },
            )
        sections = [
            *state["sections"],
            Section(state["intent"], state["row"], str(evidence_id), digest),
        ]
        update: dict[str, Any] = {"sections": sections}
        if len(sections) <= len(state["waiting"]):  # the other period of a comparison
            update |= {"intent": state["waiting"][len(sections) - 1], "sql_attempt": 0}
        return update

    def draft_report(self, state: RunState) -> dict[str, Any]:
        attempt = state.get("report_attempt", 0) + 1
        if attempt > 1:
            self._status(
                state,
                Step.REPORT_DRAFTING,
                "retrying",
                attempt=attempt,
                max_attempts=self.max_drafts,
            )
        try:
            answer = self.deps.model.chat(
                report_messages(
                    state["intent"], state["profile"], state["row"], state.get("report_feedback")
                ),
                purpose="report",
                max_tokens=REPORT_MAX_TOKENS,
                cancel=self._token(state),
            )
        except InferenceCancelled:
            raise
        except ModelError as exc:
            self._stat(state, "model_errors", f"report:{exc.code}")
            why = "busy" if isinstance(exc, GatewayBusy) else "unavailable"
            return {"report_attempt": attempt, "narrative_status": f"withheld_model_{why}"}
        self._stat(
            state,
            "model_calls",
            {
                "purpose": "report",
                "seconds": round(answer.total_seconds, 3),
                "ttft": answer.ttft_seconds,
                "tokens": answer.completion_tokens,
            },
        )
        try:
            if answer.finish_reason == "length":
                raise MalformedOutput("truncated_output")
            sentences = parse_sentences(answer.text)
        except MalformedOutput as exc:
            self._stat(state, "rejections", f"report:malformed_output_{exc.code}")
            return {
                "report_attempt": attempt,
                "report_feedback": [f"malformed output ({exc.code})"],
                "sentences": [],
            }
        self._status(state, Step.REPORT_DRAFTING, "completed", attempt=attempt)
        return {"report_attempt": attempt, "sentences": sentences, "report_feedback": []}

    def verify_report(self, state: RunState) -> dict[str, Any]:
        sentences, row, intent = state["sentences"], state["row"], state["intent"]
        feedback: list[str] = []
        for check in check_sentences(sentences, row, intent):
            for code in check.failures:
                self._stat(state, "rejections", f"report:{code}")
                feedback.append(f"sentence {check.index + 1}: {code}")
        if feedback:
            return {"report_feedback": feedback}
        evidence_text = premise(intent, state["profile"], row)
        try:
            scores = self.deps.model.check(
                [(evidence_text, s["text"]) for s in sentences], cancel=self._token(state)
            )
        except InferenceCancelled:
            raise
        except ModelError as exc:
            self._stat(state, "model_errors", f"check:{exc.code}")
            return {"narrative_status": "withheld_checker_unavailable"}
        threshold = self.deps.settings.checker_entailment_threshold
        values = [round(s.entailment, 4) for s in scores]
        self._stats_for(state)["checker_scores"] = values
        unsupported = [i for i, score in enumerate(scores) if score.entailment < threshold]
        if unsupported:
            for _ in unsupported:
                self._stat(state, "rejections", "report:claim_not_supported")
            return {
                "report_feedback": [
                    f"sentence {i + 1}: not supported by the verified figures" for i in unsupported
                ],
                "checker_scores": values,
            }
        self._status(state, Step.REPORT_VERIFICATION, "completed")
        return {"narrative_status": "verified", "checker_scores": values, "report_feedback": []}

    # -- planned analyses (app.reporting.analysis) ---------------------------------------

    def _fall_back(self, state: RunState, why: str, reason: str = "") -> dict[str, Any]:
        """No model plan passed. A plan written by the rules from the question's named parts
        answers instead; only a question a company total answers in full goes to the fixed
        questions. The answer never quietly becomes a simpler question."""

        self._stat(state, "rejections", f"plan:{why}")
        question = state["question"]
        if state.get("view") is not None:
            return self._view_plan(state, why, reason or (state.get("plan_feedback") or [""])[-1])
        if snapshot.FISCAL.search(question):
            first = state["dataset"].get("first_date")
            ref_date: date = state["dataset"]["reference_date"]
            if not (first and snapshot.fiscal_span(question, first, ref_date) is not None):
                return {
                    "terminal": self._abstain(AbstentionCode.VERIFICATION_FAILED, "fiscal_query")
                }
        last = an.no_split_reason(question) or reason or (state.get("plan_feedback") or [""])[-1]
        vocab = state.get("vocab") or self._vocab(state, [])
        needs = state.get("needs") or req.read_needs(question, vocab)
        reference: date = state["dataset"]["reference_date"]
        partly_after = any(p.kind == "days" and p.start <= reference < p.end for p in needs.periods)
        if (needs.beyond_totals or partly_after) and not state.get("ruled"):
            # A plain company total keeps the fixed questions' fuller report; days partly
            # after the data need the rules' plan, which answers the covered part.
            ruled = self._rule_plan(state, needs, vocab)
            if ruled is not None:
                return ruled
        if needs.beyond_totals:
            # The parts the fixed questions cannot carry (a product, a share, a rank ...)
            # would be dropped: say what could not be answered instead.
            parts = _named_parts(needs)
            terminal = self._abstain(AbstentionCode.UNSUPPORTED_REQUEST, f"unplanned:{why}")
            terminal["messages"] = (an.unanswered_message(last, parts), None)
            return {"terminal": terminal, "planning": False, "plan": None, "plan_feedback": []}
        decision = route(question, state["profile"], state["dataset"]["reference_date"])
        if decision.kind not in ("sales_report", "ask_model"):
            reading = read_question(self.deps.model, question, cancel=self._token(state))
            if reading is not None and reading.report:
                question = reading.report
        return {
            "planning": False,
            "fallback": True,
            "plan": None,
            "plan_feedback": [],
            "question": question,
            "fallback_reason": last,
        }

    def _rule_plan(
        self, state: RunState, needs: req.Needs, vocab: an.Vocab
    ) -> dict[str, Any] | None:
        """The rules' own plan of the question, checked like a model plan; None when the
        rules cannot write one."""

        reference: date = state["dataset"]["reference_date"]
        decision = route(state["question"], state["profile"], reference)
        latest = decision.intent.period if decision.intent is not None else None
        text = req.rule_plan(state["question"], needs, reference, latest)
        try:
            planned = an.read_plan(
                text, state["question"], vocab, state["profile"].included_statuses
            )
        except (an.PlanRejected, an.PlanUnsupported) as exc:
            self._stat(state, "rejections", f"rule_plan:{str(exc)[:80]}")
            return None
        planned = req.complete(planned, needs)
        clipped = self._clip(state, planned)
        if "terminal" in clipped:
            return {**clipped, "planning": False, "plan": None, "plan_feedback": []}
        planned = clipped["plan"]
        missing = req.unmet(planned, needs)
        if missing and len(missing) >= len(_named_parts(needs)):
            self._stat(state, "rejections", f"rule_plan:unmet:{'; '.join(missing)[:80]}")
            return None
        self._stats_for(state)["plan"] = planned.describe()
        self._stats_for(state)["rule_plan"] = True
        self._status(
            state,
            Step.PLANNING,
            "completed",
            label=f"{STEP_LABELS[Step.PLANNING]} by rules: {planned.describe()}",
        )
        return {
            "planning": True,
            "fallback": False,
            "plan": planned,
            "plan_feedback": [],
            "ruled": True,
            "needs": needs,
            "unmet": missing,
            "vocab": vocab,
            "analysis": None,
        }

    def _unasked_years(self, state: RunState, planned: an.Plan) -> str | None:
        """The years the question names, when the plan adds a period of another year that
        the data does not hold; None when it does not (or the question asks for "last
        year" or names no year, so other years may be meant)."""

        question = state["question"]
        named = sorted(set(an._YEAR.findall(question)))
        if not named or _RELATIVE_YEAR.search(question):
            return None
        asked = set(named) | ranged_years(question)
        for period in planned.periods:
            years = {str(period.start.year), str(period.end.year)}
            if not years & asked and self._unavailable(state, period) is not None:
                return " and ".join(named)
        return None

    def _clip(self, state: RunState, planned: an.Plan) -> dict[str, Any]:
        """Days partly after the end of the data keep their covered part, labelled as
        partial with the exact days on each side; any other period the data does not hold
        is refused as before."""

        reference: date = state["dataset"]["reference_date"]
        first: date | None = state["dataset"].get("first_date")
        question = state.get("question", "")
        # The model often fills a mandatory period with an arbitrary year. Keep
        # the full accessible span unless the caller supplied a time or view.
        if (
            first
            and question
            and not state.get("view")
            and not planned.invoice_snapshot
            and not names_time(question)
        ):
            everything = (day_period(first, reference),)
            if not planned.compared:
                planned = replace(planned, periods=everything)
            elif not planned.dims:
                planned = replace(planned, periods=everything, dims=("quarter",), top=None)
        spanned = self._years_as_span(planned, first, reference, question)
        if spanned is not planned and cov.asks_full_year(question):
            # "Full-year actuals from 2024 to 2026": complete years are required, as for a
            # single year, so a range the data holds only in part is refused with the
            # partial figures offered (review Dec 10, F2).
            years = [p.start.year for p in planned.periods]
            whole = cov.cover(cov.span_of_years(years[0], years[-1]), first, reference)
            if whole.covered is None or whole.uncovered:
                terminal = self._abstain(AbstentionCode.PERIOD_UNAVAILABLE, "full_year_partial")
                terminal["messages"] = cov.full_years_message(
                    years[0], years[-1], whole.covered, reference
                )
                return {"terminal": terminal}
        planned = spanned
        periods, uncovered = [], list(planned.uncovered)
        for period in planned.periods:
            if period.kind == "days" and period.start <= reference < period.end:
                periods.append(day_period(period.start, reference))
                uncovered.append(day_period(reference + timedelta(days=1), period.end))
                continue
            if period.kind == "range" and period.label == str(period.start.year):
                # "Sales by month in 2026": a year the data covers only in part keeps its
                # covered days, labelled partial; complete full-year actuals are refused
                # with the covered part offered. Compared years are never clipped (a
                # partial year beside a whole one would mislead).
                part = cov.cover(period, first, reference)
                if part.partial and cov.asks_full_year(state["question"]):
                    terminal = self._abstain(AbstentionCode.PERIOD_UNAVAILABLE, "full_year_partial")
                    terminal["messages"] = cov.full_year_message(
                        period.start.year, part.covered, reference
                    )
                    return {"terminal": terminal}
                if part.partial and len(planned.periods) == 1 and part.covered is not None:
                    periods.append(part.covered)
                    uncovered.extend(part.uncovered)
                    continue
            if len(planned.periods) == 1 and planned.time_dim and period.start <= reference:
                # A trend over a span that runs past the data ("month by month from Jan to
                # Jun" with data to 15 Jun): the covered months are shown, the last one
                # labelled partial, and the days after the data are said to be unavailable.
                part = cov.cover(period, first, reference)
                if part.partial and part.covered is not None:
                    periods.append(part.covered)
                    uncovered.extend(part.uncovered)
                    continue
            if (late := self._unavailable(state, period)) is not None:
                return {"terminal": late}
            periods.append(period)
        if not uncovered:
            return {"plan": planned}
        return {
            "plan": an.replace_plan(planned, periods=tuple(periods), uncovered=tuple(uncovered))
        }

    @staticmethod
    def _years_as_span(
        planned: an.Plan, first: date | None, reference: date, question: str = ""
    ) -> an.Plan:
        """Three or more consecutive whole years compared ("how did yearly sales change from
        2024 to 2026?") where the data covers an end year only in part: one span split by
        year instead, so the covered part is answered with each partial year named (a
        compared period the data does not hold in full is refused). Only the two end years
        planned count too when the question names them as a range ("from 2024 to 2026"):
        every year between them is included whether or not the data holds them in full
        (review Dec 10, F2), unless the question asks for just those two years ("between
        2024 and 2026 only")."""

        years = planned.periods
        if not planned.compared or planned.dims or len(years) < 2:
            return planned
        if not all(
            p.start == date(p.start.year, 1, 1) and p.end == date(p.start.year, 12, 31)
            for p in years
        ):
            return planned
        firsts = [p.start.year for p in years]
        ranged = not _JUST_TWO_YEARS.search(question) and any(
            [int(y) for y in m.groups() if y] == [firsts[0], firsts[-1]]
            for m in _YEAR_RANGE.finditer(question)
        )
        consecutive = firsts == list(range(firsts[0], firsts[-1] + 1))
        if not (ranged or (consecutive and len(years) >= 3)):
            return planned
        if ranged and not consecutive:
            # The planner kept only the range's end years: compare every year in it.
            every = tuple(cov.year_period(y) for y in range(firsts[0], firsts[-1] + 1))
            planned = an.replace_plan(planned, periods=every)
            years = planned.periods
        held = all((first is None or p.start >= first) and p.end <= reference for p in years)
        if held or (first is not None and years[-1].end < first) or years[0].start > reference:
            return planned
        whole = span((years[0].start.year, 1), (years[-1].start.year, 12))
        if whole is None:
            return planned
        return an.replace_plan(planned, periods=(whole,), dims=("year",))

    def _model_call(self, state: RunState, purpose: str, answer: Any) -> None:
        self._stat(
            state,
            "model_calls",
            {
                "purpose": purpose,
                "seconds": round(answer.total_seconds, 3),
                "ttft": answer.ttft_seconds,
                "tokens": answer.completion_tokens,
            },
        )

    def _query(self, state: RunState, sql: str) -> QueryResult:
        executor = self.deps.executor
        assert executor is not None  # noqa: S101 - planning only runs with an executor
        return executor.execute(
            tenant_id=state["tenant_id"], user_id=state["user_id"], run_id=state["run_id"], sql=sql
        )

    def _vocab(self, state: RunState, customers: list[str]) -> an.Vocab:
        rows = self._query(state, an.vocab_sql()).rows
        names: list[str] = []
        if customers:
            names = [str(r[0]) for r in self._query(state, an.customer_sql(customers)).rows]
        return an.vocab_from(rows, names)

    def plan(self, state: RunState) -> dict[str, Any]:  # noqa: PLR0915 - one planning pass
        attempt = state.get("plan_attempt", 0) + 1
        if attempt > 1:
            self._status(
                state,
                Step.PLANNING,
                "retrying",
                attempt=attempt,
                max_attempts=self.max_drafts,
                label="Planning again",
            )
        elif self.deps.model.mode is ModelMode.GATEWAY:
            self._stats_for(state)["served_models"] = self.deps.model.served_models(
                self._token(state)
            ).summary()
        dataset = state["dataset"]
        hints = an.question_customer_hints(state["question"])
        vocab = state.get("vocab") or self._vocab(state, hints)
        try:
            answer = self.deps.model.chat(
                plan_messages(
                    state["question"],
                    vocab,
                    dataset.get("first_date"),
                    dataset["reference_date"],
                    state.get("plan_feedback"),
                ),
                purpose="plan",
                max_tokens=PLAN_MAX_TOKENS,
                cancel=self._token(state),
            )
        except InferenceCancelled:
            raise
        except ModelError as exc:
            if state.get("view") is None:
                raise
            # The dashboard works without a model, and so do the questions its rules can plan.
            self._stat(state, "model_errors", f"plan:{exc.code}")
            if not isinstance(exc, GatewayBusy):
                return self._view_plan({**state, "vocab": vocab}, "model_unavailable")
            by_rules = self._view_plan({**state, "vocab": vocab}, "model_busy")
            if "terminal" in by_rules:
                raise  # "not from this view" would be wrong: the model can plan it later
            return by_rules
        self._model_call(state, "plan", answer)
        if names := an.asked_customers(answer.text):
            merged = list(dict.fromkeys([*hints, *names]))
            vocab = self._vocab(state, merged)
        try:
            if answer.finish_reason == "length":
                raise an.PlanRejected(["the plan was cut off: reply with the JSON object only"])
            planned = an.read_plan(
                answer.text, state["question"], vocab, state["profile"].included_statuses
            )
        except an.PlanUnsupported as exc:
            self._stat(state, "rejections", f"plan:unsupported:{exc.reason[:60]}")
            reference: date = state["dataset"]["reference_date"]
            if _COVERAGE_REASON.search(exc.reason) and not state.get("ruled"):
                # "Partly after the data" is not a gap in the data's figures: the rules
                # plan the asked days and report the covered part with its exact dates.
                return self._fall_back(state, "plan_unsupported_coverage", exc.reason)
            for year in sorted({int(y) for y in an._YEAR.findall(state["question"])}):
                whole = span((year, 1), (year, 12))
                if (
                    whole is not None
                    and whole.start > reference
                    and not an.FORECAST.search(f"{exc.reason} {state['question']}")
                    and (late := self._unavailable(state, whole)) is not None
                ):
                    return {"terminal": late}  # "monthly sales in 2027": a period, not a gap
            if (
                not state.get("ruled")
                # The fixed questions' reasons ("comparison", "average", "grain") are
                # parts the planner answers; only a forecast or another currency is not.
                and unsupported_reason(state["question"]) not in _NOT_PLANNABLE
                and an.no_split_reason(state["question"]) is None
                and not req.outside_the_data(state["question"])
            ):
                # Only the model calls it unsupported (a zero baseline's percentage, say):
                # the rules plan it when they can name its parts. Named days are a grain
                # the fixed questions lack, not the planner; a weekly split stays refused.
                needs = req.read_needs(state["question"], vocab)
                if needs.beyond_totals and (ruled := self._rule_plan(state, needs, vocab)):
                    return ruled
            terminal = self._abstain(AbstentionCode.UNSUPPORTED_REQUEST, "plan_unsupported")
            terminal["messages"] = (an.unsupported_message(exc.reason), None)
            return {"terminal": terminal}
        except an.PlanRejected as exc:
            for problem in exc.problems:
                self._stat(state, "rejections", f"plan:{problem[:80]}")
            if attempt >= self.max_drafts:
                return self._fall_back(state, "plan_rejected", "; ".join(exc.problems))
            return {"plan_attempt": attempt, "plan_feedback": exc.problems, "vocab": vocab}
        needs = req.read_needs(state["question"], vocab)
        planned = req.complete(planned, needs)
        missing = req.unmet(planned, needs)
        if missing:
            # The plan answers a different, smaller question: say what it leaves out.
            problem = "the plan leaves out " + "; ".join(missing)
            self._stat(state, "rejections", f"plan:unmet:{problem[:80]}")
            if attempt >= self.max_drafts:
                return self._fall_back(
                    {**state, "needs": needs, "vocab": vocab}, "plan_incomplete", problem
                )
            return {
                "plan_attempt": attempt,
                "plan_feedback": [problem],
                "vocab": vocab,
                "needs": needs,
            }
        if (named := self._unasked_years(state, planned)) is not None:
            # "Largest quarter-on-quarter change in 2025": a reviewer may ask for last
            # year's quarters too, and the data may not hold them. The question named only
            # its own years, so another year's missing period is the plan's error, not a
            # period to refuse.
            problem = f"the question names only {named}: plan only those periods"
            self._stat(state, "rejections", f"plan:{problem[:80]}")
            if attempt >= self.max_drafts:
                return self._fall_back(
                    {**state, "needs": needs, "vocab": vocab}, "plan_unasked_period", problem
                )
            return {
                "plan_attempt": attempt,
                "plan_feedback": [problem],
                "vocab": vocab,
                "needs": needs,
            }
        clipped = self._clip(state, planned)
        if "terminal" in clipped:
            return clipped
        planned = clipped["plan"]
        self._stats_for(state)["plan"] = planned.describe()
        return {
            "plan": planned,
            "plan_attempt": attempt,
            "plan_feedback": [],
            "vocab": vocab,
            "needs": needs,
            "unmet": [],
        }

    def check_plan(self, state: RunState) -> dict[str, Any]:
        planned = state["plan"]
        assert planned is not None  # noqa: S101 - set by the plan node
        if state.get("ruled"):
            self._status(state, Step.PLAN_CHECK, "completed", label="Checked the plan by rules")
            return {"plan_feedback": []}
        answer = self.deps.model.chat(
            check_messages(state["question"], planned, state["dataset"]["reference_date"]),
            purpose="plan_check",
            max_tokens=CHECK_MAX_TOKENS,
            cancel=self._token(state),
        )
        self._model_call(state, "plan_check", answer)
        try:
            answers, problem = an.plan_check_answer(answer.text)
        except MalformedOutput as exc:
            answers, problem = False, f"the review could not be read ({exc.code})"
        overridden = False
        if not answers:
            self._stat(state, "rejections", f"plan_check:{problem[:80]}")
            if state.get("plan_attempt", 0) >= self.max_drafts:
                needs = state.get("needs")
                substituted = an.no_split_reason(state["question"]) is not None
                if needs is not None and not substituted and not req.unmet(planned, needs):
                    # Every part the question names is in the plan (checked by rules): the
                    # reviewer's last objection is recorded, not obeyed. Never for a split
                    # the data does not have (weekly shown by month): that stays refused.
                    self._stat(state, "rejections", "plan_check:overridden_by_rules")
                    overridden = True
                else:
                    return self._fall_back(state, "plan_check_failed", problem)
            else:
                return {
                    "plan_feedback": [f"a reviewer said it does not answer the question: {problem}"]
                }
        reference: date = state["dataset"]["reference_date"]
        label = f"{STEP_LABELS[Step.PLANNING]}: {planned.describe()}"
        said = [n for n in planned.notes if not n.startswith("Shown as")]
        if said:
            label += " \u2014 " + " ".join(said)
        if not an._YEAR.search(state["question"]):
            label += f" (sales data up to {_day(reference)})"
        self._status(state, Step.PLANNING, "completed", label=label)
        check_label = (
            "Checked the plan covers every part of the question (rules)"
            if overridden
            else STEP_LABELS[Step.PLAN_CHECK]
        )
        self._status(state, Step.PLAN_CHECK, "completed", label=check_label)
        return {"plan_feedback": []}

    def analyse(self, state: RunState) -> dict[str, Any]:
        planned, profile = state["plan"], state["profile"]
        assert planned is not None  # noqa: S101 - set by the plan node
        view = state.get("view")
        if view is not None:
            regions = self._vocab(state, []).values.get("region", ())
            try:
                planned = limit_plan(planned, view, profile.included_statuses, regions)
            except OutsideView as exc:
                terminal = self._abstain(AbstentionCode.UNSUPPORTED_REQUEST, "outside_view")
                terminal["messages"] = exc.messages
                return {"terminal": terminal}
            for missing, why, messages in (
                (self._unnamed_customers, "unnamed_customers", UNNAMED_CUSTOMERS),
                (self._unplaced_orders, "unplaced_orders", UNPLACED_ORDERS),
                (self._incomplete_lines, "incomplete_lines", INCOMPLETE_LINES),
            ):
                if missing(state, planned):
                    terminal = self._abstain(AbstentionCode.UNSUPPORTED_REQUEST, why)
                    terminal["messages"] = messages
                    return {"terminal": terminal}
        ran = self.run_plan(state, planned)
        if "parts" not in ran:
            return ran
        parts = ran["parts"]
        self._status(state, Step.QUERY_EXECUTION, "completed")
        self._checked(state)
        first = parts[0]
        analysis = {
            "groups": first["groups"],
            "totals": first["totals"],
            "evidence": [e for p in parts for e in p["evidence"]],
            "currency": first["currency"],
        }
        if len(parts) == 1:
            return {
                "plan": planned,
                "analysis": analysis,
                "facts": first["found"],
                "summary_attempt": 0,
                "zero": first["zero"],
                "trend": first["trend"],
            }
        return {
            "analysis": {**analysis, "by_currency": parts},
            "facts": [f for p in parts for f in p["found"]],
            "summary_attempt": 0,
            "zero": all(p["zero"] for p in parts),
            "trend": all(p["trend"] for p in parts),
        }

    def run_plan(self, state: RunState, planned: an.Plan) -> dict[str, Any]:
        """Run one checked plan: its SQL passes the read-only rules, the caller's access to
        the dataset is checked now, and every currency is read, checked against its own total
        and saved as evidence by itself. ``{"parts": [...]}`` with one part per currency, or
        the dict that ends or re-plans the run. The Chat's reports and the Consultant's sales
        figures both come from here, so one plan gives both the same numbers."""

        profile = state["profile"]
        try:
            for sql in an.compile_sql(planned):
                validate_sql(sql)
        except SqlRejected as exc:
            logger.warning("analysis_sql_rejected", extra={"code": exc.code})
            return self._fall_back(state, f"sql_{exc.code}")
        self._sql_checked(state)
        with self._tx(state) as conn:
            decision = authorize_dataset(conn, state["user_id"], profile.resource_id)
        if not decision.allowed:
            return {"terminal": self._revoked(decision.reason.value, "before_execution")}
        try:
            # Amounts in different currencies are never added together (no verified
            # conversion rule): each currency is reported on its own, as itself.
            currencies = (
                [(planned.currency, 0)]
                if planned.currency is not None
                else self._currencies(state, planned)
            )
        except (QueryError, SqlRejected) as exc:
            return self._fall_back(state, f"currency_{getattr(exc, 'code', 'check')}")
        single = len(currencies) <= 1
        parts = []
        for code, orders in currencies or [(profile.currency, 0)]:
            one = planned if single else replace(planned, currency=code)
            part = self._analyse_one(state, one, code)
            if "found" not in part:
                return part
            parts.append({**part, "currency": code, "orders": orders})
        return {"parts": parts}

    def _sql_checked(self, state: RunState) -> None:
        self._status(
            state, Step.SQL_VALIDATION, "completed", label="Wrote a read-only query from the plan"
        )

    def _checked(self, state: RunState) -> None:
        self._status(
            state,
            Step.QUERY_VERIFICATION,
            "completed",
            label="Checked the figures add up to the totals",
        )

    def _analyse_one(self, state: RunState, planned: an.Plan, currency: str) -> dict[str, Any]:
        """Run, check and save one plan (one currency): its groups, totals, evidence and
        calculated sentences, or the dict that ends or re-plans the run."""

        grouped_sql, totals_sql = an.compile_sql(planned)
        try:
            grouped_ok, totals_ok = validate_sql(grouped_sql), validate_sql(totals_sql)
        except SqlRejected as exc:
            return self._fall_back(state, f"sql_{exc.code}")
        try:
            grouped = self._query(state, grouped_ok.deparsed)
            totals = self._query(state, totals_ok.deparsed)
        except QueryError as exc:
            if exc.code == "too_many_rows" and state.get("plan_attempt", 0) < self.max_drafts:
                return {"plan_feedback": ["too many groups: use a longer step, a filter or top"]}
            return self._fall_back(state, f"query_{exc.code}")
        read = self._read_result(state, planned, grouped, totals)
        if "terminal" in read or "planning" in read:
            return read
        groups, total, zero = read["groups"], read["totals"], read["zero"]
        if len(groups) > state.get("group_limit", an.MAX_GROUPS):
            if state.get("plan_attempt", 0) < self.max_drafts:
                return {
                    "plan_feedback": [
                        f"{len(groups)} groups is too many to show (at most {an.MAX_GROUPS}): "
                        "use a longer step, a filter or top"
                    ]
                }
            return self._fall_back(state, "too_many_groups")
        record: dict[str, Any] = {
            "analysis_plan": planned.describe(),
            "profile_version": state["profile"].version,
        }
        if planned.currency:
            record["currency"] = planned.currency
        saved = []
        for sql, result, what in (
            (grouped_ok, grouped, "grouped"),
            (totals_ok, totals, "totals"),
        ):
            evidence = self._save_evidence(state, sql.original, result, {**record, "part": what})
            if isinstance(evidence, dict) and "terminal" in evidence:
                return evidence
            saved.append(evidence)
        found = an.facts(planned, groups, total, currency)
        trend = an.is_trend(planned, groups)
        if trend:
            # The fixed trend answer, then any other calculation the question named.
            asked = [f for f in found if f.required and f.kind not in an.TREND_KINDS]
            found = [*an.trend_facts(planned, groups, currency), *asked]
        extra = self._coverage_facts(state, planned, total, currency, zero)
        if isinstance(extra, dict):
            return extra
        if not zero and (empty := an.empty_days(planned, groups)):
            # "By day" with days that sold nothing: say which, not only the days with rows.
            span_days = (planned.periods[0].end - planned.periods[0].start).days + 1
            extra.append(an.empty_days_fact(planned, empty, span_days))
        found[:0] = extra
        if "customer_names" in planned.extras or "customer" in planned.dims:
            names_sql = validate_sql(an.customer_names_sql(planned))
            try:
                names = self._query(state, names_sql.deparsed)
            except QueryError as exc:
                return self._fall_back(state, f"query_{exc.code}")
            evidence = self._save_evidence(
                state, names_sql.original, names, {**record, "part": "customer_names"}
            )
            if isinstance(evidence, dict) and "terminal" in evidence:
                return evidence
            saved.append(evidence)
            if names.rows[0][1] or "customer_names" in planned.extras:
                found.insert(
                    0, an.customer_names_fact(planned, names.rows[0], len(saved) - 1, currency)
                )
        return {
            "groups": groups,
            "totals": total,
            "zero": zero,
            "evidence": saved,
            "found": found,
            "trend": trend,
        }

    def _read_result(
        self, state: RunState, planned: an.Plan, grouped: QueryResult, totals: QueryResult
    ) -> dict[str, Any]:
        """The checked groups and totals; a covered, unfiltered total with no matching
        order is a verified zero, which is not the same answer as unavailable data."""

        try:
            groups, total = an.read_groups(
                planned, grouped.columns, grouped.rows, totals.columns, totals.rows
            )
            return {"groups": groups, "totals": total, "zero": False}
        except an.ResultRejected as exc:
            if exc.code != "no_matching_rows":
                return self._fall_back(state, f"result_{exc.code}")
            if planned.group_dims or planned.filters or not self._covered(state, planned):
                return {"terminal": self._abstain(AbstentionCode.NO_ACCESSIBLE_DATA, exc.code)}
        try:
            groups, total = an.read_groups(
                planned, grouped.columns, grouped.rows, totals.columns, totals.rows, zero_ok=True
            )
        except an.ResultRejected as again:
            return self._fall_back(state, f"result_{again.code}")
        return {"groups": groups, "totals": total, "zero": True}

    def _coverage_facts(
        self,
        state: RunState,
        planned: an.Plan,
        total: dict[str, Decimal],
        currency: str,
        zero: bool,
    ) -> list[an.Fact] | dict[str, Any]:
        """The sentences that lead with what the figures cover: the partial part of the
        asked days, every covered day of a plain "Total sales", or a verified zero."""

        found: list[an.Fact] = []
        if zero:
            found.append(an.zero_fact(planned, currency))
        ask = state.get("total_ask")
        if ask is not None and ask.year is None and not zero:
            try:
                empty = self._empty_months(state, planned.periods[0], planned.currency)
            except (QueryError, SqlRejected) as exc:
                return self._fall_back(state, f"gaps_{getattr(exc, 'code', 'check')}")
            found.append(an.all_data_fact(planned, total, currency, empty))
        if (
            not ask
            and not planned.invoice_snapshot
            and not planned.uncovered
            and not planned.compared
            and planned.whole.start == state["dataset"].get("first_date")
            and planned.whole.end == state["dataset"]["reference_date"]
        ):
            found.append(
                an.Fact(
                    f"All available data: {planned.whole.label}.",
                    f"كل البيانات: {planned.whole.label}.",
                    (),
                    (),
                    (planned.whole.label,),
                    (),
                    "coverage",
                )
            )
        if planned.uncovered:
            reference: date = state["dataset"]["reference_date"]
            found.append(an.partial_fact(planned, total, reference, currency))
        return found

    def _save_evidence(
        self, state: RunState, sql: str, result: QueryResult, semantics: dict[str, Any]
    ) -> Any:
        profile, dataset = state["profile"], state["dataset"]
        with self._tx(state) as conn:
            decision = authorize_dataset(conn, state["user_id"], profile.resource_id)
            if not decision.allowed:
                return {"terminal": self._revoked(decision.reason.value, "evidence")}
            epoch = conn.execute(text("SELECT policy_epoch FROM tenants")).scalar_one()
            evidence_id, digest = store.insert_evidence(
                conn,
                tenant_id=state["tenant_id"],
                run_id=state["run_id"],
                owner_user_id=state["user_id"],
                resource_id=profile.resource_id,
                report_key=profile.report_key,
                model_sql=sql,
                result=result,
                semantics=semantics,
                dataset_fingerprint=f"{dataset['dataset']}:{dataset['fingerprint']}",
                policy_epoch=int(epoch),
            )
            self._audit(
                conn,
                state,
                event_type="report.query",
                action="dataset.query",
                resource_id=profile.resource_id,
                decision="allow",
                reason="query_executed",
                details={
                    "run_id": str(state["run_id"]),
                    "evidence_id": str(evidence_id),
                    "row_count": len(result.rows),
                    "policy_epoch": int(epoch),
                },
            )
        return (str(evidence_id), digest)

    def summarise(self, state: RunState) -> dict[str, Any]:
        planned, data = state["plan"], state["analysis"]
        assert planned is not None  # noqa: S101 - set by the plan node
        attempt = state.get("summary_attempt", 0) + 1
        if attempt > 1:
            self._status(
                state,
                Step.REPORT_DRAFTING,
                "retrying",
                attempt=attempt,
                max_attempts=self.max_drafts,
            )
        groups, totals, found = data["groups"], data["totals"], state["facts"]
        if (
            planned.uncovered
            or snapshot.month_extreme(state["question"])
            or snapshot.FISCAL.search(state["question"])
            or any(f.kind == "customer_names" for f in found)
            or planned.invoice_snapshot
            or state.get("zero")
            or state.get("total_ask") is not None
            or data.get("by_currency")
            or state.get("trend")
        ):
            # Part of the asked days is after the data (or a verified zero, or a plain
            # total over the covered days): the calculated sentences say which days are
            # covered before any amount, so no drafted summary is used. Figures in more
            # than one currency are written out per currency by rules too.
            return {"summary_attempt": self.max_drafts, "summary_feedback": [], "summary": []}
        try:
            answer = self.deps.model.chat(
                summary_messages(
                    state["question"],
                    planned,
                    groups,
                    totals,
                    found,
                    data.get("currency", state["profile"].currency),
                    state.get("summary_feedback"),
                ),
                purpose="summary",
                max_tokens=SUMMARY_MAX_TOKENS,
                cancel=self._token(state),
            )
        except InferenceCancelled:
            raise
        except ModelError as exc:
            self._stat(state, "model_errors", f"summary:{exc.code}")
            return {"summary_attempt": self.max_drafts, "summary_feedback": [], "summary": []}
        self._model_call(state, "summary", answer)
        try:
            sentences = an.parse_summary(answer.text)
        except MalformedOutput as exc:
            self._stat(state, "rejections", f"summary:malformed_output_{exc.code}")
            return {
                "summary_attempt": attempt,
                "summary_feedback": [f"malformed output ({exc.code})"],
                "summary": [],
            }
        problems, cites = an.check_summary(sentences, planned, groups, totals, found)
        if problems:
            for problem in problems:
                self._stat(state, "rejections", f"summary:{problem[:80]}")
            return {"summary_attempt": attempt, "summary_feedback": problems, "summary": []}
        sentences, cites = an.drop_repeats(sentences, cites)
        self._status(state, Step.REPORT_DRAFTING, "completed", attempt=attempt)
        self._status(
            state,
            Step.REPORT_VERIFICATION,
            "completed",
            label="Checked every number in the summary",
        )
        return {
            "summary_attempt": attempt,
            "summary_feedback": [],
            "summary": sentences,
            "summary_cites": cites,
        }

    def _analysis_result(
        self, state: RunState, message_id: UUID
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        planned, data, profile = state["plan"], state["analysis"], state["profile"]
        assert planned is not None  # noqa: S101 - published only with a plan
        groups = data["groups"]
        evidence_id, digest = data["evidence"][0]
        parts = data.get("by_currency") or []
        narrative: list[dict[str, Any]] = []
        found = state["facts"]
        needs = state.get("needs")
        if parts:
            built, narrative = self._currency_tables(planned, parts)
        else:
            built = an.build_table(
                planned,
                groups,
                evidence_id,
                data.get("currency", profile.currency),
                data["totals"],
                data["evidence"][1][0],
            )
        if parts:  # written out per currency by rules (see _currency_tables)
            status, label = "calculated", VerificationLabel.CALCULATED
        elif state.get("summary"):
            status, label = "numbers_checked", VerificationLabel.NUMBERS_CHECKED
            summary = list(state["summary"])
            for sentence, cited in zip(summary, state.get("summary_cites") or [], strict=False):
                ids = [built.cite_ids[c] for c in cited if c in built.cite_ids]
                narrative.append({"text": sentence, "citations": ids})
            # Every asked-for calculation is stated: one the drafted summary left out is
            # added as its calculated sentence (it leads when it says what is covered).
            asked = an.required_facts(
                found,
                summary,
                growth=bool(needs and needs.most_growth),
                compare=bool(needs and needs.compare and len(needs.periods) == 2),
            )
            for fact in asked:
                ids = [built.cite_ids[c] for c in fact.cites if c in built.cite_ids]
                item = {"text": fact.english, "citations": ids}
                if fact.kind in ("partial", "customer_names") or (
                    fact.kind == "coverage" and not fact.numbers
                ):
                    narrative.insert(0, item)
                else:
                    narrative.append(item)
        else:
            status, label = "calculated", VerificationLabel.CALCULATED
            for fact in found if state.get("trend") else an.lead_facts(found):
                ids = [built.cite_ids[c] for c in fact.cites if c in built.cite_ids]
                narrative.append({"text": fact.english, "citations": ids})
        missing = self._closing_lines(state, planned, needs, narrative)
        included = planned.statuses or tuple(profile.status_domain)
        mode = state["inference_mode"]
        verification: dict[str, Any] = {
            "label": label.value,
            "figures": "exact_decimal_match_to_evidence",
            "query_semantics": "written_by_rules_from_a_checked_plan",
            "join_multiplicity": "verified_groups_add_up_to_totals",
            "narrative": status,
            "inference_mode": mode,
            "checker": None,
        }
        if mode == ModelMode.FAKE.value:
            verification["inference_label"] = FAKE_LABEL
        if missing:
            verification["coverage"] = {"complete": False, "unanswered": missing}
        else:
            verification["coverage"] = {"complete": True, "unanswered": []}
        keys = planned.group_dims
        fingerprint = self._fingerprint(state)
        chart = an.chart_spec(planned, groups)
        if parts:  # one axis cannot hold amounts in two currencies: the table shows them
            chart |= {"kind": "table", "notes": ["Currencies are not drawn on one chart."]}
        result = {
            "message_id": str(message_id),
            "report_key": profile.report_key,
            "title": planned.title(),
            "period": planned.whole.model_dump(mode="json"),
            "definition": {
                "date_basis": (
                    "invoice_issue_date"
                    if planned.date_basis == "issue_date"
                    else profile.date_basis
                ),
                "included_statuses": list(included),
                "excluded_statuses": [s for s in profile.status_domain if s not in included],
                "currency": (
                    " and ".join(p["currency"] for p in parts) + " (each shown separately)"
                    if parts
                    else data.get("currency", profile.currency)
                ),
                **({"currencies": [p["currency"] for p in parts]} if parts else {}),
                "tax_treatment": profile.tax_treatment,
                "grain": "by_" + "_and_".join(keys) if keys else "period_total",
            },
            # The days the figures cover, the asked days they do not, and the cutoff.
            "data_coverage": {
                "covered": [p.model_dump(mode="json") for p in planned.periods],
                "unavailable": [p.model_dump(mode="json") for p in planned.uncovered],
                "partial": bool(planned.uncovered),
                "cutoff": (
                    planned.invoice_snapshot or state["dataset"]["reference_date"]
                ).isoformat(),
                "verified_zero": bool(state.get("zero")),
            },
            "table": {
                "columns": built.columns,
                "rows": built.rows,
                **({"row_labels": built.row_labels} if keys or parts else {}),
            },
            "narrative": narrative,
            "citations": built.citations,
            "verification": verification,
            "evidence": {
                "evidence_id": evidence_id,
                "result_sha256": digest,
                "dataset_fingerprint": fingerprint,
            },
            "more_evidence": [
                {"evidence_id": eid, "result_sha256": dig, "dataset_fingerprint": fingerprint}
                for eid, dig in data["evidence"][1:]
            ],
            "analysis": {
                "plan": planned.describe(),
                "measures": list(planned.measures),
                "group_by": list(keys),
            },
            "chart": chart,
        }
        return result, built.citations

    @staticmethod
    def _closing_lines(
        state: RunState, planned: an.Plan, needs: req.Needs | None, narrative: list[dict[str, Any]]
    ) -> list[str]:
        """After the figures: what "revenue" means here, then any part not answered.
        Returns the unanswered parts."""

        if (basis := an.basis_fact(state["question"], planned)) is not None:
            narrative.append({"text": basis.english, "citations": []})
        missing = list(state.get("unmet") or [])
        if needs is not None:
            missing = list(dict.fromkeys([*missing, *req.unmet(planned, needs)]))
        if missing:
            narrative.append(
                {
                    "text": "Not answered here: "
                    + "; ".join(missing)
                    + ". The figures above cover the rest of the question.",
                    "citations": [],
                }
            )
        return missing

    @staticmethod
    def _currency_tables(
        planned: an.Plan, parts: list[dict[str, Any]]
    ) -> tuple[an.Built, list[dict[str, Any]]]:
        """One table with each currency's rows (cited to that currency's queries) and the
        calculated sentences of each currency, after one that says they are kept apart."""

        listed = ", ".join(f"{p['currency']} ({p['orders']:,} orders)" for p in parts)
        narrative: list[dict[str, Any]] = [
            {
                "text": f"The orders in {planned.whole.label} are in {len(parts)} currencies: "
                f"{listed}. There is no verified conversion rule, so each currency's figures "
                "are shown separately and are not added into one total.",
                "citations": [],
            }
        ]
        combined = an.Built([], [], [], [])
        for part in parts:
            one = replace(planned, currency=part["currency"])
            (grouped_id, _d), (totals_id, _t) = part["evidence"][:2]
            built = an.build_table(
                one, part["groups"], grouped_id, part["currency"], part["totals"], totals_id
            )
            combined.columns = combined.columns or built.columns
            offset = len(combined.rows)
            renamed: dict[str, str] = {}
            for cite in built.citations:
                new_id = f"c{len(combined.citations) + 1}"
                renamed[cite["citation_id"]] = new_id
                label = f"{cite['label']} ({part['currency']})"
                combined.citations.append({**cite, "citation_id": new_id, "label": label})
            for row in built.rows:
                combined.rows.append(
                    [{**cell, "citation_id": renamed[cell["citation_id"]]} for cell in row]
                )
            combined.row_labels += [f"{part['currency']} · {x}" for x in built.row_labels]
            for (index, key), cid in built.cite_ids.items():
                combined.cite_ids[offset + index, key] = renamed[cid]
            for fact in part["found"] if part["trend"] else an.lead_facts(part["found"]):
                ids = [renamed[built.cite_ids[c]] for c in fact.cites if c in built.cite_ids]
                narrative.append({"text": fact.english, "citations": ids})
        return combined, narrative

    # -- endings -------------------------------------------------------------------

    @staticmethod
    def _abstain(code: AbstentionCode, private: str) -> Terminal:
        return {"kind": "abstain", "code": code, "private": private}

    @staticmethod
    def _revoked(private: str, stage: str) -> Terminal:
        return {"kind": "fail", "code": ErrorCode.ACCESS_REVOKED, "private": f"{stage}:{private}"}

    def _closed(
        self, conn: Any, state: Any, sources: Mapping[UUID, int | None], stage: str
    ) -> Terminal | None:
        """The end of the run when one of ``sources`` may no longer be shown to the user or
        changed since it was read, else None. The rows stay locked until the transaction
        ends; the caller holds the policy epoch."""

        from app.documents import access  # noqa: PLC0415 - avoid an import cycle
        from app.documents.store import lock_documents  # noqa: PLC0415

        locked = lock_documents(conn, sorted(sources))
        closed = access.first_closed(conn, state["user_id"], locked, sources)
        if closed is None:
            return None
        document_id, reason = closed
        self._audit(
            conn,
            state,
            event_type="document.publish",
            action="resource.read",
            resource_id=document_id,
            decision="deny",
            reason=reason,
            details={"run_id": str(state["run_id"]), "stage": stage},
        )
        return self._revoked(reason, stage)

    @staticmethod
    def _disabled(stage: str) -> Terminal:
        return {"kind": "fail", "code": ErrorCode.CAPABILITY_DISABLED, "private": f"{stage}:pack"}

    def _build_result(
        self, state: RunState, message_id: UUID
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        profile, sections = state["profile"], state["sections"]
        intent, form = sections[0].intent, state["form"]
        many = len(sections) > 1
        narrative_status = state.get("narrative_status") or "withheld_failed_verification"
        citations: list[dict[str, Any]] = []
        cite_ids: dict[tuple[int, str], str] = {}
        rows = []
        for index, section in enumerate(sections):
            cells = []
            for column in OUTPUT_COLUMNS:
                cid = cite_ids[index, column] = f"c{len(citations) + 1}"
                ref = {"evidence_id": section.evidence_id, "row": 0, "column": column}
                label = COLUMN_LABELS[column] + (f", {section.label}" if many else "")
                citations.append({"citation_id": cid, **ref, "label": label})
                value = section.row[column]
                display = (
                    f"{int(value):,}"
                    if column == "order_count"
                    else _money_display(intent.currency, value)
                )
                cells.append(
                    {
                        "column": column,
                        "value": value,
                        "display": display,
                        "ref": ref,
                        "citation_id": cid,
                    }
                )
            rows.append(cells)
        narrative = []
        if form != "total":
            narrative_status = "calculated"
            for sentence, cites in calculated_sentences(form, state["claim"], sections):
                narrative.append({"text": sentence, "citations": [cite_ids[c] for c in cites]})
        elif narrative_status == "verified":
            for drafted in state["sentences"]:
                narrative.append(
                    {
                        "text": drafted["text"],
                        "citations": [
                            cite_ids[0, c] for c in drafted["cites"] if (0, c) in cite_ids
                        ],
                    }
                )
        label = {
            "verified": VerificationLabel.VERIFIED_DEV_CHECKER,
            "calculated": VerificationLabel.CALCULATED,
        }.get(narrative_status, VerificationLabel.STRUCTURED_ONLY)
        mode = state["inference_mode"]
        verification: dict[str, Any] = {
            "label": label.value,
            "figures": "exact_decimal_match_to_evidence",
            "query_semantics": "verified_against_report_definition",
            "join_multiplicity": "verified_no_fan_out",
            "narrative": narrative_status,
            "inference_mode": mode,
            "checker": None,
        }
        if narrative_status == "verified" and mode == ModelMode.GATEWAY.value:
            verification["checker"] = {
                "model": self.deps.settings.model_checker_name,
                "revision": self.deps.settings.model_checker_revision,
                "status": "development_baseline_not_final_trained_checker",
                "threshold": self.deps.settings.checker_entailment_threshold,
                "threshold_status": "uncalibrated",
                "scores": state.get("checker_scores", []),
            }
        if mode == ModelMode.FAKE.value:
            verification["inference_label"] = FAKE_LABEL
        excluded = [s for s in profile.status_domain if s not in intent.included_statuses]
        result = {
            "message_id": str(message_id),
            "report_key": profile.report_key,
            "title": f"{profile.title}, {' compared with '.join(x.label for x in sections)}",
            "period": intent.period.model_dump(mode="json"),
            "definition": {
                "date_basis": intent.date_basis,
                "included_statuses": list(intent.included_statuses),
                "excluded_statuses": excluded,
                "currency": intent.currency,
                "tax_treatment": profile.tax_treatment,
                "grain": intent.grain,
            },
            "table": {
                "columns": [
                    {
                        "key": c,
                        "label": COLUMN_LABELS[c],
                        "type": "integer" if c == "order_count" else "money",
                    }
                    for c in OUTPUT_COLUMNS
                ],
                "rows": rows,
                **({"row_labels": [x.label for x in sections]} if many else {}),
            },
            "narrative": narrative,
            "citations": citations,
            "verification": verification,
            "evidence": self._evidence(state, sections[0]),
            **({"more_evidence": [self._evidence(state, x) for x in sections[1:]]} if many else {}),
        }
        return result, citations

    def _evidence(self, state: RunState, section: Section) -> dict[str, str]:
        return {
            "evidence_id": section.evidence_id,
            "result_sha256": section.evidence_sha256,
            "dataset_fingerprint": self._fingerprint(state),
        }

    @staticmethod
    def _arabic_summary(
        conn: Any, state: RunState, rows: list[list[dict[str, Any]]]
    ) -> dict[str, str]:
        if not store.asked_in_arabic(conn, state["run_id"]):
            return {}
        if state.get("plan") is not None and state.get("analysis"):
            lead = [f.arabic for f in an.lead_facts(state.get("facts") or [])]
            planned = state["plan"]
            if planned and (basis := an.basis_fact(state["question"], planned)) is not None:
                lead.append(basis.arabic)
            return {"arabic": " ".join(lead)}
        sections = state["sections"]
        answer = calculated_summary(state["form"], state["claim"], sections)
        lines = [
            sales_summary(section.intent.period, {c["column"]: c["display"] for c in cells})
            for section, cells in zip(sections, rows, strict=True)
        ]
        return {"arabic": " ".join([*([answer] if answer else []), *lines])}

    @staticmethod
    def _fingerprint(state: RunState) -> str:
        return f"{state['dataset']['dataset']}:{state['dataset']['fingerprint']}"

    def publish(self, state: RunState) -> dict[str, Any]:
        message_id = uuid.uuid4()
        if state.get("plan") is not None and state.get("analysis"):
            result, citations = self._analysis_result(state, message_id)
        else:
            result, citations = self._build_result(state, message_id)
        with self._tx(state) as conn:
            # Publication boundary: blocks concurrent policy-epoch bumps until commit.
            epoch = int(conn.execute(text("SELECT lock_tenant_policy_epoch()")).scalar_one())
            run = store.lock_run(conn, state["run_id"])
            if run is None or run.status in TERMINAL_STATUSES:
                return {"terminal": {"kind": "noop"}}
            if run.cancel_requested:
                return {"terminal": {"kind": "cancel", "code": ErrorCode.CANCELLED}}
            if not pack_enabled(conn, "report"):
                return {"terminal": self._disabled("publication")}
            decision = authorize_dataset(conn, state["user_id"], state["profile"].resource_id)
            self._audit(
                conn,
                state,
                event_type="report.publish",
                action="dataset.query",
                resource_id=state["profile"].resource_id,
                decision="allow" if decision.allowed else "deny",
                reason=decision.reason.value,
                details={"run_id": str(run.id), "policy_epoch": epoch},
            )
            if not decision.allowed:
                return {"terminal": self._revoked(decision.reason.value, "publication")}
            # Figures from uploaded files: the caller must still read every source file.
            if (denied := self._record_sources(conn, state)) is not None:
                return {"terminal": self._revoked(denied.reason.value, "publication_source")}
            rid, tid = state["run_id"], state["tenant_id"]
            store.append_event(
                conn,
                rid,
                tid,
                EventType.STATUS,
                {
                    "step": Step.PUBLICATION.value,
                    "state": "completed",
                    "label": STEP_LABELS[Step.PUBLICATION],
                    "inference": state["inference_mode"],
                    **(
                        {"inference_label": FAKE_LABEL} if state["inference_mode"] == "fake" else {}
                    ),
                },
            )
            store.append_event(
                conn,
                rid,
                tid,
                EventType.TOKEN,
                {
                    "message_id": str(message_id),
                    "part": "table",
                    "title": result["title"],
                    "table": result["table"],
                    "definition": result["definition"],
                    **self._arabic_summary(conn, state, result["table"]["rows"]),
                },
            )
            for index, sentence in enumerate(result["narrative"]):
                store.append_event(
                    conn,
                    rid,
                    tid,
                    EventType.TOKEN,
                    {
                        "message_id": str(message_id),
                        "part": "text",
                        "index": index,
                        "text": sentence["text"],
                        "citations": sentence["citations"],
                    },
                )
            for citation in citations:
                store.append_event(conn, rid, tid, EventType.CITATION, citation)
            store.append_event(
                conn,
                rid,
                tid,
                EventType.DONE,
                {
                    "message_id": str(message_id),
                    "outcome": Outcome.PUBLISHED.value,
                    "verification": result["verification"],
                    "abstention": None,
                    "inference": state["inference_mode"],
                },
            )
            stats = self._final_stats(state)
            store.update_run(
                conn,
                rid,
                status=RunStatus.PUBLISHED,
                result=result,
                policy_epoch_at_publication=epoch,
                outcome_code=result["verification"]["label"],
                stats=stats,
                finished_at="now",
            )
            store.finish_job(conn, rid)
        return {"terminal": {"kind": "published"}}

    def _final_stats(self, state: Any) -> dict[str, Any]:
        stats = dict(self._stats_for(state))
        stats["sql_attempts"] = state.get("sql_attempt", 0)
        stats["report_attempts"] = state.get("report_attempt", 0)
        stats["max_repairs"] = self.deps.settings.report_max_repairs
        return stats

    def finish(self, state: RunState) -> dict[str, Any]:
        terminal = state.get("terminal") or {
            "kind": "abstain",
            "code": AbstentionCode.VERIFICATION_FAILED,
            "private": "no_terminal",
        }
        kind = terminal["kind"]
        if kind in ("published", "noop"):
            return {}
        code = terminal.get("code")
        if kind == "abstain" and not isinstance(code, AbstentionCode):
            code = AbstentionCode.VERIFICATION_FAILED
        if kind != "abstain" and not isinstance(code, ErrorCode):
            code = ErrorCode.INTERNAL
        # The documents a refusal says something about ("Which report do you mean: ..."), with
        # the generation that was read: decided again here, like those of an answer.
        consulted: dict[UUID, int | None] = terminal.get("consulted") or {}
        with self._tx(state) as conn:
            if kind == "abstain" and consulted:
                conn.execute(text("SELECT lock_tenant_policy_epoch()"))
            run = store.lock_run(conn, state["run_id"])
            if run is None or run.status in TERMINAL_STATUSES:
                return {}
            rid, tid = state["run_id"], state["tenant_id"]
            if kind == "abstain" and consulted:
                if (closed := self._closed(conn, state, consulted, "refusal")) is not None:
                    terminal, kind, code = closed, closed["kind"], closed["code"]
                else:
                    store.record_sources(conn, rid, tid, list(consulted))
            if kind == "abstain" and code in _READING_MATTERS and run.stats.get("unread_busy"):
                # The rules took the words as they stand, because the busy model could not
                # read them: a reply about the question or its sources could be wrong.
                kind, code = "fail", ErrorCode.MODEL_BUSY
            if kind == "abstain":
                status, outcome = RunStatus.ABSTAINED, Outcome.ABSTAINED
                assert isinstance(code, AbstentionCode)  # noqa: S101 - narrowed above
                message, arabic = terminal.get("messages", (ABSTENTION_MESSAGES[code], None))
                if state.get("fallback") and code is AbstentionCode.UNSUPPORTED_REQUEST:
                    message, arabic = an.unplanned_message(state.get("fallback_reason") or ""), None
                if store.asked_in_arabic(conn, rid):
                    message = f"{arabic}\n{message}" if arabic else with_arabic(code, message)
                abstention = {"code": code.value, "message": message}
            else:
                status = RunStatus.CANCELLED if kind == "cancel" else RunStatus.FAILED
                outcome = Outcome.CANCELLED if kind == "cancel" else Outcome.FAILED
                abstention = None
                assert isinstance(code, ErrorCode)  # noqa: S101 - narrowed above
                error: dict[str, Any] = {"code": code.value, "message": ERROR_MESSAGES[code]}
                # M8: say which kind of model failure it was (a fixed class name such as
                # "unavailable" or "revision_mismatch"; never a message, URL or token).
                private = terminal.get("private")
                if code is ErrorCode.MODEL_UNAVAILABLE and private in MODEL_FAILURE_DETAILS:
                    error["detail"] = private
                store.append_event(conn, rid, tid, EventType.ERROR, error)
            store.append_event(
                conn,
                rid,
                tid,
                EventType.DONE,
                {
                    "message_id": None,
                    "outcome": outcome.value,
                    "verification": None,
                    "abstention": abstention,
                    "inference": state.get("inference_mode"),
                },
            )
            stats = self._final_stats(state)
            stats["private_reason"] = terminal.get("private")
            store.update_run(
                conn,
                rid,
                status=status,
                outcome_code=str(code.value),
                stats=stats,
                finished_at="now",
            )
            store.finish_job(conn, rid)
            self._audit(
                conn,
                state,
                event_type="report.finish",
                action="dataset.query",
                resource_id=run.resource_id,
                decision="deny"
                if code in (AbstentionCode.NO_ACCESSIBLE_DATA, ErrorCode.ACCESS_REVOKED)
                else "info",
                reason=str(terminal.get("private") or code.value),
                details={"run_id": str(rid), "outcome": outcome.value, "code": code.value},
            )
        return {}

    # -- entry point ---------------------------------------------------------------

    def run(
        self,
        run_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        question: str,
        mode: str,
        model_busy: Mapping[str, Any] | None = None,
    ) -> None:
        """``model_busy``: what this question has already waited for a busy model, and how
        often it was refused, while it was read or in an earlier attempt at this run. The
        run has only the rest of the budget and its statistics go on from there."""

        state: RunState = {
            "run_id": run_id,
            "tenant_id": tenant_id,
            "user_id": user_id,
            "question": question,
            "inference_mode": mode,
            "terminal": None,
        }
        busy = model_busy or {}
        token = CancelToken(
            lambda waiting: self._show_waiting(state, waiting),
            busy_spent=float(busy.get("waited_seconds", 0.0)),
            busy_rejected=int(busy.get("rejected", 0)),
        )
        self._cancel_tokens[run_id] = token
        stop = threading.Event()
        watcher = threading.Thread(
            target=self._watch_cancel, args=(state, token, stop), daemon=True
        )
        watcher.start()
        try:
            self.graph.invoke(state, config={"recursion_limit": 60})
        finally:
            stop.set()
            watcher.join(timeout=2)
            self._cancel_tokens.pop(run_id, None)
            self._stats.pop(run_id, None)

    def _watch_cancel(self, state: RunState, token: CancelToken, stop: threading.Event) -> None:
        while not stop.wait(0.5):
            try:
                with self._tx(state) as conn:
                    if store.cancel_requested(conn, state["run_id"]):
                        token.cancel()
                        return
            except Exception:  # noqa: S112 - watcher must never crash the run
                continue


Kind = Literal["abstain", "fail", "cancel", "published", "noop"]

# Replies that depend on how the question was read. Access and coverage do not.
_READING_MATTERS = frozenset(
    {
        AbstentionCode.CLARIFICATION_NEEDED,
        AbstentionCode.UNSUPPORTED_REQUEST,
        AbstentionCode.NO_SOURCES,
    }
)

SALES_REP_MESSAGE = (
    "The sales data does not record which sales rep handled an order, so it cannot rank "
    "sales reps or count the deals each one closed. It can rank customers, products, "
    "product tiers, regions or countries by sales, orders or units instead."
)
SALES_REP_MESSAGE_AR = (
    "بيانات المبيعات لا تسجّل مندوب المبيعات المسؤول عن كل طلب، لذلك لا يمكن ترتيب "
    "المندوبين أو عدّ الصفقات التي أغلقها كل منهم. يمكن بدلًا من ذلك ترتيب العملاء أو "
    "المنتجات أو الفئات أو المناطق أو الدول حسب المبيعات أو الطلبات أو الوحدات."
)
MARGIN_MESSAGE = (
    "The sales data holds selling prices, not costs, so it cannot give a margin, a profit "
    "or a cost of sales. It can give net, tax and gross sales, orders, units and average "
    "order value for the same product, period or region instead."
)
MARGIN_MESSAGE_AR = (
    "بيانات المبيعات تسجّل أسعار البيع وليس التكاليف، لذلك لا يمكن حساب هامش الربح أو الربح "
    "أو تكلفة المبيعات. يمكن بدلًا من ذلك عرض صافي المبيعات والضريبة وإجمالي المبيعات "
    "والطلبات والوحدات ومتوسط قيمة الطلب لنفس المنتج أو الفترة أو المنطقة."
)
# The router's reasons that no plan can answer (the others name parts a plan covers).
_NOT_PLANNABLE = frozenset({"forecast", "currency"})
# A question that asks for other years without naming them.
_YEAR_RANGE = re.compile(
    r"\b(?:from|between)\s+(20\d\d)\s+(?:to|through|until|till|and)\s+(20\d\d)\b"
    r"|\b(20\d\d)\s*[-\u2013]\s*(20\d\d)\b",
    re.IGNORECASE,
)


def ranged_years(question: str) -> set[str]:
    """Every year inside a range the question names ("each year from 2023 to 2026" asks for
    2024 and 2025 too), unless it asks for just the two years. Live Dec 10: the plan check
    rejected 2024 and 2025 as years the question did not name."""

    if _JUST_TWO_YEARS.search(question):
        return set()
    found: set[str] = set()
    for m in _YEAR_RANGE.finditer(question):
        ends = [int(y) for y in m.groups() if y]
        if len(ends) == 2 and ends[0] < ends[1] <= ends[0] + 20:
            found |= {str(y) for y in range(ends[0], ends[1] + 1)}
    return found


# "between 2024 and 2026 only", "just 2024 and 2026": those two years, not the range.
_JUST_TWO_YEARS = re.compile(
    r"\b20\d\d\s+(?:and|&)\s+20\d\d\s+only\b"
    r"|\b(?:only|just)\s+(?:the\s+years?\s+|in\s+|for\s+)?20\d\d\s+(?:and|&)\s+20\d\d\b",
    re.IGNORECASE,
)
_RELATIVE_YEAR = re.compile(
    r"\b(?:last|previous|prior|same|a)\s+year\b|year[- ](?:over|on)[- ]year|\byoy\b"
    r"|\byear[- ]earlier\b|\bago\b",
    re.IGNORECASE,
)
# A model's "unsupported" that is about dates after the data, not a missing figure.
_COVERAGE_REASON = re.compile(
    r"\b(?:coverage|covered|available|availability|after the|beyond|not yet|future|"
    r"data (?:ends|only)|partial)\b",
    re.I,
)


def _named_parts(needs: req.Needs) -> list[str]:
    """The parts a question names, in words, for a reply that cannot answer them."""

    out = [f"the {an.CATEGORY_DIMS[d].words} {an.show_value(d, v)}" for d, v in needs.entities]
    out += [an.measure(m).words for m in needs.measures]
    out += [f"the period {p.label}" for p in needs.periods]
    for flag, words in (
        (needs.share, "a share of the total"),
        (needs.points, "a change in percentage points"),
        (needs.difference, "a difference between two figures"),
        (needs.overlap, "the customers in both periods"),
        (needs.overall, "a figure for the whole period"),
        (needs.dependent_rank, "a rank by a second figure"),
        (needs.issue_date, "invoices dated by issue date"),
        (needs.customer_names, "whether customers are named"),
        (needs.spread, "how far the highest is above the lowest"),
        (bool(needs.top), f"the top {needs.top}"),
    ):
        if flag:
            out.append(words)
    return out


# Public model-failure classes (ModelError.code values plus the general mode's empty reply).
MODEL_FAILURE_DETAILS = frozenset(
    {
        "not_configured",
        "unavailable",
        "timeout",
        "auth_failed",
        "protocol_error",
        "revision_mismatch",
        "chat_server_down",
        "empty_reply",
    }
)
