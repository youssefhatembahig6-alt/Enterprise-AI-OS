"""Database engines and transaction-scoped tenant context.

The application role is subject to Row-Level Security. Every tenant-scoped
transaction starts by setting ``app.tenant_id`` / ``app.user_id`` with
``set_config(..., is_local => true)`` so the values disappear at COMMIT or
ROLLBACK. When a pooled connection is returned it is additionally rolled back
and cleaned with ``DISCARD ALL`` so nothing session-level can leak to the next
borrower. A transaction that never sets the context sees no tenant rows.

``deadline_connection`` borrows a pooled connection for a limited time (``/ready``).
Other users of the engine keep the pool's normal limits.
"""

from __future__ import annotations

import logging
import math
import os
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, create_engine, event, text
from sqlalchemy.pool import ConnectionPoolEntry, QueuePool

logger = logging.getLogger("eaios.db")

# How long after its deadline a connection may still be used, so that a server that is
# alive can report the statement timeout and the connection can go back to the pool.
DEADLINE_GRACE_SECONDS = 0.5


def _discard_on_checkin(dbapi_connection: Any, record: ConnectionPoolEntry) -> None:
    if dbapi_connection is None:
        return
    try:
        dbapi_connection.rollback()
        previous = dbapi_connection.autocommit
        dbapi_connection.autocommit = True
        try:
            with dbapi_connection.cursor() as cursor:
                cursor.execute("DISCARD ALL")
        finally:
            dbapi_connection.autocommit = previous
    except Exception as exc:
        # An exception raised here would skip the pool's bookkeeping and lose the slot
        # for good. Close the connection instead: the slot reconnects on its next use,
        # and a connection that could not be cleaned is never handed out.
        logger.warning("connection_discard_failed", extra={"error_type": type(exc).__name__})
        record.invalidate(e=exc)


@dataclass(frozen=True)
class GoogleScope:
    """ADR 0604: the Drive folder this process may serve, and the one tenant it serves it for.

    Every pooled connection carries both as session settings (``eaios.google_drive_root``,
    ``eaios.google_tenant``), set at each checkout and cleared by ``DISCARD ALL`` at checkin.
    The shared authorization SQL (``app.repositories.resources``) serves a Google Drive
    source's content only while its root equals the setting, so changing or clearing
    ``GOOGLE_DRIVE_ALLOWED_ROOT`` denies already indexed documents at the next
    authorization point (search, reopening, approval, delivery), before any new sync.
    Both empty, or either one missing, means no Google Drive content at all."""

    tenant: str = ""
    root: str = ""

    @classmethod
    def of(cls, tenant: str | None, root: str | None) -> GoogleScope:
        if not tenant or not root:
            return cls()
        return cls(tenant, root)

    @classmethod
    def from_env(cls) -> GoogleScope:
        env = os.environ
        return cls.of(env.get("GOOGLE_DEMO_TENANT"), env.get("GOOGLE_DRIVE_ALLOWED_ROOT"))

    @classmethod
    def from_settings(cls, settings: Any) -> GoogleScope:
        return cls.of(settings.google_demo_tenant, settings.google_drive_allowed_root)


def _google_scope_on_checkout(scope: GoogleScope) -> Any:
    def apply(dbapi_connection: Any, _record: Any, _proxy: Any) -> None:
        with dbapi_connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('eaios.google_tenant', %s, false),"
                " set_config('eaios.google_drive_root', %s, false)",
                (scope.tenant, scope.root),
            )
        # Committed, so a transaction that must start with SET TRANSACTION still can.
        dbapi_connection.commit()

    return apply


class _Deadline:
    """The time limit of one ``deadline_connection`` and the socket it may cut.

    libpq has no client-side read timeout, so a server that stops answering would block
    the caller until TCP gives up. ``cut`` shuts the socket down from another thread,
    which makes the blocked call fail at once. It works on a duplicate descriptor, so it
    can never hit an unrelated socket that reused the number.
    """

    def __init__(self, seconds: float) -> None:
        self._at = time.monotonic() + seconds
        self._lock = threading.Lock()
        self._socket: socket.socket | None = None
        self._cut = False

    def remaining(self) -> float:
        return max(0.0, self._at - time.monotonic())

    def attach(self, dbapi_connection: Any) -> None:
        with self._lock:
            self._release()
            try:
                self._socket = socket.fromfd(
                    dbapi_connection.fileno(), socket.AF_INET, socket.SOCK_STREAM
                )
            except Exception:
                return  # already closed: its next use fails without blocking
            if self._cut:
                self._shutdown()

    def detach(self) -> None:
        """Called before the connection becomes available to another borrower."""

        with self._lock:
            self._release()

    def cut(self) -> None:
        with self._lock:
            self._cut = True
            self._shutdown()

    def _shutdown(self) -> None:
        if self._socket is not None:
            with suppress(OSError):  # the peer already closed it
                self._socket.shutdown(socket.SHUT_RDWR)

    def _release(self) -> None:
        if self._socket is not None:
            self._socket.close()
            self._socket = None


class _Active(threading.local):
    deadline: _Deadline | None = None


_active = _Active()


