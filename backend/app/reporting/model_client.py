"""Model gateway client with explicit chat, embed and check methods.

Route composition (docs/contracts/model-gateway.md):

    chat   POST {LLM_BASE_URL}{MODEL_CHAT_PATH}    default /v1/chat/completions (vLLM, streamed)
    embed  POST {LLM_BASE_URL}{MODEL_EMBED_PATH}   default /v1/embeddings      (BGE-M3)
    check  POST {LLM_BASE_URL}{MODEL_CHECK_PATH}   default /check              (NLI checker)
    health GET  {LLM_BASE_URL}{MODEL_HEALTH_PATH}  default /health             (served revisions)

Every call sends ``Authorization: Bearer <MODEL_GATEWAY_TOKEN>`` (server-side only),
uses a connect timeout, a per-chunk read timeout and a whole-call deadline, and can be
cancelled through a ``CancelToken``. A cancelled chat closes the HTTP stream, which
makes vLLM abort the request (measured in M1). Failures are typed. A chat refused because
every slot is in use (429) is asked again within one bounded budget (``GatewayBusy``).

``FakeModelClient`` is an explicit deterministic double. Its ``mode`` is ``"fake"``;
the workflow stores that on the run and every event, and the UI labels it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import random
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal, Protocol

import httpx

from app.config import ModelMode, Settings

Purpose = Literal[
    "router",
    "sql",
    "report",
    "answer",
    "general",
    "translate",
    "understand",
    "plan",
    "plan_check",
    "summary",
    "consult_frame",
    "consult_judge",
    "consult_review",
]

logger = logging.getLogger("eaios.model")

RETRY_PAUSE_SECONDS = 0.5

# A busy gateway (429: every chat slot is in use) refused the request before running anything,
# so it is asked again: after about 1, 2, 4 and 8 s, then every 8 s. A question waits for at
# most BUSY_BUDGET_SECONDS in all, however many calls it needs and however many of them the
# model takes in between (``CancelToken``). Every wait differs by up to a quarter, so
# questions refused together do not all come back together.
BUSY_PAUSES = (1.0, 2.0, 4.0, 8.0)
BUSY_JITTER = 0.25
BUSY_BUDGET_SECONDS = 30.0
BUSY_MAX_RETRIES = 8  # of one call: what the budget allows with the shortest waits


class ModelError(Exception):
    code = "model_error"

    def __init__(self, detail: str = "") -> None:
        super().__init__(f"{self.code}: {detail}" if detail else self.code)
        self.detail = detail


class GatewayNotConfigured(ModelError):
    code = "not_configured"


class GatewayUnavailable(ModelError):
    code = "unavailable"


class GatewayBusy(ModelError):
    """The gateway answered 429: it is up, but every chat slot is in use. It ran nothing.
    Deliberately not a ``GatewayUnavailable``: callers that repeat a dropped call must not
    repeat, and multiply, the waiting that ``chat`` has already done."""

    code = "busy"

    def __init__(self, detail: str = "", retry_after: float | None = None) -> None:
        super().__init__(detail)
        self.retry_after = retry_after  # seconds the gateway asked for, if it did


class GatewayTimeout(ModelError):
    code = "timeout"


class GatewayAuthError(ModelError):
    code = "auth_failed"


class GatewayProtocolError(ModelError):
    code = "protocol_error"


class GatewayRevisionMismatch(ModelError):
    """The gateway serves another model or revision than the pinned one, or does not say
    which. Never used for a malformed response (``GatewayProtocolError``)."""

    code = "revision_mismatch"


class GatewayChatServerDown(ModelError):
    """M8: the gateway answers but its chat server (vLLM serving Qwen) is not ready."""

    code = "chat_server_down"


class InferenceCancelled(ModelError):
    code = "cancelled"


class SpeechNotServed(ModelError):
    """The gateway runs without its speech model (voice questions are off)."""

    code = "speech_unavailable"


class CancelToken:
    """A question's hold on its model calls. It cancels them, and it carries what they share
    while the model is busy: the waiting budget, the counts and whom to tell.

    ``on_busy`` gets True when a call starts to wait for a free slot and False when the
    gateway takes the request. ``busy_spent`` and ``busy_rejected`` start with what the same
    question has already waited and been refused, before this token existed."""

    def __init__(
        self,
        on_busy: Callable[[bool], None] | None = None,
        busy_spent: float = 0.0,
        busy_rejected: int = 0,
    ) -> None:
        self._event = threading.Event()
        self._on_busy = on_busy
        self.waiting = False
        self.gave_up = False  # the last call ended busy
        self.busy_spent = busy_spent  # seconds in all: never given back
        self.busy_rejected = busy_rejected  # requests refused with 429

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise InferenceCancelled

    def wait(self, seconds: float) -> bool:
        """Waits, or returns True as soon as the question is cancelled."""

        return self._event.wait(seconds)

    def busy_stats(self) -> dict[str, Any]:
        """``report_runs.stats.model_busy``: the question as a whole. A wait that is still
        going on counts as the whole budget: its end is not known yet."""

        spent = max(self.busy_spent, BUSY_BUDGET_SECONDS) if self.waiting else self.busy_spent
        return {"rejected": self.busy_rejected, "waited_seconds": round(spent, 2)}

    def start_waiting(self) -> None:
        if not self.waiting:
            self.waiting = True
            if self._on_busy is not None:
                self._on_busy(True)

    def accepted(self) -> None:
        """The gateway took a request: the question is not waiting any more."""

        self.gave_up = False
        if self.waiting:
            self.waiting = False
            if self._on_busy is not None:
                self._on_busy(False)


@dataclass(frozen=True, slots=True)
class ChatResult:
    text: str
    finish_reason: str
    completion_tokens: int | None
    ttft_seconds: float | None
    total_seconds: float


@dataclass(frozen=True, slots=True)
class CheckResult:
    entailment: float
    neutral: float
    contradiction: float


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    language: str  # "en" or "ar"


@dataclass
class ServedModels:
    """What the gateway reports it is serving; recorded on every real run."""

    raw: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        return self.raw


@dataclass(frozen=True, slots=True)
class TextEmbedding:
    """Dense vector plus BGE-M3 style sparse lexical weights (token id -> weight)."""

    dense: list[float]
    sparse: dict[int, float]


@dataclass(frozen=True, slots=True)
class EmbeddingSpace:
    """Identity of the vectors a client produces; chunks are only comparable within one."""

    model: str
    revision: str
    dense_size: int
    fake: bool

    @property
    def slug(self) -> str:
        base = re.sub(r"[^a-z0-9]+", "_", f"{self.model}_{self.revision[:12]}".lower())
        return f"{base.strip('_')}_{self.dense_size}"


class ModelClient(Protocol):
    mode: ModelMode

    def describe(self) -> dict[str, Any]: ...

    def served_models(self, cancel: CancelToken | None = None) -> ServedModels: ...

    def ready(self, cancel: CancelToken | None = None) -> dict[str, Any]: ...

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        purpose: Purpose,
        max_tokens: int,
        cancel: CancelToken | None = None,
        json_schema: dict[str, Any] | None = None,
    ) -> ChatResult: ...

    def embed(
        self, texts: list[str], *, cancel: CancelToken | None = None
    ) -> list[list[float]]: ...

    def embedding_space(self) -> EmbeddingSpace: ...

    def embed_text(
        self, texts: list[str], *, cancel: CancelToken | None = None
    ) -> list[TextEmbedding]: ...

    def check(
        self, pairs: list[tuple[str, str]], *, cancel: CancelToken | None = None
    ) -> list[CheckResult]: ...

    def parse_document(self, filename: str, data: bytes) -> dict[str, Any]: ...

    def transcribe(self, wav: bytes) -> Transcript: ...


def _json_body(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise GatewayProtocolError("response is not JSON") from exc


_FLOAT32_MAX = 3.4028234663852886e38  # Qdrant stores float32
_UINT32_MAX = 2**32 - 1  # Qdrant sparse index


def _float_array(value: Any) -> list[float]:
    """A JSON array of finite numbers. ``float()`` alone would also take booleans, numeric
    strings and NaN, and iterating would take a string or an object's keys."""

    if not isinstance(value, list) or not all(
        # The comparison is false for NaN and the infinities, and safe for huge integers.
        type(v) in (int, float) and abs(v) <= _FLOAT32_MAX
        for v in value
    ):
        raise GatewayProtocolError("malformed embeddings")
    return [float(v) for v in value]


