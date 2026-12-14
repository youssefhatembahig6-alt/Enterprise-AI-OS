"""Backend client against the real Colab gateway app, with stub models (CPU only).

Proves the HTTP contract end to end: one root URL, explicit routes, service auth,
streamed chat relay, checker and embedder payloads, health revisions, refusal of
over-long checker inputs instead of truncation, client errors for malformed requests, and
the embedding identity on every response.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.reporting.model_client import (
    GatewayAuthError,
    GatewayChatServerDown,
    GatewayModelClient,
    GatewayProtocolError,
    GatewayRevisionMismatch,
    GatewayUnavailable,
)

GATEWAY_FILE = Path(__file__).resolve().parents[3] / "ml" / "model-gateway" / "gateway.py"
pytestmark = pytest.mark.skipif(not GATEWAY_FILE.exists(), reason="ml/ not in this build")
ROOT = "https://colab-gateway.example.test"
TOKEN = "gateway-token-for-tests-0000"


def load_gateway() -> ModuleType:
    spec = importlib.util.spec_from_file_location("eaios_model_gateway", GATEWAY_FILE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


class StubEmbedder:
    def encode(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(t)), *[0.0] * 1023] for t in texts]

    def encode_with_sparse(self, texts: list[str]) -> list[tuple[list[float], dict[int, float]]]:
        return [([0.5] * 1024, {7: 0.25, len(t): 1.5}) for t in texts]


class StubChecker:
    def score(self, premise: str, hypothesis: str) -> dict[str, Any]:
        if len(hypothesis) > 300:
            return {"status": "over_token_limit", "tokens": 700}
        entail = 0.95 if hypothesis in premise else 0.1
        return {
            "status": "ok",
            "tokens": 40,
            "probs": {"entailment": entail, "neutral": 0.0, "contradiction": 1 - entail},
        }


VLLM = {"up": True}  # the stub chat server's state (tests switch it off and on)


def vllm_stub(request: httpx.Request) -> httpx.Response:
    assert request.headers["authorization"] == "Bearer vllm-local-key"
    if not VLLM["up"]:
        raise httpx.ConnectError("vLLM is down", request=request)
    if request.method == "GET" and request.url.path == "/health":
        return httpx.Response(200)
    if request.method == "GET" and request.url.path == "/v1/models":
        return httpx.Response(
            200, json={"data": [{"id": "Qwen/Qwen3-8B-AWQ", "root": "/models/qwen"}]}
        )
    body = json.loads(request.content)
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    chunks = [
        {"choices": [{"delta": {"content": '{"sql": '}, "finish_reason": None}]},
        {"choices": [{"delta": {"content": '"SELECT 1"}'}, "finish_reason": "stop"}]},
    ]
    payload = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(
        200, content=payload.encode(), headers={"content-type": "text/event-stream"}
    )


@pytest.fixture
def gateway_client() -> Any:
    VLLM["up"] = True
    gateway = load_gateway()
    app = gateway.create_app(
        gateway.GatewayConfig(token=TOKEN, vllm_api_key="vllm-local-key"),
        embedder=StubEmbedder(),
        checker=StubChecker(),
        transport=httpx.MockTransport(vllm_stub),
    )
    with TestClient(app, base_url=ROOT) as client:
        yield gateway, client


def asgi_transport(test_client: TestClient) -> httpx.MockTransport:
    """Send the backend's httpx requests to the gateway app. TestClient's own transport
    speaks httpx2 (Starlette 1.x), which an httpx client cannot use."""

    def forward(request: httpx.Request) -> httpx.Response:
        reply = test_client.request(
            request.method,
            str(request.url),
            content=request.content,
            headers=dict(request.headers),
            follow_redirects=False,
        )
        return httpx.Response(reply.status_code, headers=dict(reply.headers), content=reply.content)

    return httpx.MockTransport(forward)


def backend_client(test_client: TestClient, token: str = TOKEN) -> GatewayModelClient:
    settings = Settings(
        DATABASE_URL="postgresql+psycopg://x@localhost/none",
        REDIS_URL="redis://localhost:6379/0",
        QDRANT_URL="http://localhost:6333",
        S3_ENDPOINT_URL="http://localhost:8333",
        JWT_SECRET="unit-test-secret-unit-test-secret-0000",
        LLM_BASE_URL=ROOT,
        MODEL_GATEWAY_TOKEN=token,
    )
    return GatewayModelClient(settings, transport=asgi_transport(test_client))


def test_backend_and_gateway_agree_on_every_route(gateway_client: Any) -> None:
    gateway, client = gateway_client
    model = backend_client(client)
    served = model.served_models().raw
    assert served["models"]["chat"] == gateway.PINNED["chat"]
    assert served["engine"]["gpu_memory_utilization"] == 0.75
    assert served["engine"]["max_model_len"] == 4096
    chat = model.chat([{"role": "user", "content": "q"}], purpose="sql", max_tokens=20)
    assert chat.text == '{"sql": "SELECT 1"}' and chat.finish_reason == "stop"
    scores = model.check([("Net sales were USD 1.00.", "Net sales were USD 1.00.")])
    assert scores[0].entailment == 0.95
    assert model.embed(["abc"]) == [[3.0, *[0.0] * 1023]]


def test_gateway_requires_the_service_token(gateway_client: Any) -> None:
    _, client = gateway_client
    with pytest.raises(GatewayAuthError):
        backend_client(client, token="wrong-token-wrong-token-00").check([("a", "b")])
    assert client.get("/health").status_code == 200  # health is public, no content
    assert client.post("/check", json={"pairs": []}).status_code == 401


def test_over_long_checker_input_is_refused_not_truncated(gateway_client: Any) -> None:
    _, client = gateway_client
    with pytest.raises(GatewayProtocolError):
        backend_client(client).check([("premise", "x" * 400)])


def test_vllm_command_uses_the_measured_configuration() -> None:
    gateway = load_gateway()
    command = gateway.vllm_command("/models/qwen", 8000, "key")
    joined = " ".join(command)
    for flag in (
        "--gpu-memory-utilization 0.75",
        "--max-model-len 4096",
        "--max-num-seqs 8",
        "--quantization awq",
        "--dtype half",
        "--host 127.0.0.1",
    ):
        assert flag in joined


def test_hybrid_embeddings_round_trip(gateway_client: Any) -> None:
    _, client = gateway_client
    vectors = backend_client(client).embed_text(["abc", "hello"])
    assert len(vectors) == 2 and len(vectors[0].dense) == 1024
    assert vectors[0].sparse == {7: 0.25, 3: 1.5}
    assert vectors[1].sparse == {7: 0.25, 5: 1.5}


class StubParser:
    info: ClassVar[dict[str, str]] = {"model": "docling", "version": "stub"}

    def __init__(self) -> None:
        self.seen: list[tuple[str, bytes]] = []

    def parse(self, filename: str, data: bytes) -> dict[str, Any]:
        self.seen.append((filename, data))
        return {
            "parser": "docling-stub",
            "elements": [
                {"type": "heading", "text": "Results", "page": 1, "heading_path": ["Results"]},
                {
                    "type": "table",
                    "text": "Region | Net\nEMEA | 1.0",
                    "page": 1,
                    "heading_path": ["Results"],
                    "header_end": 12,
                },
            ],
            "notes": {"docling_version": "stub"},
        }


def test_docling_parse_route_feeds_the_backend_parser() -> None:
    from app.documents.parsers import parse

    gateway = load_gateway()
    stub = StubParser()
    app = gateway.create_app(
        gateway.GatewayConfig(token=TOKEN), embedder=None, checker=None, parser=stub
    )
    pdf = b"%PDF-1.4\n" + b"x" * (400 * 1024)  # larger than the 256 KB JSON route limit
    with TestClient(app, base_url=ROOT) as client:
        model = backend_client(client)
        assert model.served_models().raw["models"]["parser"]["model"] == "docling"
        doc = parse("report.pdf", pdf, docling=model.parse_document)
        assert client.post("/parse", json={}).status_code == 401
    assert stub.seen == [("report.pdf", pdf)]
    assert doc.parser == "docling-stub"
    assert doc.text == "Results\n\nRegion | Net\nEMEA | 1.0"
    table = doc.elements[1]
    assert doc.text[table.start : table.end].startswith("Region | Net")
    assert table.element.header_end == 12


def test_gateway_without_docling_triggers_the_documented_fallback() -> None:
    from app.documents.parsers import DoclingUnavailable

    gateway = load_gateway()
    app = gateway.create_app(gateway.GatewayConfig(token=TOKEN), embedder=None, checker=None)
    with TestClient(app, base_url=ROOT) as client:
        response = client.post(
            "/parse",
            json={"filename": "a.pdf", "content_base64": "JVBERg=="},
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "parser_not_loaded"
        with pytest.raises(Exception) as caught:
            backend_client(client).parse_document("a.pdf", b"%PDF-1.4")
    assert not isinstance(caught.value, DoclingUnavailable)  # ingestion maps it


def test_docling_subprocess_runs_the_worker_in_its_own_interpreter(tmp_path: Path) -> None:
    gateway = load_gateway()
    worker = tmp_path / "worker.py"
    worker.write_text(
        "import json, sys\n"
        "data = open(sys.argv[1], 'rb').read()\n"
        "json.dump({'parser': 'docling-x', 'elements': [], 'notes': {'size': len(data)}},"
        " sys.stdout)\n"
    )
    runner = gateway.DoclingSubprocess.__new__(gateway.DoclingSubprocess)
    runner._python, runner._timeout, runner._worker = sys.executable, 30.0, str(worker)
    assert runner.parse("x.pdf", b"12345")["notes"] == {"size": 5}
    worker.write_text("import sys\nsys.exit('boom')\n")
    with pytest.raises(gateway.ParseError, match="boom"):
        runner.parse("x.pdf", b"1")


def test_ready_asks_the_chat_server_behind_the_gateway(gateway_client: Any) -> None:
    gateway, client = gateway_client
    backend = backend_client(client)
    ready = backend.ready()
    assert ready["chat"] == {**gateway.PINNED["chat"], "ready": True}
    # /ready carries the bearer token requirement; /health does not.
    assert client.get("/ready").status_code == 401
    with pytest.raises(GatewayAuthError):
        backend_client(client, token="wrong-token-0000000000").ready()


def test_qwen_down_while_gateway_up_is_not_ready_and_recovers(gateway_client: Any) -> None:
    _, client = gateway_client
    backend = backend_client(client)
    VLLM["up"] = False  # only the chat server stops; the gateway process keeps running
    assert client.get("/health").status_code == 200
    backend.served_models()  # the public health view still looks fine
    with pytest.raises(GatewayChatServerDown) as stopped:
        backend.ready()
    assert stopped.value.detail == "chat_server_unreachable"
    VLLM["up"] = True
    assert backend.ready()["chat"]["ready"] is True


# -- request validation (remediation PR 8) ----------------------------------------------

AUTH = {"Authorization": f"Bearer {TOKEN}"}
CHAT_MODEL = "Qwen/Qwen3-8B-AWQ"
POST_ROUTES = [
    "/v1/chat/completions",
    "/v1/embeddings",
    "/check",
    "/parse",
    "/v1/audio/transcriptions",
]


class Untouched:
    """Stands in for every model: a refused request must not reach one."""

    info: ClassVar[dict[str, str]] = {"model": "docling", "version": "stub"}

    def _fail(self, *_: Any) -> Any:
        raise AssertionError("a refused request reached a model")

    encode = encode_with_sparse = score = parse = transcribe = _fail


@pytest.fixture
def strict_gateway() -> Any:
    """All capabilities loaded; any call into a model or vLLM fails the test."""

    gateway = load_gateway()
    stub = Untouched()
    app = gateway.create_app(
        gateway.GatewayConfig(token=TOKEN),
        embedder=stub,
        checker=stub,
        parser=stub,
        transcriber=stub,
        transport=httpx.MockTransport(stub._fail),
    )
    with TestClient(app, base_url=ROOT) as client:
        yield client


def refused(client: TestClient, route: str, body: Any) -> str:
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    response = client.post(route, content=content, headers=AUTH)
    assert response.status_code == 400, response.text
    payload = response.json()
    assert set(payload) == {"error"} and set(payload["error"]) == {"code"}
    return str(payload["error"]["code"])


@pytest.mark.parametrize("route", POST_ROUTES)
@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"{",
        b"model=x",
        b"\xff\xfe{}",  # not decodable
        b'{"x": NaN}',
        b'{"x": 1e999}',  # parses to infinity
        b'{"x": "\\ud800"}',  # lone surrogate: no tokenizer takes it
        b"[" * 100_000,
    ],
)
def test_malformed_json_is_a_client_error(strict_gateway: Any, route: str, content: bytes) -> None:
    assert refused(strict_gateway, route, content) == "invalid_json"


@pytest.mark.parametrize("route", POST_ROUTES)
@pytest.mark.parametrize("body", [None, True, 3, "text", [], [{"model": "x"}]])
def test_non_object_bodies_are_client_errors(strict_gateway: Any, route: str, body: Any) -> None:
    assert refused(strict_gateway, route, body) == "invalid_body"


@pytest.mark.parametrize("route", POST_ROUTES[:3])
@pytest.mark.parametrize("model", ["other/model", "", None, 5, ["BAAI/bge-m3"]])
def test_requests_for_another_model_are_refused(
    strict_gateway: Any, route: str, model: Any
) -> None:
    body = {
        "model": model,
        "stream": True,
        "messages": [{"role": "user", "content": "q"}],
        "input": ["a"],
        "pairs": [{"premise": "p", "hypothesis": "h"}],
    }
    assert refused(strict_gateway, route, body) == "model_mismatch"


@pytest.mark.parametrize(
    "pairs",
    [
        None,
        {},
        "pairs",
        [],
        [{"premise": "p", "hypothesis": "h"}] * 17,
        ["premise"],
        [None],
        [["p", "h"]],
        [{}],
        [{"premise": "p"}],
        [{"hypothesis": "h"}],
        [{"premise": None, "hypothesis": "h"}],
        [{"premise": "p", "hypothesis": 3}],
        [{"premise": ["p"], "hypothesis": "h"}],
        # A bad pair after a good one: nothing is scored.
        [{"premise": "p", "hypothesis": "h"}, {"premise": "p"}],
    ],
)
def test_invalid_checker_pairs_are_refused_before_scoring(strict_gateway: Any, pairs: Any) -> None:
    assert refused(strict_gateway, "/check", {"pairs": pairs}) == "invalid_pairs"


@pytest.mark.parametrize(
    ("route", "body", "code"),
    [
        ("/v1/embeddings", {}, "invalid_input"),
        ("/v1/embeddings", {"input": []}, "invalid_input"),
        ("/v1/embeddings", {"input": {"a": 1}}, "invalid_input"),
        ("/v1/embeddings", {"input": ["a", 3]}, "invalid_input"),
        ("/v1/embeddings", {"input": ["a", None]}, "invalid_input"),
        ("/v1/embeddings", {"input": ["a"] * 65}, "invalid_input"),
        ("/v1/embeddings", {"input": ["a"], "return_sparse": "yes"}, "invalid_input"),
        ("/v1/chat/completions", {"model": CHAT_MODEL}, "unsupported_request"),
        ("/v1/chat/completions", {"model": CHAT_MODEL, "stream": False}, "unsupported_request"),
        ("/v1/chat/completions", {"model": CHAT_MODEL, "stream": True}, "invalid_messages"),
        (
            "/v1/chat/completions",
            {"model": CHAT_MODEL, "stream": True, "messages": ["hi"]},
            "invalid_messages",
        ),
        (
            "/v1/chat/completions",
            {"model": CHAT_MODEL, "stream": True, "messages": [{"content": "hi"}]},
            "invalid_messages",
        ),
        *[
            (
                "/v1/chat/completions",
                {
                    "model": CHAT_MODEL,
                    "stream": True,
                    "messages": [{"role": "system", "content": "s"}, {"role": "user", **content}],
                },
                "invalid_messages",
            )
            for content in (
                {"content": 42},
                {"content": True},
                {"content": None},
                {"content": {"text": "hi"}},
                {"content": ["hi"]},
                {"content": [{"type": "text", "text": "hi"}]},
                {},
            )
        ],
        ("/parse", {}, "invalid_content"),
        ("/parse", {"content_base64": ""}, "invalid_content"),
        ("/parse", {"content_base64": 12}, "invalid_content"),
        ("/parse", {"content_base64": "not base64!"}, "invalid_content"),
        ("/parse", {"filename": ["a.pdf"], "content_base64": "JVBERg=="}, "invalid_filename"),
        ("/parse", {"filename": "a.p\0df", "content_base64": "JVBERg=="}, "invalid_filename"),
    ],
)
def test_invalid_fields_are_client_errors(
    strict_gateway: Any, route: str, body: Any, code: str
) -> None:
    assert refused(strict_gateway, route, body) == code


def test_auth_and_disabled_capabilities_come_before_the_body() -> None:
    gateway = load_gateway()
    app = gateway.create_app(gateway.GatewayConfig(token=TOKEN), embedder=None, checker=None)
    codes = {
        "/v1/embeddings": "embedder_not_loaded",
        "/check": "checker_not_loaded",
        "/parse": "parser_not_loaded",
        "/v1/audio/transcriptions": "speech_not_loaded",
    }
    with TestClient(app, base_url=ROOT) as client:
        for route in POST_ROUTES:
            denied = client.post(route, content=b"{")
            assert (denied.status_code, denied.json()["error"]["code"]) == (401, "unauthorized")
        for route, code in codes.items():
            off = client.post(route, content=b"{", headers=AUTH)
            assert (off.status_code, off.json()["error"]["code"]) == (503, code)


def test_valid_requests_on_all_six_routes() -> None:
    VLLM["up"] = True
    gateway = load_gateway()
    app = gateway.create_app(
        gateway.GatewayConfig(token=TOKEN, vllm_api_key="vllm-local-key"),
        embedder=StubEmbedder(),
        checker=StubChecker(),
        parser=StubParser(),
        transport=httpx.MockTransport(vllm_stub),
    )
    embed, checker = gateway.PINNED["embed"], gateway.PINNED["checker"]
    with TestClient(app, base_url=ROOT, headers=AUTH) as client:
        assert client.get("/health").json()["models"]["embed"] == embed
        assert client.get("/ready").json()["status"] == "ready"
        chat = client.post(
            "/v1/chat/completions",
            json={
                "model": CHAT_MODEL,
                "stream": True,
                "messages": [{"role": "user", "content": "q"}],
                "chat_template_kwargs": {"enable_thinking": False},
            },
        )
        assert chat.status_code == 200
        assert chat.headers["content-type"].startswith("text/event-stream")
        assert chat.text.endswith("data: [DONE]\n\n")
        # Requests without ``model`` and a single string input keep working.
        for body in (
            {"input": "abc"},
            {"model": embed["model"], "input": ["abc"], "return_sparse": False},
            {"model": embed["model"], "input": ["abc"], "return_sparse": True},
        ):
            vectors = client.post("/v1/embeddings", json=body).json()
            assert (vectors["model"], vectors["revision"]) == (embed["model"], embed["revision"])
            assert vectors["object"] == "list" and vectors["data"][0]["index"] == 0
            assert ("sparse" in vectors["data"][0]) is body.get("return_sparse", False)
        for extra in ({}, {"model": checker["model"]}):
            scored = client.post(
                "/check", json={"pairs": [{"premise": "p", "hypothesis": "p"}], **extra}
            ).json()
            assert (scored["model"], scored["revision"]) == (checker["model"], checker["revision"])
            assert scored["results"][0]["entailment"] == 0.95
        for extra in ({}, {"filename": None}, {"filename": "a.pdf"}):
            parsed = client.post("/parse", json={"content_base64": "JVBERg==", **extra})
            assert parsed.json()["parser"] == "docling-stub"


@pytest.mark.parametrize(
    "served",
    [
        {"model": "BAAI/bge-m3", "revision": "0" * 40},
        {"model": "other/bge-m3", "revision": "5617a9f61b028005a4858fdac845db406aefb181"},
    ],
)
def test_backend_refuses_a_gateway_serving_another_embedder(served: dict[str, str]) -> None:
    """Same vector size. The gateway itself refuses another model name; another revision
    of the same model is visible only in its response."""

    gateway = load_gateway()
    config = gateway.GatewayConfig(token=TOKEN, served={**gateway.PINNED, "embed": served})
    app = gateway.create_app(config, embedder=StubEmbedder(), checker=None)
    with TestClient(app, base_url=ROOT) as client:
        for call in (backend_client(client).embed, backend_client(client).embed_text):
            with pytest.raises(GatewayRevisionMismatch):
                call(["abc"])


def test_numeric_chat_content_is_refused_without_an_upstream_call() -> None:
    gateway = load_gateway()
    upstream: list[str] = []

    def vllm(request: httpx.Request) -> httpx.Response:
        upstream.append(request.url.path)
        return vllm_stub(request)

    app = gateway.create_app(
        gateway.GatewayConfig(token=TOKEN, vllm_api_key="vllm-local-key"),
        embedder=None,
        checker=None,
        transport=httpx.MockTransport(vllm),
    )
    VLLM["up"] = True
    with TestClient(app, base_url=ROOT) as client:
        body = {
            "model": CHAT_MODEL,
            "stream": True,
            "messages": [{"role": "user", "content": 42}],
            "chat_template_kwargs": {"enable_thinking": False},
        }
        assert refused(client, "/v1/chat/completions", body) == "invalid_messages"
        assert upstream == []
        # The same request with text is relayed as before.
        body["messages"] = [{"role": "user", "content": "42"}]
        valid = client.post("/v1/chat/completions", json=body, headers=AUTH)
        assert valid.status_code == 200 and valid.text.endswith("data: [DONE]\n\n")
        assert upstream == ["/v1/chat/completions"]


def test_a_check_survives_one_brief_tunnel_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.reporting.model_client.RETRY_PAUSE_SECONDS", 0)
    script: list[int | Exception] = []
    calls = 0

    def tunnel(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        step = script.pop(0)
        if isinstance(step, Exception):
            raise step
        return httpx.Response(step, json={"chat": {"ready": False}})

    settings = Settings(
        DATABASE_URL="postgresql+psycopg://x@localhost/none",
        REDIS_URL="redis://localhost:6379/0",
        QDRANT_URL="http://localhost:6333",
        S3_ENDPOINT_URL="http://localhost:8333",
        JWT_SECRET="unit-test-secret-that-is-long-enough-000",
        MODEL_MODE="gateway",
        LLM_BASE_URL=ROOT,
        MODEL_GATEWAY_TOKEN=TOKEN,
    )
    client = GatewayModelClient(settings, transport=httpx.MockTransport(tunnel))
    dropped = httpx.RemoteProtocolError("Server disconnected")
    cases: list[tuple[list[int | Exception], type[Exception], int]] = [
        ([dropped, 200], GatewayChatServerDown, 2),  # the second answer is the one used
        ([502, 200], GatewayChatServerDown, 2),
        ([dropped, dropped], GatewayUnavailable, 2),  # really gone
        ([401], GatewayAuthError, 1),  # an answer is never asked for twice
        ([503], GatewayChatServerDown, 1),
    ]
    for steps, expected, count in cases:
        script[:], calls = steps, 0
        with pytest.raises(expected):
            client.ready()
        assert calls == count


# --- voice questions (Whisper) ------------------------------------------------------------


def wav_bytes(seconds: float, *, rate: int = 16_000, channels: int = 1, width: int = 2) -> bytes:
    import io
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(width)
        out.setframerate(rate)
        out.writeframes(b"\x01\x00" * int(seconds * rate) * channels * (width // 2 or 1))
    return buffer.getvalue()


def b64(data: bytes) -> str:
    import base64

    return base64.b64encode(data).decode()


class StubTranscriber:
    def __init__(self, language: str = "ar") -> None:
        self.language = language
        self.seen: list[tuple[int, tuple[str, ...]]] = []

    def transcribe(self, pcm16: bytes, languages: tuple[str, ...]) -> dict[str, Any]:
        self.seen.append((len(pcm16), languages))
        text = "ما هي سياسة المصروفات؟" if self.language == "ar" else "What is the expense policy?"
        return {"text": f"  {text} ", "language": self.language}


def speech_gateway(transcriber: Any) -> Any:
    gateway = load_gateway()
    app = gateway.create_app(
        gateway.GatewayConfig(token=TOKEN), embedder=None, checker=None, transcriber=transcriber
    )
    return gateway, app


@pytest.mark.parametrize("language", ["en", "ar"])
def test_backend_transcribes_english_and_arabic_through_the_gateway(language: str) -> None:
    stub = StubTranscriber(language)
    gateway, app = speech_gateway(stub)
    with TestClient(app, base_url=ROOT) as client:
        assert client.get("/health").json()["models"]["speech"] == gateway.PINNED["speech"]
        heard = backend_client(client).transcribe(wav_bytes(2.0))
    assert heard.language == language and heard.text == heard.text.strip() and heard.text
    # Only English and Arabic are offered to the model; 2 s of 16 kHz 16-bit samples.
    assert stub.seen == [(64_000, ("en", "ar"))]


def test_backend_pins_the_whisper_model_it_expects() -> None:
    gateway = load_gateway()
    assert gateway.PINNED["speech"] == {
        "model": "openai/whisper-large-v3-turbo",
        "revision": "41f01f3fe87f28c78e2fbf8b568835947dd65ed9",
    }
    fields = Settings.model_fields
    assert fields["model_speech_name"].default == gateway.PINNED["speech"]["model"]
    assert fields["model_speech_revision"].default == gateway.PINNED["speech"]["revision"]


def test_backend_refuses_another_speech_revision() -> None:
    gateway = load_gateway()
    other = {"model": "openai/whisper-large-v3-turbo", "revision": "0" * 40}
    app = gateway.create_app(
        gateway.GatewayConfig(token=TOKEN, served={**gateway.PINNED, "speech": other}),
        embedder=None,
        checker=None,
        transcriber=StubTranscriber(),
    )
    with TestClient(app, base_url=ROOT) as client, pytest.raises(GatewayRevisionMismatch):
        backend_client(client).transcribe(wav_bytes(1.0))


def test_a_gateway_without_whisper_says_so() -> None:
    from app.reporting.model_client import SpeechNotServed

    _, app = speech_gateway(None)
    with TestClient(app, base_url=ROOT) as client:
        assert "speech" not in client.get("/health").json()["models"]
        with pytest.raises(SpeechNotServed):
            backend_client(client).transcribe(wav_bytes(1.0))


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({}, "invalid_audio"),
        ({"audio_wav_base64": 5}, "invalid_audio"),
        ({"audio_wav_base64": "not base64!"}, "invalid_audio"),
        ({"audio_wav_base64": b64(b"RIFF....not a wav")}, "invalid_audio"),
        ({"audio_wav_base64": b64(wav_bytes(1.0, rate=44_100))}, "invalid_audio_format"),
        ({"audio_wav_base64": b64(wav_bytes(1.0, channels=2))}, "invalid_audio_format"),
        ({"audio_wav_base64": b64(wav_bytes(30.5))}, "audio_too_long"),
        ({"audio_wav_base64": b64(wav_bytes(0.1))}, "audio_too_short"),
        (
            {"model": "openai/whisper-small", "audio_wav_base64": b64(wav_bytes(1.0))},
            "model_mismatch",
        ),
    ],
)
def test_bad_recordings_are_refused_before_whisper(
    strict_gateway: Any, body: Any, code: str
) -> None:
    assert refused(strict_gateway, "/v1/audio/transcriptions", body) == code


def test_thirty_seconds_fits_the_speech_body_limit() -> None:
    gateway = load_gateway()
    assert len(b64(wav_bytes(30.0))) + 200 < gateway.MAX_SPEECH_BODY_BYTES


@pytest.mark.parametrize(
    ("text", "detected", "label"),
    [
        ("What is the expense policy for travel?", "ar", "en"),  # Egyptian accent
        ("أريد مبيعات الربع الأول 2026", "en", "ar"),
        ("عايز net sales بتاعة الربع الأول", "en", "ar"),
        ("2026", "ar", "ar"),
        ("", "en", "en"),
    ],
)
def test_the_language_label_follows_the_written_text(text: str, detected: str, label: str) -> None:
    assert load_gateway().written_language(text, detected) == label


def test_the_hint_leaves_room_for_the_answer() -> None:
    gateway = load_gateway()
    for prompt in gateway.SPEECH_PROMPTS.values():
        # Whisper's tokenizer needs at most ~3 tokens per Arabic word here; 448 positions.
        assert len(prompt.split()) * 3 < gateway.WHISPER_TARGET_POSITIONS - 200


def test_t4_profile_is_explicit_and_model_specific(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GATEWAY_PROFILE", "t4")
    monkeypatch.setenv("GATEWAY_CHAT_MODEL", "Qwen/Qwen3-8B-AWQ")
    gateway = load_gateway()
    command = gateway.vllm_command("/models/qwen", 8000, "key")
    assert "--enforce-eager" in command
    assert command[command.index("--gpu-memory-utilization") + 1] == "0.65"
    assert gateway.VLLM_ARGS["enforce_eager"]
    monkeypatch.setenv("GATEWAY_CHAT_MODEL", "Qwen/Qwen3-14B-AWQ")
    with pytest.raises(ValueError, match="T4 profile"):
        load_gateway()
    monkeypatch.delenv("GATEWAY_PROFILE")
    gateway = load_gateway()
    assert "--enforce-eager" not in gateway.vllm_command("/models/qwen", 8000, "key")
    assert gateway.VLLM_ARGS["gpu_memory_utilization"] == 0.75
