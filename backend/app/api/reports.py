"""Report routes: POST /chat streams a run over SSE; runs can be replayed, inspected
and cancelled; evidence is viewable while the caller is still authorized.

Foreign, unknown and no-longer-authorized runs and evidence all return the same 404.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import secrets
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Connection

from app.actions.figure import FigureUnavailable, render_figure
from app.actions.pdf import PdfRenderError, render_report_pdf
from app.api.admin import capability_disabled
from app.api.deps import CurrentContext
from app.api.errors import ApiError, temporarily_unavailable, unauthenticated
from app.chat.arabic import CLARIFY, to_arabic, with_arabic
from app.chat.history import ChatHistory, ConversationNotFound
from app.chat.pending import PendingRequests
from app.chat.routing import ChatRoute, clarifying_question, is_settled, route_chat
from app.chat.translation import (
    UNREADABLE_MESSAGE,
    TranslationFailed,
    needs_translation,
    to_english,
)
from app.chat.understanding import Reading, read_question
from app.consultant import store as consultant_store
from app.consultant.schemas import ConsultantInput, RecalculateIn, RecalculateOut
from app.documents import named_report
from app.reporting import store
from app.reporting.access import authorize_dataset
from app.reporting.asked import read_fixed
from app.reporting.contracts import (
    ABSTENTION_MESSAGES,
    ERROR_MESSAGES,
    AbstentionCode,
    ErrorCode,
    EventType,
    Outcome,
    RunStatus,
    Step,
)
from app.reporting.dashboard_question import ViewLimit, scoped_question
from app.reporting.model_client import (
    CancelToken,
    GatewayBusy,
    InferenceCancelled,
    ModelClient,
)
from app.reporting.requirements import classify_order, is_order_identity_question
from app.reporting.router import _TOPIC, _YEAR_ONLY, extract_periods, unsupported_reason
from app.reporting.service import (
    AccessLost,
    ReportService,
    RunNotFound,
    content_decision,
    sse_frame,
)
from app.reporting.workflow import SUPPORTED_REPORT
from app.schemas.auth import ErrorResponse
from app.schemas.reports import (
    ChatRequest,
    ChatRequestState,
    EvidenceOut,
    RunFigureOut,
    RunOut,
)
from app.security.context import AccessContext
from app.tenancy.config import RUN_KIND_PACK, CapabilityDisabled, load_settings

router = APIRouter(prefix="/api/v1", tags=["reports"])
_bearer = HTTPBearer(auto_error=False)
logger = logging.getLogger("eaios.chat")

SSE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Accel-Buffering": "no",  # disable proxy buffering
    "Connection": "keep-alive",
}
_SSE_DOC: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "Server-Sent Events: status, token, citation, approval_required, "
        "error, done (docs/contracts/reports.md). Event ids increase per run.",
        "content": {"text/event-stream": {"schema": {"type": "string"}}},
    },
    401: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}


# Auto routing cues (M5). Kept narrow so ordinary document questions ("the method for
# expense claims", "notice period for leave") stay with the documents pack.
_LEGAL = re.compile(r"\b(contracts?|agreements?|clauses?|licen[cs]es?)\b", re.I)
_CODE = re.compile(
    r"\b(code|codebase|source code|repositor(?:y|ies)|repo|endpoints?|implemented|"
    r"implementation)\b|\bfunction\s+`?\w+|\b\w+\(\)|`[^`]+`|"
    r"\b[\w/-]+\.(?:py|ts|tsx|js|jsx|go|java|rs|sql)\b",
    re.I,
)


def choose_kind(question: str, mode: str, enabled: frozenset[str] | None = None) -> str:
    """``auto`` routes contract clause/expiry questions to the legal pack and repository
    code questions to the code pack (M5), keeps M2 behaviour for anything that looks like
    a sales/period request (topic word, quarter, month or year) and sends the rest to
    document answers.

    M4: only packs the tenant enabled are routable. An explicit mode for a disabled
    pack raises ``CapabilityDisabled``; ``auto`` falls back to an enabled pack."""

    def on(kind: str) -> bool:
        return enabled is None or RUN_KIND_PACK[kind] in enabled

    if mode in ("report", "documents", "legal", "code", "general"):
        kind = mode  # general (M8) is explicit only; auto never routes there
    elif _LEGAL.search(question) and on("legal"):
        kind = "legal"
    elif _CODE.search(question) and on("code"):
        kind = "code"
    elif _TOPIC.search(question) or extract_periods(question) or _YEAR_ONLY.search(question):
        kind = "report"
    else:
        kind = "documents"
    if on(kind):
        return kind
    if mode == "auto":
        for other in ("documents", "report"):
            if on(other):
                return other
    raise CapabilityDisabled("pack", RUN_KIND_PACK[kind])


def get_report_service(request: Request) -> ReportService:
    service: ReportService = request.app.state.reports
    return service


Service = Annotated[ReportService, Depends(get_report_service)]


def _token(credentials: HTTPAuthorizationCredentials | None) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthenticated()
    return credentials.credentials


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "Not found.")


def _require_available(service: ReportService) -> None:
    if not service.available:
        raise ApiError(503, "reports_unavailable", "Reporting is not configured on this server.")


def get_chat_history(request: Request) -> ChatHistory:
    history: ChatHistory = request.app.state.chat_history
    return history


History = Annotated[ChatHistory, Depends(get_chat_history)]


def get_model(request: Request) -> ModelClient:
    model: ModelClient = request.app.state.model
    return model


Model = Annotated[ModelClient, Depends(get_model)]


def get_pending(request: Request) -> PendingRequests:
    pending: PendingRequests = request.app.state.pending_chats
    return pending


Pending = Annotated[PendingRequests, Depends(get_pending)]


@dataclass(frozen=True, slots=True)
class _Read:
    """The question in English (None: the model could not translate it) and its meaning."""

    english: str | None
    reading: Reading | None = None
    rest: tuple[str, ...] = ()  # the other questions of the same message, in order
    busy: bool = False  # not translated because the model was busy, whatever the wording


def _read(
    model: ModelClient,
    question: str,
    arabic: bool,
    earlier: Sequence[str] = (),
    quote: str | None = None,
    cancel: CancelToken | None = None,
) -> _Read:
    english = question
    if arabic:
        try:
            english = to_english(model, question, cancel)
        except TranslationFailed as exc:
            return _untranslated(exc)
    if not quote and named_report.split_register(english):
        # "What does the report say, and does it match the register?": one answer from both
        # sources, each read with its own permission and evidence.
        return _Read(english)
    order = classify_order(english)
    if order.kind == "mixed":
        if not order.parts or quote or earlier:
            return _Read(english)
        first, *rest = order.parts
        reading = None
    else:
        if is_settled(english) and not quote:
            return _Read(english)
        reading = read_question(model, english, earlier, cancel, quoted=quote)
        if reading is None or not reading.parts or order.kind == "record":
            return _Read(english, reading)
        first, *rest = reading.parts
    if arabic:
        # The client asks the other parts next, so they go back in Arabic: answered in English
        # otherwise. Checked like every Arabic answer; when that fails the message stays whole.
        back = to_arabic(model, rest, cancel)
        if back is None:
            return _Read(english, reading)
        rest = back
    meaning = None if is_settled(first) else read_question(model, first, cancel=cancel)
    return _Read(first, meaning, tuple(rest))


def _read_documents(model: ModelClient, question: str, cancel: CancelToken | None = None) -> _Read:
    """Translate an explicit document request without changing its source scope."""

    try:
        return _Read(to_english(model, question, cancel))
    except TranslationFailed as exc:
        return _untranslated(exc)


def _untranslated(exc: TranslationFailed) -> _Read:
    logger.warning("question_translation_failed", extra={"reason": exc.code})
    return _Read(None, busy=exc.code == GatewayBusy.code)


# Only record-shaped requests are ambiguous between sales SQL and documents.
# A denied report must reach report authorization so its denial is audited.
_SALES_RECORD = re.compile(
    r"\b(?:(?:account|customer|client) (?:profile|summary)|(?:sales |quarterly )?targets?|"
    r"target attainment|price list|list price|unit price|"
    r"which skus? make up|product line|generations? of|"
    r"customer accounts? (?:are )?recorded in|"
    r"how many orders did [\w.'\u2019&(), -]{1,80}? place)\b|"
    r"\b(?:price|cost)\b[^?]{0,40}\b[a-z]{2,5}-\d{3,5}\b|"
    r"\b[a-z]{2,5}-\d{3,5}\b[^?]{0,40}\b(?:price|cost)\b",
    re.I,
)


def _sales_allowed(conn: Connection, ctx: AccessContext) -> bool:
    """Whether the caller may query the sales dataset now."""

    profile = store.load_profile(conn, SUPPORTED_REPORT)
    return profile is not None and authorize_dataset(conn, ctx.user_id, profile.resource_id).allowed


def _choose(
    typed: str,
    read: _Read,
    enabled: frozenset[str] | None,
    planner: bool = False,
    sales_allowed: Callable[[], bool] | None = None,
    in_files: bool = False,
) -> tuple[ChatRoute, str, str]:
    """(handler, the question it gets, the reply when the handler is ``clarify``).
    A reader without dataset access can still ask about a profile or a targets record.
    ``in_files``: a file the employee may open answers what the rules could not place.
    Ordinary report requests always use the report handler and its authorization checks."""

    if read.english is None:
        return ChatRoute("clarify", "translation_failed"), typed, UNREADABLE_MESSAGE
    arabic = needs_translation(typed)
    english, reading = read.english, read.reading
    if reading and reading.follow_up and reading.about == "unclear":
        # "and in Q1 2026?" after a policy question: sales or the policy? Ask, never guess.
        route = ChatRoute("clarify", "model_unclear_follow_up")
        message = clarifying_question(enabled)
        return route, typed, f"{CLARIFY}\n{message}" if arabic else message
    english = _standalone(read) or english
    route = route_chat(english, enabled, reading)
    documents = enabled is None or RUN_KIND_PACK["documents"] in enabled
    if in_files and route.reason in _UNPLACED and documents:
        route = ChatRoute("documents", "matching_file")
    if route.reason in ("order_record_unavailable", "mixed_order_request"):
        if route.reason == "mixed_order_request":
            message = (
                "Please ask for the aggregate report and the individual order or invoice "
                "separately. Include the relevant customer and period in each question."
            )
            if arabic:
                message = (
                    "اطلب التقرير الإجمالي وتفاصيل الطلب أو الفاتورة في سؤالين منفصلين "
                    "مع تحديد العميل والفترة لكل سؤال."
                )
        else:
            message = "Individual order and invoice details require document access."
            if arabic:
                message = "تتطلب تفاصيل الطلب أو الفاتورة صلاحية الوصول إلى المستندات."
        return route, typed, message
    if (
        route.route == "report"
        and _SALES_RECORD.search(english)
        and sales_allowed is not None
        and documents
        and not sales_allowed()
    ):
        route = ChatRoute("documents", f"{route.reason}_no_dataset")
    asked = _asked(route, typed, english, read, planner)
    if asked is None:
        code = AbstentionCode.UNSUPPORTED_REQUEST
        message = ABSTENTION_MESSAGES[code]
        route = ChatRoute("clarify", "model_not_a_total")
        return route, typed, with_arabic(code, message) if arabic else message
    message = clarifying_question(enabled)
    return route, asked, f"{CLARIFY}\n{message}" if arabic else message


def _standalone(read: _Read) -> str | None:
    """The question in full, also when it follows an earlier one."""

    reading, english = read.reading, read.english
    if (
        english is not None
        and reading
        and reading.follow_up
        and reading.question
        and not is_order_identity_question(english)
        and (reading.about != "sales" or is_order_identity_question(reading.question))
    ):
        return reading.question
    return english


# Routes chosen without a company word in the question: by the model, or because nothing else
# was left. ``route_chat`` answers greetings, definitions and writing requests before them.
_UNPLACED = frozenset({"no_company_terms", "model_general", "model_unclear", "model_report"})


def _in_files(
    service: ReportService, ctx: AccessContext, typed: str, read: _Read, cancel: CancelToken
) -> bool:
    """Whether a file the employee may open answers a question that has no company word.
    Asked before the request's transaction: it may wait for one embedding."""

    if service.files is None or cancel.gave_up or (asked := _standalone(read)) is None:
        return False
    if read.reading and read.reading.follow_up and read.reading.about == "unclear":
        return False
    reason = route_chat(asked, None, read.reading).reason
    if reason not in _UNPLACED:
        return False
    return service.files.matches(
        ctx,
        asked,
        typed if needs_translation(typed) and asked == read.english and not read.rest else None,
        # The model read a question about sales: only a table row may say otherwise.
        rows_only=reason == "model_report",
        cancel=cancel,
    )


