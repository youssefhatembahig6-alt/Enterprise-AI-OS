"""The AI Business Consultant run (PR 1): one bounded graph, no second agent.

prepare -> understand -> plan -> retrieve -> analyse -> explain -> compose -> translate
-> publish -> finish

The rules decide (``decide``); one validated model call explains the decision and reviews
it critically (``judge``); the brief is written from the typed decision and checked against
it after composing, after translating and before publishing (``brief.check_brief``).
Stage timings (understanding, retrieval of documents and of sales figures, analysis,
explanation, translation, verification and the total) are kept in the run's stats.

It is a normal run (``report_runs.kind = 'consultant'``): tenant pack switch checked at
start and at publication, owner-only replay re-authorized per content event, cancellation,
typed model failures, audit rows. Evidence comes only from the existing services, with
their own permission checks: eligible-ID document retrieval (access re-checked per
document) and the verified sales analysis (``dataset.query`` authorized before each
query). Connector reads are never planned in PR 1. Before publication every cited
document and the dataset are authorized again; if any is no longer readable the whole
brief is withheld, because the recommendation was derived from it.

Progress events are status events with fixed labels; no model text is streamed before the
brief has passed validation.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from itertools import pairwise
from typing import Any, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError
from sqlalchemy import text

from app.chat.arabic import to_arabic
from app.config import ModelMode
from app.consultant import brief as briefs
from app.consultant import connectors as live
from app.consultant import guard, intent, targets
from app.consultant import judge as jd
from app.consultant import sales_text as say
from app.consultant import store as requests_store
from app.consultant.decide import Draft, SalesFact, decide
from app.consultant.evidence import (
    Conflict,
    Item,
    from_passages,
    prices_subject,
    reconcile,
    title_subject,
)
from app.consultant.findings import add_changes, conclude, of_subject, on_subject
from app.consultant.sales import (
    SALES_GAPS,
    asked_number,
    asks_debtors,
    customer_hints,
    impossible_dates,
    only_owed,
)
from app.consultant.sales import read as read_sales
from app.consultant.sales_answer import (
    SalesRead,
    advise,
    explain_dates,
    facts_of,
    receivables,
)
from app.consultant.schemas import ConsultantInput
from app.consultant.understand import (
    FRAME_SCHEMA,
    Frame,
    clarification,
    frame_messages,
    merge_model_frame,
    read_frame,
)
from app.documents.store import budget_passages, document_heads
from app.integrations.policy import evidence_still_allowed
from app.reporting import analysis as an
from app.reporting import coverage as cov
from app.reporting import snapshot
from app.reporting import store as runs
from app.reporting.access import authorize_dataset
from app.reporting.contracts import (
    TERMINAL_STATUSES,
    AbstentionCode,
    ErrorCode,
    EventType,
    Outcome,
    Period,
    RunStatus,
    Step,
    VerificationLabel,
)
from app.reporting.executor import QueryError
from app.reporting.model_client import (
    FAKE_LABEL,
    GatewayProtocolError,
    GatewayUnavailable,
    ModelError,
)
from app.reporting.router import day_period
from app.reporting.sales_request import SalesRequest, build
from app.reporting.sql_guard import SqlRejected
from app.reporting.workflow import SUPPORTED_REPORT, ReportWorkflow, WorkflowDeps
from app.tenancy.config import load_settings, pack_enabled

logger = logging.getLogger("eaios.consultant")

FRAME_MAX_TOKENS = 250
PUBLISHED_LABEL = "Published the decision brief"


class ConsultState(TypedDict, total=False):
    run_id: UUID
    tenant_id: UUID
    user_id: UUID
    question: str
    inference_mode: str
    terminal: dict[str, Any] | None
    frame: Frame
    own_names: dict[str, str]  # costs of an Arabic question, as the employee named them
    clarify: str | None
    steps: list[tuple[str, str]]
    items: list[Item]
    sales: list[SalesFact]
    sql: list[briefs.SqlEvidence]
    coverage: dict[str, str]
    conflicts: list[Conflict]
    draft: Draft
    judgment: jd.Judgment | None
    brief: dict[str, Any]
    cited: dict[str, dict[str, Any]]
    templates: dict[str, str]
    model_paths: dict[str, str]
    names: dict[str, str]
    arabic: bool
    model_ok: bool
    sales_read: SalesRead
    sales_periods: tuple[Period, ...]  # the days the verified figures cover
    own: tuple[str, ...]  # the company's own name
    # The sales analysis reuses the report workflow's helpers, which read these.
    profile: Any
    dataset: dict[str, Any]
    plan_attempt: int
    external: live.Gathered


# "Which product fell most": each one in two periods is read, and only a few are stated.
_COMPARED_GROUPS = 3 * an.MAX_GROUPS


def _outside(periods: Sequence[Period], first: date, last: date) -> tuple[Any, Any]:
    names = " and ".join(p.label for p in periods)
    return say.not_covered(names, day_period(first, last).label, len(periods) > 1)


def _only_cited(
    sales: list[SalesFact], sql: list[briefs.SqlEvidence]
) -> tuple[list[SalesFact], list[briefs.SqlEvidence]]:
    """Each sentence once, and the saved queries that one of them rests on."""

    # Two currencies of one question give the same sentence about the days they cover.
    seen: set[str] = set()
    once = []
    for fact in sales:
        if fact.lead is not None or fact.text not in seen:
            once.append(fact)
        seen.add(fact.text)
    sales = once
    kept = sorted({fact.source for fact in sales})
    for fact in sales:
        fact.source = kept.index(fact.source)
    return sales, [sql[n] for n in kept]


class ConsultantWorkflow(ReportWorkflow):
    kind = "consultant"

    def __init__(
        self,
        deps: WorkflowDeps,
        documents: Any | None,
        integrations: Any | None = None,
    ) -> None:
        # ``documents``: the document answer workflow, whose retrieval (eligible IDs, the
        # per-document access recheck and the relevance filter) the consultant reuses.
        # ``integrations``: the IntegrationService for live business sources (PRs 3-6).
        self.documents = documents
        self.integrations = integrations
        super().__init__(deps)

    def _build(self) -> Any:
        graph: StateGraph[ConsultState] = StateGraph(ConsultState)
        nodes = {
            "prepare": self.c_prepare,
            "understand": self.understand,
            "plan": self.c_plan,
            "retrieve": self.c_retrieve,
            "analyse": self.c_analyse,
            "explain": self.explain,
            "compose": self.compose,
            "translate": self.translate,
            "publish": self.c_publish,
            "finish": self.finish,
        }
        for name, fn in nodes.items():
            graph.add_node(name, self._wrap(name, fn))  # type: ignore[call-overload]
        order = list(nodes)
        graph.add_edge(START, "prepare")
        for a, b in pairwise(order[:-1]):
            graph.add_conditional_edges(a, self._next_or_finish(b))
        graph.add_edge("publish", "finish")
        graph.add_edge("finish", END)
        return graph.compile()

    def _final_stats(self, state: Any) -> dict[str, Any]:
        stats = dict(self._stats_for(state))
        started = stats.pop("_started", None)
        if started is not None:
            stats["timings"] = {
                **stats.get("timings", {}),
                "total": round(time.monotonic() - started, 3),
            }
        return stats

    def _now(self) -> datetime:
        return datetime.now(UTC)

    def _is_cancelled(self, state: ConsultState) -> bool:
        """Between connector reads: stop starting new provider work once cancelled."""

        try:
            self._check_cancel(state)
        except Exception:
            return True
        return False

    # -- prepare and understand -------------------------------------------------------------

    def c_prepare(self, state: ConsultState) -> dict[str, Any]:
        with self._tx(state) as conn:
            run = runs.load_run(conn, state["run_id"])
            if run is None or run.status in TERMINAL_STATUSES:
                return {"terminal": {"kind": "noop"}}
            runs.update_run(conn, run.id, status=RunStatus.RUNNING)
            if not pack_enabled(conn, self.kind):
                return {"terminal": self._disabled("start")}
            arabic = runs.asked_in_arabic(conn, run.id)
        self._status(state, Step.AUTHORIZATION, "completed")
        stats = self._stats_for(state)
        stats.setdefault("_started", time.monotonic())
        stats["model"] = self.deps.model.describe()
        model_ok = True
        if self.deps.model.mode is ModelMode.GATEWAY:
            try:
                stats["served_models"] = self.deps.model.served_models(self._token(state)).summary()
            except ModelError as exc:
                # The consultant still works without the model: the fixed rules write the
                # brief (authored_by "rules"); an Arabic brief then stays in English.
                model_ok = False
                self._stat(state, "model_errors", f"served_models:{exc.code}")
        return {"arabic": arabic, "plan_attempt": 0, "model_ok": model_ok}

    def understand(self, state: ConsultState) -> dict[str, Any]:
        with self._tx(state) as conn:
            raw = requests_store.load(conn, state["run_id"])
            company = conn.execute(text("SELECT name FROM tenants")).scalar_one_or_none()
            typed = ""
            if state.get("arabic"):
                asked_in = requests_store.first_run(conn, state["run_id"])
                typed = requests_store.typed_question(conn, asked_in, state["user_id"])
        extra = ConsultantInput.model_validate(raw) if raw else None
        frame = read_frame(state["question"], extra, company=company, typed=typed)
        # A changed amount keeps the name that was written beside the first one.
        given = read_frame(state["question"], None) if extra and extra.overrides else frame
        own_names = briefs.own_names(given, typed)
        constrained = self.deps.settings.consultant_constrained_decoding
        schema: dict[str, Any] | None = FRAME_SCHEMA if constrained else None
        # The rules settle most questions; the model only helps with an unsettled one, and a
        # clarifying question depends on nothing it could add.
        clarify = clarification(frame)
        while state.get("model_ok") and clarify is None and not frame.clear:
            try:
                result = self.deps.model.chat(
                    frame_messages(frame),
                    purpose="consult_frame",
                    max_tokens=FRAME_MAX_TOKENS,
                    cancel=self._token(state),
                    json_schema=schema,
                )
                self._model_call(state, "consult_frame", result)  # type: ignore[arg-type]
                frame, dropped = merge_model_frame(frame, jd.parse_object(result.text))
                if dropped and dropped != ["empty"]:
                    self._stat(state, "rejections", {"stage": "frame", "dropped": dropped[:5]})
            except (GatewayUnavailable, GatewayProtocolError) as exc:
                self._stat(state, "model_errors", f"consult_frame:{exc.code}")
                if schema is not None and isinstance(exc, GatewayProtocolError):
                    schema = None  # an engine without constrained decoding: once without it
                    continue
            except ModelError as exc:
                # The rules' reading stands; the model is optional at this stage.
                self._stat(state, "model_errors", f"consult_frame:{exc.code}")
            break
        self._status(state, Step.CONSULT_UNDERSTAND, "completed")
        stats = self._stats_for(state)
        stats["frame"] = {
            "decision_type": frame.decision_type,
            "operation": frame.operation,
            "also": list(frame.also),
            "clear": frame.clear,
            "alternatives": len(frame.alternatives),
            "assumptions": len(frame.assumptions),
            "sources": list(frame.sources),
            "model_read": frame.model_read,
        }
        return {"frame": frame, "clarify": clarify, "own_names": own_names}

    # -- plan and retrieve ------------------------------------------------------------------

    def c_plan(self, state: ConsultState) -> dict[str, Any]:
        """The server's capability registry: which existing services may answer which part.
        Only registered reads with fixed arguments; nothing the model names is executed.

        A source is read when the question's operation needs it (``frame.evidence``), the
        employee selected it and its pack is on; each read then checks access itself. A
        source the question does not need stays ``not_requested``. What the question's words
        alone leave open (``frame.gaps``) is settled when the sales records are read."""

        if state.get("clarify"):
            return {"steps": [], "coverage": {}}
        frame = state["frame"]
        with self._tx(state) as conn:
            enabled = load_settings(conn).enabled_packs
        steps: list[tuple[str, str]] = []
        coverage: dict[str, str] = {}
        topics = " ".join(frame.topics[:8])
        docs_on = "documents" in enabled
        needed = set(frame.evidence)
        if "documents" in frame.sources and "documents" in needed:
            if docs_on and self.documents is not None:
                steps.append(("documents", frame.question))
            coverage["documents"] = "none" if docs_on else "unavailable"
        else:
            coverage["documents"] = "not_requested"
        if "policies" in frame.sources and "policies" in needed:
            if docs_on and self.documents is not None:
                steps.append(("policies", f"{topics} policy approval rules"))
            coverage["policies"] = "none" if docs_on else "unavailable"
        else:
            coverage["policies"] = "not_requested"
        if "sales_reports" in frame.sources and "sales_reports" in needed:
            if "sales_reports" in enabled and self.deps.executor is not None:
                steps.append(("sales", frame.question))
                coverage["sales_reports"] = "none"
            else:
                coverage["sales_reports"] = "unavailable"
        else:
            coverage["sales_reports"] = "not_requested"
        chosen = tuple(k for k in live.CONNECTOR_KEYS if k in frame.sources and k in needed)
        if chosen:
            # Read live only when the employee selected them; each read re-checks access.
            steps.append(("connectors", ",".join(chosen)))
        for key in live.CONNECTOR_KEYS:
            coverage[key] = "unavailable" if key in chosen else "not_requested"
        kinds = [kind for kind, _ in steps]
        self._stats_for(state)["plan"] = {
            "steps": kinds,
            "connectors": list(chosen),
            # What a sales read settles is recorded with that read.
            "gaps": [g for g in frame.gaps if not ("sales" in kinds and g in SALES_GAPS)],
        }
        return {"steps": steps, "coverage": coverage}

    def _documents(self, state: ConsultState, query: str) -> list[dict[str, Any]]:
        assert self.documents is not None  # noqa: S101 - planned only with documents
        sub = {
            "run_id": state["run_id"],
            "tenant_id": state["tenant_id"],
            "user_id": state["user_id"],
            "question": query[:1000],
            "inference_mode": state["inference_mode"],
            "terminal": None,
        }
        try:
            found = self.documents.retrieve(sub)
        finally:
            self.documents._stats.pop(state["run_id"], None)
        passages = found.get("passages") or []
        return list(passages)

    def _heads(self, state: ConsultState, passages: list[dict[str, Any]]) -> dict[str, str]:
        """The opening text of each document a passage came from (its status and dates)."""

        pairs = [
            (UUID(str(p["document_id"])), int(p["generation"]))
            for p in passages
            if p.get("document_id") and p.get("generation") is not None
        ]
        if not pairs:
            return {}
        with self._tx(state) as conn:
            found = document_heads(conn, pairs)
        return {str(k): v for k, v in found.items()}

    def c_retrieve(self, state: ConsultState) -> dict[str, Any]:  # noqa: PLR0915 - one read per step
        frame = state["frame"]
        coverage = dict(state.get("coverage") or {})
        items: list[Item] = []
        sales: list[SalesFact] = []
        sql: list[briefs.SqlEvidence] = []
        read = SalesRead(gaps=frame.gaps)
        extra: dict[str, Any] = {}
        with self._tx(state) as conn:
            epoch, company = conn.execute(text("SELECT policy_epoch, name FROM tenants")).one()
        epoch = int(epoch)
        # The company's own name names every document; it never tells them apart.
        ignore = {w for w in str(company).split() if len(w) >= 4}
        now = self._now()
        seen: set[tuple[str, int]] = set()
        for kind, query in state.get("steps") or []:
            self._check_cancel(state)
            if kind in ("documents", "policies"):
                step = Step.CONSULT_POLICIES if kind == "policies" else Step.CONSULT_EVIDENCE
                started = time.monotonic()
                passages = self._documents(state, query)
                if kind == "documents" and (frame.budgeted or intent.asks_budget(frame.question)):
                    related = [
                        p
                        for p in passages
                        if title_subject(str(p["title"]), list(frame.topics), ignore)
                    ]
                    if related:
                        with self._tx(state) as conn:
                            passages = [*passages, *budget_passages(conn, related)]
                heads = self._heads(state, passages)
                found = from_passages(
                    passages,
                    list(frame.topics),
                    start=len(items) + 1,
                    now=now,
                    policy_epoch=epoch,
                    policy=kind == "policies",
                    ignore=ignore,
                    heads=heads,
                )
                if kind == "documents":
                    found = of_subject(frame, found)
                self._timing(state, f"retrieve_{kind}", time.monotonic() - started)
                for item in found:
                    key = (str(item.document_id), int(item.char_start or 0))
                    if key in seen:
                        continue
                    seen.add(key)
                    items.append(item)
                if found:
                    coverage[kind] = "complete"
                self._status(state, step, "completed")
            elif kind == "sales":
                started = time.monotonic()
                got = self._sales(state, frame, now, epoch, (str(company),))
                self._timing(state, "sql_analysis", time.monotonic() - started)
                if "terminal" in got:
                    return got
                sales, sql = got["sales"], got["sql"]
                coverage["sales_reports"] = got["coverage"]
                read = got["read"]
                extra = got.get("state") or {}
                self._status(state, Step.CONSULT_EVIDENCE, "completed")
        for n, item in enumerate(items, start=1):
            item.id = f"e{n}"
        base = len(items)
        for n, ev in enumerate(sql, start=1):
            ev.id = f"e{base + n}"
        for fact in sales:
            fact.evidence_id = sql[fact.source].id
        external = self._connectors(state, now, len(items) + len(sql))
        priced = {
            i.id for i in external.items if prices_subject(i.title, list(frame.topics), ignore)
        }
        external.costs = [c for c in external.costs if c.ref in priced]
        external = on_subject(frame, external)
        for provider, state_word in external.coverage.items():
            if provider in coverage:
                coverage[provider] = state_word
        if not state.get("steps"):
            self._status(state, Step.CONSULT_EVIDENCE, "completed")
        self._stats_for(state)["evidence"] = {
            "items": len(items),
            "sales_facts": len(sales),
            "connector_items": len(external.items),
            "coverage": coverage,
        }
        return {
            "items": items,
            "sales": sales,
            "sql": sql,
            "coverage": coverage,
            "external": external,
            "sales_read": read,
            "own": (str(company),),
            **extra,
        }

    def _connectors(self, state: ConsultState, now: datetime, start: int) -> live.Gathered:
        """The selected live business sources, read with the run owner's access."""

        chosen = next((q for k, q in state.get("steps") or [] if k == "connectors"), None)
        if not chosen or self.integrations is None:
            return live.Gathered()
        self._check_cancel(state)
        started = time.monotonic()
        with self._tx(state) as conn:
            caller = live.load_caller(
                conn, state["user_id"], state["tenant_id"], f"consultant:{state['run_id']}"
            )
            raw = requests_store.load(conn, state["run_id"])
        extra = ConsultantInput.model_validate(raw) if raw else None
        web = (
            (extra.web_query, str(extra.web_approval_id))
            if extra and extra.web_query and extra.web_approval_id
            else None
        )
        external = live.gather(
            self.integrations,
            caller,
            tuple(chosen.split(",")),
            now.date(),
            evidence_start=start,
            calc_start=0,
            cancelled=lambda: self._is_cancelled(state),
            web=web,
            decision=not state["frame"].factual,
        )
        self._timing(state, "retrieve_connectors", time.monotonic() - started)
        self._status(state, Step.CONSULT_EVIDENCE, "completed")
        return external

    # The report workflow's checked execution, with the Consultant's own way to end.

    def _query(self, state: Any, sql: str) -> Any:
        stats = self._stats_for(state)
        stats["sales_queries"] = int(stats.get("sales_queries", 0)) + 1
        return super()._query(state, sql)

    def _sql_checked(self, state: Any) -> None:
        """The brief reports its own steps, not those of each query."""

    def _fall_back(self, state: Any, why: str, reason: str = "") -> dict[str, Any]:
        """A figure that did not pass a check is left out. The report's own way back, a
        simpler question read by the model, would answer something else than was asked."""

        self._stat(state, "rejections", {"stage": "sales_query", "why": why[:120]})
        return {"terminal": self._abstain(AbstentionCode.VERIFICATION_FAILED, why)}

    def _sales(
        self,
        state: ConsultState,
        frame: Frame,
        now: datetime,
        epoch: int,
        own: tuple[str, ...],
    ) -> dict[str, Any]:
        """Verified sales figures for exactly what the question asks (``sales.read``), through
        the report workflow's own plan, SQL checks, authorization and evidence rows. A period
        the data does not hold is never replaced by another one."""

        with self._tx(state) as conn:
            profile = runs.load_profile(conn, SUPPORTED_REPORT)
            allowed = (
                profile is not None
                and authorize_dataset(conn, state["user_id"], profile.resource_id).allowed
            )
            dataset = runs.dataset_info(conn, state["user_id"]) if allowed else None
            if profile is not None and dataset is not None:
                runs.update_run(
                    conn,
                    state["run_id"],
                    resource_id=profile.resource_id,
                    report_key=profile.report_key,
                )
        if profile is None or dataset is None or dataset.get("first_date") is None:
            # Same words as "no data": never reveals that a dataset exists.
            register = tuple(g for g in frame.gaps if g == "register_receivables")
            only = bool(register) and only_owed(frame.question)
            unread = SalesRead(gaps=register, lacking=[] if only else [say.NO_SALES])
            return {"sales": [], "sql": [], "coverage": "none", "read": unread}
        if (no_date := self._no_such_date(state, frame)) is not None:
            return {"sales": [], "sql": [], "coverage": "none", "read": no_date}
        dataset["data_end"] = dataset["reference_date"]
        dataset["reference_date"] = cov.cutoff(dataset["reference_date"], self._today())
        first, last = dataset["first_date"], dataset["reference_date"]
        # A plan that fails a check is not written again: ``plan_attempt`` is the last one.
        local: dict[str, Any] = {
            **state,
            "profile": profile,
            "dataset": dataset,
            "plan_attempt": self.max_drafts,
            "group_limit": _COMPARED_GROUPS,
            "question": frame.question if cov.asks_full_year(frame.question) else "",
        }
        try:
            vocab = self._vocab(local, customer_hints(frame.question))  # type: ignore[arg-type]
        except (QueryError, SqlRejected) as exc:
            self._fall_back(state, f"vocabulary_{exc.code}")
            unread = SalesRead(gaps=frame.gaps, lacking=[say.NOT_READ])
            return {"sales": [], "sql": [], "coverage": "unavailable", "read": unread}
        asked = read_sales(
            frame.question, frame.operation, frame.also, frame.gaps, vocab, first, last, own
        )
        read = SalesRead(gaps=tuple(sorted(asked.gaps)), periods=asked.dated.periods)
        plans: list[tuple[SalesRequest | None, an.Plan]] = []
        for wanted in asked.requests:
            plans += self._sales_plan(local, wanted, asked.dated.before, vocab, read)
        if "register_receivables" in frame.gaps and "owed_scope" not in frame.gaps:
            plans += self._register_plans(local, frame, read)
        sales: list[SalesFact] = []
        sql: list[briefs.SqlEvidence] = []
        for request, planned in plans:
            ended = self._sales_result(local, request, planned, read, sales, sql)
            if ended is not None:
                return {"terminal": ended}
            if request is not None and sales:
                step = "advice" in frame.also or asked.planned
                advise(read, request, "explanation" in frame.also, step, asked.ahead)
        if sales and asked.requests:
            read.notes = explain_dates(asked.dated, first, last, read.alone)
        if sales and asked.ahead:
            read.leads.insert(0, say.nothing_ahead(asked.ahead[0].label, last))
        sales, sql = _only_cited(sales, sql)
        for ev in sql:
            ev.retrieved_at = now.isoformat(timespec="seconds")
            ev.authorization = f"dataset.query at policy epoch {epoch}"
        self._stats_for(state)["sales"] = {
            "requests": [planned.describe() for _, planned in plans],
            "asked": [p.label for p in asked.dated.periods],
            "data_end": str(last),
            "gaps": list(read.gaps),
        }
        partial = any(s.partial for s in sql) or (bool(sales) and bool(read.lacking))
        coverage = "partial" if partial else "complete"
        if not sales:
            failed = say.NOT_READ in read.lacking
            coverage = "unavailable" if failed or set(read.gaps) & SALES_GAPS else "none"
        periods = tuple(p for _, planned in plans for p in planned.periods)
        return {
            "sales": sales,
            "sql": sql,
            "coverage": coverage,
            "read": read,
            "state": {"profile": profile, "dataset": dataset, "sales_periods": periods},
        }

    def _no_such_date(self, state: ConsultState, frame: Frame) -> SalesRead | None:
        """What is said instead of any figure when the question names a date that no calendar
        holds. Only the employee knows which one was meant: nothing is read in its place."""

        unreal = impossible_dates(frame.question, frame.operation, frame.also, frame.typed)
        if not unreal:
            return None
        self._stats_for(state)["sales"] = {"unreal": [d.name for d in unreal]}
        owed = tuple(g for g in frame.gaps if g == "register_receivables")
        return SalesRead(gaps=owed, lacking=[say.not_a_date(unreal)], unreal=True)

    def _target_texts(self, state: ConsultState, items: list[Item]) -> dict[str, str]:
        """The documents that were found, read whole, when one of them states a target: what it
        covers may be said anywhere in it. Access is decided again before anything is read, and
        only the version that was found is."""

        from app.documents import checked  # noqa: PLC0415 - avoid cycle

        ids = targets.documents(items)
        if not ids:
            return {}
        made = {str(i.document_id): i.generation for i in items}
        with self._tx(state) as conn:
            found = checked.read(conn, state["user_id"], tuple(UUID(i) for i in ids)).sources
        return {
            str(s.document_id): s.text for s in found if made[str(s.document_id)] == s.generation
        }

    def _sales_result(
        self,
        local: dict[str, Any],
        request: SalesRequest | None,
        planned: an.Plan,
        read: SalesRead,
        sales: list[SalesFact],
        sql: list[briefs.SqlEvidence],
    ) -> dict[str, Any] | None:
        """Run one plan and add its sentences and saved queries, one currency at a time; the
        end of the run when the access was taken away meanwhile."""

        self._check_cancel(local)
        ran = self.run_plan(local, planned)  # type: ignore[arg-type]
        if "parts" not in ran:
            terminal: dict[str, Any] = ran.get("terminal") or {}
            if terminal.get("code") is ErrorCode.ACCESS_REVOKED:
                return terminal
            empty = terminal.get("code") is AbstentionCode.NO_ACCESSIBLE_DATA
            why = say.NOTHING_SOLD if empty else say.NOT_READ
            if why not in read.lacking:
                read.lacking.append(why)
            return None
        limits = self._sales_limits(local, planned) if request is not None else []
        for part in ran["parts"]:
            if request is not None:
                sales += facts_of(request, planned, part, len(sql))
            elif (owed := receivables(planned, part, len(sql))) is not None:
                sales.append(owed)
                read.register = True
                read.gaps = tuple(g for g in read.gaps if g != "register_receivables")
                if planned.dims == ("customer",):
                    read.closed = frozenset(("owed_ranking", "owed_customers"))
                else:  # the overdue part is stated by itself, beside all that is open
                    read.overdue = True
            label = f"{briefs.cap(planned.describe())} ({part['currency']})"
            facts = {"period": planned.whole.label, "currency": str(part["currency"])}
            sql += [
                briefs.SqlEvidence(
                    "", str(evidence_id), label, "", "", facts,
                    partial=bool(planned.uncovered or limits),
                )
                for evidence_id, _ in part["evidence"]
            ]  # fmt: skip
        if len(ran["parts"]) > 1:
            limits.append(say.CURRENCIES_APART)
        read.limits += [x for x in limits if x not in read.limits]
        return None

    def _sales_plan(
        self,
        local: dict[str, Any],
        request: SalesRequest,
        before: bool,
        vocab: an.Vocab,
        read: SalesRead,
    ) -> list[tuple[SalesRequest | None, an.Plan]]:
        """The checked plan of one request, or nothing when the data does not hold its days."""

        first, last = local["dataset"]["first_date"], local["dataset"]["reference_date"]
        outside = [p for p in request.periods if self._unavailable(local, p) is not None]  # type: ignore[arg-type]
        if before and len(outside) == 1 and outside[0] == request.periods[0]:
            # The month asked about is held; the one before it, which nobody named, is not.
            read.lacking.append(_outside(outside, first, last))
            read.alone = True
            request = replace(request, periods=request.periods[1:], comparison=False)
        try:
            planned = build(request, vocab, first, last, local["profile"].included_statuses)
            clipped = self._clip(local, planned)  # type: ignore[arg-type]
        except (an.PlanRejected, an.PlanUnsupported) as exc:
            self._stat(local, "rejections", {"stage": "sales_plan", "why": str(exc)[:120]})
            read.gaps = tuple(dict.fromkeys((*read.gaps, "sales_scope")))
            return []
        if "plan" not in clipped:
            read.lacking.append(_outside(outside or list(request.periods), first, last))
            return []
        return [(request, clipped["plan"])]

    def _register_plans(
        self, local: dict[str, Any], frame: Frame, read: SalesRead
    ) -> list[tuple[SalesRequest | None, an.Plan]]:
        """What is outstanding, and overdue, in the company's own sales records at their fixed
        snapshot: the shared receivables plans of the reports, never another reading."""

        as_of = local["dataset"].get("invoice_snapshot", local["dataset"]["reference_date"])
        if as_of > local["dataset"]["reference_date"]:
            return []
        kinds = ["outstanding", "overdue"]
        if intent.asks_overdue(frame.question):
            kinds.reverse()
        ranked = "owed_ranking" in frame.gaps or "owed_customers" in frame.gaps
        if ranked or asks_debtors(frame.question):
            top = min(asked_number(frame.question) or 5, an.MAX_TOP)
            wanted = [f"top {top} customers by {kinds[0]} invoices"]
        else:
            wanted = [f"{kind} invoices" for kind in kinds]
        found = [snapshot.invoice_plan(q, local["dataset"]["first_date"], as_of) for q in wanted]
        return [(None, plan) for plan in found if plan is not None]

    def _sales_limits(self, local: dict[str, Any], planned: an.Plan) -> list[tuple[str, str]]:
        """Orders the figures cannot include, because the records do not say enough of them."""

        try:
            checks = (
                (self._incomplete_lines, say.LINES_MISSING),
                (self._unplaced_orders, say.PLACE_MISSING),
            )
            return [text for check, text in checks if check(local, planned)]  # type: ignore[arg-type]
        except (QueryError, SqlRejected) as exc:
            self._stat(local, "rejections", {"stage": "sales_limits", "why": exc.code})
            return [say.LINES_MISSING]

    # -- analyse, judge, review -------------------------------------------------------------

    def c_analyse(self, state: ConsultState) -> dict[str, Any]:
        if state.get("clarify"):
            return {}
        frame, items, sales = state["frame"], state["items"], state.get("sales") or []
        asked = {a.currency for a in frame.money_assumptions() if a.currency}
        today = self._now().date()
        conflicts = reconcile(items, today, asked)
        external = state.get("external") or live.Gathered()
        read = state.get("sales_read") or SalesRead(gaps=frame.gaps)
        # What a verified query answered is no longer open.
        known = replace(
            frame, gaps=tuple(g for g in frame.gaps if g not in SALES_GAPS or g in read.gaps)
        )
        draft = decide(known, items, conflicts, sales, today, estimates=external.costs)
        # Odoo's orders are the whole company's, so only its whole sales are set beside them.
        company: list[dict[str, Any]] = []
        for fact in sales:
            if fact.values and fact.part is None and fact.values not in company:
                company.append(fact.values)
                external.conflicts += live.sql_conflicts(external, fact.values)
        live.apply(draft, external)
        add_changes(draft, sales)
        if "target" in read.gaps and state.get("dataset"):
            held = state["dataset"]
            targets.compare(
                draft, items, sales, read, (held["first_date"], held["reference_date"]),
                today, state.get("own") or (), self._target_texts(state, items),
            )  # fmt: skip
        conclude(
            draft,
            known,
            sales,
            external,
            state.get("coverage") or {},
            today,
            read,
        )
        self._status(state, Step.CONSULT_COMPARE, "completed")
        self._status(state, Step.CONSULT_CALCULATE, "completed")
        self._stats_for(state)["rules"] = {
            "status": draft.status,
            "options": len(draft.options),
            "calculations": len(draft.calculations),
            "missing": len(draft.missing),
            "action": draft.decision.action,
            "conflicts": [c.kind for c in [*conflicts, *draft.conflicts]],
        }
        return {"draft": draft, "conflicts": conflicts}

    def explain(self, state: ConsultState) -> dict[str, Any]:
        """One model call that explains and critically reviews the rules' decision, validated
        against the strict schema and the text guard, with one repair; else no model text.
        A malformed reply is a counted rejection, never an exception."""

        if (
            state.get("clarify")
            or not state.get("model_ok")
            or not jd.worth_explaining(
                state["frame"],
                state["draft"],
                only_figures=bool(state.get("sales"))
                and not state["items"]
                and not state["external"].items,
            )
        ):
            self._status(state, Step.CONSULT_REVIEW, "completed")
            return {"judgment": None}
        frame, items, draft = state["frame"], state["items"], state["draft"]
        block = jd.data_block(frame, items, draft)
        schema: dict[str, Any] | None = (
            jd.response_schema(frame, items, draft)
            if self.deps.settings.consultant_constrained_decoding
            else None
        )
        feedback: list[str] | None = None
        found: jd.Judgment | None = None
        for attempt in range(2):
            try:
                result = self.deps.model.chat(
                    jd.messages(jd.EXPLAIN_PROMPT, block, feedback),
                    purpose="consult_judge",
                    max_tokens=jd.EXPLAIN_MAX_TOKENS,
                    cancel=self._token(state),
                    json_schema=schema,
                )
            except (GatewayUnavailable, GatewayProtocolError) as exc:
                if schema is None:
                    self._stat(state, "model_errors", f"consult_judge:{exc.code}")
                    break
                # A dropped connection, or an engine that refuses constrained decoding:
                # ask once more without it.
                self._stat(state, "model_errors", f"consult_judge_schema:{exc.code}")
                schema = None
                continue
            except ModelError as exc:
                self._stat(state, "model_errors", f"consult_judge:{exc.code}")
                break
            self._model_call(state, "consult_judge", result)  # type: ignore[arg-type]
            found, problems = jd.check_explanation(result.text, frame, items, draft)
            if found is not None:
                if problems:  # sentences left out; the rest passed every check
                    self._stat(
                        state,
                        "rejections",
                        {"stage": "consult_judge_sentences", "why": problems[:4]},
                    )
                break
            self._stat(
                state,
                "rejections",
                {"stage": "consult_judge", "attempt": attempt, "why": problems[:4]},
            )
            if problems == ["empty"]:
                break
            feedback = problems
        self._status(state, Step.CONSULT_REVIEW, "completed")
        return {"judgment": found}

    # -- compose, translate, publish --------------------------------------------------------

    def _verify(self, state: ConsultState, brief: dict[str, Any], names: dict[str, str]) -> None:
        started = time.monotonic()
        try:
            briefs.check_brief(brief, state["draft"], state.get("templates") or {}, names)
        finally:
            self._timing(state, "verification", time.monotonic() - started)

    def compose(self, state: ConsultState) -> dict[str, Any]:
        frame = state["frame"]
        now = self._now()
        as_of = now.date().isoformat()
        language = "ar" if state.get("arabic") else "en"
        if state.get("clarify"):
            brief = briefs.clarify_brief(frame, str(state["clarify"]), as_of, language)
            self._status(state, Step.CONSULT_BRIEF, "completed")
            return {"brief": brief, "cited": {}, "templates": {}, "model_paths": {}}
        external = state.get("external") or live.Gathered()
        args: dict[str, Any] = {
            "frame": frame,
            "items": state["items"],
            "sales": state.get("sales") or [],
            "sql": state.get("sql") or [],
            "draft": state["draft"],
            "conflicts": state.get("conflicts") or [],
            "coverage": state.get("coverage") or {},
            "as_of": as_of,
            "now": now.isoformat(timespec="seconds"),
            "language": language,
            "external": external.items,
            "odoo_scope": external.odoo_scope,
        }
        started = time.monotonic()
        try:
            made = briefs.compose(**args, judgment=state.get("judgment"))
        except (ValidationError, briefs.BriefInconsistent) as exc:
            why = exc.problems[:4] if isinstance(exc, briefs.BriefInconsistent) else ["schema"]
            self._stat(state, "rejections", {"stage": "brief", "why": why})
            try:
                made = briefs.compose(**args, judgment=None)
            except (ValidationError, briefs.BriefInconsistent) as again:
                detail = again.problems[:4] if isinstance(again, briefs.BriefInconsistent) else []
                self._stat(state, "rejections", {"stage": "brief_rules", "why": detail})
                return {
                    "terminal": {"kind": "fail", "code": ErrorCode.INTERNAL, "private": "brief"}
                }
        finally:
            self._timing(state, "verification", time.monotonic() - started)
        self._status(state, Step.CONSULT_BRIEF, "completed")
        return {
            "brief": made.brief,
            "cited": made.cited,
            "templates": made.templates,
            "model_paths": made.model_paths,
            "names": {},
        }

    def translate(self, state: ConsultState) -> dict[str, Any]:
        """The decision-critical Arabic is already in the brief (written by the rules).
        The model translates only the employee's names and the model's own sentences;
        each translation must keep the concepts and direction of its English and add no
        figure, or it is left out (that sentence stays in English)."""

        brief = state["brief"]
        if not state.get("arabic") or not state.get("model_ok") or brief.get("status") == "clarify":
            return {}
        templates = state.get("templates") or {}
        names = state.get("own_names") or {}
        names = {n: ar for n, ar in names.items() if not guard.figures(ar) and "«" not in ar}
        names_en = [
            n
            for n in briefs.translatable_names(state["draft"], state["frame"], templates)
            if n not in names
        ]
        written = state.get("model_paths") or {}
        if not names_en and not written and not names:
            # Every sentence is the rules' own Arabic already, and the reader sees the
            # question as it was asked in place of its English objective.
            return {}
        model_paths = {"objective": brief["objective"], **written}
        texts = [*names_en, *model_paths.values()]
        arabic = to_arabic(
            self.deps.model,
            [t[:1500] for t in texts],
            self._token(state),
            lambda code: self._stat(state, "rejections", {"stage": "translate", "why": code}),
        )
        if arabic is None:
            # What the employee wrote in Arabic needs no translation.
            self._stats_for(state)["arabic"] = "rules_only"
            arabic, names_en, model_paths = [], [], {}
        for english, translated in zip(names_en, arabic[: len(names_en)], strict=True):
            ar = translated
            # A hiring phase and hiring in phases are different decisions.
            if english.casefold() in {"phase hiring", "phased hiring", "phase recruitment"}:
                ar = "التوظيف على مراحل"
            if guard.translation_problems(english, ar) or guard.figures(ar) or "«" in ar:
                self._stat(state, "rejections", {"stage": "translate_name"})
                continue
            names[english] = ar
        for english, ar in briefs.in_own_words(state["draft"], state["frame"], names).items():
            if names.pop(english, None):  # the model named another place than the employee did
                self._stat(state, "rejections", {"stage": "translate_name"})
            if not guard.figures(ar) and "«" not in ar:
                names[english] = ar
        if not (arabic or names):
            return {}
        model_ar: dict[str, str] = {}
        for (p, english), ar in zip(model_paths.items(), arabic[len(names_en) :], strict=True):
            bad = guard.translation_problems(english, ar) + [
                x
                for x in guard.model_text_problems(ar, option=None, options=[])
                if not x.startswith("a point about")
            ]
            if bad:
                self._stat(state, "rejections", {"stage": "translate_text", "why": bad[:2]})
                continue
            model_ar[p] = ar
        for n, o in enumerate(brief.get("options", [])):
            source = next(
                (x.name for x in state["draft"].options if briefs.cap(x.name) == o["name"]), None
            )
            if source in names:
                model_ar[briefs.path("options", n, "name")] = names[source]
        for n, a in enumerate(brief.get("assumptions", [])):
            if a.get("label") in names:
                model_ar[briefs.path("assumptions", n, "label")] = names[a["label"]]
        table = briefs.arabic_table(templates, names, model_ar)
        candidate = briefs.validate({**brief, "language": "ar", "arabic": table})
        try:
            self._verify(state, candidate, names)
        except briefs.BriefInconsistent as exc:
            self._stat(state, "rejections", {"stage": "translate_check", "why": exc.problems[:3]})
            return {}
        self._status(state, Step.ANSWER_TRANSLATION, "completed")
        return {"brief": candidate, "names": names}

    def _content_still_allowed(self, conn: Any, state: ConsultState) -> str | None:
        """None when every source of the brief is readable now; else the private reason."""

        from app.documents import access as doc_access  # noqa: PLC0415 - avoid cycle
        from app.documents import store as doc_store  # noqa: PLC0415

        for citation in (state.get("cited") or {}).values():
            document_id = UUID(str(citation["document_id"]))
            doc = doc_store.load_document(conn, document_id)
            if doc is None or doc.deleted_at is not None:
                return "document_removed"
            if not doc_access.can_read(conn, state["user_id"], document_id).allowed:
                return "document_access"
        if state.get("sql"):
            run = runs.load_run(conn, state["run_id"])
            if (
                run is None
                or not authorize_dataset(conn, state["user_id"], run.resource_id).allowed
            ):
                return "dataset_access"
        external = state.get("external")
        if external is not None and external.evidence_ids:
            lost = evidence_still_allowed(
                conn, state["user_id"], external.evidence_ids, self._now()
            )
            if lost is not None:
                return f"connector_{lost}"
        return None

    def c_publish(self, state: ConsultState) -> dict[str, Any]:
        from app.documents import store as doc_store  # noqa: PLC0415 - avoid cycle

        message_id = uuid.uuid4()
        mode = state["inference_mode"]
        brief = state["brief"]
        cited = state.get("cited") or {}
        if brief.get("status") != "clarify":
            try:
                # Last check before anything is published: the brief still says exactly
                # what the typed decision says.
                self._verify(state, brief, state.get("names") or {})
            except briefs.BriefInconsistent as exc:
                self._stat(state, "rejections", {"stage": "publish_check", "why": exc.problems[:3]})
                return {
                    "terminal": {"kind": "fail", "code": ErrorCode.INTERNAL, "private": "brief"}
                }
        verification: dict[str, Any] = {
            "label": VerificationLabel.CONSULTANT_BRIEF.value,
            "narrative": "Facts are exact quotes of documents you can open or verified query "
            "results; calculations use fixed rules; the recommendation is judgment.",
            "inference_mode": mode,
            "authored_by": brief.get("authored_by"),
            "checker": None,
        }
        if mode == ModelMode.FAKE.value:
            verification["inference_label"] = FAKE_LABEL
        result = {
            "message_id": str(message_id),
            "kind": self.kind,
            "brief": brief,
            "citations": list(cited.values()),
            "verification": verification,
            # Stored connector evidence this brief used: re-checked on every replay.
            "connector_evidence": list((state.get("external") or live.Gathered()).evidence_ids),
        }
        # Retrieval may precede a slow explanation or translation. Recheck with
        # the provider outside the publication transaction, then check local grants
        # under the run lock as usual.
        ids = result["connector_evidence"]
        if ids and self.integrations is not None:
            with self._tx(state) as conn:
                caller = live.load_caller(
                    conn, state["user_id"], state["tenant_id"], f"consultant:{state['run_id']}"
                )
            reason = self.integrations.reverify(caller, ids)
            if reason is not None:
                return {"terminal": self._revoked(f"connector_{reason}", "publication")}
        with self._tx(state) as conn:
            run = runs.lock_run(conn, state["run_id"])
            if run is None or run.status in TERMINAL_STATUSES:
                return {"terminal": {"kind": "noop"}}
            if run.cancel_requested:
                return {"terminal": {"kind": "cancel", "code": ErrorCode.CANCELLED}}
            if not pack_enabled(conn, self.kind):
                return {"terminal": self._disabled("publication")}
            lost = self._content_still_allowed(conn, state)
            if lost is not None:
                return {"terminal": self._revoked(lost, "publication")}
            if state.get("sql"):
                # The files whose orders the figures may include: each still readable, and
                # recorded, so that a replay is checked against them too.
                denied = self._record_uploads(conn, state, state["sales_periods"])
                if denied is not None:
                    return {"terminal": self._revoked("upload_access", "publication")}
            rid, tid = state["run_id"], state["tenant_id"]
            for cid, c in cited.items():
                quote = str(c["quote"])
                doc_store.insert_source(
                    conn,
                    tid,
                    doc_store.SourceRow(
                        run_id=rid,
                        citation_id=cid,
                        document_id=UUID(str(c["document_id"])),
                        version=int(c["version"]),
                        generation=int(c["generation"]),
                        point_id=UUID(str(c["point_id"])),
                        char_start=int(c["char_start"]),
                        char_end=int(c["char_end"]),
                        text_sha256=str(c["text_sha256"]),
                        quote_sha256=hashlib.sha256(quote.encode()).hexdigest(),
                    ),
                )
            label = {"inference_label": FAKE_LABEL} if mode == ModelMode.FAKE.value else {}
            runs.append_event(
                conn,
                rid,
                tid,
                EventType.STATUS,
                {
                    "step": Step.PUBLICATION.value,
                    "state": "completed",
                    "label": PUBLISHED_LABEL,
                    "inference": mode,
                    **label,
                },
            )
            runs.append_event(
                conn,
                rid,
                tid,
                EventType.TOKEN,
                {"message_id": str(message_id), "part": "brief", "brief": brief},
            )
            for c in cited.values():
                runs.append_event(conn, rid, tid, EventType.CITATION, c)
            runs.append_event(
                conn,
                rid,
                tid,
                EventType.DONE,
                {
                    "message_id": str(message_id),
                    "outcome": Outcome.PUBLISHED.value,
                    "verification": verification,
                    "abstention": None,
                    "inference": mode,
                },
            )
            self._audit(
                conn,
                state,
                event_type="consultant.publish",
                action="consultant.advise",
                decision="info",
                reason="published",
                details={
                    "run_id": str(rid),
                    "status": brief["status"],
                    "citations": len(cited),
                    "authored_by": brief.get("authored_by"),
                    "inference": mode,
                },
            )
            runs.update_run(
                conn,
                rid,
                status=RunStatus.PUBLISHED,
                result=json.loads(json.dumps(result, default=str)),
                outcome_code=f"consultant_{brief['status']}",
                stats=self._final_stats(state),
                finished_at="now",
            )
            runs.finish_job(conn, rid)
        return {"terminal": {"kind": "published"}}


__all__ = ["ConsultantWorkflow"]
