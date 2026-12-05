"""Liveness and readiness checks.

Readiness reports only component names and ``ok``/``unavailable``; error text
(which may contain hosts or credentials) is never returned.

One budget, ``READINESS_TIMEOUT_SECONDS``, covers a whole readiness answer. The request
waits on the event loop, not in a worker thread, so it needs no slot in the API's thread
pool. The checks block, so each runs in its own daemon thread, with at most one probe per
component at any time: concurrent requests share it. A component without a verdict
when the budget ends is ``unavailable``; its probe is left to end at its own limits and
no second one starts until then.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import httpx
from alembic.config import Config
from alembic.script import ScriptDirectory
from redis import Redis
from sqlalchemy import Engine, text

from app.db.engine import DEADLINE_GRACE_SECONDS, deadline_connection

logger = logging.getLogger("eaios.health")

_BACKEND_ROOT = Path(__file__).resolve().parents[2]


def expected_schema_head() -> str | None:
    config = Config(str(_BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND_ROOT / "app/db/migrations"))
    return ScriptDirectory.from_config(config).get_current_head()


@dataclass(frozen=True, slots=True)
class ReadinessReport:
    ready: bool
    checks: dict[str, str]


class _Probe:
    """One run of a component check, shared by every request that arrives meanwhile."""

    def __init__(self, name: str, run: Callable[[], None], budget: float) -> None:
        self._run = run
        self._deadline = time.monotonic() + budget
        self._lock = threading.Lock()
        self._waiters: set[Callable[[], object]] = set()
        self.done = False
        self.in_time = False
        self.error: str | None = None
        self.thread = threading.Thread(target=self._work, name=f"readiness-{name}", daemon=True)

    def start(self) -> None:
        try:
            self.thread.start()
        except RuntimeError as exc:  # the process cannot start another thread
            self._finish(type(exc).__name__)

    def _work(self) -> None:
        error: str | None = None
        try:
            self._run()
        except Exception as exc:
            error = type(exc).__name__
        self._finish(error)

    def _finish(self, error: str | None) -> None:
        with self._lock:
            self.error = error
            self.in_time = time.monotonic() <= self._deadline
            self.done = True
            waiters, self._waiters = self._waiters, set()
        for wake in waiters:
            with suppress(RuntimeError):  # that request's event loop has closed
                wake()

    async def wait(self, seconds: float) -> bool:
        """Whether the probe ended within ``seconds``. Giving up leaves nothing behind."""

        loop = asyncio.get_running_loop()
        ended = asyncio.Event()

        def wake() -> None:
            loop.call_soon_threadsafe(ended.set)

        with self._lock:
            if self.done:
                return True
            self._waiters.add(wake)
        try:
            async with asyncio.timeout(seconds):
                await ended.wait()
        except TimeoutError:
            return False
        finally:
            with self._lock:
                self._waiters.discard(wake)
        return True


class ReadinessChecker:
    def __init__(
        self,
        *,
        engine: Engine,
        redis: Redis,
        qdrant_url: str,
        s3_endpoint_url: str,
        timeout: float,
    ) -> None:
        self._engine = engine
        self._redis = redis
        self._qdrant_url = qdrant_url.rstrip("/")
        self._s3_url = s3_endpoint_url.rstrip("/")
        self._timeout = timeout
        self._schema_head = expected_schema_head()
        self._checks: dict[str, Callable[[], None]] = {
            "postgres": self._postgres,
            "redis": self._redis_ping,
            "qdrant": self._qdrant,
            "storage": self._storage,
        }
        self._lock = threading.Lock()
        self._probes: dict[str, _Probe] = {}  # the latest probe of each component
        self._closed = False

    def _postgres(self) -> None:
        with deadline_connection(self._engine, self._timeout) as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        if version != self._schema_head:
            raise RuntimeError("schema_not_at_head")

    def _redis_ping(self) -> None:
        if not self._redis.ping():
            raise RuntimeError("redis_ping_failed")

    def _qdrant(self) -> None:
        # The status line and headers decide; the body is not read (here and below).
        with httpx.stream("GET", f"{self._qdrant_url}/readyz", timeout=self._timeout) as response:
            response.raise_for_status()

    def _storage(self) -> None:
        # Any non-5xx answer (an unauthenticated S3 request yields 403) means serving.
        with httpx.stream("GET", f"{self._s3_url}/", timeout=self._timeout) as response:
            if response.status_code >= 500:
                raise RuntimeError("storage_error_status")

    def _current_probe(self, name: str) -> _Probe | None:
        """The running probe of a component, or a new one if none is running."""

        with self._lock:
            if self._closed:
                return None
            probe = self._probes.get(name)
            if probe is None or probe.done:
                probe = _Probe(name, self._checks[name], self._timeout)
                self._probes[name] = probe
                probe.start()
            return probe

    async def _verdict(self, name: str, deadline: float) -> str | None:
        """None if the component is healthy, otherwise the type of the failure."""

        while (remaining := deadline - time.monotonic()) > 0:
            probe = self._current_probe(name)
            if probe is None:
                return "ReadinessClosed"
            if not await probe.wait(remaining):
                break
            if probe.in_time:
                return probe.error
            # This probe belonged to an earlier request and outlived its budget, so it says
            # little about now. Spend what is left of this request's budget on a new one.
        return "TimeoutError"

    async def check(self) -> ReadinessReport:
        """Check every component. Answers within the readiness budget."""

        deadline = time.monotonic() + self._timeout
        names = list(self._checks)
        errors = await asyncio.gather(*(self._verdict(name, deadline) for name in names))
        for name, error in zip(names, errors, strict=True):
            if error is not None:
                logger.warning(
                    "readiness_check_failed", extra={"component": name, "error_type": error}
                )
        return ReadinessReport(
            ready=not any(errors),
            checks={
                name: "ok" if error is None else "unavailable"
                for name, error in zip(names, errors, strict=True)
            },
        )

    def close(self) -> None:
        """Start no more probes and give running ones one budget (plus the database grace)
        to return their connections. A probe that is still stuck after that is a daemon
        thread and does not keep the process alive."""

        with self._lock:
            self._closed = True
            probes = list(self._probes.values())
        deadline = time.monotonic() + self._timeout + DEADLINE_GRACE_SECONDS
        for probe in probes:
            if not probe.done:
                probe.thread.join(max(0.0, deadline - time.monotonic()))
