"""Executes validated report SQL through the separate read-only query role.

Per query:

1. Check out a query-role connection and read its backend PID.
2. In an *application-role* transaction bound to the trusted tenant and user, call
   ``report_context_open(pid, run, ttl)``. Only the application role can do this, and
   the function takes the tenant from the application transaction, never from SQL.
3. On the query connection: a READ ONLY transaction with local statement/lock/idle
   timeouts and ``search_path = reporting``; confirm ``report_context_tenant()``
   equals the expected tenant; run the deparsed validated statement under an outer
   ``LIMIT`` and fetch at most ``max_rows + 1`` rows; roll back.
4. Always close the context row, and return the connection to the pool, where it is
   rolled back and cleaned with ``DISCARD ALL``.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import psycopg
from sqlalchemy import Engine, text

from app.db.engine import create_app_engine, tenant_transaction

# PostgreSQL type OIDs accepted in report results, mapped to evidence types.
RESULT_TYPES = {
    20: "integer",  # int8
    23: "integer",  # int4
    21: "integer",  # int2
    1700: "decimal",  # numeric
    1082: "date",
    25: "text",
    1043: "text",
    16: "boolean",
    2950: "text",  # uuid, returned as its canonical string
}


class QueryError(Exception):
    """Typed execution failure. ``code`` is safe to log and to show the model."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class QueryResult:
    executed_sql: str
    parameters: dict[str, Any]
    columns: list[dict[str, str]]
    rows: list[list[Any]]  # JSON-safe typed cells: Decimal -> exact string
    executed_at: datetime

    def row_dicts(self) -> list[dict[str, Any]]:
        names = [c["name"] for c in self.columns]
        return [dict(zip(names, row, strict=True)) for row in self.rows]


@dataclass(frozen=True, slots=True)
class FixedQuery:
    """One SELECT written in this repository (never by a model or a client) with its values
    bound by the server. ``max_rows`` bounds the result, like the limit of ``execute``."""

    sql: str
    values: Mapping[str, Any]
    max_rows: int


Select = Callable[[FixedQuery], QueryResult]


def create_report_engine(url: str, pool_size: int = 2) -> Engine:
    return create_app_engine(url, pool_size=pool_size, application_name="eaios-report")


def _cell(value: Any) -> Any:
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise QueryError("non_finite_number")
        return format(value, "f")
    if isinstance(value, bool | int | str) or value is None:
        return value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise QueryError("unsupported_result_type", type(value).__name__)


