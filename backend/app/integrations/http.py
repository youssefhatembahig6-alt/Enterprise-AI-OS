"""The only way an adapter reaches a provider (ADR 1001 "transport rules").

* Fixed origin per provider, chosen by the server. A call names a path from the adapter's
  own constants, never a URL from a request, a model or a provider response.
* HTTPS only, except loopback/private hosts outside production (isolated local tests).
* No redirects. A 3xx is a failure, so a provider cannot send the credential elsewhere.
* Bounded response size (streamed, cut at the limit) and typed JSON parsing.
* One retry for a safe transient read (timeout, 502/503/504) inside the read budget.
  429 is never retried: ``Retry-After`` is returned to the caller.
* The credential travels only in the header the adapter names. Nothing here logs a URL,
  query string, header or body; errors carry a short code only.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.integrations.contracts import Budget

_SAFE_RETRY = frozenset({502, 503, 504})


class ProviderError(Exception):
    """A provider call failed. ``code`` is safe to store and show."""

    def __init__(
        self,
        code: str,
        *,
        status: int | None = None,
        retry_after: int | None = None,
        retry_after_raw: str | None = None,
    ):
        super().__init__(code)
        self.code = code
        self.status = status
        self.retry_after = retry_after
        # The header exactly as sent (429 and 5xx), for callers that must honour a delay
        # longer than the clamped ``retry_after`` (Atlassian account reporting).
        self.retry_after_raw = retry_after_raw


@dataclass(frozen=True)
class Reply:
    """A successful answer with its status and headers (``ProviderHttp.exchange``)."""

    status: int
    headers: dict[str, str]
    payload: Any


def _local(host: str) -> bool:
    from app.config import _local_host  # noqa: PLC0415 - shared rule with the model gateway

    return _local_host(host)


def check_origin(origin: str, *, allow_local_http: bool) -> str:
    parts = urlsplit(origin)
    if not parts.hostname or parts.path not in ("", "/") or parts.query or parts.username:
        raise ValueError("a provider origin is scheme://host[:port] only")
    if parts.scheme == "https":
        return f"https://{parts.netloc}"
    if parts.scheme == "http" and allow_local_http and _local(parts.hostname):
        return f"http://{parts.netloc}"
    raise ValueError("provider origins must use HTTPS")


@dataclass
class Deadline:
    """The read budget. Every call takes ``min(request timeout, time left)``."""

    budget: Budget
    started: float

    @classmethod
    def start(cls, budget: Budget) -> Deadline:
        return cls(budget, time.monotonic())

    def remaining(self) -> float:
        return self.budget.total_seconds - (time.monotonic() - self.started)

    def timeout(self) -> float:
        left = self.remaining()
        if left <= 0.05:
            raise ProviderError("budget_exhausted")
        return min(self.budget.request_timeout, left)


class ProviderHttp:
    """One provider origin. ``transport`` is injected by tests and by the offline fakes."""

    def __init__(
        self,
        origin: str,
        *,
        transport: httpx.BaseTransport | None,
        allow_local_http: bool,
        max_bytes: int,
    ) -> None:
        self.origin = check_origin(origin, allow_local_http=allow_local_http)
        self._transport = transport
        self._max_bytes = max_bytes
        self.calls = 0

    def request(
        self,
        method: str,
        path: str,
        *,
        deadline: Deadline,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        retry: bool = True,
    ) -> Any:
        if not path.startswith("/") or "//" in path or ".." in path or "?" in path:
            raise ProviderError("bad_path")
        return self.exchange(
            method,
            path,
            deadline=deadline,
            headers=headers,
            params=params,
            json_body=json_body,
            retry=retry,
        ).payload

    def exchange(
        self,
        method: str,
        path: str,
        *,
        deadline: Deadline,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        retry: bool = True,
    ) -> Reply:
        """Like ``request``, but also returns the status and the response headers."""

        if not path.startswith("/") or "//" in path or ".." in path or "?" in path:
            raise ProviderError("bad_path")
        attempts = 1 + (deadline.budget.retries if retry else 0)
        last: ProviderError | None = None
        for attempt in range(attempts):
            try:
                return self._once(method, path, deadline, headers, params, json_body)
            except ProviderError as exc:
                last = exc
                transient = exc.code == "timeout" or exc.status in _SAFE_RETRY
                if not transient or attempt + 1 >= attempts or deadline.remaining() < 1:
                    raise
        raise last or ProviderError("unavailable")

    def _once(
        self,
        method: str,
        path: str,
        deadline: Deadline,
        headers: dict[str, str] | None,
        params: dict[str, Any] | None,
        json_body: Any,
    ) -> Reply:
        timeout = deadline.timeout()
        self.calls += 1
        try:
            with (
                httpx.Client(
                    transport=self._transport,
                    follow_redirects=False,
                    timeout=timeout,
                    trust_env=False,
                ) as client,
                client.stream(
                    method,
                    self.origin + path,
                    headers={"Accept": "application/json", **(headers or {})},
                    params=params,
                    json=json_body,
                ) as response,
            ):
                status = response.status_code
                if 300 <= status < 400:
                    raise ProviderError("redirect_refused", status=status)
                raw_retry = response.headers.get("retry-after")
                if status == 429:
                    raise ProviderError(
                        "rate_limited",
                        status=status,
                        retry_after=_retry_after(response),
                        retry_after_raw=raw_retry,
                    )
                if status in (401, 403):
                    raise ProviderError(
                        "unauthorized" if status == 401 else "forbidden", status=status
                    )
                if status == 404:
                    raise ProviderError("not_found", status=status)
                if status >= 400:
                    raise ProviderError(
                        "provider_error",
                        status=status,
                        retry_after_raw=raw_retry if status >= 500 else None,
                    )
                reply_headers = {k.lower(): v for k, v in response.headers.items()}
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > self._max_bytes:
                        raise ProviderError("response_too_large", status=status)
        except httpx.TimeoutException as exc:
            raise ProviderError("timeout") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("unreachable") from exc
        if status == 204:
            # No Content (Atlassian account reporting: nothing to do)
            return Reply(status, reply_headers, None)
        try:
            return Reply(status, reply_headers, json.loads(bytes(body)))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderError("invalid_response", status=status) from exc


def _retry_after(response: httpx.Response) -> int:
    raw = response.headers.get("retry-after", "")
    try:
        return max(1, min(3600, int(raw)))
    except ValueError:
        return 30
