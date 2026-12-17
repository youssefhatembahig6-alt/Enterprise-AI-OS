"""The AI Business Consultant run (PR 1): one bounded graph, no second agent.

prepare -> understand -> plan -> retrieve -> analyse -> judge -> review -> compose
-> translate -> publish -> finish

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
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from itertools import pairwise
from typing import Any, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError
from sqlalchemy import text

from app.chat.arabic import to_arabic
from app.config import ModelMode
from app.consultant import brief as briefs
from app.consultant import judge as jd
from app.consultant import store as requests_store
from app.consultant.calc import Input, percent_change
from app.consultant.decide import Draft, SalesFact, decide
from app.consultant.evidence import Conflict, Item, from_passages, reconcile
from app.consultant.schemas import ConsultantInput
from app.consultant.understand import (
    Frame,
    clarification,
    frame_messages,
    merge_model_frame,
    read_frame,
)
from app.reporting import analysis as an
from app.reporting import store as runs
from app.reporting.access import authorize_dataset
from app.reporting.contracts import (
    TERMINAL_STATUSES,
    ErrorCode,
    EventType,
    Outcome,
    RunStatus,
    Step,
    VerificationLabel,
)
from app.reporting.model_client import FAKE_LABEL, ModelError
from app.reporting.router import extract_periods
from app.reporting.workflow import SUPPORTED_REPORT, ReportWorkflow, WorkflowDeps
from app.tenancy.config import load_settings, pack_enabled

logger = logging.getLogger("eaios.consultant")

FRAME_MAX_TOKENS = 250
PUBLISHED_LABEL = "Published the decision brief"
_POLICY_WORDS = ("policy", "approval", "approve", "discount", "allowed", "permitted", "rule")


class ConsultState(TypedDict, total=False):
    run_id: UUID
    tenant_id: UUID
    user_id: UUID
    question: str
    inference_mode: str
    terminal: dict[str, Any] | None
    frame: Frame
    clarify: str | None
    steps: list[tuple[str, str]]
    items: list[Item]
    sales: list[SalesFact]
    sql: list[briefs.SqlEvidence]
    coverage: dict[str, str]
    conflicts: list[Conflict]
    draft: Draft
    judgment: jd.Judgment | None
    review: jd.Judgment | None
    brief: dict[str, Any]
    cited: dict[str, dict[str, Any]]
    arabic: bool
    model_ok: bool
    # The sales analysis reuses the report workflow's helpers, which read these.
    profile: Any
    dataset: dict[str, Any]
    plan_attempt: int


class ConsultantWorkflow(ReportWorkflow):
    kind = "consultant"

    def __init__(self, deps: WorkflowDeps, documents: Any | None) -> None:
        # ``documents``: the document answer workflow, whose retrieval (eligible IDs, the
        # per-document access recheck and the relevance filter) the consultant reuses.
        self.documents = documents
        super().__init__(deps)

    def _build(self) -> Any:
        graph: StateGraph[ConsultState] = StateGraph(ConsultState)
        nodes = {
            "prepare": self.c_prepare,
            "understand": self.understand,
            "plan": self.c_plan,
            "retrieve": self.c_retrieve,
            "analyse": self.c_analyse,
            "judge": self.judge,
            "review": self.c_review,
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
        return dict(self._stats_for(state))

    def _now(self) -> datetime:
        return datetime.now(UTC)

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
        extra = ConsultantInput.model_validate(raw) if raw else None
        frame = read_frame(state["question"], extra)
        if state.get("model_ok"):
            try:
                result = self.deps.model.chat(
                    frame_messages(frame),
                    purpose="consult_frame",
                    max_tokens=FRAME_MAX_TOKENS,
                    cancel=self._token(state),
                )
                self._model_call(state, "consult_frame", result)  # type: ignore[arg-type]
                frame, dropped = merge_model_frame(frame, jd._object(result.text))
                if dropped and dropped != ["empty"]:
                    self._stat(state, "rejections", {"stage": "frame", "dropped": dropped[:5]})
            except ModelError as exc:
                # The rules' reading stands; the model is optional at this stage.
                self._stat(state, "model_errors", f"consult_frame:{exc.code}")
        self._status(state, Step.CONSULT_UNDERSTAND, "completed")
        stats = self._stats_for(state)
        stats["frame"] = {
            "decision_type": frame.decision_type,
            "alternatives": len(frame.alternatives),
            "assumptions": len(frame.assumptions),
            "sources": list(frame.sources),
            "model_read": frame.model_read,
        }
        return {"frame": frame, "clarify": clarification(frame)}

    # -- plan and retrieve ------------------------------------------------------------------

    def c_plan(self, state: ConsultState) -> dict[str, Any]:
        """The server's capability registry: which existing services may answer which part.
        Only registered reads with fixed arguments; nothing the model names is executed."""

        if state.get("clarify"):
            return {"steps": [], "coverage": {}}
        frame = state["frame"]
        with self._tx(state) as conn:
            enabled = load_settings(conn).enabled_packs
        steps: list[tuple[str, str]] = []
        coverage: dict[str, str] = {}
        topics = " ".join(frame.topics[:8])
        docs_on = "documents" in enabled
        if "documents" in frame.sources:
            if docs_on and self.documents is not None:
                steps.append(("documents", frame.question))
            coverage["documents"] = "none" if docs_on else "unavailable"
        else:
            coverage["documents"] = "not_requested"
        policy_like = frame.decision_type == "policy" or any(
            w in frame.question.lower() for w in _POLICY_WORDS
        )
        if "policies" in frame.sources and policy_like:
            if docs_on and self.documents is not None:
                steps.append(("policies", f"{topics} policy approval rules"))
            coverage["policies"] = "none" if docs_on else "unavailable"
        else:
            coverage["policies"] = "not_requested"
        sales_like = frame.decision_type == "historical"
        if "sales_reports" in frame.sources and sales_like:
            if "sales_reports" in enabled and self.deps.executor is not None:
                steps.append(("sales", frame.question))
                coverage["sales_reports"] = "none"
            else:
                coverage["sales_reports"] = "unavailable"
        else:
            coverage["sales_reports"] = "not_requested"
        coverage["connectors"] = "not_requested"  # PRs 2-6 add live provider reads here
        self._stats_for(state)["plan"] = [kind for kind, _ in steps]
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

    def c_retrieve(self, state: ConsultState) -> dict[str, Any]:
        frame = state["frame"]
        coverage = dict(state.get("coverage") or {})
        items: list[Item] = []
        sales: list[SalesFact] = []
        sql: list[briefs.SqlEvidence] = []
        with self._tx(state) as conn:
            epoch = int(conn.execute(text("SELECT policy_epoch FROM tenants")).scalar_one())
        now = self._now()
        seen: set[tuple[str, int]] = set()
        for kind, query in state.get("steps") or []:
            self._check_cancel(state)
            if kind in ("documents", "policies"):
                step = Step.CONSULT_POLICIES if kind == "policies" else Step.CONSULT_EVIDENCE
                passages = self._documents(state, query)
                found = from_passages(
                    passages,
                    list(frame.topics),
                    start=len(items) + 1,
                    now=now,
                    policy_epoch=epoch,
                    policy=kind == "policies",
                )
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
                got = self._sales(state, frame, now, epoch, start=len(items) + 1)
                if "terminal" in got:
                    return got
                sales, sql = got["sales"], got["sql"]
                coverage["sales_reports"] = got["coverage"]
                self._status(state, Step.CONSULT_EVIDENCE, "completed")
        for n, item in enumerate(items, start=1):
            item.id = f"e{n}"
        base = len(items)
        for n, (fact, ev) in enumerate(zip(sales, sql, strict=True), start=1):
            fact.evidence_id = ev.id = f"e{base + n}"
        if not state.get("steps"):
            self._status(state, Step.CONSULT_EVIDENCE, "completed")
        self._stats_for(state)["evidence"] = {
            "items": len(items),
            "sales_facts": len(sales),
            "coverage": coverage,
        }
        return {"items": items, "sales": sales, "sql": sql, "coverage": coverage}

    def _sales(
        self, state: ConsultState, frame: Frame, now: datetime, epoch: int, start: int
    ) -> dict[str, Any]:
        """Verified sales figures for the periods the question names (or the last two
        quarters the data covers), through the report workflow's own plan, SQL checks,
        authorization and evidence rows."""

        with self._tx(state) as conn:
            profile = runs.load_profile(conn, SUPPORTED_REPORT)
            if profile is None:
                return {"sales": [], "sql": [], "coverage": "none"}
            decision = authorize_dataset(conn, state["user_id"], profile.resource_id)
            if not decision.allowed:
                # Same coverage word as "no data": never reveals that a dataset exists.
                return {"sales": [], "sql": [], "coverage": "none"}
            runs.update_run(
                conn,
                state["run_id"],
                resource_id=profile.resource_id,
                report_key=profile.report_key,
            )
            dataset = runs.dataset_info(conn, state["user_id"])
        if dataset is None:
            return {"sales": [], "sql": [], "coverage": "none"}
        dataset["data_end"] = dataset["reference_date"]
        end = dataset["reference_date"]
        periods = [p for p in extract_periods(frame.question) if p.start <= end]
        if len(periods) < 2:
            year, quarter = end.year, (end.month - 1) // 3 + 1
            last = an.read_period(f"Q{quarter} {year}")
            if last is not None and last.end > end:
                quarter, year = (quarter - 1, year) if quarter > 1 else (4, year - 1)
            before = (quarter - 1, year) if quarter > 1 else (4, year - 1)
            labels = [f"Q{before[0]} {before[1]}", f"Q{quarter} {year}"]
        else:
            labels = [p.label for p in periods[:2]]
        plan_text = json.dumps(
            {"measures": ["net_sales", "orders"], "periods": {"each": labels}, "dims": []}
        )
        try:
            planned = an.read_plan(plan_text, frame.question, an.Vocab({}))
        except (an.PlanRejected, an.PlanUnsupported) as exc:
            self._stat(state, "rejections", {"stage": "sales_plan", "reason": str(exc)[:120]})
            return {"sales": [], "sql": [], "coverage": "unavailable"}
        local: dict[str, Any] = {**state, "profile": profile, "dataset": dataset}
        part = self._analyse_one(local, planned, profile.currency)  # type: ignore[arg-type]
        if "terminal" in part:
            terminal = part["terminal"]
            if terminal.get("code") is ErrorCode.ACCESS_REVOKED:
                return {"terminal": terminal}
            return {"sales": [], "sql": [], "coverage": "unavailable"}
        if "found" not in part:
            return {"sales": [], "sql": [], "coverage": "unavailable"}
        values: dict[str, tuple[Decimal, str | None]] = {
            g.label: (g.values["net_sales"], profile.currency)
            for g in part["groups"]
            if "net_sales" in g.values
        }
        evidence_uuid = part["evidence"][0][0] if part["evidence"] else ""
        sales = []
        sql = []
        for fact in part["found"][:6]:
            sales.append(SalesFact(fact.english, "", values))
            sql.append(
                briefs.SqlEvidence(
                    "",
                    str(evidence_uuid),
                    fact.english,
                    now.isoformat(timespec="seconds"),
                    f"dataset.query at policy epoch {epoch}",
                )
            )
        self._stats_for(state)["sales"] = {"periods": labels, "data_end": str(end)}
        return {"sales": sales, "sql": sql, "coverage": "complete" if sales else "none"}

    # -- analyse, judge, review -------------------------------------------------------------

    def c_analyse(self, state: ConsultState) -> dict[str, Any]:
        if state.get("clarify"):
            return {}
        frame, items, sales = state["frame"], state["items"], state.get("sales") or []
        asked = {a.currency for a in frame.money_assumptions() if a.currency}
        conflicts = reconcile(items, self._now().date(), asked)
        draft = decide(frame, items, conflicts, sales)
        values = sales[0].values if sales else {}
        if len(values) == 2:
            (first, (a, cur)), (second, (b, _)) = list(values.items())
            change = percent_change(
                f"k{len(draft.calculations) + 1}",
                Input(f"net sales {first}", a, "money", cur, sales[0].evidence_id),
                Input(f"net sales {second}", b, "money", cur, sales[0].evidence_id),
                f"Net sales change from {first} to {second}",
            )
            draft.calculations.append(change)
        self._status(state, Step.CONSULT_COMPARE, "completed")
        self._status(state, Step.CONSULT_CALCULATE, "completed")
        self._stats_for(state)["rules"] = {
            "status": draft.status,
            "options": len(draft.options),
            "calculations": len(draft.calculations),
            "missing": len(draft.missing),
            "conflicts": [c.kind for c in conflicts],
        }
        return {"draft": draft, "conflicts": conflicts}

    def _ask(
        self, state: ConsultState, purpose: str, prompt: str, max_tokens: int, check: Any
    ) -> Any:
        """One validated model reply with one repair, or None (the rules' text stands)."""

        if not state.get("model_ok"):
            return None
        frame, items, draft = state["frame"], state["items"], state["draft"]
        block = jd.data_block(frame, items, draft)
        feedback: list[str] | None = None
        for attempt in range(2):
            try:
                result = self.deps.model.chat(
                    jd.messages(prompt, block, feedback),
                    purpose=purpose,  # type: ignore[arg-type]
                    max_tokens=max_tokens,
                    cancel=self._token(state),
                )
            except ModelError as exc:
                self._stat(state, "model_errors", f"{purpose}:{exc.code}")
                return None
            self._model_call(state, purpose, result)  # type: ignore[arg-type]
            found, problems = check(result.text, frame, items, draft)
            if found is not None:
                return found
            self._stat(
                state, "rejections", {"stage": purpose, "attempt": attempt, "why": problems[:4]}
            )
            if problems == ["empty"]:
                return None
            feedback = problems
        return None

    def judge(self, state: ConsultState) -> dict[str, Any]:
        if state.get("clarify"):
            return {"judgment": None}
        found = self._ask(
            state, "consult_judge", jd.JUDGE_PROMPT, jd.JUDGE_MAX_TOKENS, jd.check_judgment
        )
        return {"judgment": found}

    def c_review(self, state: ConsultState) -> dict[str, Any]:
        if state.get("clarify"):
            return {"review": None}
        found = self._ask(
            state, "consult_review", jd.REVIEW_PROMPT, jd.REVIEW_MAX_TOKENS, jd.check_review
        )
        self._status(state, Step.CONSULT_REVIEW, "completed")
        return {"review": found}

    # -- compose, translate, publish --------------------------------------------------------

    def compose(self, state: ConsultState) -> dict[str, Any]:
        frame = state["frame"]
        now = self._now()
        as_of = now.date().isoformat()
        language = "ar" if state.get("arabic") else "en"
        if state.get("clarify"):
            brief = briefs.clarify_brief(frame, str(state["clarify"]), as_of, language)
            self._status(state, Step.CONSULT_BRIEF, "completed")
            return {"brief": brief, "cited": {}}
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
        }
        try:
            brief, cited = briefs.compose(
                **args, judgment=state.get("judgment"), review=state.get("review")
            )
        except ValidationError as exc:
            self._stat(state, "rejections", {"stage": "brief", "errors": exc.error_count()})
            try:
                brief, cited = briefs.compose(**args, judgment=None, review=None)
            except ValidationError:
                return {
                    "terminal": {"kind": "fail", "code": ErrorCode.INTERNAL, "private": "brief"}
                }
            brief = briefs.fallback(brief)
        self._status(state, Step.CONSULT_BRIEF, "completed")
        return {"brief": brief, "cited": cited}

    def translate(self, state: ConsultState) -> dict[str, Any]:
        if not state.get("arabic") or not state.get("model_ok"):
            return {}
        brief = state["brief"]
        pairs = briefs.translatable(brief)
        if not pairs:
            return {}
        paths = [p for p, _ in pairs]
        texts = [t[:1500] for _, t in pairs]
        arabic = to_arabic(
            self.deps.model,
            texts,
            self._token(state),
            lambda code: self._stat(state, "rejections", {"stage": "translate", "why": code}),
        )
        if arabic is None:
            self._stats_for(state)["arabic"] = "unavailable"
            return {}
        self._status(state, Step.ANSWER_TRANSLATION, "completed")
        return {"brief": briefs.with_arabic(brief, paths, arabic)}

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
        return None

    def c_publish(self, state: ConsultState) -> dict[str, Any]:
        from app.documents import store as doc_store  # noqa: PLC0415 - avoid cycle

        message_id = uuid.uuid4()
        mode = state["inference_mode"]
        brief = state["brief"]
        cited = state.get("cited") or {}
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
        }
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
