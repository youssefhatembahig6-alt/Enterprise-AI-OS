"""Report runs: creation with a durable job row, dispatch, execution, cancellation,
authorized event streaming/replay and authorized evidence access."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from app.chat.routing import HANDLER_LABELS
from app.config import ModelMode, ReportDispatch, Settings
from app.db.engine import contextless_transaction, tenant_transaction
from app.reporting import store
from app.reporting.access import authorize_dataset
from app.reporting.contracts import (
    CONTENT_EVENTS,
    ERROR_MESSAGES,
    STEP_LABELS,
    TERMINAL_STATUSES,
    ErrorCode,
    EventType,
    RunStatus,
    Step,
)
from app.reporting.model_client import FAKE_LABEL
from app.reporting.workflow import ReportWorkflow
from app.repositories.audit import record_audit_event
from app.security.context import AccessContext
from app.security.policy import Decision, Reason
from app.services.identity import AuthenticationFailed
from app.tasks.queues import queue_for
from app.tenancy.config import DOCUMENT_RUN_KINDS, RUN_KIND_PACK, pack_enabled, require_pack

if TYPE_CHECKING:
    from app.documents.file_probe import FileProbe
    from app.documents.store import DocumentRow, SourceRow, VersionRow

logger = logging.getLogger("eaios.reports")


class RunNotFound(Exception):
    """Unknown, foreign or no-longer-authorized run or evidence (uniform 404)."""


class AccessLost(Exception):
    """Authentication or authorization failed during a stream."""


@dataclass
class Submission:
    """One chat request inside its transaction (``ReportService.submission``)."""

    conn: Connection
    existing: store.RunRow | None
    """The run an earlier request with the same key created; nothing may be added then."""
    create: Callable[..., tuple[store.RunRow, bool]]
    """(question, kind, route_reason, reading) -> (run, created). Refuses a disabled
    pack. ``reading``: how the question differs from the typed one (``Step.TRANSLATION`` for
    an Arabic question in English, ``Step.READING`` for the model's reading), or None.
    ``original``: the employee's Arabic words, when ``question`` is all of them in English."""


class Dispatcher(Protocol):
    def dispatch(self, run_id: UUID, tenant_id: UUID) -> None: ...


@dataclass
class ReportRunner:
    """Executes one job. Safe under duplicate delivery: only one worker can claim a
    job at a time, and a run that already reached a terminal state is not re-run."""

    app_engine: Engine
    workflow: ReportWorkflow
    settings: Settings
    documents_workflow: ReportWorkflow | None = None
    # M5: legal and code workflows, keyed by run kind.
    extra_workflows: Mapping[str, ReportWorkflow] | None = None

    def run_job(self, run_id: UUID, tenant_id: UUID) -> str:
        with tenant_transaction(self.app_engine, tenant_id) as conn:
            run = store.load_run(conn, run_id)
            if run is None:
                return "missing"
            if run.status in TERMINAL_STATUSES:
                store.finish_job(conn, run_id)
                return "already_finished"
            attempt = store.claim_job(conn, run_id, self.settings.report_job_lease_seconds)
            if attempt is None:
                return "not_claimed"
        if attempt > self.settings.report_job_max_attempts:
            self._fail_exhausted(run_id, tenant_id, run.owner_user_id)
            return "attempts_exhausted"
        workflow: ReportWorkflow | None = self.workflow
        if run.kind != "report":
            workflow = (
                self.documents_workflow
                if run.kind == "documents"
                else (self.extra_workflows or {}).get(run.kind)
            )
            if workflow is None:
                self._fail_exhausted(run_id, tenant_id, run.owner_user_id)
                return f"{run.kind}_unavailable"
        assert workflow is not None  # noqa: S101 - reports always have a workflow
        workflow.run(
            run_id,
            tenant_id,
            run.owner_user_id,
            run.question,
            run.inference_mode,
            model_busy=run.stats.get("model_busy"),
        )
        return "ran"

    def _fail_exhausted(self, run_id: UUID, tenant_id: UUID, user_id: UUID) -> None:
        with tenant_transaction(self.app_engine, tenant_id, user_id) as conn:
            run = store.lock_run(conn, run_id)
            if run is None or run.status in TERMINAL_STATUSES:
                return
            store.append_event(
                conn,
                run_id,
                tenant_id,
                EventType.ERROR,
                {
                    "code": ErrorCode.INTERNAL.value,
                    "message": ERROR_MESSAGES[ErrorCode.INTERNAL],
                },
            )
            store.append_event(
                conn,
                run_id,
                tenant_id,
                EventType.DONE,
                {
                    "message_id": None,
                    "outcome": "failed",
                    "verification": None,
                    "abstention": None,
                    "inference": run.inference_mode,
                },
            )
            store.update_run(
                conn,
                run_id,
                status=RunStatus.FAILED,
                outcome_code="job_attempts_exhausted",
                finished_at="now",
            )
            store.finish_job(conn, run_id)


class JobRunner(Protocol):
    def run_job(self, job_id: UUID, tenant_id: UUID) -> str: ...


class InlineDispatcher:
    """Runs jobs on a small thread pool inside the API process (tests, single-process
    development). The job row is still the source of truth. Used for report/answer
    runs and for ingestion jobs (any runner with ``run_job(id, tenant_id)``)."""

    def __init__(self, runner: JobRunner, workers: int = 2) -> None:
        self._runner = runner
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="report")

    def dispatch(self, run_id: UUID, tenant_id: UUID) -> None:
        self._pool.submit(self._safe, run_id, tenant_id)

    def _safe(self, run_id: UUID, tenant_id: UUID) -> None:
        try:
            self._runner.run_job(run_id, tenant_id)
        except Exception:
            logger.exception("inline_report_job_failed")

    def shutdown(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=False)


