"""Wiring for run execution (reports and document answers) and document ingestion.

Used by the API (inline dispatch) and the Celery worker. The report runner no longer
requires ``REPORT_DATABASE_URL``: without it, report runs end with
``reports_unavailable`` while document answers still work.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import httpx
from sqlalchemy import Engine

from app.code.workflow import CodeAnswerWorkflow
from app.config import DocumentStoreKind, Settings
from app.connectors.drive import ConnectorConfig, DriveClientFactory, http_client_factory
from app.connectors.github import GitHubClientFactory, GitHubConnectorConfig
from app.connectors.github import http_client_factory as github_http_factory
from app.connectors.github_sync import GitHubSyncService
from app.connectors.router import ConnectorSyncRouter
from app.connectors.sync import DriveSyncService
from app.consultant.workflow import ConsultantWorkflow
from app.documents.answers import DocumentAnswerWorkflow
from app.documents.ingest import IngestionRunner, collection_name
from app.documents.qdrant import QdrantClient
from app.documents.storage import FileSystemStore, ObjectStore, S3Store
from app.general.workflow import GeneralAnswerWorkflow
from app.google.wiring import allowed_roots, build_google
from app.google.wiring import drive_clients as google_drive_clients
from app.integrations.service import IntegrationService
from app.legal.workflow import LegalAnswerWorkflow
from app.reporting.executor import ReportExecutor, create_report_engine
from app.reporting.model_client import ModelClient, build_model_client
from app.reporting.service import ReportRunner
from app.reporting.workflow import ReportWorkflow, WorkflowDeps


@dataclass
class Components:
    model: ModelClient
    objects: ObjectStore
    qdrant: QdrantClient
    runner: ReportRunner
    ingestion: IngestionRunner
    report_engine: Engine | None
    drive_sync: DriveSyncService | None = None
    github_sync: GitHubSyncService | None = None
    sync_router: ConnectorSyncRouter | None = None
    integrations: IntegrationService | None = None

    def close(self) -> None:
        self.qdrant.close()
        if self.report_engine is not None:
            self.report_engine.dispose()


def build_object_store(settings: Settings) -> ObjectStore:
    if settings.document_store is DocumentStoreKind.FILESYSTEM:
        return FileSystemStore(Path(settings.document_fs_root))
    return S3Store(
        settings.s3_endpoint_url,
        settings.s3_bucket,
        settings.s3_access_key.get_secret_value(),
        settings.s3_secret_key.get_secret_value(),
    )


def build_components(
    settings: Settings,
    app_engine: Engine,
    model: ModelClient | None = None,
    objects: ObjectStore | None = None,
    qdrant: QdrantClient | None = None,
    drive_clients: DriveClientFactory | None = None,
    ingest_dispatch: Callable[[UUID, UUID], None] | None = None,
    github_clients: GitHubClientFactory | None = None,
    google_transport: httpx.BaseTransport | None = None,
    integrations_transport: httpx.BaseTransport | None = None,
) -> Components:
    model = model or build_model_client(settings)
    objects = objects or build_object_store(settings)
    qdrant = qdrant or QdrantClient(settings.qdrant_url)
    report_engine = None
    executor = None
    if settings.report_database_url is not None:
        report_engine = create_report_engine(
            settings.report_database_url.get_secret_value(), pool_size=settings.report_pool_size
        )
        executor = ReportExecutor(
            app_engine,
            report_engine,
            statement_timeout_ms=settings.report_statement_timeout_ms,
            max_rows=settings.report_max_rows,
        )
    deps = WorkflowDeps(app_engine=app_engine, executor=executor, model=model, settings=settings)
    documents = DocumentAnswerWorkflow(
        # Used only to set a report's own figure beside the order register's (TRP-06), after
        # the permission on the dataset is decided for the employee.
        WorkflowDeps(app_engine=app_engine, executor=executor, model=model, settings=settings),
        qdrant,
        lambda: collection_name(settings, model),
    )
    # ADR 0604: OAuth demo sources read Drive through the tenant's Google connection.
    google = build_google(app_engine, settings, google_transport)
    # ADR 1001/1003: live business sources for the consultant (each read re-authorized).
    integrations = IntegrationService(app_engine, settings, integrations_transport, google=google)
    doc_deps = WorkflowDeps(app_engine=app_engine, executor=None, model=model, settings=settings)
    collection = lambda: collection_name(settings, model)  # noqa: E731
    extra = {
        "legal": LegalAnswerWorkflow(doc_deps, qdrant, collection),
        "code": CodeAnswerWorkflow(doc_deps, qdrant, collection),
        "general": GeneralAnswerWorkflow(doc_deps),
        # PR 1: reuses the document retrieval above and the sales analysis (``deps`` has
        # the report executor).
        "consultant": ConsultantWorkflow(deps, documents, integrations),
    }
    runner = ReportRunner(app_engine, ReportWorkflow(deps), settings, documents, extra)
    ingestion = IngestionRunner(app_engine, settings, objects, qdrant, model)
    connector_config = ConnectorConfig(settings.drive_connector_config)
    clients = drive_clients or http_client_factory(connector_config)
    drive_sync = DriveSyncService(
        app_engine,
        settings,
        objects,
        qdrant,
        model,
        clients,
        ingest_dispatch,
        lease_seconds=settings.drive_sync_lease_seconds,
        roots=connector_config.allowed_roots,
    )
    drive_sync.use_google(
        google_drive_clients(google, settings, google_transport), allowed_roots(settings)
    )
    github_config = GitHubConnectorConfig(settings.github_connector_config)
    github_sync = GitHubSyncService(
        app_engine,
        settings,
        objects,
        qdrant,
        model,
        github_clients or github_http_factory(github_config),
        ingest_dispatch,
        lease_seconds=settings.drive_sync_lease_seconds,
        roots=github_config.allowed_repositories,
    )
    router = ConnectorSyncRouter(app_engine, {"google_drive": drive_sync, "github": github_sync})
    return Components(
        model,
        objects,
        qdrant,
        runner,
        ingestion,
        report_engine,
        drive_sync,
        github_sync,
        router,
        integrations,
    )


def build_runner(
    settings: Settings, app_engine: Engine, model: ModelClient | None = None
) -> tuple[ReportRunner, Engine] | None:
    """Backward-compatible helper used by M2 code paths (report role required)."""

    if settings.report_database_url is None:
        return None
    components = build_components(settings, app_engine, model)
    assert components.report_engine is not None  # noqa: S101
    return components.runner, components.report_engine