def result_sha256(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


class ReportExecutor:
    def __init__(
        self,
        app_engine: Engine,
        report_engine: Engine,
        *,
        statement_timeout_ms: int = 5000,
        max_rows: int = 200,
        context_ttl_seconds: int = 30,
    ) -> None:
        self._app = app_engine
        self._report = report_engine
        self._timeout_ms = int(statement_timeout_ms)
        self._max_rows = int(max_rows)
        self._ttl = int(context_ttl_seconds)

    @contextmanager
    def _bound_connection(
        self, tenant_id: UUID, user_id: UUID, run_id: UUID
    ) -> Iterator[tuple[psycopg.Connection[Any], str]]:
        """Bind a query-role connection to the trusted tenant for one query.

        The connection reports its own session identity ``(pid, backend_start)``; the
        application role stores it with the SHA-256 of a fresh secret. The caller
        must set the secret with ``SET LOCAL eaios.report_ctx`` inside the query
        transaction; RLS matches all three (migration 0004).
        """

        conn = self._report.connect()
        pid: int | None = None
        try:
            raw = conn.connection.driver_connection
            if not isinstance(raw, psycopg.Connection):
                raise QueryError("unexpected_driver")
            raw.rollback()
            with raw.cursor() as cur:
                cur.execute(
                    "SELECT pg_backend_pid(), a.backend_start"
                    " FROM pg_stat_get_activity(pg_backend_pid()) a"
                )
                row = cur.fetchone()
                if row is None or row[1] is None:
                    raise QueryError("no_session_identity")
                pid, backend_start = int(row[0]), row[1]
            raw.rollback()
            secret = secrets.token_hex(32)
            with tenant_transaction(self._app, tenant_id, user_id) as app_conn:
                app_conn.execute(
                    text("SELECT report_context_open(:pid, :start, :digest, :run, :ttl)"),
                    {
                        "pid": pid,
                        "start": backend_start,
                        "digest": hashlib.sha256(secret.encode()).hexdigest(),
                        "run": str(run_id),
                        "ttl": self._ttl,
                    },
                )
            yield raw, secret
        finally:
            try:
                if pid is not None:
                    with tenant_transaction(self._app, tenant_id, user_id) as app_conn:
                        app_conn.execute(text("SELECT report_context_close(:pid)"), {"pid": pid})
            finally:
                conn.close()

    def execute(self, *, tenant_id: UUID, user_id: UUID, run_id: UUID, sql: str) -> QueryResult:
        """Run one validated, deparsed SELECT and return exact typed rows."""

        # ``sql`` is the deparsed tree that passed validate_sql(); a literal % is escaped
        # and only the limit is bound.
        query = FixedQuery(sql.replace("%", "%%"), {}, self._max_rows)
        with self._transaction(tenant_id, user_id, run_id) as select:
            result = select(query)
        return replace(result, executed_sql=sql)

    @contextmanager
    def snapshot(self, *, tenant_id: UUID, user_id: UUID) -> Iterator[Select]:
        """Run several fixed aggregates against one consistent snapshot of the data: a single
        REPEATABLE READ, READ ONLY transaction of the reporting role, with the same tenant
        binding, row-level security and timeouts as ``execute``. The tenant binding is checked
        again at the end: one that expired half way would have read as "no rows"."""

        with self._transaction(tenant_id, user_id, uuid4(), consistent=True) as select:
            yield select

    @contextmanager
    def _transaction(
        self, tenant_id: UUID, user_id: UUID, run_id: UUID, *, consistent: bool = False
    ) -> Iterator[Select]:
        with self._bound_connection(tenant_id, user_id, run_id) as (raw, secret):
            try:
                with raw.cursor() as cur:
                    # psycopg opens the transaction implicitly; these run first in it.
                    cur.execute("SET TRANSACTION READ ONLY")
                    if consistent:
                        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    cur.execute(f"SET LOCAL statement_timeout = {self._timeout_ms}")
                    cur.execute("SET LOCAL lock_timeout = 1000")
                    cur.execute("SET LOCAL idle_in_transaction_session_timeout = 15000")
                    cur.execute("SET LOCAL search_path = reporting")
                    cur.execute("SET LOCAL work_mem = '16MB'")
                    # Transaction-local: gone at rollback, never on another session.
                    cur.execute("SELECT set_config('eaios.report_ctx', %s, true)", (secret,))
                    self._check_bound(cur, tenant_id)
                    yield lambda query: self._select(cur, query)
                    if consistent:
                        self._check_bound(cur, tenant_id)
            except psycopg.errors.QueryCanceled as exc:
                raise QueryError("statement_timeout") from exc
            except psycopg.errors.InsufficientPrivilege as exc:
                raise QueryError("permission_denied") from exc
            except psycopg.errors.ReadOnlySqlTransaction as exc:
                raise QueryError("read_only_violation") from exc
            except psycopg.Error as exc:
                raise QueryError("database_error", exc.sqlstate or type(exc).__name__) from exc
            finally:
                raw.rollback()

    @staticmethod
    def _check_bound(cur: psycopg.Cursor[Any], tenant_id: UUID) -> None:
        cur.execute("SELECT reporting_ctx.report_context_tenant()")
        bound = cur.fetchone()
        if bound is None or bound[0] is None or UUID(str(bound[0])) != tenant_id:
            raise QueryError("context_mismatch")

    @staticmethod
    def _select(cur: psycopg.Cursor[Any], query: FixedQuery) -> QueryResult:
        limit = query.max_rows + 1
        # Server-side bound parameters; the SQL text itself is fixed or validated.
        wrapped = f"SELECT * FROM ({query.sql}) AS report_query LIMIT %(row_limit)s"  # noqa: S608
        parameters = {**query.values, "row_limit": limit}
        cur.execute(wrapped, parameters)
        if cur.description is None:
            raise QueryError("no_result_set")
        columns = []
        for column in cur.description:
            kind = RESULT_TYPES.get(column.type_code)
            if kind is None:
                raise QueryError("unsupported_result_type", str(column.type_code))
            columns.append({"name": column.name, "type": kind})
        fetched = cur.fetchmany(limit)
        executed_at = datetime.now(UTC)
        if len(fetched) > query.max_rows:
            raise QueryError("too_many_rows", f"limit {query.max_rows}")
        return QueryResult(
            executed_sql=query.sql,
            parameters=parameters,
            columns=columns,
            rows=[[_cell(value) for value in row] for row in fetched],
            executed_at=executed_at,
        )