class CeleryDispatcher:
    """Publishes a Celery message after the run/job transaction committed. If the
    publish fails, the beat task re-dispatches pending jobs from PostgreSQL."""

    def __init__(
        self,
        app_engine: Engine,
        send: Callable[[str, list[str]], None],
        task: str = "app.tasks.reports.run_report",
        mark: Callable[[Any, UUID], None] = store.mark_dispatched,
    ) -> None:
        self._engine = app_engine
        self._send = send
        self._task = task
        self._mark = mark

    def dispatch(self, run_id: UUID, tenant_id: UUID) -> None:
        try:
            self._send(self._task, [str(run_id), str(tenant_id)])
        except Exception:
            logger.warning("job_dispatch_failed", extra={"job_id": str(run_id), "task": self._task})
            return
        with tenant_transaction(self._engine, tenant_id) as conn:
            self._mark(conn, run_id)


def dispatch_due_jobs(app_engine: Engine, dispatcher: Dispatcher, limit: int = 20) -> int:
    """Re-dispatch pending jobs not dispatched recently and lease-expired claims."""

    with contextless_transaction(app_engine) as conn:
        due = conn.execute(
            text("SELECT run_id, tenant_id FROM report_jobs_due(:n, interval '30 seconds')"),
            {"n": limit},
        ).all()
    for row in due:
        dispatcher.dispatch(row.run_id, row.tenant_id)
    return len(due)


