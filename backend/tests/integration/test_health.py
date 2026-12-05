"""Liveness/readiness at the application boundary with real and broken dependencies."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from functools import partial
from typing import Any

import anyio.to_thread
import httpx2
import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from app.db.engine import create_app_engine, deadline_connection
from app.main import create_app
from app.services.health import ReadinessChecker
from tests.integration.conftest import DbHarness, make_settings

# make_settings sets READINESS_TIMEOUT_SECONDS to this.
BUDGET = 1.0
# The documented bound is the budget plus scheduling delay. This is the allowance for a busy
# CI machine; the limits it must stay below are seconds away (pool checkout alone is 30 s).
TOLERANCE = 1.0
ALL_OK = {"postgres": "ok", "redis": "ok", "qdrant": "ok", "storage": "ok"}


def test_liveness_needs_no_dependencies(test_db: DbHarness) -> None:
    settings = make_settings(
        test_db,
        "http://127.0.0.1:1",
        DATABASE_URL="postgresql+psycopg://nobody:nopass@127.0.0.1:1/none",
        REDIS_URL="redis://127.0.0.1:1/0",
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_when_dependencies_healthy(client: TestClient) -> None:
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"postgres": "ok", "redis": "ok", "qdrant": "ok", "storage": "ok"},
        "model_inference": "not_configured",
    }


@pytest.mark.parametrize(
    ("override", "failing"),
    [
        ({"REDIS_URL": "redis://127.0.0.1:1/0"}, "redis"),
        ({"QDRANT_URL": "http://127.0.0.1:1"}, "qdrant"),
        ({"S3_ENDPOINT_URL": "http://127.0.0.1:1"}, "storage"),
        ("bad_db_password", "postgres"),
    ],
)
def test_not_ready_when_a_dependency_fails(
    test_db: DbHarness, stub_http_url: str, override: object, failing: str
) -> None:
    if override == "bad_db_password":
        wrong = "definitely-not-the-password"
        override = {"DATABASE_URL": test_db.app_url.replace(test_db.secrets[1], wrong)}
        assert wrong in override["DATABASE_URL"]
    assert isinstance(override, dict)
    settings = make_settings(test_db, stub_http_url, **override)
    with TestClient(create_app(settings)) as client:
        response = client.get("/ready")
    body = response.json()
    assert response.status_code == 503
    assert body["status"] == "not_ready"
    assert body["checks"][failing] == "unavailable"
    assert all(v == "ok" for k, v in body["checks"].items() if k != failing)
    for secret in test_db.secrets:
        assert secret not in response.text
    assert "127.0.0.1" not in response.text
    assert "definitely-not-the-password" not in response.text


def test_external_model_gateway_is_not_claimed_as_capability(
    test_db: DbHarness, stub_http_url: str
) -> None:
    # M2 contract: LLM_BASE_URL is the gateway root (a trailing /v1 is rejected).
    settings = make_settings(test_db, stub_http_url, LLM_BASE_URL="http://127.0.0.1:1")
    with TestClient(create_app(settings)) as client:
        response = client.get("/ready")
    assert response.status_code == 200
    assert response.json()["model_inference"] == "external_unchecked"


# --- One response budget (remediation PR 10) -----------------------------------------------


def _timed_ready(client: TestClient) -> tuple[httpx2.Response, float]:
    started = time.monotonic()
    response = client.get("/ready")
    return response, time.monotonic() - started


def _assert_unavailable(client: TestClient, component: str) -> None:
    response, elapsed = _timed_ready(client)
    assert response.status_code == 503, response.text
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"] == {**ALL_OK, component: "unavailable"}
    assert elapsed < BUDGET + TOLERANCE


def _assert_bounded_while_stalled(client: TestClient, component: str) -> None:
    """Consecutive, then concurrent requests: each answers in time and blames only the
    stalled component."""

    for _ in range(3):
        _assert_unavailable(client, component)
    with ThreadPoolExecutor(max_workers=12) as callers:
        for future in [callers.submit(_assert_unavailable, client, component) for _ in range(24)]:
            future.result()


def _assert_ready(client: TestClient) -> None:
    response, elapsed = _timed_ready(client)
    assert response.status_code == 200, response.text
    assert response.json()["checks"] == ALL_OK
    assert elapsed < BUDGET + TOLERANCE


def _probe_threads() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name.startswith("readiness-")]


@contextmanager
def _peak(measure: Callable[[], int]) -> Iterator[list[int]]:
    """Samples ``measure`` in the background; the list ends up holding its maximum."""

    stop, peak = threading.Event(), [0]

    def sample() -> None:
        while not stop.wait(0.01):
            peak[0] = max(peak[0], measure())

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    try:
        yield peak
    finally:
        stop.set()
        sampler.join()


def _eventually(condition: Callable[[], bool], seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


class _Running:
    """Counts the checks of each component that run at the same time."""

    def __init__(self, client: TestClient) -> None:
        checker: ReadinessChecker = client.app.state.readiness  # type: ignore[attr-defined]
        self._lock = threading.Lock()
        self._now = dict.fromkeys(ALL_OK, 0)
        self.most = dict.fromkeys(ALL_OK, 0)
        for name, check in list(checker._checks.items()):
            checker._checks[name] = partial(self._run, name, check)

    def _run(self, name: str, check: Callable[[], None]) -> None:
        with self._lock:
            self._now[name] += 1
            self.most[name] = max(self.most[name], self._now[name])
        try:
            check()
        finally:
            with self._lock:
                self._now[name] -= 1


class _Stall:
    """Replaces one component check with one that blocks until the test releases it."""

    def __init__(self, client: TestClient, component: str) -> None:
        checker: ReadinessChecker = client.app.state.readiness  # type: ignore[attr-defined]
        self._original = checker._checks[component]
        self.release = threading.Event()
        self.started = 0
        checker._checks[component] = self._run

    def _run(self) -> None:
        self.started += 1  # only one probe runs at a time, which is what the test asserts
        assert self.release.wait(60)
        self._original()


@pytest.mark.parametrize("component", ["postgres", "redis", "qdrant", "storage"])
def test_stalled_check_is_bounded_shared_and_recovers(client: TestClient, component: str) -> None:
    _assert_ready(client)
    stall = _Stall(client, component)
    running = _Running(client)
    try:
        _assert_bounded_while_stalled(client, component)
        # 27 requests over several budgets: one stalled probe, and never two per component.
        assert stall.started == 1
        assert running.most == dict.fromkeys(ALL_OK, 1)
        assert _eventually(lambda: _probe_threads() == [f"readiness-{component}"])
        checker: ReadinessChecker = client.app.state.readiness  # type: ignore[attr-defined]
        assert not checker._probes[component]._waiters  # requests that gave up left nothing
    finally:
        stall.release.set()
    _assert_ready(client)  # the very next request, without waiting for the old probe first
    assert _eventually(lambda: not _probe_threads())


def test_request_waiting_on_an_old_probe_sees_the_recovery(client: TestClient) -> None:
    stall = _Stall(client, "redis")
    try:
        _assert_unavailable(client, "redis")
        checker: ReadinessChecker = client.app.state.readiness  # type: ignore[attr-defined]
        # The probe started a moment after the request, so its own budget ends a moment later.
        old = checker._probes["redis"]
        assert _eventually(lambda: time.monotonic() > old._deadline)
        with ThreadPoolExecutor(max_workers=1) as caller:
            waiting = caller.submit(_timed_ready, client)
            assert _eventually(lambda: bool(checker._probes["redis"]._waiters))
            stall.release.set()
            response, elapsed = waiting.result()
    finally:
        stall.release.set()
    assert response.status_code == 200
    assert elapsed < BUDGET + TOLERANCE
    assert stall.started == 2  # the late result was not used; a new probe answered


def test_ready_does_not_wait_for_the_request_thread_pool(client: TestClient) -> None:
    """Every worker thread of the API is busy, for example waiting for the database."""

    release = threading.Event()
    portal = client.portal
    assert portal is not None

    async def limiter() -> Any:
        return anyio.to_thread.current_default_thread_limiter()

    threads = portal.call(limiter)
    tokens = int(threads.total_tokens)
    try:
        for _ in range(tokens):
            portal.start_task_soon(anyio.to_thread.run_sync, release.wait, 60)
        assert _eventually(lambda: threads.borrowed_tokens == tokens)
        _assert_ready(client)
    finally:
        release.set()


def _app_engine(client: TestClient) -> Engine:
    engine: Engine = client.app.state.engine  # type: ignore[attr-defined]
    return engine


def _pool_checked_out(client: TestClient) -> int:
    return int(_app_engine(client).pool.checkedout())  # type: ignore[attr-defined]


def test_exhausted_pool_is_bounded_and_recovers(client: TestClient) -> None:
    """Checkout: all connections (DATABASE_POOL_SIZE=2) are in use by other requests."""

    engine = _app_engine(client)
    held = [engine.connect(), engine.connect()]
    try:
        _assert_bounded_while_stalled(client, "postgres")
        # The wait for a slot ends with the budget too, not after the pool's 30 seconds.
        assert _eventually(lambda: not _probe_threads())
    finally:
        for conn in held:
            conn.close()
    _assert_ready(client)
    assert _pool_checked_out(client) == 0


def test_blocked_schema_query_is_cancelled_on_the_server(
    client: TestClient, test_db: DbHarness
) -> None:
    """Query: another session holds the schema table, as a migration can."""

    _assert_ready(client)
    with test_db.owner_engine.connect() as locker:
        locker.execute(text("LOCK TABLE alembic_version IN ACCESS EXCLUSIVE MODE"))
        with _peak(lambda: _pool_checked_out(client)) as peak:
            _assert_bounded_while_stalled(client, "postgres")
        assert peak[0] == 1
        waiting = text(
            "SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype = 'relation'"
            " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
        )
        # No server process is left waiting for the lock once the probes have ended.
        assert _eventually(lambda: not _probe_threads())
        assert locker.execute(waiting).scalar_one() == 0
        assert _pool_checked_out(client) == 0
        locker.rollback()
    _assert_ready(client)


class _FreezableProxy:
    """A TCP proxy in front of PostgreSQL. While frozen it still accepts connections and
    forwards nothing, like a host that hangs."""

    def __init__(self, host: str, port: int) -> None:
        self._target = (host, port)
        self._flowing = threading.Event()
        self._flowing.set()
        self._lock = threading.Lock()
        self._sockets: list[socket.socket] = []
        self.open = 0  # client connections whose client has not hung up
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def freeze(self) -> None:
        self._flowing.clear()

    def thaw(self) -> None:
        self._flowing.set()

    def _accept(self) -> None:
        while True:
            try:
                near, _ = self._listener.accept()
            except OSError:
                return
            far = socket.create_connection(self._target)
            with self._lock:
                self._sockets += [near, far]
                self.open += 1
            threading.Thread(target=self._pump, args=(near, far, True), daemon=True).start()
            threading.Thread(target=self._pump, args=(far, near, False), daemon=True).start()

    def _pump(self, source: socket.socket, sink: socket.socket, is_client: bool) -> None:
        try:
            while data := source.recv(65536):
                self._flowing.wait()
                sink.sendall(data)
        except OSError:
            pass
        finally:
            if is_client:
                with self._lock:
                    self.open -= 1
            for sock in (source, sink):
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        self.thaw()
        self._listener.close()
        for sock in self._sockets:
            sock.close()


@pytest.fixture
def frozen_db(test_db: DbHarness) -> Iterator[tuple[_FreezableProxy, str]]:
    url = make_url(test_db.app_url)
    assert url.host
    proxy = _FreezableProxy(url.host, url.port or 5432)
    try:
        through = url.set(host="127.0.0.1", port=proxy.port)
        yield proxy, through.render_as_string(hide_password=False)
    finally:
        proxy.close()


@pytest.mark.parametrize("pooled", [True, False], ids=["pooled-connection", "new-connection"])
def test_unresponsive_database_host_is_bounded_and_recovers(
    test_db: DbHarness,
    stub_http_url: str,
    frozen_db: tuple[_FreezableProxy, str],
    pooled: bool,
) -> None:
    """Pre-ping on a pooled connection, and connecting: the server never answers."""

    proxy, url = frozen_db
    settings = make_settings(test_db, stub_http_url, DATABASE_URL=url)
    with TestClient(create_app(settings)) as client:
        if pooled:
            _assert_ready(client)
        proxy.freeze()
        try:
            with _peak(lambda: _pool_checked_out(client)) as peak:
                _assert_bounded_while_stalled(client, "postgres")
            assert peak[0] <= 1
            # The socket is cut, so the thread and the pool slot come back while the
            # server is still frozen (a connection attempt takes 2 s at least).
            assert _eventually(lambda: not _probe_threads())
            assert _pool_checked_out(client) == 0
        finally:
            proxy.thaw()
        _assert_ready(client)


def test_shutdown_is_bounded_while_a_check_is_stalled(
    test_db: DbHarness, stub_http_url: str
) -> None:
    with TestClient(create_app(make_settings(test_db, stub_http_url))) as client:
        stall = _Stall(client, "storage")
        _assert_unavailable(client, "storage")
        stopping = time.monotonic()
    try:
        # One budget plus the 0.5 s database grace; the stuck thread is a daemon.
        assert time.monotonic() - stopping < BUDGET + 0.5 + TOLERANCE
        stuck = [t for t in threading.enumerate() if t.name == "readiness-storage"]
        assert [t.daemon for t in stuck] == [True]
    finally:
        stall.release.set()
    assert _eventually(lambda: not _probe_threads())


def test_connection_that_cannot_be_cleaned_frees_its_pool_slot(test_db: DbHarness) -> None:
    """The socket can be cut during DISCARD ALL. With a lost slot, a pool of one would be
    exhausted for good."""

    engine = create_app_engine(test_db.app_url, pool_size=1)
    try:
        for _ in range(2):
            with engine.connect() as conn:
                pid = conn.execute(text("SELECT pg_backend_pid()")).scalar_one()
                conn.commit()
                raw: Any = conn.connection.dbapi_connection
                with socket.fromfd(raw.fileno(), socket.AF_INET, socket.SOCK_STREAM) as sock:
                    sock.shutdown(socket.SHUT_RDWR)
            assert engine.pool.checkedout() == 0  # type: ignore[attr-defined]
        with engine.connect() as conn:
            assert conn.execute(text("SELECT pg_backend_pid()")).scalar_one() != pid
    finally:
        engine.dispose()


def test_readiness_connect_timeout_stays_with_its_own_connection(
    test_db: DbHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SQLAlchemy passes the same argument dict to every connect of an engine, so changing
    it for a readiness probe would change all later connections."""

    timeouts: list[Any] = []
    connect = psycopg.connect

    def recording(*args: Any, **kwargs: Any) -> Any:
        timeouts.append(kwargs.get("connect_timeout"))
        return connect(*args, **kwargs)

    monkeypatch.setattr(psycopg, "connect", recording)
    engine = create_app_engine(test_db.app_url, pool_size=1)

    def ordinary() -> None:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT 1")).scalar_one() == 1
            conn.invalidate()  # the next borrower opens a new physical connection

    def readiness(budget: float) -> None:
        with deadline_connection(engine, budget) as conn:
            assert conn.execute(text("SELECT 1")).scalar_one() == 1
            conn.invalidate()

    try:
        ordinary()
        readiness(1.5)  # shorter than the default
        ordinary()
        readiness(8.0)  # longer than the default
        ordinary()
    finally:
        engine.dispose()
    assert timeouts == [3, 2, 3, 8, 3]
