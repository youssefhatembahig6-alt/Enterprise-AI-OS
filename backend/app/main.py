"""FastAPI application factory."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from redis import Redis

from app.actions.briefings import ActionWorker, BriefingRunner
from app.actions.delivery import EmailDelivery
from app.actions.service import ActionService
from app.actions.store import mark_outbox_dispatched
from app.admin.service import AdminService
from app.api import (
    actions,
    admin,
    auth,
    conversations,
    dashboard,
    documents,
    health,
    local_folders,
    reports,
    signin,
)
from app.api import google as google_api
from app.api import integrations as integrations_api
from app.api import model as model_api
from app.api import voice as voice_api
from app.api.errors import install_error_handlers
from app.chat.history import ChatHistory
from app.chat.pending import PendingRequests
from app.config import Environment, Settings, get_settings
from app.connectors.dispatch import ManualSyncDispatcher
from app.connectors.drive import ConnectorConfig, DriveClientFactory, http_client_factory
from app.connectors.github import GitHubClientFactory, GitHubConnectorConfig
from app.connectors.github import http_client_factory as github_http_factory
from app.connectors.github_sync import GitHubSyncService
from app.connectors.local_folder import LocalFolderService
from app.connectors.router import ConnectorSyncRouter
from app.connectors.sync import DriveSyncService, SyncOutcome
from app.db.engine import GoogleScope, create_app_engine
from app.documents import store as doc_store
from app.documents.file_probe import FileProbe
from app.documents.ingest import DocumentService
from app.documents.qdrant import QdrantClient
from app.google.wiring import allowed_roots, build_google, gmail_delivery
from app.google.wiring import drive_clients as drive_clients_for_google
from app.integrations.service import IntegrationService
from app.logging_setup import configure_logging, request_id_var
from app.reporting.dashboard import SalesDashboardService
from app.reporting.executor import ReportExecutor, create_report_engine
from app.reporting.factory import build_components, build_object_store
from app.reporting.model_client import ModelClient, build_model_client
from app.reporting.service import InlineDispatcher, ReportService, build_dispatcher
from app.security.passwords import PasswordVerifier
from app.security.ratelimit import LoginRateLimiter
from app.services.health import ReadinessChecker
from app.services.identity import IdentityService
from app.tasks.queues import queue_for


def create_app(  # noqa: PLR0915
    settings: Settings | None = None,
    model: ModelClient | None = None,
    drive_clients: DriveClientFactory | None = None,
    github_clients: GitHubClientFactory | None = None,
    google_transport: httpx.BaseTransport | None = None,
    integrations_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    """Build the API. ``model``, ``drive_clients`` and ``github_clients`` override the
    model client and the Google Drive / GitHub client factories (tests inject doubles).
    ``google_transport`` sends every Google call (OAuth, Drive, Gmail) to a test double
    (ADR 0604). ``integrations_transport`` does the same for the consultant integrations
    (ADR 1001); with ``INTEGRATIONS_FAKE`` and no transport the offline fakes answer."""

    settings = settings or get_settings()
    configure_logging()

    engine = create_app_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.database_pool_size,
        google_scope=GoogleScope.from_settings(settings),
    )
    redis = Redis.from_url(
        settings.redis_url.get_secret_value(),
        socket_timeout=settings.readiness_timeout_seconds,
        socket_connect_timeout=settings.readiness_timeout_seconds,
    )

    # Runs (reports and document answers) and ingestion. With inline dispatch the API
    # executes jobs on its own thread pools; with Celery the worker does and the API
    # only writes job rows and publishes messages.
    model_client = model or build_model_client(settings)
    objects = build_object_store(settings)
    qdrant = QdrantClient(settings.qdrant_url)
    components = None
    if settings.report_dispatch.value == "inline":
        components = build_components(
            settings,
            engine,
            model_client,
            objects,
            qdrant,
            github_clients=github_clients,
            google_transport=google_transport,
            integrations_transport=integrations_transport,
        )
    runner = components.runner if components else None
    dispatcher = build_dispatcher(settings, runner, engine)
    ingest_dispatcher = build_dispatcher(
        settings,
        components.ingestion if components else None,
        engine,
        task="app.tasks.documents.ingest_document",
        mark=doc_store.mark_job_dispatched,
    )

    # The dashboard reads fixed aggregates in the request, also when the worker runs reports,
    # so the API holds its own small pool of the restricted reporting role.
    dashboard_engine = (
        create_report_engine(
            settings.report_database_url.get_secret_value(), settings.report_pool_size
        )
        if settings.report_database_url is not None
        else None
    )
    dashboard_service = SalesDashboardService(
        engine,
        ReportExecutor(
            engine, dashboard_engine, statement_timeout_ms=settings.report_statement_timeout_ms
        )
        if dashboard_engine is not None
        else None,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        readiness.close()  # before the engine and Redis client its probes use
        for pool in (dispatcher, ingest_dispatcher, email_dispatcher):
            if isinstance(pool, InlineDispatcher):
                pool.shutdown()
        delivery.close()
        if components is not None:
            components.close()
        else:
            qdrant.close()
        if dashboard_engine is not None:
            dashboard_engine.dispose()
        engine.dispose()
        redis.close()  # type: ignore[no-untyped-call]

    app = FastAPI(
        title="Enterprise AI OS API",
        version="0.6.0-m6",
        description=(
            "Identity, tenant isolation and health (M0); verified SQL reports (M2) and "
            "authorized document answers with exact citations (M3), streamed over "
            "Server-Sent Events; Google Drive sync, scoped administration and tenant "
            "configuration (M4); legal clause/expiry answers, GitHub repositories with "
            "code citations and desktop local folders (M5); human-approved email drafts from "
            "verified reports delivered through a durable outbox via Gmail, and "
            "review-only scheduled briefings (M6); a General chat mode answered by the model "
            "alone and a model status check (M8)."
        ),
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.model = model_client  # M8: /api/v1/model/status
    app.state.pending_chats = PendingRequests()
    app.state.model_status_cache = model_api.new_cache()
    limiter = LoginRateLimiter(
        redis,
        prefix=settings.rate_limit_key_prefix,
        max_per_identity=settings.login_max_failures_per_identity,
        max_per_client=settings.login_max_failures_per_client,
        window_seconds=settings.login_failure_window_seconds,
    )
    verifier = PasswordVerifier(
        concurrency=settings.password_verify_concurrency,
        queue_timeout_seconds=settings.password_verify_queue_timeout_seconds,
    )
    identity = IdentityService(engine, settings, limiter, verifier)
    app.state.identity = identity
    app.state.reports = ReportService(
        engine,
        settings,
        dispatcher,
        reauthenticate=lambda token: identity.authenticate(token, request_id_var.get()),
        connector_verifier=lambda ctx, ids: app.state.integrations.reverify(ctx, ids),
        files=FileProbe(engine, settings, model_client, qdrant),
    )
    app.state.report_runner = runner
    app.state.dashboard = dashboard_service
    app.state.chat_history = ChatHistory(engine)  # M8: private chat history
    # M6: email actions. With inline dispatch the API delivers on its own thread pool;
    # with Celery the worker does and beat runs recovery, reconciliation and briefings.
    # ADR 0604: the tenant's Google connection (OAuth, OAuth-backed Drive, Gmail).
    google = build_google(engine, settings, google_transport)
    app.state.google = google
    # The inline runner's consultant and the API share one service (one clock and fake).
    app.state.integrations = (
        components.integrations
        if components is not None and components.integrations is not None
        else IntegrationService(engine, settings, integrations_transport, google=google)
    )
    delivery = EmailDelivery(
        engine,
        settings,
        **gmail_delivery(google, settings, google_transport),
    )
    email_dispatcher = build_dispatcher(
        settings,
        delivery,
        engine,
        task="app.tasks.actions.deliver_email",
        mark=mark_outbox_dispatched,
    )
    app.state.email_delivery = delivery
    app.state.actions = ActionService(
        engine, settings, email_dispatcher.dispatch if email_dispatcher else None
    )
    app.state.action_worker = ActionWorker(
        engine,
        settings,
        delivery,
        BriefingRunner(engine, app.state.reports.create_run_for, settings),
        None,
    )
    app.state.ingestion_runner = components.ingestion if components else None
    app.state.documents = DocumentService(
        engine,
        settings,
        objects,
        qdrant,
        model_client,
        ingest_dispatcher.dispatch if ingest_dispatcher else None,
    )
    # M4: Drive sync. Inline dispatch runs a manual sync in the request (tests and
    # single-process development); Celery queues it for the worker.
    drive_config = ConnectorConfig(settings.drive_connector_config)
    drive_sync = DriveSyncService(
        engine,
        settings,
        objects,
        qdrant,
        model_client,
        drive_clients or http_client_factory(drive_config),
        ingest_dispatcher.dispatch if ingest_dispatcher else None,
        lease_seconds=settings.drive_sync_lease_seconds,
        roots=drive_config.allowed_roots,
    )
    drive_sync.use_google(
        drive_clients_for_google(google, settings, google_transport), allowed_roots(settings)
    )
    app.state.drive_sync = drive_sync
    # M5: GitHub repositories (same fenced runs) and desktop local folders (push).
    github_config = GitHubConnectorConfig(settings.github_connector_config)
    github_sync = GitHubSyncService(
        engine,
        settings,
        objects,
        qdrant,
        model_client,
        github_clients or github_http_factory(github_config),
        ingest_dispatcher.dispatch if ingest_dispatcher else None,
        lease_seconds=settings.drive_sync_lease_seconds,
        roots=github_config.allowed_repositories,
    )
    app.state.github_sync = github_sync
    sync_router = ConnectorSyncRouter(engine, {"google_drive": drive_sync, "github": github_sync})
    app.state.sync_router = sync_router
    local = LocalFolderService(
        engine,
        settings,
        objects,
        qdrant,
        model_client,
        ingest_dispatcher.dispatch if ingest_dispatcher else None,
    )
    app.state.local_folders = local

    def send_sync(name: str, args: list[str | None]) -> None:
        from app.tasks.worker import celery_app  # noqa: PLC0415

        celery_app.send_task(name, args=args, queue=queue_for(name))

    if settings.report_dispatch.value != "inline":
        from app.tasks.worker import celery_app  # noqa: PLC0415

        celery_app.conf.broker_url = settings.redis_url.get_secret_value()
        # The API only publishes. An unresponsive broker must not hold a request open:
        # the row is committed, so the publish fails and the worker scan recovers it.
        # Set before the first publish; the producer pool keeps the options it starts with.
        celery_app.conf.broker_transport_options = {
            "socket_connect_timeout": settings.readiness_timeout_seconds,
            "socket_timeout": settings.readiness_timeout_seconds,
        }
    manual_syncs = ManualSyncDispatcher(engine, send_sync)

    def run_sync(
        tenant_id: uuid.UUID, source_id: uuid.UUID, user_id: uuid.UUID, run_id: uuid.UUID
    ) -> SyncOutcome | None:
        if settings.report_dispatch.value == "inline":
            return sync_router.sync(
                tenant_id, source_id, trigger="manual", requested_by=user_id, run_id=run_id
            )
        # On failure the run stays queued and beat publishes it (recover_manual_syncs).
        manual_syncs.dispatch(run_id, tenant_id, source_id, user_id)
        return None

    app.state.admin = AdminService(
        engine,
        drive_config,
        run_sync,
        github_config,
        local.drop_points,
        allowed_roots(settings),
    )
    readiness = ReadinessChecker(
        engine=engine,
        redis=redis,
        qdrant_url=settings.qdrant_url,
        s3_endpoint_url=settings.s3_endpoint_url,
        timeout=settings.readiness_timeout_seconds,
    )
    app.state.readiness = readiness

    @app.middleware("http")
    async def request_id_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Always server-generated; an inbound X-Request-ID is not trusted.
        request_id = str(uuid.uuid4())
        token = request_id_var.set(request_id)
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        response.headers["X-Request-ID"] = request_id
        response.headers["Cache-Control"] = "no-store"
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=[
            "X-Request-ID",
            "Retry-After",
            "X-Run-ID",
            "X-Conversation-ID",
            "X-Handler",
            "X-Next-Questions",
            "X-Content-SHA256",
            # The PDF file name for downloads from the chat (the web app runs on another origin).
            "Content-Disposition",
        ],
        max_age=600,
    )
    install_error_handlers(app)
    app.include_router(health.router)
    app.include_router(auth.router)
    if settings.environment == Environment.TEST:
        app.include_router(auth.test_router)
    app.state.signin_redis = redis
    app.include_router(signin.router)
    app.include_router(reports.router)
    app.include_router(dashboard.router)
    app.include_router(conversations.router)
    app.include_router(model_api.router)
    app.include_router(voice_api.router)
    app.include_router(documents.router)
    app.include_router(admin.router)
    app.include_router(local_folders.router)
    app.include_router(actions.router)
    app.include_router(google_api.router)
    app.include_router(google_api.callback_router)
    app.include_router(integrations_api.callback_router)
    # After the Google routes: /connectors/google/* is matched there first.
    app.include_router(integrations_api.router)
    return app