def content_decision(conn: Any, user_id: UUID, run: store.RunRow) -> Decision:
    """Current authorization of ``user_id`` for a run's published content.

    Reports: ``dataset.query`` on the report's dataset. Document answers:
    ``resource.read`` on every document they cite, name or speak of without a citation, none
    of which may be deleted, and ``dataset.query`` when a figure was compared with the order
    register. Used for the run owner (replay, evidence) and, in M6, for email recipients of
    that content.
    """

    if run.kind == "general":
        # M8: a general reply uses no company data; only its owner may see it, and it
        # can never be an email source (actions accept published reports only).
        return Decision.allow() if user_id == run.owner_user_id else Decision.deny(Reason.NO_GRANT)
    from app.documents import access as doc_access  # noqa: PLC0415 - avoid cycle
    from app.documents import store as doc_store  # noqa: PLC0415

    if run.kind == "consultant":
        # PR 1: a decision brief is derived from every source it cites, so it is shown only
        # to its owner, while the pack is on, every cited document is readable and, when
        # it used verified sales figures, the dataset is too. One lost source hides it all.
        if user_id != run.owner_user_id:
            return Decision.deny(Reason.NO_GRANT)
        if not pack_enabled(conn, "consultant"):
            return Decision.deny(Reason.NO_GRANT)
        # PR 3: live connector evidence the brief used must still be the owner's to see
        # (switch, policy, connection generation, allowlisted object, 12-hour lifetime).
        connector_ids = list((run.result or {}).get("connector_evidence") or [])
        if connector_ids:
            from app.integrations.policy import evidence_still_allowed  # noqa: PLC0415

            if evidence_still_allowed(conn, user_id, connector_ids, datetime.now(UTC)):
                return Decision.deny(Reason.RESOURCE_INACTIVE)
        if run.resource_id is not None:
            decision = authorize_dataset(conn, user_id, run.resource_id)
            if not decision.allowed:
                return decision

    if run.kind not in DOCUMENT_RUN_KINDS and run.kind != "consultant":
        decision = authorize_dataset(conn, user_id, run.resource_id)
        if not decision.allowed:
            return decision
        # 2026-12-08 review: figures loaded from uploaded files follow those files'
        # permissions too. Revoking a file (or deleting it) hides every result built
        # from it, on replay, evidence, PDF, email draft and send alike.
        used = store.run_sources(conn, run.id)
    else:
        if run.kind in DOCUMENT_RUN_KINDS and run.resource_id is not None:
            decision = authorize_dataset(conn, user_id, run.resource_id)
            if not decision.allowed:
                return decision
        used = list(
            conn.execute(
                text(
                    "SELECT document_id FROM answer_sources WHERE run_id = :r"
                    " UNION SELECT document_id FROM report_run_sources WHERE run_id = :r"
                ),
                {"r": run.id},
            )
            .scalars()
            .all()
        )
    # Every one of them is decided now, with one set of statements for all: an answer may
    # cite a record of every department, and this runs before each event.
    docs = doc_store.load_documents(conn, used)
    if any(i not in docs or docs[i].deleted_at is not None for i in used):
        return Decision.deny(Reason.RESOURCE_INACTIVE)
    decisions = doc_access.documents_access(conn, user_id, list(docs.values()))
    denied = (d.read for d in decisions.values() if not d.read.allowed)
    return next(denied, Decision.allow())


def sse_frame(seq: int | None, event: str, payload: dict[str, Any]) -> str:
    data = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    head = f"id: {seq}\n" if seq is not None else ""
    return f"{head}event: {event}\ndata: {data}\n\n"


