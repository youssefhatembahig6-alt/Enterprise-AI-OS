"""Chat requests whose question is still being read, before a run exists.

The model translates and reads a question before the server creates its run, so for that time
there is no run to follow or to cancel. While the model is busy it can take up to the whole
busy budget. This keeps each such request's ``CancelToken`` under its owner and
``client_request_id``, so the employee can see that it waits and can stop it.

Kept in this process's memory: the API is one process, and an entry lives only as long as its
request. Nothing about the question is kept. Another employee's request, an unknown one and a
finished one all look the same: not found.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal
from uuid import UUID

from app.reporting.model_client import CancelToken
from app.security.context import AccessContext

_Key = tuple[UUID, UUID, str]


class PendingRequests:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: dict[_Key, list[CancelToken]] = {}  # a retry may overlap its first request

    @staticmethod
    def _key(ctx: AccessContext, client_request_id: str) -> _Key:
        return ctx.tenant_id, ctx.user_id, client_request_id

    @contextmanager
    def reading(self, ctx: AccessContext, client_request_id: str) -> Iterator[CancelToken]:
        key, token = self._key(ctx, client_request_id), CancelToken()
        with self._lock:
            self._open.setdefault(key, []).append(token)
        try:
            yield token
        finally:
            with self._lock:
                tokens = self._open[key]
                tokens.remove(token)
                if not tokens:
                    del self._open[key]

    def _tokens(self, ctx: AccessContext, client_request_id: str) -> list[CancelToken]:
        with self._lock:
            return list(self._open.get(self._key(ctx, client_request_id), ()))

    def state(
        self, ctx: AccessContext, client_request_id: str
    ) -> Literal["reading", "waiting"] | None:
        """``waiting`` while the model is busy; None when the request is not being read."""

        tokens = self._tokens(ctx, client_request_id)
        if not tokens:
            return None
        return "waiting" if any(t.waiting for t in tokens) else "reading"

    def cancel(self, ctx: AccessContext, client_request_id: str) -> bool:
        """Stops the reading. False when there is none: a run may already exist."""

        tokens = self._tokens(ctx, client_request_id)
        for token in tokens:
            token.cancel()
        return bool(tokens)