def _sparse_weights(value: Any) -> dict[int, float]:
    if not isinstance(value, dict):
        raise GatewayProtocolError("malformed embeddings")
    indices, weights = value.get("indices"), _float_array(value.get("values"))
    if (
        not isinstance(indices, list)
        or not all(type(i) is int and 0 <= i <= _UINT32_MAX for i in indices)
        or len(indices) != len(weights)
        or len(set(indices)) != len(indices)
    ):
        raise GatewayProtocolError("malformed embeddings")
    return dict(zip(indices, weights, strict=True))


def _error_code(response: httpx.Response) -> str | None:
    """The gateway's ``{"error": {"code"}}``, if the body has one; also reads a stream's."""

    try:
        code = json.loads(response.read())["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return None
    return code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,40}", code) else None


def _retry_after(response: httpx.Response) -> float | None:
    """The seconds a ``Retry-After`` header asks for (a number or an HTTP date), or None
    without a usable one. The gateway does not have to send it."""

    value = response.headers.get("Retry-After", "").strip()
    if re.fullmatch(r"[0-9]{1,100}", value):
        return float(value)
    try:
        until = parsedate_to_datetime(value)
    except (ValueError, TypeError):
        return None
    if until.tzinfo is None:
        return None
    seconds: float = (until - datetime.now(UTC)).total_seconds()
    return max(0.0, seconds)