class ReportService:
    def __init__(
        self,
        app_engine: Engine,
        settings: Settings,
        dispatcher: Dispatcher | None,
        reauthenticate: Callable[[str], AccessContext],
        connector_verifier: Callable[[AccessContext, list[str]], object] | None = None,
        files: FileProbe | None = None,
    ) -> None:
        self._engine = app_engine
        # Asks remote-access providers (Docs, Jira, Slack) to confirm stored evidence
        # before a consultant brief is replayed; without it such briefs stay hidden.
        self._verify_connectors = connector_verifier
        # Looks for a readable file that answers a question without company words.
        self.files = files
        self._settings = settings
        self._dispatcher = dispatcher
        self._reauthenticate = reauthenticate

    @property
    def available(self) -> bool:
        return self._dispatcher is not None

    @property
    def inference_mode(self) -> str:
        return self._settings.model_mode.value

    @property
    def planner(self) -> bool:
        """Whether sales questions are planned from building blocks (``REPORT_PLANNER``)."""

        return self._settings.report_planner

    @contextmanager
    def submission(self, ctx: AccessContext, client_request_id: str) -> Iterator[Submission]:
        """One transaction for a whole chat request: find the run of an earlier request
        with this key, or else route the question and save the outcome (run and turn, or a
        clarification). A created run is dispatched after the commit.

        Requests with the same owner and key take turns, from before the lookup until the
        commit. A retry therefore sees the first request's run even when the two overlap,
        and is never routed again by settings that have changed since."""

        created_run: store.RunRow | None = None
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            store.lock_request_key(conn, ctx.tenant_id, ctx.user_id, client_request_id)

            def create(
                question: str,
                kind: str,
                route_reason: str | None,
                reading: Step | None,
                source_scope: str = "company",
                dashboard: dict[str, Any] | None = None,
                original: str | None = None,
            ) -> tuple[store.RunRow, bool]:
                nonlocal created_run
                run, created = self._insert_run(
                    conn,
                    ctx.tenant_id,
                    ctx.user_id,
                    ctx.policy_epoch,
                    question,
                    client_request_id,
                    kind,
                    request_id=ctx.request_id,
                    route_reason=route_reason,
                    reading=reading,
                    source_scope=source_scope,
                    dashboard=dashboard,
                    original=original,
                )
                if created:
                    created_run = run
                return run, created

            existing = store.load_run_by_key(conn, ctx.tenant_id, ctx.user_id, client_request_id)
            yield Submission(conn, existing, create)
        if created_run is not None and self._dispatcher is not None:
            self._dispatcher.dispatch(created_run.id, ctx.tenant_id)

    def has_run(self, ctx: AccessContext, client_request_id: str) -> bool:
        """Whether an earlier request with this key already created a run."""

        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            run = store.load_run_by_key(conn, ctx.tenant_id, ctx.user_id, client_request_id)
        return run is not None

    def create_run(
        self,
        ctx: AccessContext,
        question: str,
        client_request_id: str,
        kind: str = "report",
        *,
        route_reason: str | None = None,
    ) -> store.RunRow:
        return self.create_run_for(
            ctx.tenant_id,
            ctx.user_id,
            ctx.policy_epoch,
            question,
            client_request_id,
            kind,
            request_id=ctx.request_id,
            route_reason=route_reason,
        )

    def create_run_for(
        self,
        tenant_id: UUID,
        user_id: UUID,
        policy_epoch: int,
        question: str,
        client_request_id: str,
        kind: str = "report",
        *,
        request_id: str | None = None,
        route_reason: str | None = None,
    ) -> store.RunRow:
        """Create (idempotently, by ``client_request_id``) and dispatch a run owned by a
        trusted, server-identified user. Request handlers pass the session's identity;
        scheduled briefings (M6) pass the schedule owner after reloading them.

        The first event names the handler (M8), so the chat can label the answer, also
        when it is replayed; ``route_reason`` is the chat orchestrator's rule, if any."""

        with tenant_transaction(self._engine, tenant_id, user_id) as conn:
            run, created = self._insert_run(
                conn,
                tenant_id,
                user_id,
                policy_epoch,
                question,
                client_request_id,
                kind,
                request_id=request_id,
                route_reason=route_reason,
            )
        if created and self._dispatcher is not None:
            self._dispatcher.dispatch(run.id, tenant_id)
        return run

    def _insert_run(
        self,
        conn: Connection,
        tenant_id: UUID,
        user_id: UUID,
        policy_epoch: int,
        question: str,
        client_request_id: str,
        kind: str,
        *,
        request_id: str | None,
        route_reason: str | None,
        reading: Step | None = None,
        source_scope: str = "company",
        dashboard: dict[str, Any] | None = None,
        original: str | None = None,
    ) -> tuple[store.RunRow, bool]:
        """Insert the run, its job, first event and audit row in the caller's transaction."""

        require_pack(conn, RUN_KIND_PACK[kind])  # M4: backend-enforced tenant packs
        if source_scope != "company" and kind != "documents":
            raise ValueError("a source scope applies to document answers only")
        run, created = store.create_run(
            conn,
            tenant_id=tenant_id,
            owner_user_id=user_id,
            question=question,
            client_request_id=client_request_id,
            inference_mode=self.inference_mode,
            policy_epoch=policy_epoch,
            kind=kind,
            source_scope=source_scope,
        )
        if created:
            payload: dict[str, Any] = {
                "step": Step.ACCEPTED.value,
                "state": "completed",
                "label": STEP_LABELS[Step.ACCEPTED],
                "run_id": str(run.id),
                "inference": self.inference_mode,
                "handler": kind,
                "handler_label": "Google Drive PDFs"
                if source_scope == "drive"
                else HANDLER_LABELS[kind],
            }
            if route_reason is not None:
                payload["route_reason"] = route_reason
            if source_scope != "company":
                payload["source_scope"] = source_scope
            if dashboard is not None:
                payload["dashboard"] = dashboard
            if self.inference_mode == ModelMode.FAKE.value:
                payload["inference_label"] = FAKE_LABEL
            store.append_event(conn, run.id, tenant_id, EventType.STATUS, payload)
            if reading is not None:
                # Shown with the answer, so the employee can see what was searched for.
                store.append_event(
                    conn,
                    run.id,
                    tenant_id,
                    EventType.STATUS,
                    {
                        "step": reading.value,
                        "state": "completed",
                        "label": f"{STEP_LABELS[reading]} \u201c{question}\u201d",
                        "inference": self.inference_mode,
                        **({"original": original} if original else {}),
                    },
                )
            record_audit_event(
                conn,
                request_id=request_id,
                tenant_id=tenant_id,
                user_id=user_id,
                event_type="report.run",
                action="report.create",
                decision="info",
                reason="run_created",
                details={
                    "run_id": str(run.id),
                    "inference": self.inference_mode,
                    "kind": kind,
                    **({"route_reason": route_reason} if route_reason else {}),
                    **({"reading": reading.value} if reading else {}),
                },
            )
        return run, created

    def get_run(self, ctx: AccessContext, run_id: UUID) -> tuple[store.RunRow, bool]:
        """Return the owner's run and whether its published content may be shown now."""

        self.reverify_connectors(ctx, run_id)
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            run = store.load_run(conn, run_id, ctx.user_id)
            if run is None:
                raise RunNotFound
            content_allowed = True
            if run.status is RunStatus.PUBLISHED or self._refused_from_documents(run):
                content_allowed = self._content_allowed(conn, ctx.user_id, run)
        return run, content_allowed

    def cancel(self, ctx: AccessContext, run_id: UUID) -> store.RunRow:
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            run = store.load_run(conn, run_id, ctx.user_id)
            if run is None:
                raise RunNotFound
            if run.status not in TERMINAL_STATUSES:
                run = store.request_cancel(conn, run_id, ctx.user_id) or run
                record_audit_event(
                    conn,
                    request_id=ctx.request_id,
                    tenant_id=ctx.tenant_id,
                    user_id=ctx.user_id,
                    event_type="report.run",
                    action="report.cancel",
                    decision="info",
                    reason="cancel_requested",
                    details={"run_id": str(run_id)},
                )
        return run

    def cancel_request(self, ctx: AccessContext, client_request_id: str) -> store.RunRow:
        """Cancel the caller's run of an earlier chat request with this key."""

        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            run = store.load_run_by_key(conn, ctx.tenant_id, ctx.user_id, client_request_id)
        if run is None:
            raise RunNotFound
        return self.cancel(ctx, run.id)

    # -- content authorization -----------------------------------------------------

    @staticmethod
    def _content_decision(conn: Any, user_id: UUID, run: store.RunRow) -> Decision:
        return content_decision(conn, user_id, run)

    def _content_allowed(self, conn: Any, user_id: UUID, run: store.RunRow) -> bool:
        return self._content_decision(conn, user_id, run).allowed

    # -- streaming -----------------------------------------------------------------

    def _check_access(self, token: str, run_id: UUID, content: bool) -> AccessContext:
        """Fresh authentication and, for content, fresh authorization of the content.

        A refusal raises only after its transaction has committed, so the denial audit
        row survives the exception and is stored before the stream ends.
        """

        # Only a failed sign-in ends the session. A database or Redis error while checking
        # it is not a sign-out: it propagates, and the API answers 503 so the client keeps
        # retrying (review Dec 10, F4).
        try:
            ctx = self._reauthenticate(token)
        except AuthenticationFailed as exc:
            raise AccessLost("session") from exc
        decision = Decision.allow()
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            run = store.load_run(conn, run_id, ctx.user_id)
            if run is None:
                raise RunNotFound
            if content and (
                run.status is not RunStatus.ABSTAINED or self._refused_from_documents(run)
            ):
                decision = self._content_decision(conn, ctx.user_id, run)
                if not decision.allowed:
                    record_audit_event(
                        conn,
                        request_id=ctx.request_id,
                        tenant_id=ctx.tenant_id,
                        user_id=ctx.user_id,
                        event_type="report.replay",
                        action=(
                            "resource.read" if run.kind in DOCUMENT_RUN_KINDS else "dataset.query"
                        ),
                        resource_id=run.resource_id,
                        decision="deny",
                        reason=decision.reason.value,
                        details={"run_id": str(run_id)},
                    )
        if not decision.allowed:
            raise AccessLost(decision.reason.value)
        return ctx

    def open_stream(self, token: str, run_id: UUID) -> AccessContext:
        """Authorize before any byte is streamed (raises RunNotFound for foreign runs)."""

        return self._check_access(token, run_id, content=False)

    def reverify_connectors(self, ctx: AccessContext, run_id: UUID) -> None:
        """Before a stored consultant brief is shown: the providers that decide access
        themselves confirm it now (outside any database transaction). A refusal or an
        unreachable provider leaves the evidence unconfirmed, so the content is withheld
        by ``content_decision``; nothing else changes."""

        if self._verify_connectors is None:
            return
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            run = store.load_run(conn, run_id, ctx.user_id)
        if run is None or run.kind != "consultant" or run.owner_user_id != ctx.user_id:
            return
        ids = [str(i) for i in (run.result or {}).get("connector_evidence") or []]
        if ids:
            self._verify_connectors(ctx, ids)

    @staticmethod
    def _refused_from_documents(run: store.RunRow) -> bool:
        """A refusal or clarification about documents, which may name some of them. The other
        kinds' refusals say nothing that needs a permission."""

        return run.status is RunStatus.ABSTAINED and run.kind in DOCUMENT_RUN_KINDS

    @staticmethod
    def _carries_content(event: store.EventRow) -> bool:
        return event.event_type in CONTENT_EVENTS or (
            event.event_type is EventType.DONE
            and event.payload.get("outcome") in ("published", "abstained")
        )

    @staticmethod
    def _revoked_frame() -> str:
        return sse_frame(
            None,
            EventType.ERROR.value,
            {
                "code": ErrorCode.ACCESS_REVOKED.value,
                "message": ERROR_MESSAGES[ErrorCode.ACCESS_REVOKED],
            },
        )

    def stream(self, token: str, ctx: AccessContext, run_id: UUID, after: int) -> Iterator[str]:
        """Yield SSE frames from ``after`` until the terminal ``done`` event.

        Only persisted events are sent, so the stream and a later replay are identical.
        Every content-bearing event (``token``, ``citation``) and a published ``done``, or one
        with a refusal that may name documents, is re-authorized individually, from current
        PostgreSQL state, immediately before it is yielded, including events that arrived in
        the same fetched batch. The check
        runs when the consumer asks for the next frame, so a revocation between two
        frames stops the stream with one ``error`` (``access_revoked``) and nothing else.
        """

        s = self._settings
        # Both GET replay and an idempotent POST can stream an existing run.
        self.reverify_connectors(ctx, run_id)
        cursor = after
        started = last_beat = last_auth = time.monotonic()
        yield "retry: 3000\n\n"
        while True:
            now = time.monotonic()
            if now - started > s.sse_max_stream_seconds:
                return
            try:
                if now - last_auth > 5.0:
                    self._check_access(token, run_id, content=False)
                    last_auth = now
                with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
                    events = store.events_after(conn, run_id, cursor)
            except (AccessLost, RunNotFound):
                yield self._revoked_frame()
                return
            for event in events:
                if self._carries_content(event):
                    try:
                        self._check_access(token, run_id, content=True)
                    except (AccessLost, RunNotFound):
                        yield self._revoked_frame()
                        return
                    last_auth = time.monotonic()
                cursor = event.seq
                yield sse_frame(
                    event.seq,
                    event.event_type.value,
                    {"run_id": str(run_id), "version": event.version, **event.payload},
                )
                if event.event_type is EventType.DONE:
                    return
            if not events:
                if time.monotonic() - last_beat >= s.sse_heartbeat_seconds:
                    last_beat = time.monotonic()
                    yield ": heartbeat\n\n"
                time.sleep(s.sse_poll_interval_seconds)

    # -- document citations ------------------------------------------------------

    def _open_source(
        self, ctx: AccessContext, run_id: UUID, citation_id: str, **audit: bool
    ) -> tuple[SourceRow, DocumentRow, VersionRow]:
        """The cited source, or ``RunNotFound``: owner only, published runs only, document
        not deleted, and ``resource.read`` re-evaluated now. Every attempt is audited."""

        from app.documents import access as doc_access  # noqa: PLC0415 - avoid cycle
        from app.documents import store as doc_store  # noqa: PLC0415

        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            run = store.load_run(conn, run_id, ctx.user_id)
            source = doc_store.load_source(conn, run_id, citation_id) if run else None
            allowed, reason = False, "not_found"
            doc = version = None
            if run is not None and run.status is RunStatus.PUBLISHED and source is not None:
                doc = doc_store.load_document(conn, source.document_id)
                version = doc_store.load_version(conn, source.document_id, source.version)
                if doc is None or doc.deleted_at is not None or version is None:
                    reason = "document_removed"
                else:
                    decision = doc_access.can_read(conn, ctx.user_id, source.document_id)
                    allowed, reason = decision.allowed, decision.reason.value
            record_audit_event(
                conn,
                request_id=ctx.request_id,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                event_type="document.citation",
                action="resource.read",
                resource_id=source.document_id if source and allowed else None,
                decision="allow" if allowed else "deny",
                reason=reason,
                details={
                    "run_id": str(run_id),
                    "citation_id": citation_id,
                    **{key: True for key, on in audit.items() if on},
                },
            )
        if not allowed or source is None or doc is None or version is None:
            raise RunNotFound
        return source, doc, version

    def cited_version(self, ctx: AccessContext, run_id: UUID, citation_id: str) -> VersionRow:
        """The exact document version a citation quotes, for reading its original file.
        The same checks and audit row as opening the passage."""

        return self._open_source(ctx, run_id, citation_id, original_file=True)[2]

    def citation(
        self, ctx: AccessContext, run_id: UUID, citation_id: str, *, whole: bool = False
    ) -> dict[str, Any]:
        """Open a cited passage in the exact document version the answer used
        (``_open_source`` checks access). The passage is sliced by code points on the
        server, so the browser never converts offsets (JavaScript strings index UTF-16
        units).

        ``whole`` returns the rest of that version's text around the passage instead of a
        short context. Permission is per document, so it is the same check.
        """

        source, doc, version = self._open_source(ctx, run_id, citation_id, whole_document=whole)
        context_chars = 240
        canonical = version.canonical_text or ""
        quote = canonical[source.char_start : source.char_end]
        located = source_location(version, canonical, source.char_start, source.char_end)
        integrity = (
            hashlib.sha256(canonical.encode()).hexdigest()
            == source.text_sha256
            == version.text_sha256
            and hashlib.sha256(quote.encode()).hexdigest() == source.quote_sha256
        )
        before_start = 0 if whole else max(0, source.char_start - context_chars)
        after_end = len(canonical) if whole else source.char_end + context_chars
        return {
            "run_id": str(run_id),
            "citation_id": citation_id,
            "document_id": str(source.document_id),
            "title": doc.title,
            "version": source.version,
            "current_version": doc.current_version,
            "is_current_version": source.version == doc.current_version,
            "filename": version.filename,
            "media_type": version.media_type,
            "byte_size": version.byte_size,
            "char_start": source.char_start,
            "char_end": source.char_end,
            "offset_unit": "unicode_code_point",
            "text_sha256": source.text_sha256,
            "before": canonical[before_start : source.char_start],
            "quote": quote,
            "after": canonical[source.char_end : after_end],
            "context_start": before_start,
            "integrity": "verified" if integrity else "mismatch",
            **located,
        }

    # -- evidence ------------------------------------------------------------------

    def evidence(self, ctx: AccessContext, evidence_id: UUID) -> dict[str, Any]:
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            found = store.load_evidence(conn, evidence_id, ctx.user_id)
        if found is not None:
            self.reverify_connectors(ctx, found.run_id)
        with tenant_transaction(self._engine, ctx.tenant_id, ctx.user_id) as conn:
            row = store.load_evidence(conn, evidence_id, ctx.user_id)
            run = store.load_run(conn, row.run_id, ctx.user_id) if row else None
            decision_reason = "not_found"
            allowed = False
            if row is not None and run is not None and run.status is RunStatus.PUBLISHED:
                # The run's whole content policy: the dataset and its source files.
                decision = content_decision(conn, ctx.user_id, run)
                allowed, decision_reason = decision.allowed, decision.reason.value
            elif row is not None:
                decision_reason = "run_not_published"
            record_audit_event(
                conn,
                request_id=ctx.request_id,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                event_type="report.evidence",
                action="evidence.read",
                resource_id=row.resource_id if row and allowed else None,
                decision="allow" if allowed else "deny",
                reason=decision_reason,
                details={"evidence_id": str(evidence_id)},
            )
        if not allowed or row is None:
            raise RunNotFound
        recomputed = row.recomputed_sha256()
        return {
            "evidence_id": str(row.id),
            "run_id": str(row.run_id),
            "report_key": row.report_key,
            "executed_sql": row.executed_sql,
            "parameters": row.parameters,
            "columns": row.columns,
            "rows": row.rows,
            "row_count": row.row_count,
            "semantics": row.semantics,
            "dataset_fingerprint": row.dataset_fingerprint,
            "policy_epoch": row.policy_epoch,
            "executed_at": store.evidence_time(row.executed_at),
            "result_sha256": row.result_sha256,
            "integrity": "verified" if recomputed == row.result_sha256 else "mismatch",
        }


