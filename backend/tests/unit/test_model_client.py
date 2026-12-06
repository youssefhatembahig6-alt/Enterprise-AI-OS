"""Model gateway client contract: route composition, service auth, typed failures,
streaming cancellation and pinned-revision checks (no network)."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.reporting.model_client import (
    CancelToken,
    FakeModelClient,
    GatewayAuthError,
    GatewayModelClient,
    GatewayNotConfigured,
    GatewayProtocolError,
    GatewayRevisionMismatch,
    GatewayTimeout,
    GatewayUnavailable,
    InferenceCancelled,
    UnconfiguredModelClient,
    build_model_client,
)

ROOT = "https://gpu-gateway.example.test/eaios"
TOKEN = "service-token-for-tests-only"


def settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "DATABASE_URL": "postgresql+psycopg://x@localhost/none",
        "REDIS_URL": "redis://localhost:6379/0",
        "QDRANT_URL": "http://localhost:6333",
        "S3_ENDPOINT_URL": "http://localhost:8333",
        "JWT_SECRET": "unit-test-secret-unit-test-secret-0000",
        "LLM_BASE_URL": ROOT,
        "MODEL_GATEWAY_TOKEN": TOKEN,
        "MODEL_READ_TIMEOUT_SECONDS": 2,
    }
    values.update(overrides)
    return Settings(**values)


def sse(chunks: list[dict[str, Any]]) -> bytes:
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return body.encode()


def chunk(text: str | None = None, finish: str | None = None) -> dict[str, Any]:
    delta = {"content": text} if text is not None else {}
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


HEALTH = {
    "models": {
        "chat": {
            "model": "Qwen/Qwen3-8B-AWQ",
            "revision": "4da05a8edb55c6046cce958586c33b61da07bb79",
        },
        "embed": {"model": "BAAI/bge-m3", "revision": "5617a9f61b028005a4858fdac845db406aefb181"},
        "checker": {
            "model": "MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli",
            "revision": "6f5cf0a2b59cabb106aca4c287eed12e357e90eb",
        },
    },
    "engine": {"gpu_memory_utilization": 0.75, "max_model_len": 4096},
}


EMBED = {"model": "BAAI/bge-m3", "revision": "5617a9f61b028005a4858fdac845db406aefb181"}


def client_with(
    handler: Callable[[httpx.Request], httpx.Response], **kw: Any
) -> GatewayModelClient:
    return GatewayModelClient(settings(**kw), transport=httpx.MockTransport(handler))


def test_routes_are_composed_from_root_and_explicit_paths() -> None:
    seen: list[tuple[str, str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url), request.headers.get("authorization")))
        path = request.url.path
        if path.endswith("/chat/completions"):
            return httpx.Response(200, content=sse([chunk("hi"), chunk(finish="stop")]))
        if path.endswith("/embeddings"):
            return httpx.Response(200, json={**EMBED, "data": [{"embedding": [0.5] * 1024}]})
        if path.endswith("/check"):
            body = json.loads(request.content)
            assert body["pairs"] == [{"premise": "p", "hypothesis": "h"}]
            return httpx.Response(
                200, json={"results": [{"entailment": 0.9, "neutral": 0.05, "contradiction": 0.05}]}
            )
        return httpx.Response(200, json=HEALTH)

    client = client_with(handler)
    assert client.chat([{"role": "user", "content": "x"}], purpose="sql", max_tokens=5).text == "hi"
    assert client.embed(["q"]) == [[0.5] * 1024]
    assert client.check([("p", "h")])[0].entailment == 0.9
    client.served_models()
    assert [u for _, u, _ in seen] == [
        f"{ROOT}/v1/chat/completions",
        f"{ROOT}/v1/embeddings",
        f"{ROOT}/check",
        f"{ROOT}/health",
    ]
    assert {auth for _, _, auth in seen} == {f"Bearer {TOKEN}"}


def test_chat_request_disables_thinking_and_streams() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, content=sse([chunk("a"), chunk("b", "stop")]))

    result = client_with(handler).chat(
        [{"role": "user", "content": "x"}], purpose="sql", max_tokens=7
    )
    assert result.text == "ab" and result.finish_reason == "stop"
    assert captured["stream"] is True and captured["max_tokens"] == 7
    assert captured["chat_template_kwargs"] == {"enable_thinking": False}
    assert captured["model"] == "Qwen/Qwen3-8B-AWQ" and captured["temperature"] == 0.0


def test_root_with_v1_is_rejected() -> None:
    with pytest.raises(ValueError, match="trailing /v1"):
        settings(LLM_BASE_URL="https://gateway.example.test/v1")


def test_unconfigured_gateway_fails_typed() -> None:
    client = build_model_client(settings(LLM_BASE_URL="", MODEL_GATEWAY_TOKEN=None))
    assert isinstance(client, UnconfiguredModelClient)
    with pytest.raises(GatewayNotConfigured):
        client.chat([], purpose="sql", max_tokens=1)
    with pytest.raises(GatewayNotConfigured):
        client.check([("a", "b")])


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, GatewayAuthError),
        (403, GatewayAuthError),
        (502, GatewayUnavailable),
        (503, GatewayUnavailable),
        (404, GatewayUnavailable),
        (400, GatewayProtocolError),
    ],
)
def test_http_status_is_typed(status: int, error: type[Exception]) -> None:
    client = client_with(lambda _: httpx.Response(status, json={}))
    with pytest.raises(error):
        client.check([("a", "b")])
    with pytest.raises(error):
        client.chat([{"role": "user", "content": "x"}], purpose="report", max_tokens=1)


def test_transport_failures_are_typed() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(GatewayUnavailable):
        client_with(refuse).check([("a", "b")])
    with pytest.raises(GatewayTimeout):
        client_with(slow).chat([{"role": "user", "content": "x"}], purpose="sql", max_tokens=1)


@pytest.mark.parametrize(
    "body",
    [
        b"data: not-json\n\n",
        sse([{"error": {"message": "CUDA out of memory"}}]),
        sse([chunk("partial")]),  # stream ends without finish_reason
    ],
)
def test_malformed_or_failed_streams_raise(body: bytes) -> None:
    client = client_with(lambda _: httpx.Response(200, content=body))
    with pytest.raises((GatewayProtocolError, GatewayUnavailable)):
        client.chat([{"role": "user", "content": "x"}], purpose="sql", max_tokens=5)


def _json_handler(body: Any) -> Callable[[httpx.Request], httpx.Response]:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    return handler


def test_malformed_check_payloads_raise() -> None:
    payloads: list[dict[str, Any]] = [
        {"results": [{"entailment": "x"}]},
        {"nope": 1},
        {"results": []},
    ]
    for payload in payloads:
        with pytest.raises(GatewayProtocolError):
            client_with(_json_handler(payload)).check([("a", "b")])


class _SlowStream(httpx.SyncByteStream):
    """Streams chunks forever; the user cancels after a few have arrived."""

    def __init__(self, closed: threading.Event, token: CancelToken) -> None:
        self.closed = closed
        self.token = token
        self.sent = 0

    def __iter__(self) -> Iterator[bytes]:
        for i in range(10_000):
            self.sent += 1
            if self.sent == 5:
                self.token.cancel()
            yield f"data: {json.dumps(chunk(str(i)))}\n\n".encode()

    def close(self) -> None:
        self.closed.set()


def test_cancellation_closes_the_stream_mid_generation() -> None:
    closed = threading.Event()
    token = CancelToken()
    stream = _SlowStream(closed, token)
    client = client_with(lambda _: httpx.Response(200, stream=stream))
    with pytest.raises(InferenceCancelled):
        client.chat(
            [{"role": "user", "content": "x"}], purpose="report", max_tokens=5, cancel=token
        )
    assert closed.is_set(), "the HTTP stream must be closed so vLLM aborts the request"
    assert stream.sent < 50


def test_served_revisions_must_match_the_pinned_configuration() -> None:
    assert client_with(_json_handler(HEALTH)).served_models().raw == HEALTH
    changes: list[tuple[str, str, Any]] = [
        ("chat", "revision", "0" * 40),
        ("checker", "model", "other/checker"),
        ("engine", "gpu_memory_utilization", 0.85),
        ("engine", "max_model_len", 8192),
    ]
    for section, key, value in changes:
        health = json.loads(json.dumps(HEALTH))
        target = health["engine"] if section == "engine" else health["models"][section]
        target[key] = value
        with pytest.raises(GatewayRevisionMismatch):
            client_with(_json_handler(health)).served_models()


def test_fake_client_is_labelled_and_scriptable() -> None:
    fake = FakeModelClient({"sql": [GatewayUnavailable("down"), '{"sql": "SELECT 1"}']})
    assert fake.mode.value == "fake" and "FAKE INFERENCE" in fake.describe()["label"]
    with pytest.raises(GatewayUnavailable):
        fake.chat([{"role": "user", "content": "x"}], purpose="sql", max_tokens=1)
    assert fake.chat([{"role": "user", "content": "x"}], purpose="sql", max_tokens=1).text == (
        '{"sql": "SELECT 1"}'
    )


def test_redirects_are_refused_on_token_requests() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(307, headers={"location": "https://elsewhere.example/steal"})

    client = client_with(handler)
    with pytest.raises(GatewayProtocolError):
        client.served_models()
    with pytest.raises(GatewayProtocolError):
        client.chat([{"role": "user", "content": "x"}], purpose="general", max_tokens=5)
    with pytest.raises(GatewayProtocolError):
        client.ready()
    assert all("elsewhere" not in u for u in seen)  # the redirect target was never contacted


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("https://gateway.example.org", True),
        ("http://127.0.0.1:8100", True),
        ("http://localhost:8100", True),
        ("http://172.19.0.1:18100", True),  # private network (container bridge)
        ("http://gateway.example.org", False),  # external host over plain HTTP
        ("http://8.8.8.8:8100", False),
        ("https://user:pw@gateway.example.org", False),
        ("https://gateway.example.org/?x=1", False),
    ],
)
def test_external_gateway_urls_must_use_https(url: str, ok: bool) -> None:
    if ok:
        assert settings(LLM_BASE_URL=url).model_gateway_url == url
    else:
        with pytest.raises(ValueError):
            settings(LLM_BASE_URL=url)


# -- embedding identity (remediation PR 8) ----------------------------------------------


class EmbeddingGateway:
    """Answers like the gateway; ``change`` edits the response body of batch ``at``."""

    def __init__(self, change: Callable[[dict[str, Any]], Any] | None = None, at: int = 0) -> None:
        self.change = change
        self.at = at
        self.batches: list[int] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sent = json.loads(request.content)
        data: list[dict[str, Any]] = []
        for i, text in enumerate(sent["input"]):
            item: dict[str, Any] = {"index": i, "embedding": [float(len(text))] * 1024}
            if sent.get("return_sparse"):
                item["sparse"] = {"indices": [len(text)], "values": [0.5]}
            data.append(item)
        body: Any = {"object": "list", **EMBED, "data": data}
        if self.change is not None and len(self.batches) == self.at:
            body = self.change(body)
        self.batches.append(len(sent["input"]))
        # json.dumps, unlike httpx, also writes NaN and Infinity, as a faulty server could.
        return httpx.Response(200, content=json.dumps(body).encode())


TEXTS = ["x" * (i + 1) for i in range(70)]  # three batches of at most 32


def _without(*keys: str) -> Callable[[dict[str, Any]], Any]:
    return lambda body: {k: v for k, v in body.items() if k not in keys}


def _with(**values: Any) -> Callable[[dict[str, Any]], Any]:
    return lambda body: {**body, **values}


@pytest.mark.parametrize("method", ["embed", "embed_text"])
def test_matching_embeddings_are_returned_in_order_across_batches(method: str) -> None:
    gateway = EmbeddingGateway()
    vectors = getattr(client_with(gateway), method)(TEXTS)
    dense = [v.dense if method == "embed_text" else v for v in vectors]
    assert [d[0] for d in dense] == [float(len(t)) for t in TEXTS]
    assert gateway.batches == [32, 32, 6]


@pytest.mark.parametrize("method", ["embed", "embed_text"])
@pytest.mark.parametrize("at", [0, 2])
@pytest.mark.parametrize(
    "change",
    [
        _with(model="other/embedder"),
        _with(revision="0" * 40),
        _with(revision="5617a9f"),  # an abbreviation is not the pinned revision
        _with(revision="main"),
        _with(revision=["5617a9f61b028005a4858fdac845db406aefb181"]),
        _without("model"),
        _without("revision"),  # a gateway from before this contract
        _without("model", "revision"),
        _with(revision=None),
        # Wrong identity and wrong shape: the identity is the diagnosis.
        _with(revision="0" * 40, data=[{"embedding": [0.1]}]),
    ],
)
def test_vectors_of_another_embedder_are_never_returned(
    method: str, at: int, change: Callable[[dict[str, Any]], Any]
) -> None:
    """The vectors have the right size, so only the stated identity tells them apart. A
    mismatch in the last batch discards the earlier ones too."""

    gateway = EmbeddingGateway(change, at)
    with pytest.raises(GatewayRevisionMismatch) as caught:
        getattr(client_with(gateway), method)(TEXTS)
    assert caught.value.code == "revision_mismatch"
    assert len(gateway.batches) == at + 1  # nothing more is sent


def test_absent_and_different_identity_are_told_apart() -> None:
    with pytest.raises(GatewayRevisionMismatch, match="does not state its model and revision"):
        client_with(EmbeddingGateway(_without("revision"))).embed_text(["a"])
    with pytest.raises(GatewayRevisionMismatch, match="is not BAAI/bge-m3@5617a9f61b02"):
        client_with(EmbeddingGateway(_with(revision="0" * 40))).embed_text(["a"])


@pytest.mark.parametrize("method", ["embed", "embed_text"])
@pytest.mark.parametrize(
    "change",
    [
        lambda body: [body],
        lambda body: None,
        _without("data"),
        _with(data={"0": {}}),
        _with(data=[]),
        _with(data=["vector"]),
        _with(data=[{"index": 0}]),
        _with(data=[{"embedding": ["x"] * 1024, "sparse": {"indices": [], "values": []}}]),
        _with(data=[{"embedding": [0.5] * 256, "sparse": {"indices": [], "values": []}}]),
    ],
)
def test_malformed_embeddings_are_protocol_errors(
    method: str, change: Callable[[dict[str, Any]], Any]
) -> None:
    with pytest.raises(GatewayProtocolError) as caught:
        getattr(client_with(EmbeddingGateway(change)), method)(["a"])
    assert caught.value.code == "protocol_error"


BAD_NUMBERS: list[Any] = [
    True,
    "0.5",
    None,
    [0.5],
    float("nan"),
    float("inf"),
    float("-inf"),
    1e39,  # finite, but infinite as float32
    10**400,
]


def _damage(**fields: Any) -> Callable[[dict[str, Any]], Any]:
    """Correct identity; the last vector of the batch has other fields."""

    return lambda body: {**body, "data": [*body["data"][:-1], {**body["data"][-1], **fields}]}


@pytest.mark.parametrize("at", [0, 2])
@pytest.mark.parametrize("method", ["embed", "embed_text"])
@pytest.mark.parametrize(
    "dense",
    [
        *[[0.5] * 1023 + [bad] for bad in BAD_NUMBERS],
        "1" * 1024,  # iterating it gives 1024 numeric strings
        {str(i): 0.5 for i in range(1024)},  # ... and this 1024 numeric keys
        None,
        0.5,
    ],
)
def test_dense_vectors_must_be_arrays_of_finite_numbers(method: str, dense: Any, at: int) -> None:
    gateway = EmbeddingGateway(_damage(embedding=dense), at)
    with pytest.raises(GatewayProtocolError, match="malformed embeddings"):
        getattr(client_with(gateway), method)(TEXTS)
    assert len(gateway.batches) == at + 1


@pytest.mark.parametrize("at", [0, 2])
@pytest.mark.parametrize(
    "sparse",
    [
        None,
        [],
        "sparse",
        {"indices": [1]},
        {"values": [0.5]},
        {"indices": [1], "values": []},
        {"indices": "12", "values": [0.5, 0.5]},
        {"indices": {"1": 0}, "values": [0.5]},
        {"indices": [1, 2], "values": "12"},
        {"indices": [1], "values": {"1": 0}},
        *[{"indices": [1], "values": [bad]} for bad in BAD_NUMBERS],
        *[{"indices": [bad], "values": [0.5]} for bad in (*BAD_NUMBERS, 1.0, 1.5, -1, 2**32)],
        {"indices": [1, 1], "values": [0.5, 0.25]},
    ],
)
def test_sparse_weights_must_be_arrays_of_valid_numbers(sparse: Any, at: int) -> None:
    gateway = EmbeddingGateway(_damage(sparse=sparse), at)
    with pytest.raises(GatewayProtocolError, match="malformed embeddings"):
        client_with(gateway).embed_text(TEXTS)
    assert len(gateway.batches) == at + 1


def test_identity_is_reported_before_malformed_vectors() -> None:
    for identity in (_with(revision="0" * 40), _without("revision")):
        gateway = EmbeddingGateway(
            lambda body, edit=identity: edit(_damage(embedding="1" * 1024)(body))  # type: ignore[misc]
        )
        with pytest.raises(GatewayRevisionMismatch):
            client_with(gateway).embed_text(["a"])


def test_integer_components_are_numbers() -> None:
    sparse = {"indices": [0, 2**32 - 1], "values": [1, 0.5]}
    gateway = EmbeddingGateway(_damage(embedding=[1] * 1024, sparse=sparse))
    (vector,) = client_with(gateway).embed_text(["a"])
    assert vector.dense == [1.0] * 1024 and vector.sparse == {0: 1.0, 2**32 - 1: 0.5}


def test_refused_requests_keep_the_gateway_error_code() -> None:
    def refuse(code: Any) -> GatewayModelClient:
        return client_with(lambda _: httpx.Response(400, json={"error": {"code": code}}))

    def chat(client: GatewayModelClient) -> Any:
        return client.chat([{"role": "user", "content": "x"}], purpose="sql", max_tokens=1)

    calls: list[Callable[[GatewayModelClient], Any]] = [
        chat,
        lambda c: c.check([("a", "b")]),
        lambda c: c.embed(["a"]),
        lambda c: c.embed_text(["a"]),
    ]
    for call in calls:
        with pytest.raises(GatewayRevisionMismatch):
            call(refuse("model_mismatch"))
        with pytest.raises(GatewayProtocolError) as caught:
            call(refuse("invalid_json"))
        assert caught.value.detail == "400 invalid_json"
        with pytest.raises(GatewayProtocolError) as caught:
            call(refuse("<b>free text</b>"))  # only plain codes are repeated
        assert caught.value.detail == "400"


def test_a_connection_that_cannot_be_opened_is_tried_again_with_a_fresh_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Docker's resolver sometimes answers with addresses the container cannot reach
    (IPv6 only, without IPv6). The next lookup usually works, so the call must not fail."""

    import socket
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Checker(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps(
                {"results": [{"entailment": 0.9, "neutral": 0.05, "contradiction": 0.05}]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Checker)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))  # bound, never listening: connecting to it is refused
    real_lookup = socket.getaddrinfo
    lookups: list[int] = []

    def flaky_lookup(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        lookups.append(port)
        if len(lookups) == 1:
            return real_lookup(host, closed.getsockname()[1], *args, **kwargs)
        return real_lookup(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", flaky_lookup)
    try:
        client = GatewayModelClient(
            settings(LLM_BASE_URL=f"http://127.0.0.1:{server.server_address[1]}")
        )
        [result] = client.check([("premise", "hypothesis")])
    finally:
        server.shutdown()
        closed.close()
    assert result.entailment == 0.9
    assert len(lookups) == 2