# A connection that could not be opened is tried again, each time with a fresh DNS lookup.
# Nothing was sent, so this is safe for every call, chat included. Seen on the laptop stack:
# Docker's resolver sometimes answers the tunnel's name with IPv6 addresses only, which a
# container without IPv6 cannot reach ("Network is unreachable"), and the run then ended
# as checker_unavailable or model_unavailable.
CONNECT_PAUSES = (0.0, 0.5, 1.0, 2.0, 4.0, 8.0)  # about 15 s in all


class Reconnecting(httpx.BaseTransport):
    """Opens a connection again as described above. httpx can do that too, but it knows
    nothing of a call's deadline: seven attempts and their pauses can take 50 s.

    A chat passes ``ends`` (its deadline on the monotonic clock) and ``cancel`` as request
    extensions. No pause goes past ``ends`` then, no timeout of an attempt is longer than
    what is left when the attempt begins, and cancelling ends a pause at once."""

    def __init__(self, transport: httpx.BaseTransport) -> None:
        self._transport = transport

    def close(self) -> None:
        self._transport.close()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        ends: float = request.extensions.get("ends", math.inf)
        cancel: CancelToken = request.extensions.get("cancel") or CancelToken()
        usual = request.extensions["timeout"]
        for pause in (*CONNECT_PAUSES, None):
            left = ends - time.monotonic()
            if left <= 0:
                raise httpx.ConnectTimeout("no time left", request=request)
            if left < math.inf:
                limits = {k: left if v is None else min(v, left) for k, v in usual.items()}
                request.extensions["timeout"] = limits
            try:
                return self._transport.handle_request(request)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if pause is None or time.monotonic() + pause >= ends:
                    raise
            if cancel.wait(pause):
                raise InferenceCancelled("connecting")
        raise AssertionError("unreachable")