def source_location(version: Any, canonical: str, start: int, end: int) -> dict[str, Any]:
    """Repository, path, commit and exact source lines of a cited span (M5). Lines are
    given only for verbatim (line-preserving) canonical texts."""

    from app.documents.canonical import line_range  # noqa: PLC0415 - avoid cycle

    out: dict[str, Any] = {}
    revision = version.source_revision or {}
    for key in ("repository", "path", "commit", "blob_sha"):
        if revision.get(key):
            out[key] = revision[key]
    notes = version.parse_notes or {}
    if notes.get("verbatim_lines"):
        first, last = line_range(canonical, int(notes.get("first_line") or 1), start, end)
        out["line_start"], out["line_end"] = first, last
        if revision.get("repository") and revision.get("commit") and revision.get("path"):
            from urllib.parse import quote  # noqa: PLC0415

            out["url"] = (
                f"https://github.com/{revision['repository']}/blob/{revision['commit']}/"
                f"{quote(revision['path'])}#L{first}-L{last}"
            )
    return out


def build_dispatcher(
    settings: Settings,
    runner: JobRunner | None,
    app_engine: Engine,
    task: str = "app.tasks.reports.run_report",
    mark: Callable[[Any, UUID], None] = store.mark_dispatched,
) -> Dispatcher | None:
    if settings.report_dispatch is ReportDispatch.INLINE:
        return InlineDispatcher(runner) if runner is not None else None
    # Imported lazily: the Celery app reads REDIS_URL at import time.
    from app.tasks.worker import celery_app  # noqa: PLC0415

    celery_app.conf.broker_url = settings.redis_url.get_secret_value()

    def send(name: str, args: list[str]) -> None:
        celery_app.send_task(name, args=args, queue=queue_for(name))

    return CeleryDispatcher(app_engine, send, task, mark)