def _asked(
    route: ChatRoute, typed: str, english: str, read: _Read, planner: bool = False
) -> str | None:
    """The question the handler gets. Without the planner, None for a split, ranking or
    forecast of sales, which the fixed questions do not have: never a total in its place.
    With it, a sales question goes as asked (standalone when it follows an earlier one), and
    the model plans the analysis that answers it."""

    reading = read.reading
    if route.route in ("general", "clarify"):
        if reading is None or not reading.follow_up:
            return english if read.rest else typed
        return f"{english} Answer in Arabic." if needs_translation(typed) else english
    if reading is None:
        return english
    if route.route == "report" and reading.about == "sales":
        if planner:
            fixed = read_fixed(reading.report) if reading.report else None
            if fixed is not None and fixed.form == "check":
                return reading.report  # a stated amount: the fixed question checks it exactly
            return reading.question if reading.follow_up and reading.question else english
        if reading.report:
            return reading.report
        return english if reading.total or unsupported_reason(english) else None
    if route.reason == "model_documents":
        # Informal words ("days off") that the rules do not know: search with the usual ones.
        return reading.question or english
    return english


def _next_questions(rest: Sequence[str]) -> dict[str, str]:
    """The other questions of the message, which the client asks next in the same chat."""

    return {"X-Next-Questions": quote(json.dumps(list(rest)))} if rest else {}