class _DeadlinePool(QueuePool):
    """A QueuePool whose checkout also obeys the calling thread's ``_Deadline``, if any."""

    @property
    def _timeout(self) -> float:
        deadline = _active.deadline
        return self._default_timeout if deadline is None else deadline.remaining()

    @_timeout.setter
    def _timeout(self, value: float) -> None:
        self._default_timeout = value

    def _do_get(self) -> ConnectionPoolEntry:
        record = super()._do_get()
        # Before the pre-ping, which already talks to the server.
        if _active.deadline is not None and record.dbapi_connection is not None:
            _active.deadline.attach(record.dbapi_connection)
        return record


def _limit_connect(dialect: Any, _record: Any, cargs: Any, cparams: dict[str, Any]) -> Any:
    """Open a deadline's connection with its own timeout. None means the normal connect.

    ``cparams`` is one dict shared by every connect of the engine, so it is never changed.
    """

    deadline = _active.deadline
    if deadline is None:
        return None
    remaining = deadline.remaining()
    if remaining <= 0:  # for example the reconnect after a failed pre-ping
        raise TimeoutError("connection deadline passed")
    timeout = math.ceil(remaining)  # whole seconds; the driver's minimum is 2
    return dialect.connect(*cargs, **{**cparams, "connect_timeout": timeout})


def _attach_on_connect(dbapi_connection: Any, _record: Any) -> None:
    if _active.deadline is not None:
        _active.deadline.attach(dbapi_connection)


def _detach_on_checkin(_dbapi_connection: Any, _record: Any) -> None:
    if _active.deadline is not None:
        _active.deadline.detach()


def create_app_engine(
    url: str,
    pool_size: int = 5,
    application_name: str = "eaios-app",
    google_scope: GoogleScope | None = None,
) -> Engine:
    """``google_scope``: see ``GoogleScope``; read from the environment when not given."""

    engine = create_engine(
        url,
        poolclass=_DeadlinePool,
        pool_size=pool_size,
        max_overflow=0,
        pool_pre_ping=True,
        pool_reset_on_return="rollback",
        connect_args={
            "connect_timeout": 3,
            "application_name": application_name,
            # DISCARD ALL deallocates prepared statements, so psycopg must not
            # auto-prepare server-side statements on pooled connections.
            "prepare_threshold": None,
        },
    )
    event.listen(engine, "do_connect", _limit_connect)
    # First, so the driver's own initialization queries are covered too.
    event.listen(engine, "connect", _attach_on_connect, insert=True)
    event.listen(engine, "checkin", _discard_on_checkin)
    event.listen(engine, "checkin", _detach_on_checkin)  # after DISCARD ALL
    scope = google_scope if google_scope is not None else GoogleScope.from_env()
    event.listen(engine, "checkout", _google_scope_on_checkout(scope))
    return engine


@contextmanager
def deadline_connection(engine: Engine, seconds: float) -> Iterator[Connection]:
    """Borrow a pooled connection from ``create_app_engine`` for at most ``seconds``.

    * Waiting for a free pool slot ends at the deadline.
    * Connecting is limited to the time left, rounded up to whole seconds (at least 2, the
      driver's minimum) for each address of the host. Name resolution has no limit here.
    * PostgreSQL cancels a statement at the deadline (``statement_timeout``), so a query
      that waits for a lock does not leave a server process behind.
    * Pre-ping, statements, rollback and ``DISCARD ALL`` lose their socket
      ``DEADLINE_GRACE_SECONDS`` after the deadline if the server does not answer. The
      pool then closes the connection and the slot is free again.
    """

    deadline = _Deadline(seconds)
    timer = threading.Timer(seconds + DEADLINE_GRACE_SECONDS, deadline.cut)
    timer.daemon = True
    timer.name = "db-deadline"
    timer.start()
    _active.deadline = deadline
    try:
        with engine.connect() as conn:
            milliseconds = max(1, int(deadline.remaining() * 1000))  # 0 would mean no limit
            conn.execute(
                text("SELECT set_config('statement_timeout', :ms, true)"), {"ms": str(milliseconds)}
            )
            yield conn
    finally:
        _active.deadline = None
        timer.cancel()
        deadline.detach()


_SET_CONTEXT = text(
    "SELECT set_config('app.tenant_id', :tenant_id, true),"
    " set_config('app.user_id', :user_id, true)"
)


@contextmanager
def tenant_transaction(
    engine: Engine, tenant_id: UUID, user_id: UUID | None = None, *, snapshot: bool = False
) -> Iterator[Connection]:
    """Open a transaction bound to a trusted tenant (and optionally user) identity.

    ``tenant_id`` must come from a verified source (a validated session token or
    the restricted login lookup), never from request JSON or headers.

    ``snapshot=True`` runs the transaction at REPEATABLE READ, so every statement in it
    sees one snapshot. Use it for reads that combine several statements into one answer
    (for example a document's ``active_generation`` and its version ``status``): under the
    default READ COMMITTED a concurrent commit could land between them.
    """

    with engine.begin() as conn:
        if snapshot:  # must be the first statement of the transaction
            conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        conn.execute(
            _SET_CONTEXT,
            {"tenant_id": str(tenant_id), "user_id": str(user_id) if user_id else ""},
        )
        yield conn


@contextmanager
def contextless_transaction(engine: Engine) -> Iterator[Connection]:
    """A transaction with no tenant context: tenant tables return no rows.

    Used only for the restricted login lookup function and health checks.
    """

    with engine.begin() as conn:
        yield conn