class GatewayModelClient:
    mode = ModelMode.GATEWAY

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None) -> None:
        if not settings.model_gateway_url:
            raise GatewayNotConfigured("LLM_BASE_URL is not set")
        if settings.model_gateway_token is None:
            raise GatewayNotConfigured("MODEL_GATEWAY_TOKEN is not set")
        self._s = settings
        self._root = settings.model_gateway_url
        self._deadline = settings.model_call_deadline_seconds
        self._client = httpx.Client(
            timeout=httpx.Timeout(
                connect=settings.model_connect_timeout_seconds,
                read=settings.model_read_timeout_seconds,
                write=10.0,
                pool=5.0,
            ),
            headers={
                "Authorization": f"Bearer {settings.model_gateway_token.get_secret_value()}",
                "User-Agent": "eaios-backend",
            },
            follow_redirects=False,
            transport=transport or Reconnecting(httpx.HTTPTransport()),
        )

    def url(self, path: str) -> str:
        return f"{self._root}{path}"

    def describe(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "chat": {"model": self._s.model_chat_name, "revision": self._s.model_chat_revision},
            "embed": {"model": self._s.model_embed_name, "revision": self._s.model_embed_revision},
            "checker": {
                "model": self._s.model_checker_name,
                "revision": self._s.model_checker_revision,
                "status": "development_baseline",
            },
            "expected": {
                "gpu_memory_utilization": self._s.model_expected_gpu_memory_utilization,
                "max_model_len": self._s.model_expected_max_model_len,
            },
        }

    @contextmanager
    def _errors(self) -> Iterator[None]:
        try:
            yield
        except httpx.TimeoutException as exc:
            raise GatewayTimeout(type(exc).__name__) from exc
        except httpx.TransportError as exc:
            raise GatewayUnavailable(type(exc).__name__) from exc

    def _get(self, path: str) -> httpx.Response:
        """A read-only check, tried once more after a brief tunnel failure. A dropped idle
        connection or one 502/504 from the tunnel does not mean the model is gone."""

        for last in (False, True):
            try:
                response = self._client.get(self.url(path))
            except httpx.TimeoutException:
                raise  # already waited for the whole timeout
            except httpx.TransportError:
                if last:
                    raise
            else:
                if last or response.status_code not in (502, 504):
                    return response
            time.sleep(RETRY_PAUSE_SECONDS)
        raise AssertionError("unreachable")

    def _raise_for_status(self, response: httpx.Response) -> None:
        if 300 <= response.status_code < 400:
            # Never follow (the client has follow_redirects=False): a redirect could send
            # the bearer token to another host.
            raise GatewayProtocolError(f"redirect refused ({response.status_code})")
        if response.status_code in (401, 403):
            raise GatewayAuthError(str(response.status_code))
        if response.status_code == 429:
            raise GatewayBusy("429", _retry_after(response))
        if response.status_code >= 500 or response.status_code == 404:
            raise GatewayUnavailable(str(response.status_code))
        if response.status_code >= 400:
            code = _error_code(response)
            if code == "model_mismatch":
                raise GatewayRevisionMismatch("the gateway does not serve the requested model")
            raise GatewayProtocolError(f"{response.status_code} {code or ''}".rstrip())

    def _post(self, path: str, body: dict[str, Any], cancel: CancelToken | None) -> Any:
        if cancel:
            cancel.raise_if_cancelled()
        with self._errors():
            response = self._client.post(self.url(path), json=body, timeout=self._deadline)
        self._raise_for_status(response)
        if cancel:
            cancel.raise_if_cancelled()
        return _json_body(response)

    def served_models(self, cancel: CancelToken | None = None) -> ServedModels:
        """Fetch served revisions and refuse to run against anything but the pinned set."""

        if cancel:
            cancel.raise_if_cancelled()
        with self._errors():
            response = self._get(self._s.model_health_path)
        self._raise_for_status(response)
        body = _json_body(response)
        if not isinstance(body, dict) or not isinstance(body.get("models"), dict):
            raise GatewayProtocolError("health response has no models")
        models = body["models"]
        # The chat model must be the pinned one. The checker may be absent (narrative
        # is then withheld), but a different checker is never accepted.
        expected = {
            "chat": (self._s.model_chat_name, self._s.model_chat_revision, True),
            "checker": (self._s.model_checker_name, self._s.model_checker_revision, False),
            "speech": (self._s.model_speech_name, self._s.model_speech_revision, False),
        }
        for key, (name, revision, required) in expected.items():
            served = models.get(key)
            if served is None and not required:
                continue
            served = served or {}
            if served.get("model") != name or served.get("revision") != revision:
                raise GatewayRevisionMismatch(f"{key} is not {name}@{revision[:12]}")
        engine = body.get("engine") or {}
        util = engine.get("gpu_memory_utilization")
        if (
            util is not None
            and abs(float(util) - self._s.model_expected_gpu_memory_utilization) > 1e-9
        ):
            raise GatewayRevisionMismatch(
                f"gpu_memory_utilization {util}, expected "
                f"{self._s.model_expected_gpu_memory_utilization}"
            )
        max_len = engine.get("max_model_len")
        if max_len is not None and int(max_len) != self._s.model_expected_max_model_len:
            raise GatewayRevisionMismatch(
                f"max_model_len {max_len}, expected {self._s.model_expected_max_model_len}"
            )
        return ServedModels(raw=body)

    def ready(self, cancel: CancelToken | None = None) -> dict[str, Any]:
        """M8: authenticated readiness of the actual chat server. The gateway's ``/ready``
        (bearer token required) asks vLLM's own /health and /v1/models; the pinned chat
        model and revision must come back. /health alone is public and proves less."""

        if cancel:
            cancel.raise_if_cancelled()
        with self._errors():
            response = self._get(self._s.model_ready_path)
        if response.status_code == 503:
            body = _json_body(response) if response.content else {}
            code = ((body or {}).get("error") or {}).get("code", "not_ready")
            raise GatewayChatServerDown(str(code))
        if response.status_code == 404:
            raise GatewayProtocolError("gateway has no /ready route (update the gateway)")
        self._raise_for_status(response)
        body = _json_body(response)
        chat = body.get("chat") if isinstance(body, dict) else None
        if not isinstance(chat, dict) or not chat.get("ready"):
            raise GatewayChatServerDown("chat not ready")
        if (chat.get("model"), chat.get("revision")) != (
            self._s.model_chat_name,
            self._s.model_chat_revision,
        ):
            raise GatewayRevisionMismatch("ready chat model is not the pinned one")
        return dict(body)

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        purpose: Purpose,
        max_tokens: int,
        cancel: CancelToken | None = None,
        json_schema: dict[str, Any] | None = None,
    ) -> ChatResult:
        """One chat completion. A busy gateway is asked again within the busy budget. A brief
        tunnel failure (a dropped connection, a 502/503/504, an engine error event) is tried
        once more, unless half the deadline has gone. All of it, attempts, pauses and waits,
        happens before the one moment ``ends``. The reply is collected whole before anyone
        sees it, so neither shows half an answer twice, and an answer that has been given is
        never asked for again."""

        question = cancel or CancelToken()
        started = time.monotonic()
        ends = started + self._deadline
        refused = 0
        tried_again = False
        try:
            while True:
                asked = time.monotonic()
                try:
                    return self._chat_once(
                        messages,
                        purpose=purpose,
                        max_tokens=max_tokens,
                        cancel=question,
                        json_schema=json_schema,
                        ends=ends,
                    )
                except GatewayBusy as exc:
                    refused += 1
                    question.busy_rejected += 1
                    question.busy_spent += time.monotonic() - asked
                    pause = self._busy_pause(
                        exc.retry_after,
                        refused,
                        BUSY_BUDGET_SECONDS - question.busy_spent,
                        ends - time.monotonic(),
                    )
                    logger.info(
                        "model_busy",
                        extra={"purpose": purpose, "refused": refused, "retry_in": pause},
                    )
                    if pause is None:
                        question.gave_up = True
                        raise
                    question.start_waiting()
                    began = time.monotonic()
                    cancelled = question.wait(pause)
                    question.busy_spent += time.monotonic() - began
                    if cancelled:
                        raise InferenceCancelled(f"{purpose} waiting for a slot") from exc
                except GatewayUnavailable as exc:
                    if tried_again or time.monotonic() - started > self._deadline / 2:
                        raise
                    tried_again = True
                    if question.wait(RETRY_PAUSE_SECONDS):
                        raise InferenceCancelled(f"{purpose} after an outage") from exc
        finally:
            question.waiting = False

    @staticmethod
    def _busy_pause(
        retry_after: float | None, refused: int, budget: float, deadline: float
    ) -> float | None:
        """How long to wait before asking a busy gateway again, or None to give up: never
        sooner than it asked for, never beyond the budget or the call's own deadline."""

        asked = retry_after or 0.0
        if refused > BUSY_MAX_RETRIES or budget <= 0 or asked > budget:
            return None
        usual = BUSY_PAUSES[min(refused, len(BUSY_PAUSES)) - 1]
        usual *= random.uniform(1 - BUSY_JITTER, 1 + BUSY_JITTER)  # noqa: S311 - not a secret
        pause = min(max(asked, usual), budget)
        return pause if pause < deadline else None

    def _chat_once(
        self,
        messages: list[dict[str, str]],
        *,
        purpose: Purpose,
        max_tokens: int,
        cancel: CancelToken,
        json_schema: dict[str, Any] | None,
        ends: float,
    ) -> ChatResult:
        body = {
            "model": self._s.model_chat_name,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0.0,
            "stream": True,
            "stream_options": {"include_usage": True},
            # Qwen3: thinking off for agents (specification section 6).
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if json_schema is not None:
            # Constrained decoding by the served engine (the gateway forwards the body);
            # the caller still validates every reply.
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": purpose, "schema": json_schema, "strict": True},
            }
        started = time.monotonic()
        ttft: float | None = None
        parts: list[str] = []
        finish: str | None = None
        tokens: int | None = None
        cancel.raise_if_cancelled()
        with (
            self._errors(),
            self._client.stream(
                "POST",
                self.url(self._s.model_chat_path),
                json=body,
                extensions={"ends": ends, "cancel": cancel},
            ) as response,
        ):
            self._raise_for_status(response)
            cancel.accepted()
            for line in response.iter_lines():
                if cancel.cancelled:
                    raise InferenceCancelled(f"{purpose} stream closed")
                if time.monotonic() > ends:
                    raise GatewayTimeout(f"{purpose} deadline")
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError as exc:
                    raise GatewayProtocolError("bad stream chunk") from exc
                if "error" in chunk:
                    raise GatewayUnavailable("engine error event in stream")
                if chunk.get("usage"):
                    tokens = chunk["usage"].get("completion_tokens")
                for choice in chunk.get("choices") or []:
                    delta = (choice.get("delta") or {}).get("content")
                    if delta:
                        if ttft is None:
                            ttft = time.monotonic() - started
                        parts.append(delta)
                    if choice.get("finish_reason"):
                        finish = choice["finish_reason"]
        if finish is None:
            raise GatewayProtocolError("stream ended without finish_reason")
        return ChatResult(
            text="".join(parts),
            finish_reason=finish,
            completion_tokens=tokens,
            ttft_seconds=ttft,
            total_seconds=time.monotonic() - started,
        )

    def _embedding_items(
        self, texts: list[str], options: dict[str, Any], cancel: CancelToken | None
    ) -> Iterator[tuple[dict[str, Any], list[float]]]:
        """Response items and their dense vectors, batch by batch. Every response must state
        the pinned embedding model and revision: the vectors are stored and searched under
        that identity, and another model's can have the same size. Identity is checked
        first, so a wrong model is never reported as a malformed response."""

        name, revision = self._s.model_embed_name, self._s.model_embed_revision
        for start in range(0, len(texts), EMBED_BATCH):
            batch = texts[start : start + EMBED_BATCH]
            body = self._post(
                self._s.model_embed_path, {"model": name, "input": batch, **options}, cancel
            )
            if not isinstance(body, dict):
                raise GatewayProtocolError("malformed embeddings")
            if body.get("model") is None or body.get("revision") is None:
                raise GatewayRevisionMismatch(
                    "the embedding response does not state its model and revision"
                    " (update the gateway)"
                )
            if (body["model"], body["revision"]) != (name, revision):
                raise GatewayRevisionMismatch(f"embed response is not {name}@{revision[:12]}")
            items = body.get("data")
            if not isinstance(items, list):
                raise GatewayProtocolError("malformed embeddings")
            if len(items) != len(batch):
                raise GatewayProtocolError("embedding count mismatch")
            for item in items:
                if not isinstance(item, dict):
                    raise GatewayProtocolError("malformed embeddings")
                dense = _float_array(item.get("embedding"))
                if len(dense) != BGE_M3_DENSE_SIZE:
                    raise GatewayProtocolError("unexpected embedding size")
                yield item, dense

    def embed(self, texts: list[str], *, cancel: CancelToken | None = None) -> list[list[float]]:
        return [dense for _, dense in self._embedding_items(texts, {}, cancel)]

    def embedding_space(self) -> EmbeddingSpace:
        return EmbeddingSpace(
            self._s.model_embed_name, self._s.model_embed_revision, BGE_M3_DENSE_SIZE, False
        )

    def embed_text(
        self, texts: list[str], *, cancel: CancelToken | None = None
    ) -> list[TextEmbedding]:
        """BGE-M3 dense and sparse vectors in one call (``return_sparse``)."""

        return [
            TextEmbedding(dense, _sparse_weights(item.get("sparse")))
            for item, dense in self._embedding_items(texts, {"return_sparse": True}, cancel)
        ]

    def check(
        self, pairs: list[tuple[str, str]], *, cancel: CancelToken | None = None
    ) -> list[CheckResult]:
        body = self._post(
            self._s.model_check_path,
            {
                "model": self._s.model_checker_name,
                "pairs": [{"premise": p, "hypothesis": h} for p, h in pairs],
            },
            cancel,
        )
        try:
            results = [
                CheckResult(
                    entailment=float(r["entailment"]),
                    neutral=float(r["neutral"]),
                    contradiction=float(r["contradiction"]),
                )
                for r in body["results"]
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise GatewayProtocolError("malformed check results") from exc
        if len(results) != len(pairs):
            raise GatewayProtocolError("check result count mismatch")
        return results

    def parse_document(self, filename: str, data: bytes) -> dict[str, Any]:
        """Docling on the gateway: canonical elements for a PDF (layout, tables, OCR)."""

        with self._errors():
            response = self._client.post(
                self.url(self._s.model_parse_path),
                json={"filename": filename, "content_base64": base64.b64encode(data).decode()},
                timeout=self._s.docling_timeout_seconds,
            )
        self._raise_for_status(response)
        body = _json_body(response)
        if not isinstance(body, dict) or "elements" not in body:
            raise GatewayProtocolError("malformed parse result")
        return body

    def transcribe(self, wav: bytes) -> Transcript:
        """Whisper on the gateway: the words of a short English or Arabic voice question."""

        with self._errors():
            response = self._client.post(
                self.url(self._s.model_transcribe_path),
                json={
                    "model": self._s.model_speech_name,
                    "audio_wav_base64": base64.b64encode(wav).decode(),
                },
                timeout=self._deadline,
            )
        if response.status_code == 503 and _error_code(response) == "speech_not_loaded":
            raise SpeechNotServed("the gateway has no speech model loaded")
        self._raise_for_status(response)
        body = _json_body(response)
        if not isinstance(body, dict):
            raise GatewayProtocolError("malformed transcription")
        if (body.get("model"), body.get("revision")) != (
            self._s.model_speech_name,
            self._s.model_speech_revision,
        ):
            raise GatewayRevisionMismatch("speech model is not the pinned revision")
        text, language = body.get("text"), body.get("language")
        if not isinstance(text, str) or language not in ("en", "ar"):
            raise GatewayProtocolError("malformed transcription")
        return Transcript(text=text.strip(), language=language)


# --- explicit fake ---------------------------------------------------------------

BGE_M3_DENSE_SIZE = 1024
EMBED_BATCH = 32
FAKE_DENSE_SIZE = 256
_WORD = re.compile(r"\w+", re.UNICODE)


def _feature_index(feature: str, modulo: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % modulo, 1.0 if (value >> 63) & 1 else -1.0


def fake_embedding(text: str) -> TextEmbedding:
    """Deterministic feature-hashing vectors (words and character trigrams). Lexical
    similarity only: a development/test double for BGE-M3, never model evidence."""

    words = [w.lower() for w in _WORD.findall(text)]
    dense = [0.0] * FAKE_DENSE_SIZE
    for word in words:
        index, sign = _feature_index("w:" + word, FAKE_DENSE_SIZE)
        dense[index] += sign
        padded = f"#{word}#"
        for i in range(len(padded) - 2):
            index, sign = _feature_index("t:" + padded[i : i + 3], FAKE_DENSE_SIZE)
            dense[index] += 0.5 * sign
    norm = math.sqrt(sum(v * v for v in dense)) or 1.0
    sparse: dict[int, float] = {}
    for word in words:
        index, _ = _feature_index("s:" + word, 2**31 - 1)
        sparse[index] = sparse.get(index, 0.0) + 1.0
    return TextEmbedding(
        [v / norm for v in dense], {k: 1.0 + math.log(v) for k, v in sparse.items()}
    )


FAKE_LABEL = "FAKE INFERENCE (deterministic development double, not model output)"
FAKE_TRANSCRIPT = "FAKE TRANSCRIPT (no speech model in fake mode)"

ScriptStep = str | Exception | Callable[[list[dict[str, str]]], str]


class FakeModelClient:
    """Deterministic double. Either scripted per purpose (tests) or a simple default
    that writes the canonical query for the intent in the prompt (development demo).
    """

    mode = ModelMode.FAKE

    def __init__(
        self,
        script: dict[str, list[ScriptStep]] | None = None,
        *,
        checker: Callable[[str, str], CheckResult] | Exception | None = None,
        checker_available: bool = True,
        embed_error: Exception | None = None,
        parse_result: dict[str, Any] | Exception | None = None,
    ) -> None:
        self._embed_error = embed_error
        self._parse_result = parse_result
        self._script = {k: list(v) for k, v in (script or {}).items()}
        self._checker = checker
        self._checker_available = checker_available
        self.calls: list[tuple[str, list[dict[str, str]]]] = []
        self._lock = threading.Lock()

    def describe(self) -> dict[str, Any]:
        return {"mode": self.mode.value, "label": FAKE_LABEL}

    def served_models(self, cancel: CancelToken | None = None) -> ServedModels:
        return ServedModels(raw={"fake": True, "label": FAKE_LABEL})

    def ready(self, cancel: CancelToken | None = None) -> dict[str, Any]:
        return {"fake": True, "label": FAKE_LABEL}

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        purpose: Purpose,
        max_tokens: int,
        cancel: CancelToken | None = None,
        json_schema: dict[str, Any] | None = None,
    ) -> ChatResult:
        if cancel:
            cancel.raise_if_cancelled()
        with self._lock:
            self.calls.append((purpose, messages))
            queue = self._script.get(purpose)
            step: ScriptStep | None = queue.pop(0) if queue else None
        if step is None:
            text = _default_fake(purpose, messages)
        elif isinstance(step, Exception):
            raise step
        elif callable(step):
            text = step(messages)
        else:
            text = step
        if cancel:
            cancel.raise_if_cancelled()
        return ChatResult(
            text=text,
            finish_reason="stop",
            completion_tokens=None,
            ttft_seconds=0.0,
            total_seconds=0.0,
        )

    def embed(self, texts: list[str], *, cancel: CancelToken | None = None) -> list[list[float]]:
        return [e.dense for e in self.embed_text(texts, cancel=cancel)]

    def embedding_space(self) -> EmbeddingSpace:
        return EmbeddingSpace("fake-feature-hash", "v1", FAKE_DENSE_SIZE, True)

    def embed_text(
        self, texts: list[str], *, cancel: CancelToken | None = None
    ) -> list[TextEmbedding]:
        if cancel:
            cancel.raise_if_cancelled()
        if self._embed_error is not None:
            raise self._embed_error
        return [fake_embedding(t) for t in texts]

    def check(
        self, pairs: list[tuple[str, str]], *, cancel: CancelToken | None = None
    ) -> list[CheckResult]:
        if not self._checker_available:
            raise GatewayUnavailable("fake checker disabled")
        if isinstance(self._checker, Exception):
            raise self._checker
        if self._checker is not None:
            return [self._checker(p, h) for p, h in pairs]
        return [CheckResult(entailment=0.99, neutral=0.005, contradiction=0.005) for _ in pairs]

    def transcribe(self, wav: bytes) -> Transcript:
        """No speech model in fake mode: a labelled placeholder, never a transcript."""

        return Transcript(text=FAKE_TRANSCRIPT, language="en")

    def parse_document(self, filename: str, data: bytes) -> dict[str, Any]:
        """No Docling in fake mode unless a test provides a canned result; ingestion then
        uses the documented local fallback."""

        if isinstance(self._parse_result, Exception):
            raise self._parse_result
        if self._parse_result is None:
            raise GatewayNotConfigured("no Docling in fake mode")
        return self._parse_result


def _fake_answer(prompt: str) -> str:
    """Quote the sentence of the first source that best overlaps the question."""

    question = re.search(r"^Question: (.+)$", prompt, flags=re.MULTILINE)
    terms = {
        t.lower()[:6] for t in _WORD.findall(question.group(1) if question else "") if len(t) > 3
    }
    for match in re.finditer(r'<source id="(s\d+)"[^\n]*>\n(.*?)\n</source>', prompt, flags=re.S):
        source_id, body = match.group(1), match.group(2)
        best, best_score = "", 0
        for raw_sentence in re.split(r"(?<=[.!?])\s+|\n", body):
            sentence = raw_sentence.strip()
            score = len(terms & {t.lower()[:6] for t in _WORD.findall(sentence) if len(t) > 3})
            if score > best_score and len(sentence) >= 8:
                best, best_score = sentence[:400], score
        if best:
            return json.dumps(
                {
                    "answerable": True,
                    "sentences": [{"text": best, "cites": [source_id], "quote": best}],
                }
            )
    return json.dumps({"answerable": False})


def _default_fake(purpose: Purpose, messages: list[dict[str, str]]) -> str:
    prompt = messages[-1]["content"] if purpose != "answer" else messages[1]["content"]
    if purpose == "general":
        return (
            "FAKE general reply (deterministic development double, not model output). "
            f"You asked: {prompt.strip()[:200]}"
        )
    if purpose == "answer":
        return _fake_answer(prompt)
    if purpose == "translate":
        return "{}"  # the double cannot translate: the chat asks the employee to rephrase
    if purpose in ("consult_frame", "consult_judge", "consult_review"):
        # The double cannot judge business decisions: the consultant's fixed rules decide
        # and write instead, and the brief says so (authored_by "rules").
        return "{}"
    if purpose in ("understand", "plan", "summary"):
        # The double cannot read questions, plan analyses or summarise them: the fixed rules
        # decide and write instead.
        return "{}"
    if purpose == "plan_check":
        return json.dumps({"answers": True})
    if purpose == "router":
        return json.dumps({"route": "sales_report"})
    if purpose == "sql":
        match = re.search(
            r"order_date from (\d{4}-\d{2}-\d{2}) through (\d{4}-\d{2}-\d{2})", prompt
        )
        statuses = re.search(r"Included order statuses: ([A-Z_, ]+)", prompt)
        start, end = (match.group(1), match.group(2)) if match else ("1900-01-01", "1900-01-01")
        status_list = ", ".join(
            f"'{s.strip()}'" for s in (statuses.group(1) if statuses else "FULFILLED").split(",")
        )
        sql = (
            "SELECT count(*) AS order_count, sum(o.subtotal) AS net_sales,"
            " sum(o.tax) AS tax_amount, sum(o.total) AS gross_sales"
            " FROM reporting.sales_orders o"
            f" WHERE o.order_date >= DATE '{start}' AND o.order_date <= DATE '{end}'"
            f" AND o.status IN ({status_list})"
        )
        return json.dumps({"sql": sql})
    figures = dict(re.findall(r"^- (\w+): (.+)$", prompt, flags=re.MULTILINE))
    label = re.search(r"Period: (.+)$", prompt, flags=re.MULTILINE)
    period = label.group(1).strip() if label else "the period"
    return json.dumps(
        {
            "sentences": [
                {
                    "text": (
                        f"In {period}, net sales (tax-exclusive) were "
                        f"{figures.get('net_sales', '?')} from {figures.get('order_count', '?')}"
                        " fulfilled orders."
                    ),
                    "cites": ["net_sales", "order_count"],
                },
                {
                    "text": (
                        f"Tax was {figures.get('tax_amount', '?')}, giving gross sales of "
                        f"{figures.get('gross_sales', '?')}."
                    ),
                    "cites": ["tax_amount", "gross_sales"],
                },
            ]
        }
    )


class UnconfiguredModelClient:
    """Gateway mode without a configured gateway: every call fails clearly and typed,
    so runs end with ``model_unavailable`` instead of falling back to anything."""

    mode = ModelMode.GATEWAY

    def __init__(self, reason: str) -> None:
        self._reason = reason

    def describe(self) -> dict[str, Any]:
        return {"mode": self.mode.value, "configured": False, "reason": self._reason}

    def served_models(self, cancel: CancelToken | None = None) -> ServedModels:
        raise GatewayNotConfigured(self._reason)

    def ready(self, cancel: CancelToken | None = None) -> dict[str, Any]:
        raise GatewayNotConfigured(self._reason)

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        purpose: Purpose,
        max_tokens: int,
        cancel: CancelToken | None = None,
        json_schema: dict[str, Any] | None = None,
    ) -> ChatResult:
        raise GatewayNotConfigured(self._reason)

    def embed(self, texts: list[str], *, cancel: CancelToken | None = None) -> list[list[float]]:
        raise GatewayNotConfigured(self._reason)

    def embedding_space(self) -> EmbeddingSpace:
        return EmbeddingSpace("unconfigured", "none", BGE_M3_DENSE_SIZE, False)

    def embed_text(
        self, texts: list[str], *, cancel: CancelToken | None = None
    ) -> list[TextEmbedding]:
        raise GatewayNotConfigured(self._reason)

    def check(
        self, pairs: list[tuple[str, str]], *, cancel: CancelToken | None = None
    ) -> list[CheckResult]:
        raise GatewayNotConfigured(self._reason)

    def parse_document(self, filename: str, data: bytes) -> dict[str, Any]:
        raise GatewayNotConfigured(self._reason)

    def transcribe(self, wav: bytes) -> Transcript:
        raise GatewayNotConfigured(self._reason)


def build_model_client(settings: Settings) -> ModelClient:
    if settings.model_mode is ModelMode.FAKE:
        return FakeModelClient()
    try:
        return GatewayModelClient(settings)
    except GatewayNotConfigured as exc:
        return UnconfiguredModelClient(exc.detail)