def _clarify_stream(route: ChatRoute, message: str) -> Iterator[str]:
    """A clarifying question is not a run: two events in the run stream's own format."""

    yield sse_frame(
        1,
        EventType.STATUS.value,
        {
            "step": "routing",
            "state": "completed",
            "label": "Needs a little more detail",
            "handler": route.route,
            "handler_label": route.label,
            "route_reason": route.reason,
        },
    )
    yield sse_frame(
        2,
        EventType.DONE.value,
        {
            "message_id": None,
            "outcome": "abstained",
            "verification": None,
            "abstention": {"code": "clarification_needed", "message": message},
            "inference": None,
            "handler": route.route,
        },
    )


def _clarify_response(
    route: ChatRoute, message: str, conversation: UUID | None, rest: Sequence[str] = ()
) -> StreamingResponse:
    return StreamingResponse(
        _clarify_stream(route, message),
        media_type="text/event-stream",
        headers={
            **SSE_HEADERS,
            "X-Handler": "clarify",
            **_next_questions(rest),
            **({"X-Conversation-ID": str(conversation)} if conversation else {}),
        },
    )


def _unstarted_response(code: ErrorCode) -> StreamingResponse:
    """The question ended before it had a run: cancelled, or the busy model could not read it
    in time and nothing else can. The two events are those of a run that ended this way.
    Nothing is saved, so asking again leaves no second copy in the chat."""

    outcome = Outcome.CANCELLED if code is ErrorCode.CANCELLED else Outcome.FAILED
    done = {
        "message_id": None,
        "outcome": outcome.value,
        "verification": None,
        "abstention": None,
        "inference": None,
    }
    error = {"code": code.value, "message": ERROR_MESSAGES[code]}
    frames = [
        sse_frame(1, EventType.ERROR.value, error),
        sse_frame(2, EventType.DONE.value, done),
    ]
    return StreamingResponse(
        iter(frames),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.get(
    "/chat/requests/{client_request_id}",
    response_model=ChatRequestState,
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def chat_request_state(
    client_request_id: str, ctx: CurrentContext, pending: Pending
) -> ChatRequestState:
    """Whether the caller's own question is being read, or waits for a busy model, before its
    run exists. 404 once the run exists or the request ended."""

    state = pending.state(ctx, client_request_id)
    if state is None:
        raise _not_found()
    return ChatRequestState(state=state)


@router.post(
    "/chat/requests/{client_request_id}/cancel",
    status_code=status.HTTP_202_ACCEPTED,
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def cancel_chat_request(
    client_request_id: str, ctx: CurrentContext, service: Service, pending: Pending
) -> ChatRequestState:
    """Stops the caller's own question by its ``client_request_id``: while it is being read,
    which ends any wait for the model at once, or else the run it already became."""

    if not pending.cancel(ctx, client_request_id):
        try:
            service.cancel_request(ctx, client_request_id)
        except RunNotFound as exc:
            raise _not_found() from exc
    return ChatRequestState(state="cancelled")


@router.post("/chat", response_class=StreamingResponse, responses=_SSE_DOC)
def chat(
    body: ChatRequest,
    ctx: CurrentContext,
    service: Service,
    history: History,
    model: Model,
    pending: Pending,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> StreamingResponse:
    """Route the question, create the handler's run and stream its events. Only status
    events are sent before the result passes verification. The exchange is saved to the
    caller's own conversation (X-Conversation-ID) in the transaction that creates the run;
    a retry with the same ``client_request_id`` gets the first request's run, handler and
    conversation and saves nothing, also when the enabled packs have changed since.

    A mostly Arabic question is first put into English by the model. The model then reads
    what the question means (``app.chat.understanding``), also with the last questions of the
    conversation, and fixed rules check the reading and choose the handler; a General reply
    still gets the original question. When one message asks several things, this run answers
    the first and ``X-Next-Questions`` (percent-encoded JSON) names the others, which the
    client asks next as questions of their own.

    Until the run exists, ``/chat/requests/{client_request_id}`` says whether the question
    waits for a busy model, and its ``/cancel`` stops it. A question that is stopped by then,
    or that needs the reading a busy model could not give, gets an ``error`` and a ``done``
    event, no run and no saved turn."""

    _require_available(service)
    token = _token(credentials)
    key = body.client_request_id or secrets.token_urlsafe(16)
    with pending.reading(ctx, key) as cancel:
        try:
            response = _chat(body, ctx, service, history, model, token, key, cancel)
        except InferenceCancelled:
            return _unstarted_response(ErrorCode.CANCELLED)
    run_id = response.headers.get("X-Run-ID")
    if cancel.cancelled and run_id is not None:  # stopped while the run was being created
        service.cancel(ctx, UUID(run_id))
    return response


def _chat(  # noqa: PLR0915 - one request: route, consultant or document scope
    body: ChatRequest,
    ctx: AccessContext,
    service: ReportService,
    history: ChatHistory,
    model: ModelClient,
    token: str,
    key: str,
    cancel: CancelToken,
) -> StreamingResponse:
    question = body.question.strip()
    quote = " ".join((body.quote or "").split()) or None
    if quote is not None and not history.quote_usable(ctx, quote):
        # Quoted from an answer the caller may no longer see: never read by the model.
        raise ApiError(
            403,
            "quote_source_revoked",
            "The quoted text came from an answer you no longer have access to.",
        )
    earlier: list[str] = []
    if body.conversation_id is not None:
        try:
            earlier = history.earlier_questions(ctx, body.conversation_id)
        except ConversationNotFound as exc:
            raise _not_found() from exc
    arabic = needs_translation(question)
    read, in_files = _Read(question), False
    # Before the transaction below, which must not stay open during a model call.
    view = ViewLimit.of(body.dashboard) if body.dashboard is not None else None
    if view is not None:
        if arabic and not service.has_run(ctx, key):
            read = _read_documents(model, question, cancel)
    elif body.mode == "auto" and body.sources == "company" and not service.has_run(ctx, key):
        read = _read(model, question, arabic, earlier, quote, cancel)
        cancel.raise_if_cancelled()
        in_files = not read.busy and _in_files(service, ctx, question, read, cancel)
    elif (
        (body.sources == "drive" or body.mode in ("documents", "consultant"))
        and arabic
        and not service.has_run(ctx, key)
    ):
        read = _read_documents(model, question, cancel)
    # Stopped or given up while it was read: nothing is created or saved.
    cancel.raise_if_cancelled()
    if read.busy:
        return _unstarted_response(ErrorCode.MODEL_BUSY)
    try:
        with service.submission(ctx, key) as submission:
            conn = submission.conn
            run, created = submission.existing, False
            if run is None:
                enabled = load_settings(conn).enabled_packs
                route_reason: str | None = None
                kind: str
                asked, unread = question, False
                if view is not None:
                    # Always the sales report, held to the view by the report workflow.
                    if read.english is None:
                        conversation = history.record_clarification(
                            conn, ctx, body.conversation_id, question, UNREADABLE_MESSAGE, quote
                        )
                        return _clarify_response(
                            ChatRoute("clarify", "translation_failed"),
                            UNREADABLE_MESSAGE,
                            conversation,
                            (),
                        )
                    kind, route_reason = "report", "dashboard_view"
                    asked = scoped_question(read.english, view)
                elif body.mode == "consultant":
                    # PR 1: explicit only. The structured input is saved with the run.
                    if read.english is None:
                        conversation = history.record_clarification(
                            conn, ctx, body.conversation_id, question, UNREADABLE_MESSAGE, quote
                        )
                        return _clarify_response(
                            ChatRoute("clarify", "translation_failed"),
                            UNREADABLE_MESSAGE,
                            conversation,
                            (),
                        )
                    kind, asked = "consultant", read.english
                elif body.sources == "drive" or body.mode == "documents":
                    # Explicit document requests can only search the chosen scope.
                    if read.english is None:
                        conversation = history.record_clarification(
                            conn, ctx, body.conversation_id, question, UNREADABLE_MESSAGE, quote
                        )
                        return _clarify_response(
                            ChatRoute("clarify", "translation_failed"),
                            UNREADABLE_MESSAGE,
                            conversation,
                            (),
                        )
                    kind, asked = "documents", read.english
                    if body.sources == "drive":
                        route_reason = "drive_only"
                elif body.mode == "auto":
                    route, asked, message = _choose(
                        question,
                        read,
                        enabled,
                        service.planner,
                        lambda: _sales_allowed(conn, ctx),
                        in_files,
                    )
                    unread = cancel.gave_up and read.reading is None
                    unplaced = route.reason == "no_company_terms" or (
                        route.route == "clarify" and message.endswith(clarifying_question(enabled))
                    )
                    if unread and unplaced:
                        # The rules cannot place it and the busy model has not read it: it
                        # may be a clear question about the company.
                        return _unstarted_response(ErrorCode.MODEL_BUSY)
                    if route.route == "clarify":
                        conversation = history.record_clarification(
                            conn, ctx, body.conversation_id, question, message, quote
                        )
                        return _clarify_response(route, message, conversation, read.rest)
                    kind, route_reason = route.route, route.reason
                else:
                    kind = choose_kind(question, body.mode, enabled)
                shown = Step.TRANSLATION if arabic else Step.READING
                run, created = submission.create(
                    asked,
                    kind,
                    route_reason,
                    shown if asked != question else None,
                    "drive" if body.sources == "drive" else "company",
                    view.record() if view is not None else None,
                    # Documents are also searched with the employee's own Arabic words.
                    question
                    if arabic and kind == "documents" and asked == read.english and not read.rest
                    else None,
                )
                if created and cancel.busy_rejected:
                    # The run has only what is left of this question's waiting budget, and
                    # its statistics include these refusals.
                    stats = {"model_busy": cancel.busy_stats(), "unread_busy": unread}
                    store.update_run(conn, run.id, stats=stats)
                if created and kind == "consultant":
                    consultant_store.save(
                        conn,
                        tenant_id=ctx.tenant_id,
                        run_id=run.id,
                        owner_user_id=ctx.user_id,
                        request=(body.consultant or ConsultantInput()).model_dump(mode="json"),
                    )
            conversation = history.record_run(
                conn, ctx, body.conversation_id, run, question, created=created, quote=quote
            )
    except CapabilityDisabled as exc:
        raise capability_disabled(exc) from exc
    except ConversationNotFound as exc:  # deleted since the check above: no run either
        raise _not_found() from exc
    return StreamingResponse(
        service.stream(token, ctx, run.id, 0),
        media_type="text/event-stream",
        headers={
            **SSE_HEADERS,
            "X-Run-ID": str(run.id),
            "X-Handler": run.kind,
            **(_next_questions(read.rest) if created else {}),
            **({"X-Conversation-ID": str(conversation)} if conversation else {}),
        },
    )


@router.post(
    "/consultant/runs/{run_id}/recalculate",
    response_model=RecalculateOut,
    status_code=status.HTTP_202_ACCEPTED,
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def recalculate(
    run_id: UUID,
    body: RecalculateIn,
    ctx: CurrentContext,
    service: Service,
    history: History,
) -> RecalculateOut:
    """Run a published consultant brief again with some of its assumptions changed.

    The new run is a consultant run of its own: the same question, the parent's structured
    input with the new values, evidence retrieved and authorized again, and fixed-rule
    calculations redone. It is saved after the parent in the same conversation. The parent
    must be the caller's own published brief and readable now (otherwise 404, the same
    answer as for a run that does not exist). Stream it with GET /runs/{id}/events."""

    _require_available(service)
    key = body.client_request_id or secrets.token_urlsafe(16)
    service.reverify_connectors(ctx, run_id)
    try:
        with service.submission(ctx, key) as submission:
            conn = submission.conn
            if submission.existing is not None:
                run = submission.existing
                conversation = history.record_run(conn, ctx, None, run, run.question, created=False)
                return RecalculateOut(run_id=str(run.id), conversation_id=_text(conversation))
            parent = store.load_run(conn, run_id, ctx.user_id)
            if (
                parent is None
                or parent.kind != "consultant"
                or parent.status.value != "published"
                or not content_decision(conn, ctx.user_id, parent).allowed
            ):
                raise _not_found()
            brief = (parent.result or {}).get("brief") or {}
            known = {str(a.get("id")): a for a in brief.get("assumptions") or []}
            unknown = [c.id for c in body.changes if c.id not in known]
            if unknown:
                raise ApiError(
                    422, "invalid_request", "Unknown assumption ids: " + ", ".join(unknown)
                )
            saved = consultant_store.load(conn, run_id) or {}
            overrides = {**(saved.get("overrides") or {})}
            overrides.update({c.id: str(c.value) for c in body.changes})
            request = ConsultantInput.model_validate({**saved, "overrides": overrides})
            arabic = store.asked_in_arabic(conn, parent.id)
            run, created = submission.create(
                parent.question,
                "consultant",
                "recalculate",
                Step.TRANSLATION if arabic else None,
            )
            consultant_store.save(
                conn,
                tenant_id=ctx.tenant_id,
                run_id=run.id,
                owner_user_id=ctx.user_id,
                request=request.model_dump(mode="json"),
                parent_run_id=parent.id,
            )
            parent_conversation = history.record_run(
                conn, ctx, None, parent, parent.question, created=False
            )
            shown = "; ".join(f"{known[c.id].get('label')} = {c.value}" for c in body.changes)
            conversation = history.record_run(
                conn,
                ctx,
                parent_conversation,
                run,
                f"Recalculate with {shown}"[:1000],
                created=created,
            )
    except CapabilityDisabled as exc:
        raise capability_disabled(exc) from exc
    except ConversationNotFound as exc:
        raise _not_found() from exc
    return RecalculateOut(run_id=str(run.id), conversation_id=_text(conversation))


def _text(value: UUID | None) -> str | None:
    return str(value) if value is not None else None


@router.get("/runs/{run_id}/events", response_class=StreamingResponse, responses=_SSE_DOC)
def run_events(
    run_id: UUID,
    service: Service,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    after: Annotated[int, Query(ge=0)] = 0,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    """Replay events after ``after`` (or ``Last-Event-ID``), then follow live events.
    Requires a valid session and current authorization; content is re-authorized."""

    _require_available(service)
    token = _token(credentials)
    if last_event_id is not None and last_event_id.isdigit():
        after = max(after, int(last_event_id))
    try:
        ctx = service.open_stream(token, run_id)
    except RunNotFound as exc:
        raise _not_found() from exc
    except AccessLost as exc:
        raise unauthenticated() from exc
    except Exception as exc:
        # Not a sign-out: the session could not be checked (review Dec 10, F4).
        logger.warning("run_events_access_check_failed", exc_info=True)
        raise temporarily_unavailable() from exc
    return StreamingResponse(
        service.stream(token, ctx, run_id, after),
        media_type="text/event-stream",
        headers={**SSE_HEADERS, "X-Run-ID": str(run_id)},
    )


@router.get(
    "/runs/{run_id}",
    response_model=RunOut,
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_run(run_id: UUID, ctx: CurrentContext, service: Service) -> RunOut:
    try:
        run, content_allowed = service.get_run(ctx, run_id)
    except RunNotFound as exc:
        raise _not_found() from exc
    return RunOut(
        run_id=run.id,
        status=run.status.value,
        inference_mode=run.inference_mode,
        outcome_code=run.outcome_code if content_allowed else "access_revoked",
        created_at=run.created_at,
        finished_at=run.finished_at,
        last_event_id=run.last_seq,
        diagnostics=_diagnostics(run.stats) if content_allowed else None,
        result=run.result if content_allowed else None,
    )


def _published_report(
    ctx: AccessContext, service: ReportService, run_id: UUID
) -> tuple[store.RunRow, dict[str, Any]]:
    """The caller's published report run and its result, while they still have access;
    otherwise the same 404 as an unknown run."""

    try:
        run, content_allowed = service.get_run(ctx, run_id)
    except RunNotFound as exc:
        raise _not_found() from exc
    if (
        run.kind != "report"
        or run.status is not RunStatus.PUBLISHED
        or not content_allowed
        or not run.result
    ):
        raise _not_found()
    return run, run.result


@router.get(
    "/runs/{run_id}/figure",
    response_model=RunFigureOut,
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_run_figure(
    run_id: UUID, ctx: CurrentContext, service: Service, response: Response
) -> RunFigureOut:
    """The chart of a published verified report, the same one its PDF attachment carries.

    404, like the run itself, when the run is not the caller's, is not a published report,
    has no net, tax and gross sales columns to plot, or the caller lost access to its data.
    """

    run, result = _published_report(ctx, service, run_id)
    try:
        rendered = render_figure(result, figure_number=1)
    except FigureUnavailable as exc:
        raise _not_found() from exc
    response.headers["Cache-Control"] = "no-store"
    spec = rendered.spec
    return RunFigureOut(
        run_id=run.id,
        kind=spec.kind,
        periods=list(spec.periods),
        currency=spec.currency,
        caption=spec.caption,
        image="data:image/png;base64," + base64.b64encode(rendered.png).decode(),
    )


@router.get(
    "/runs/{run_id}/report.pdf",
    response_class=Response,
    responses={
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        200: {
            "description": "The verified report as a PDF, the same document a report email "
            "attaches, for preview in the chat.",
            "content": {"application/pdf": {}},
        },
    },
)
def get_run_pdf(run_id: UUID, ctx: CurrentContext, service: Service) -> Response:
    """Render the published report as a PDF on request (nothing is stored or sent).

    Same template, figure and checks as the email attachment; 404 as for the run itself,
    ``422 report_pdf_failed`` when this result cannot be rendered.
    """

    _run, result = _published_report(ctx, service, run_id)
    try:
        pdf = render_report_pdf(result, ctx.display_name)
    except PdfRenderError as exc:
        raise ApiError(
            422, "report_pdf_failed", "The PDF could not be made from this report."
        ) from exc
    return Response(
        pdf.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(pdf.filename, safe='')}",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Content-SHA256": pdf.sha256,
        },
    )


_DIAGNOSTIC_KEYS = (
    "timings",
    "sql_attempts",
    "report_attempts",
    "max_repairs",
    "model_calls",
    "model",
    "served_models",
    "prompt_version",
    "profile_version",
    "checker_scores",
    "rejections",
    "model_errors",
    "model_busy",
)


def _diagnostics(stats: dict[str, Any]) -> dict[str, Any]:
    return {key: stats[key] for key in _DIAGNOSTIC_KEYS if key in stats}


@router.post(
    "/runs/{run_id}/cancel",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def cancel_run(run_id: UUID, ctx: CurrentContext, service: Service) -> RunOut:
    try:
        run = service.cancel(ctx, run_id)
    except RunNotFound as exc:
        raise _not_found() from exc
    return RunOut(
        run_id=run.id,
        status=run.status.value,
        inference_mode=run.inference_mode,
        outcome_code=run.outcome_code,
        created_at=run.created_at,
        finished_at=run.finished_at,
        last_event_id=run.last_seq,
        result=None,
    )


@router.get(
    "/evidence/{evidence_id}",
    response_model=EvidenceOut,
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_evidence(evidence_id: UUID, ctx: CurrentContext, service: Service) -> EvidenceOut:
    """Exact stored query result behind a report's cells and citations. Owner only,
    published runs only, and only while the caller is still authorized."""

    try:
        return EvidenceOut.model_validate(service.evidence(ctx, evidence_id))
    except RunNotFound as exc:
        raise _not_found() from exc
