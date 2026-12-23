"""Application settings loaded from environment variables.

Secrets are ``SecretStr`` so they never appear in ``repr`` output or logs.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _local_host(host: str) -> bool:
    """Loopback or a private-network address (plain HTTP to the gateway is allowed there)."""

    if host == "localhost":
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private


_PLACEHOLDER_MARKERS = ("change-me", "changeme", "example")


class ModelMode(StrEnum):
    # Real inference through the external gateway (Colab GPU). Never on the laptop.
    GATEWAY = "gateway"
    # Explicit deterministic double for development and tests. Every run, event and
    # screen produced in this mode is labelled as fake inference.
    FAKE = "fake"


class ReportDispatch(StrEnum):
    CELERY = "celery"  # Compose: durable job row + Celery worker
    INLINE = "inline"  # tests and single-process development: API thread pool


class DocumentStoreKind(StrEnum):
    S3 = "s3"
    FILESYSTEM = "filesystem"


class RetrievalMode(StrEnum):
    DENSE = "dense"
    HYBRID = "hybrid"  # dense + sparse prefetches fused with RRF


class RelevanceFilter(StrEnum):
    """Which retrieved passages reach the answer model (ADR 0304, M3 relevance study)."""

    LEXICAL = "lexical"  # keep passages sharing a significant term with the question
    DENSE_SCORE = "dense_score"  # keep passages whose dense cosine >= RELEVANCE_MIN_SCORE
    NONE = "none"  # keep every authorized hit; the answer model and verifier decide


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", frozen=True)

    environment: Environment = Field(default=Environment.DEVELOPMENT, alias="EAIOS_ENV")

    # Application database role (non-owner, NOBYPASSRLS). Never the migration role.
    database_url: SecretStr = Field(alias="DATABASE_URL")
    database_pool_size: int = Field(default=5, alias="DATABASE_POOL_SIZE", ge=1, le=50)

    redis_url: SecretStr = Field(alias="REDIS_URL")
    qdrant_url: str = Field(alias="QDRANT_URL")
    s3_endpoint_url: str = Field(alias="S3_ENDPOINT_URL")

    # External model gateway (Colab). One root URL; routes are composed from the
    # explicit paths below (docs/contracts/model-gateway.md). The root must not end
    # in /v1: the chat and embedding paths already carry it.
    model_gateway_url: str | None = Field(default=None, alias="LLM_BASE_URL")
    model_mode: ModelMode = Field(default=ModelMode.GATEWAY, alias="MODEL_MODE")
    model_gateway_token: SecretStr | None = Field(default=None, alias="MODEL_GATEWAY_TOKEN")
    model_chat_path: str = Field(default="/v1/chat/completions", alias="MODEL_CHAT_PATH")
    model_embed_path: str = Field(default="/v1/embeddings", alias="MODEL_EMBED_PATH")
    model_check_path: str = Field(default="/check", alias="MODEL_CHECK_PATH")
    model_health_path: str = Field(default="/health", alias="MODEL_HEALTH_PATH")
    # M8: authenticated readiness of the actual chat server (vLLM) behind the gateway.
    model_ready_path: str = Field(default="/ready", alias="MODEL_READY_PATH")
    # M3: Docling (M1 parser choice for PDFs) runs behind the gateway.
    model_parse_path: str = Field(default="/parse", alias="MODEL_PARSE_PATH")
    # Voice questions: Whisper behind the gateway (English or Arabic speech to text).
    model_transcribe_path: str = Field(
        default="/v1/audio/transcriptions", alias="MODEL_TRANSCRIBE_PATH"
    )
    model_speech_name: str = Field(
        default="openai/whisper-large-v3-turbo", alias="MODEL_SPEECH_NAME"
    )
    model_speech_revision: str = Field(
        default="41f01f3fe87f28c78e2fbf8b568835947dd65ed9", alias="MODEL_SPEECH_REVISION"
    )
    docling_timeout_seconds: float = Field(
        default=600.0, alias="DOCLING_TIMEOUT_SECONDS", gt=0, le=1800
    )
    use_docling: bool = Field(default=True, alias="USE_DOCLING")
    # Measured M1 T4 configuration (ml/gpu-feasibility/reports/2026-11-20-target-t4.md).
    model_chat_name: str = Field(default="Qwen/Qwen3-8B-AWQ", alias="MODEL_CHAT_NAME")
    model_chat_revision: str = Field(
        default="4da05a8edb55c6046cce958586c33b61da07bb79", alias="MODEL_CHAT_REVISION"
    )
    model_embed_name: str = Field(default="BAAI/bge-m3", alias="MODEL_EMBED_NAME")
    model_embed_revision: str = Field(
        default="5617a9f61b028005a4858fdac845db406aefb181", alias="MODEL_EMBED_REVISION"
    )
    model_checker_name: str = Field(
        default="MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli", alias="MODEL_CHECKER_NAME"
    )
    model_checker_revision: str = Field(
        default="6f5cf0a2b59cabb106aca4c287eed12e357e90eb", alias="MODEL_CHECKER_REVISION"
    )
    model_expected_gpu_memory_utilization: float = Field(
        default=0.75, alias="MODEL_EXPECTED_GPU_MEMORY_UTILIZATION", gt=0, lt=1
    )
    model_expected_max_model_len: int = Field(
        default=4096, alias="MODEL_EXPECTED_MAX_MODEL_LEN", ge=512
    )
    model_connect_timeout_seconds: float = Field(
        default=5.0, alias="MODEL_CONNECT_TIMEOUT_SECONDS", gt=0, le=60
    )
    # Longest gap between streamed chunks before the call fails.
    model_read_timeout_seconds: float = Field(
        default=60.0, alias="MODEL_READ_TIMEOUT_SECONDS", gt=0, le=600
    )
    # Whole-call deadline (the measured 400-token report took 113.5 s at 0.75).
    model_call_deadline_seconds: float = Field(
        default=240.0, alias="MODEL_CALL_DEADLINE_SECONDS", gt=0, le=1800
    )
    # Development NLI baseline threshold: uncalibrated (M1 report); M7 calibrates.
    checker_entailment_threshold: float = Field(
        default=0.5, alias="CHECKER_ENTAILMENT_THRESHOLD", gt=0, lt=1
    )

    # Separate read-only report query role (M2). Unset: reports are unavailable.
    report_database_url: SecretStr | None = Field(default=None, alias="REPORT_DATABASE_URL")
    report_pool_size: int = Field(default=2, alias="REPORT_POOL_SIZE", ge=1, le=8)
    report_statement_timeout_ms: int = Field(
        default=5000, alias="REPORT_STATEMENT_TIMEOUT_MS", ge=100, le=30000
    )
    report_max_rows: int = Field(default=200, alias="REPORT_MAX_ROWS", ge=1, le=5000)
    report_max_repairs: int = Field(default=2, alias="REPORT_MAX_REPAIRS", ge=0, le=2)
    # Sales questions are planned by the model from building blocks (app.reporting.analysis);
    # off: only the fixed questions of app.reporting.asked are answered.
    report_planner: bool = Field(default=False, alias="REPORT_PLANNER")
    # PR 1 consultant: send the reply's JSON schema as the request's response_format
    # (constrained decoding). Off by default: on the served vLLM it made generation 4-7x
    # slower (measured 17 Dec 2026); every reply is validated strictly either way.
    consultant_constrained_decoding: bool = Field(
        default=False, alias="CONSULTANT_CONSTRAINED_DECODING"
    )
    report_dispatch: ReportDispatch = Field(default=ReportDispatch.CELERY, alias="REPORT_DISPATCH")
    report_job_lease_seconds: int = Field(
        default=900, alias="REPORT_JOB_LEASE_SECONDS", ge=30, le=3600
    )
    report_job_max_attempts: int = Field(default=3, alias="REPORT_JOB_MAX_ATTEMPTS", ge=1, le=10)
    # M3 documents: raw bytes in S3-compatible storage (SeaweedFS) or a local directory.
    document_store: DocumentStoreKind = Field(default=DocumentStoreKind.S3, alias="DOCUMENT_STORE")
    document_fs_root: str = Field(default="/app/var/documents", alias="DOCUMENT_FS_ROOT")
    s3_bucket: str = Field(default="eaios-raw", alias="S3_BUCKET")
    s3_access_key: SecretStr = Field(default=SecretStr("eaios-dev"), alias="S3_ACCESS_KEY")
    s3_secret_key: SecretStr = Field(default=SecretStr("eaios-dev-secret"), alias="S3_SECRET_KEY")
    qdrant_collection_prefix: str = Field(
        default="eaios_chunks", alias="QDRANT_COLLECTION_PREFIX", pattern=r"^[a-z][a-z0-9_]{0,40}$"
    )
    # Start dense (roadmap); switch to hybrid only after the recorded comparison.
    retrieval_mode: RetrievalMode = Field(default=RetrievalMode.DENSE, alias="RETRIEVAL_MODE")
    document_rerank: bool = Field(default=False, alias="DOCUMENT_RERANK")
    retrieval_top_k: int = Field(default=5, alias="RETRIEVAL_TOP_K", ge=1, le=10)
    retrieval_prefetch: int = Field(default=20, alias="RETRIEVAL_PREFETCH", ge=5, le=100)
    relevance_filter: RelevanceFilter = Field(
        default=RelevanceFilter.LEXICAL, alias="RELEVANCE_FILTER"
    )
    relevance_min_score: float = Field(default=0.0, alias="RELEVANCE_MIN_SCORE", ge=-1.0, le=1.0)
    # Plan PR 8. Both only read what is stored: off, nothing has to be indexed again.
    # Also search the passages for the question's own words, and the readable files before a
    # question goes to General.
    document_text_search: bool = Field(default=True, alias="DOCUMENT_TEXT_SEARCH")
    # Read table rows of stored files for lookups and totals.
    document_row_views: bool = Field(default=True, alias="DOCUMENT_ROW_VIEWS")
    # A passage in another language than the question shares no words with it; it is kept
    # when its search vector is at least this near. On the recorded BGE-M3 run (21 November
    # 2026) relevant passages in the other language scored 0.48 to 0.71 and unrelated ones
    # up to 0.41. Provisional: to be measured again with the live embedder.
    cross_language_min_score: float = Field(
        default=0.45, alias="CROSS_LANGUAGE_MIN_SCORE", ge=0.0, le=1.0
    )
    # A question without company words is looked up in the readable files when one of their
    # passages has most of its telling words and is at least this near. Above every unrelated
    # passage of the same recorded run; provisional in the same way.
    file_match_min_score: float = Field(default=0.5, alias="FILE_MATCH_MIN_SCORE", ge=0.0, le=1.0)
    ingestion_job_lease_seconds: int = Field(
        default=600, alias="INGESTION_JOB_LEASE_SECONDS", ge=30, le=3600
    )
    ingestion_job_max_attempts: int = Field(
        default=3, alias="INGESTION_JOB_MAX_ATTEMPTS", ge=1, le=10
    )

    # M4 Google Drive connector: operator-owned JSON binding each tenant slug to its
    # server-side credentials and allowed root folders (app/connectors/drive.py).
    drive_connector_config: str | None = Field(default=None, alias="DRIVE_CONNECTOR_CONFIG")
    drive_sync_lease_seconds: int = Field(
        default=900, alias="DRIVE_SYNC_LEASE_SECONDS", ge=60, le=7200
    )
    # M5 GitHub connector: operator-owned JSON binding each tenant slug to a server-side
    # read-only token and the repositories it may sync (app/connectors/github.py).
    github_connector_config: str | None = Field(default=None, alias="GITHUB_CONNECTOR_CONFIG")

    mail_message_id_domain: str = Field(
        default="eaios.local", alias="MAIL_MESSAGE_ID_DOMAIN", pattern=r"^[a-z0-9.-]{1,100}$"
    )
    action_approval_ttl_seconds: int = Field(
        default=900, alias="ACTION_APPROVAL_TTL_SECONDS", ge=30, le=86400
    )
    # A claimed send older than this is treated as a possible crash: it becomes
    # ``uncertain`` and requires review.
    email_dispatch_lease_seconds: int = Field(
        default=120, alias="EMAIL_DISPATCH_LEASE_SECONDS", ge=1, le=3600
    )
    email_max_attempts: int = Field(default=3, alias="EMAIL_MAX_ATTEMPTS", ge=1, le=10)

    # ADR 0604: one Google account per demo tenant (OAuth in the system browser). Every
    # value is optional: without the client file and key, Google stays unavailable and
    # the app (uploads, legacy Drive) works as before.
    google_signin_client_file: str | None = Field(default=None, alias="GOOGLE_SIGNIN_CLIENT_FILE")
    google_oauth_client_file: str | None = Field(default=None, alias="GOOGLE_OAUTH_CLIENT_FILE")
    google_token_key_file: str | None = Field(default=None, alias="GOOGLE_TOKEN_KEY_FILE")
    google_redirect_uri: str = Field(
        default="http://localhost:8000/connectors/google/callback", alias="GOOGLE_REDIRECT_URI"
    )
    google_demo_account: str | None = Field(default=None, alias="GOOGLE_DEMO_ACCOUNT")
    google_sheet_ids: str = Field(default="", alias="GOOGLE_SHEET_IDS")
    google_demo_tenant: str | None = Field(default=None, alias="GOOGLE_DEMO_TENANT")
    google_drive_replace_root: str = Field(default="", alias="GOOGLE_DRIVE_REPLACE_ROOT")
    google_drive_allowed_root: str | None = Field(
        default=None, alias="GOOGLE_DRIVE_ALLOWED_ROOT", pattern=r"^[A-Za-z0-9_-]{5,200}$"
    )
    # The department the connected folder's PDFs belong to (their Drive sharing still
    # decides who reads each one).
    google_drive_department: str = Field(
        default="finance", alias="GOOGLE_DRIVE_DEPARTMENT", pattern=r"^[a-z][a-z0-9_-]{0,62}$"
    )
    gmail_demo_recipients: Annotated[tuple[str, ...], NoDecode] = Field(
        default=(), alias="GMAIL_DEMO_RECIPIENTS"
    )
    gmail_live_send_enabled: bool = Field(default=False, alias="GMAIL_LIVE_SEND_ENABLED")
    google_http_timeout_seconds: float = Field(
        default=15.0, alias="GOOGLE_HTTP_TIMEOUT_SECONDS", gt=0, le=60
    )
    # Development and tests only: send every Google call to a local fake Google
    # (python -m app.google.fake). Refused in production; the status says "Fake Google".
    google_fake_base_url: str | None = Field(default=None, alias="GOOGLE_FAKE_BASE_URL")
    # The fake's address as the browser reaches it (consent page), if it differs.
    google_fake_auth_base_url: str | None = Field(default=None, alias="GOOGLE_FAKE_AUTH_BASE_URL")

    # Consultant integrations (ADR 1001). Every provider is also switched per tenant in
    # tenant_settings (default off); these only say where the server finds each one.
    # Development and tests only: answer every provider call from the offline fakes in
    # app.integrations.fakes. Refused in production; every status says "Fake".
    integrations_fake: bool = Field(default=False, alias="INTEGRATIONS_FAKE")
    # 32 random bytes (base64) sealing provider OAuth tokens. Separate from Google's key.
    integration_token_key_file: str | None = Field(default=None, alias="INTEGRATION_TOKEN_KEY_FILE")
    integration_request_timeout_seconds: float = Field(
        default=10.0, alias="INTEGRATION_REQUEST_TIMEOUT_SECONDS", gt=0, le=30
    )
    integration_budget_seconds: float = Field(
        default=45.0, alias="INTEGRATION_BUDGET_SECONDS", gt=0, le=120
    )
    integration_max_pages: int = Field(default=3, alias="INTEGRATION_MAX_PAGES", ge=1, le=10)
    integration_max_response_bytes: int = Field(
        default=2_000_000, alias="INTEGRATION_MAX_RESPONSE_BYTES", ge=10_000, le=20_000_000
    )
    # Odoo: the origin is operator configuration only (never a request value).
    odoo_base_url: str | None = Field(default=None, alias="ODOO_BASE_URL")
    odoo_database: str | None = Field(default=None, alias="ODOO_DATABASE")
    odoo_company_id: int | None = Field(default=None, alias="ODOO_COMPANY_ID", ge=1)
    odoo_api_key_file: str | None = Field(default=None, alias="ODOO_API_KEY_FILE")
    # Jira Cloud OAuth 2.0 (3LO): a JSON file {"client_id": ..., "client_secret": ...}.
    jira_client_file: str | None = Field(default=None, alias="JIRA_CLIENT_FILE")
    jira_redirect_uri: str = Field(
        default="http://localhost:8000/connectors/jira/callback", alias="JIRA_REDIRECT_URI"
    )
    # Slack: one internal workspace per deployment, a bot token in a mounted file.
    slack_bot_token_file: str | None = Field(default=None, alias="SLACK_BOT_TOKEN_FILE")
    slack_workspace_id: str | None = Field(default=None, alias="SLACK_WORKSPACE_ID")
    # Public web search (Tavily, consultant PR 6): key file, tenant budget, per-user limit.
    # The key is sent only to https://api.tavily.com.
    web_search_api_key_file: str | None = Field(default=None, alias="WEB_SEARCH_API_KEY_FILE")
    web_search_daily_tenant_budget: int = Field(
        default=10, alias="WEB_SEARCH_DAILY_TENANT_BUDGET", ge=0, le=1000
    )
    web_search_hourly_user_limit: int = Field(
        default=3, alias="WEB_SEARCH_HOURLY_USER_LIMIT", ge=0, le=100
    )

    @field_validator(
        "odoo_base_url",
        "odoo_database",
        "odoo_api_key_file",
        "jira_client_file",
        "slack_bot_token_file",
        "slack_workspace_id",
        "web_search_api_key_file",
        "integration_token_key_file",
        "odoo_company_id",
        mode="before",
    )
    @classmethod
    def _optional_integration_value(cls, value: object) -> object:
        # Compose passes unset optional values as empty strings.
        return None if value == "" else value

    @field_validator("web_search_api_key_file")
    @classmethod
    def _web_search_key_is_tavily(cls, value: str | None) -> str | None:
        # The web search adapter is Tavily. A key file named for another provider (the
        # retired Brave adapter, or any other service) is refused, so no other provider's
        # key is ever sent to Tavily and the Tavily key is never sent anywhere else.
        name = Path(value).name.lower() if value else ""
        if value and any(other in name for other in ("brave", "slack", "odoo", "jira", "google")):
            raise ValueError(
                "WEB_SEARCH_API_KEY_FILE must hold the Tavily key (e.g. tavily.key), not "
                "another provider's key"
            )
        return value

    @field_validator("odoo_base_url")
    @classmethod
    def _odoo_origin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise ValueError("ODOO_BASE_URL must be an origin such as https://odoo.example.com")
        if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username:
            raise ValueError("ODOO_BASE_URL must be an origin only (no path, query or user)")
        if parts.scheme == "http" and not _local_host(parts.hostname):
            raise ValueError("ODOO_BASE_URL must use HTTPS outside a local network")
        return f"{parts.scheme}://{parts.netloc}"

    @field_validator("google_drive_allowed_root", mode="before")
    @classmethod
    def _optional_drive_root(cls, value: object) -> object:
        # Compose passes the unset optional folder as an empty string.
        return None if value == "" else value

    @field_validator("gmail_demo_recipients", mode="before")
    @classmethod
    def _recipient_list(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(a.strip().lower() for a in value.split(",") if a.strip())
        return value

    sse_poll_interval_seconds: float = Field(
        default=0.5, alias="SSE_POLL_INTERVAL_SECONDS", gt=0, le=5
    )
    sse_heartbeat_seconds: float = Field(default=15.0, alias="SSE_HEARTBEAT_SECONDS", gt=0, le=60)
    sse_max_stream_seconds: float = Field(
        default=1200.0, alias="SSE_MAX_STREAM_SECONDS", gt=0, le=7200
    )

    jwt_secret: SecretStr = Field(alias="JWT_SECRET")
    jwt_issuer: str = Field(default="eaios-api", alias="JWT_ISSUER")
    jwt_audience: str = Field(default="eaios-web", alias="JWT_AUDIENCE")
    access_token_ttl_seconds: int = Field(
        default=900, alias="ACCESS_TOKEN_TTL_SECONDS", ge=60, le=3600
    )
    # An open app renews its session; this long after the password, it must be given again.
    session_max_seconds: int = Field(default=43200, alias="SESSION_MAX_SECONDS", ge=3600, le=86400)

    cors_allowed_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"],
        alias="CORS_ALLOWED_ORIGINS",
    )

    login_max_failures_per_identity: int = Field(
        default=5, alias="LOGIN_MAX_FAILURES_PER_IDENTITY", ge=1
    )
    login_max_failures_per_client: int = Field(
        default=20, alias="LOGIN_MAX_FAILURES_PER_CLIENT", ge=1
    )
    login_failure_window_seconds: int = Field(
        default=900, alias="LOGIN_FAILURE_WINDOW_SECONDS", ge=1
    )
    # Argon2id verification costs ~64 MiB each. Measured in the 384 MiB API
    # container: ~68 MiB baseline + 64 MiB per concurrent verification, so 2
    # slots peak near 196 MiB. Applies per API process (uvicorn runs one).
    password_verify_concurrency: int = Field(
        default=2, alias="PASSWORD_VERIFY_CONCURRENCY", ge=1, le=16
    )
    password_verify_queue_timeout_seconds: float = Field(
        default=5.0, alias="PASSWORD_VERIFY_QUEUE_TIMEOUT_SECONDS", gt=0, le=30
    )
    rate_limit_key_prefix: str = Field(default="eaios:ratelimit", alias="RATE_LIMIT_KEY_PREFIX")

    # The whole GET /ready answer, all components together (app/services/health.py). Also
    # the socket timeout of the API's Redis client and of its Celery publishes.
    readiness_timeout_seconds: float = Field(
        default=2.0, alias="READINESS_TIMEOUT_SECONDS", gt=0, le=10
    )

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("cors_allowed_origins")
    @classmethod
    def _no_wildcard(cls, value: list[str]) -> list[str]:
        if any(origin == "*" for origin in value):
            raise ValueError("CORS origins must be listed explicitly; '*' is not allowed")
        return value

    @field_validator("jwt_secret")
    @classmethod
    def _secret_length(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode()) < 32:
            raise ValueError("JWT_SECRET must be at least 32 bytes")
        return value

    @field_validator("model_gateway_url")
    @classmethod
    def _gateway_root(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        root = value.strip().rstrip("/")
        if not root.startswith(("http://", "https://")):
            raise ValueError("LLM_BASE_URL must be an http(s) gateway root")
        parts = urlsplit(root)
        if parts.username or parts.password or parts.query or parts.fragment or not parts.hostname:
            raise ValueError("LLM_BASE_URL must be a plain gateway root (no credentials or query)")
        if parts.scheme == "http" and not _local_host(parts.hostname):
            # The bearer token travels with every request: only loopback or a private
            # network may use plain HTTP (Colab loopback runs, a local container bridge).
            raise ValueError(
                "LLM_BASE_URL must use https for a gateway outside this machine or network"
            )
        if root.endswith("/v1"):
            raise ValueError(
                "LLM_BASE_URL is the gateway root; remove the trailing /v1 "
                "(MODEL_CHAT_PATH already starts with /v1)"
            )
        return root

    @field_validator(
        "model_chat_path",
        "model_embed_path",
        "model_check_path",
        "model_health_path",
        "model_ready_path",
        "model_parse_path",
        "model_transcribe_path",
    )
    @classmethod
    def _path(cls, value: str) -> str:
        if not value.startswith("/") or "://" in value or ".." in value:
            raise ValueError("model gateway paths must be absolute paths such as /check")
        return value

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if (
            self.relevance_filter is RelevanceFilter.DENSE_SCORE
            and self.retrieval_mode is not RetrievalMode.DENSE
        ):
            # RRF fusion scores are ranks, not cosine similarities.
            raise ValueError("RELEVANCE_FILTER=dense_score requires RETRIEVAL_MODE=dense")
        if self.environment is Environment.PRODUCTION:
            secret = self.jwt_secret.get_secret_value().lower()
            if any(marker in secret for marker in _PLACEHOLDER_MARKERS):
                raise ValueError("JWT_SECRET looks like a placeholder; refusing production start")
            if self.model_mode is ModelMode.FAKE:
                raise ValueError("MODEL_MODE=fake is development/test only")
            if self.google_fake_base_url:
                raise ValueError("GOOGLE_FAKE_BASE_URL is development/test only")
            if self.integrations_fake:
                raise ValueError("INTEGRATIONS_FAKE is development/test only")
            if self.odoo_base_url and not self.odoo_base_url.startswith("https://"):
                raise ValueError("ODOO_BASE_URL must use HTTPS in production")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # values come from the environment
