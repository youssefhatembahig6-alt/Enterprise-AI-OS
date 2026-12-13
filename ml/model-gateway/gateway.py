"""EAIOS model gateway for the Colab GPU runtime (M2).

One root URL, four routes (docs/contracts/model-gateway.md):

    GET  /health                 served models, pinned revisions and engine settings
    GET  /ready                  (token) the chat server itself: vLLM /health and /v1/models
    POST /v1/chat/completions    streamed proxy to the local vLLM (Qwen3-8B-AWQ)
    POST /v1/embeddings          BGE-M3 vectors with the served model and revision
    POST /check                  NLI claim checker (public DeBERTa baseline, development only)
    POST /parse                  Docling PDF conversion to canonical elements (M3)
    POST /v1/audio/transcriptions  Whisper speech to text, English or Arabic (voice questions)

Every route except /health requires ``Authorization: Bearer $GATEWAY_TOKEN``. The
gateway is an inference service, not an authority: it receives only the text the
backend chose to send, holds no database credentials and cannot reach the backend's
services. vLLM listens on 127.0.0.1 with its own key; only this gateway is exposed.

The model objects are injected, so the HTTP contract is tested on CPU with stubs
(backend/tests/unit/test_model_gateway_contract.py) and the same file runs in Colab
with the real models (see README.md).
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import io
import json
import os
import subprocess
import tempfile
import wave
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

# Chat models this gateway may serve, each at one exact revision. The 8B model on a T4 is the
# measured M1 configuration (ml/gpu-feasibility/reports/2026-11-20-target-t4.md) and the
# default; 14B needs about 24 GB of GPU memory (L4) and 32B about 40 GB (A100).
CHAT_MODELS = {
    "Qwen/Qwen3-8B-AWQ": "4da05a8edb55c6046cce958586c33b61da07bb79",
    "Qwen/Qwen3-14B-AWQ": "31c69efc29464b6bb0aee1398b5a7b50a99340c3",
    "Qwen/Qwen3-32B-AWQ": "0499c3ac83fdef8810b907a23894ba91e95eddd8",
}
CHAT_MODEL = os.environ.get("GATEWAY_CHAT_MODEL") or "Qwen/Qwen3-8B-AWQ"
if CHAT_MODEL not in CHAT_MODELS:
    raise ValueError(f"GATEWAY_CHAT_MODEL must be one of {', '.join(CHAT_MODELS)}")
PINNED = {
    "chat": {"model": CHAT_MODEL, "revision": CHAT_MODELS[CHAT_MODEL]},
    "embed": {"model": "BAAI/bge-m3", "revision": "5617a9f61b028005a4858fdac845db406aefb181"},
    "checker": {
        "model": "MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli",
        "revision": "6f5cf0a2b59cabb106aca4c287eed12e357e90eb",
        "status": "development_baseline_not_final_trained_checker",
    },
    # Voice questions: Whisper large-v3-turbo (about 1.6 GB in fp16), English or Arabic.
    "speech": {
        "model": "openai/whisper-large-v3-turbo",
        "revision": "41f01f3fe87f28c78e2fbf8b568835947dd65ed9",
    },
}
# Explicit opt-in keeps the measured 8B configuration reproducible on larger GPUs.
T4_PROFILE = os.environ.get("GATEWAY_PROFILE") == "t4"
if T4_PROFILE and CHAT_MODEL != "Qwen/Qwen3-8B-AWQ":
    raise ValueError("The T4 profile requires Qwen3-8B-AWQ")
VLLM_ARGS = {
    # Naming "awq" forces vLLM's slow AWQ path. The 8B keeps it because it was measured that way;
    # on an L4 the 14B went from 3.3 to about 28 tokens/s with "awq_marlin" (2026-12-04).
    "quantization": "awq" if CHAT_MODEL == "Qwen/Qwen3-8B-AWQ" else "awq_marlin",
    "dtype": "half",
    "max_model_len": 4096,
    "max_num_seqs": 8,
    "gpu_memory_utilization": 0.65 if T4_PROFILE else 0.75,
    **({"enforce_eager": True} if T4_PROFILE else {}),
    "seed": 0,
}
CHECKER_MAX_TOKENS = 512
MAX_BODY_BYTES = 256 * 1024
MAX_CHECK_PAIRS = 16
MAX_EMBED_INPUTS = 64
# /parse carries a whole document: 10 MB upload limit, base64-encoded, plus JSON.
MAX_PARSE_BODY_BYTES = 14 * 1024 * 1024
MAX_PARSE_BYTES = 10 * 1024 * 1024
# A voice question: 16 kHz mono 16-bit WAV, at most 30 s (Whisper's window): 960 kB,
# about 1.3 MB in base64.
SPEECH_RATE = 16_000
MAX_SPEECH_SECONDS = 30
MIN_SPEECH_SECONDS = 0.3
MAX_SPEECH_BODY_BYTES = 1536 * 1024
SPEECH_LANGUAGES = ("en", "ar")
# Decoding: beam search, and a short hint of this company's vocabulary per language
# (Whisper's "prompt": earlier text it continues from). Chosen with speech_eval.py.
SPEECH_BEAMS = 5
SPEECH_PROMPTS = {
    # Words employees ask about. Measured best on speech_eval.py (8.6 % Arabic WER, 2026-12-08);
    # adding colloquial words ("hint v2") made it worse (10.0 %).
    "ar": "أسئلة لشركة NileTech عن المبيعات وصافي المبيعات والطلبات والعملاء والمصروفات "
    "والضرايب، في الربع الأول والربع التاني والربع التالت والربع الرابع، والنص الأول من "
    "السنة، سنة 2025 و2026.",
    "en": "Questions to NileTech about sales, net sales, orders, customers, expenses and tax, "
    "in Q1, Q2, Q3 and Q4, the first half of the year, 2025 and 2026.",
}
WHISPER_TARGET_POSITIONS = 448


class Embedder(Protocol):
    def encode(self, texts: list[str]) -> list[list[float]]: ...

    def encode_with_sparse(
        self, texts: list[str]
    ) -> list[tuple[list[float], dict[int, float]]]: ...


class Checker(Protocol):
    def score(self, premise: str, hypothesis: str) -> dict[str, Any]: ...


class DocumentParser(Protocol):
    def parse(self, filename: str, data: bytes) -> dict[str, Any]: ...


class Transcriber(Protocol):
    def transcribe(self, pcm16: bytes, languages: tuple[str, ...]) -> dict[str, Any]:
        """16 kHz mono little-endian 16-bit samples -> {"text", "language"}."""
        ...


def _speech_pcm(content: Any) -> bytes:
    """The samples of a base64 WAV that is 16 kHz, mono, 16-bit PCM and 0.3-30 s long."""

    if not isinstance(content, str):
        raise BadRequest("invalid_audio")
    try:
        data = base64.b64decode(content, validate=True)
        with wave.open(io.BytesIO(data)) as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, SPEECH_RATE):
                raise BadRequest("invalid_audio_format")
            frames = wav.getnframes()
            pcm = wav.readframes(frames)
    except (ValueError, EOFError, wave.Error) as exc:
        raise BadRequest("invalid_audio") from exc
    seconds = len(pcm) / 2 / SPEECH_RATE
    if seconds > MAX_SPEECH_SECONDS:
        raise BadRequest("audio_too_long")
    if seconds < MIN_SPEECH_SECONDS:
        raise BadRequest("audio_too_short")
    return pcm


@dataclass
class GatewayConfig:
    token: str
    vllm_url: str = "http://127.0.0.1:8000"
    vllm_api_key: str = ""
    vllm_version: str = "0.11.0"
    max_concurrent_chats: int = 4
    served: dict[str, dict[str, str]] = field(default_factory=lambda: PINNED)
    engine: dict[str, Any] = field(default_factory=lambda: dict(VLLM_ARGS))


def vllm_command(model_path: str, port: int, api_key: str, vllm_cli: str = "vllm") -> list[str]:
    """The exact vLLM command for the measured configuration."""

    return [
        vllm_cli, "serve", model_path,
        "--served-model-name", PINNED["chat"]["model"],
        "--host", "127.0.0.1", "--port", str(port),
        "--quantization", VLLM_ARGS["quantization"], "--dtype", VLLM_ARGS["dtype"],
        "--max-model-len", str(VLLM_ARGS["max_model_len"]),
        "--max-num-seqs", str(VLLM_ARGS["max_num_seqs"]),
        "--gpu-memory-utilization", str(VLLM_ARGS["gpu_memory_utilization"]),
        "--seed", str(VLLM_ARGS["seed"]),
        *(["--enforce-eager"] if T4_PROFILE else []),
        "--api-key", api_key,
    ]  # fmt: skip


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code}})


class BadRequest(Exception):
    """A request refused with HTTP 400 and this error code, before any model runs."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def _json_object(request: Request) -> dict[str, Any]:
    """The request body as a JSON object. ``json.loads`` also accepts values that no
    tokenizer or JSON encoder takes (NaN, 1e999, lone surrogates); refuse those here."""

    try:
        body = json.loads(await request.body())
        json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, RecursionError) as exc:
        raise BadRequest("invalid_json") from exc
    if not isinstance(body, dict):
        raise BadRequest("invalid_body")
    return body


def _require_model(body: dict[str, Any], served: dict[str, str]) -> None:
    """Refuse a request for another model. A request without ``model`` is accepted on the
    embedding and checker routes, as before: their response names what was served."""

    if "model" in body and body["model"] != served["model"]:
        raise BadRequest("model_mismatch")


def _check_pairs(body: dict[str, Any]) -> list[tuple[str, str]]:
    pairs = body.get("pairs")
    if not isinstance(pairs, list) or not 0 < len(pairs) <= MAX_CHECK_PAIRS:
        raise BadRequest("invalid_pairs")
    out = []
    for pair in pairs:
        if not isinstance(pair, dict):
            raise BadRequest("invalid_pairs")
        premise, hypothesis = pair.get("premise"), pair.get("hypothesis")
        if not isinstance(premise, str) or not isinstance(hypothesis, str):
            raise BadRequest("invalid_pairs")
        out.append((premise, hypothesis))
    return out


def create_app(
    config: GatewayConfig,
    *,
    embedder: Embedder | None,
    checker: Checker | None,
    parser: DocumentParser | None = None,
    transcriber: Transcriber | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    parse_slot = asyncio.Semaphore(1)  # one Docling conversion at a time
    speech_slot = asyncio.Semaphore(1)  # one transcription at a time (short clips)
    chat_slots = asyncio.Semaphore(config.max_concurrent_chats)
    upstream = httpx.AsyncClient(
        base_url=config.vllm_url,
        headers={"Authorization": f"Bearer {config.vllm_api_key}"} if config.vllm_api_key else {},
        timeout=httpx.Timeout(connect=5.0, read=120.0, write=10.0, pool=5.0),
        transport=transport,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await upstream.aclose()

    app = FastAPI(
        title="EAIOS model gateway",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.exception_handler(BadRequest)
    async def bad_request(_: Request, exc: BadRequest) -> JSONResponse:
        return _error(400, exc.code)

    def authorized(request: Request) -> bool:
        header = request.headers.get("authorization", "")
        scheme, _, supplied = header.partition(" ")
        return scheme.lower() == "bearer" and hmac.compare_digest(
            supplied.encode(), config.token.encode()
        )

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[..., Any]) -> Any:
        if request.url.path != "/health" and not authorized(request):
            return _error(401, "unauthorized")
        length = request.headers.get("content-length")
        limit = {
            "/parse": MAX_PARSE_BODY_BYTES,
            "/v1/audio/transcriptions": MAX_SPEECH_BODY_BYTES,
        }.get(request.url.path, MAX_BODY_BYTES)
        if length is not None and int(length) > limit:
            return _error(413, "body_too_large")
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        models = {k: dict(v) for k, v in config.served.items()}
        if embedder is None:
            models.pop("embed", None)
        if checker is None:
            models.pop("checker", None)
        if transcriber is None:
            models.pop("speech", None)
        if parser is not None:
            models["parser"] = getattr(parser, "info", {"model": "docling"})
        return {
            "status": "ok",
            "models": models,
            "engine": {**config.engine, "vllm_version": config.vllm_version},
        }

    @app.get("/ready")
    async def ready() -> Any:
        """Authenticated (the guard above): is the actual chat server up and serving the
        pinned Qwen model? Asks vLLM itself rather than reporting this process's view."""

        chat = config.served["chat"]
        try:
            engine = await upstream.get("/health", timeout=5.0)
            listed = await upstream.get("/v1/models", timeout=5.0)
        except httpx.HTTPError:
            return _error(503, "chat_server_unreachable")
        if engine.status_code != 200:
            return _error(503, "chat_server_unhealthy")
        if listed.status_code != 200:
            return _error(503, "chat_server_error")
        try:
            ids = {m.get("id") for m in listed.json().get("data", [])}
        except ValueError:
            return _error(503, "chat_server_error")
        if chat["model"] not in ids:
            return _error(503, "chat_model_not_served")
        return {"status": "ready", "chat": {**chat, "ready": True}}

    @app.post("/v1/chat/completions")
    async def chat(request: Request) -> Any:
        body = await _json_object(request)
        if body.get("model") != config.served["chat"]["model"]:
            return _error(400, "model_mismatch")
        if body.get("stream") is not True:
            return _error(400, "unsupported_request")
        messages = body.get("messages")
        if (
            not isinstance(messages, list)
            or not messages
            # Text only: the served model takes no images, and the backend sends no tool calls.
            or not all(
                isinstance(m, dict)
                and isinstance(m.get("role"), str)
                and isinstance(m.get("content"), str)
                for m in messages
            )
        ):
            return _error(400, "invalid_messages")
        if chat_slots.locked():
            return _error(429, "busy")

        async def relay() -> AsyncIterator[bytes]:
            async with chat_slots:
                # Closing this generator (client disconnect or cancellation) closes the
                # upstream stream, which makes vLLM abort the request.
                async with upstream.stream("POST", "/v1/chat/completions", json=body) as response:
                    if response.status_code != 200:
                        yield b'data: {"error": {"code": "engine_error"}}\n\n'
                        return
                    async for chunk in response.aiter_bytes():
                        yield chunk

        return StreamingResponse(relay(), media_type="text/event-stream")

    @app.post("/v1/embeddings")
    async def embeddings(request: Request) -> Any:
        if embedder is None:
            return _error(503, "embedder_not_loaded")
        served = config.served["embed"]
        body = await _json_object(request)
        _require_model(body, served)
        texts = body.get("input")
        if isinstance(texts, str):
            texts = [texts]
        if (
            not isinstance(texts, list)
            or not 0 < len(texts) <= MAX_EMBED_INPUTS
            or not all(isinstance(t, str) for t in texts)
        ):
            return _error(400, "invalid_input")
        return_sparse = body.get("return_sparse", False)
        if not isinstance(return_sparse, bool):
            return _error(400, "invalid_input")
        if return_sparse:
            # BGE-M3 dense CLS vector plus its sparse lexical head (M3 hybrid retrieval).
            pairs = await asyncio.to_thread(embedder.encode_with_sparse, texts)
            data = [
                {
                    "object": "embedding",
                    "index": i,
                    "embedding": dense,
                    "sparse": {"indices": list(sparse), "values": list(sparse.values())},
                }
                for i, (dense, sparse) in enumerate(pairs)
            ]
        else:
            vectors = await asyncio.to_thread(embedder.encode, texts)
            data = [
                {"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vectors)
            ]
        # The backend stores vectors under this identity and refuses a response without it.
        return {"object": "list", "model": served["model"], "revision": served["revision"],
                "data": data}

    @app.post("/check")
    async def check(request: Request) -> Any:
        if checker is None:
            return _error(503, "checker_not_loaded")
        checker_info = config.served["checker"]
        body = await _json_object(request)
        _require_model(body, checker_info)
        results = []
        for premise, hypothesis in _check_pairs(body):
            scored = await asyncio.to_thread(checker.score, premise, hypothesis)
            if scored.get("status") != "ok":
                # Never truncate silently: an over-long pair is an error, not a score.
                return _error(422, str(scored.get("status", "check_failed")))
            probs = scored["probs"]
            results.append(
                {
                    "entailment": probs.get("entailment", 0.0),
                    "neutral": probs.get("neutral", 0.0),
                    "contradiction": probs.get("contradiction", 0.0),
                    "tokens": scored.get("tokens"),
                }
            )
        return {"results": results, "model": checker_info["model"],
                "revision": checker_info["revision"], "status": checker_info.get("status")}

    @app.post("/parse")
    async def parse(request: Request) -> Any:
        if parser is None:
            return _error(503, "parser_not_loaded")
        body = await _json_object(request)
        filename = body.get("filename")
        if filename is None or filename == "":
            filename = "document.pdf"
        if not isinstance(filename, str) or "\0" in filename:
            return _error(400, "invalid_filename")
        content = body.get("content_base64")
        if not isinstance(content, str):
            return _error(400, "invalid_content")
        try:
            data = base64.b64decode(content, validate=True)
        except ValueError:
            return _error(400, "invalid_content")
        if not data or len(data) > MAX_PARSE_BYTES:
            return _error(400, "invalid_content")
        async with parse_slot:
            try:
                return await asyncio.to_thread(parser.parse, filename, data)
            except subprocess.TimeoutExpired:
                return _error(504, "parse_timeout")
            except ParseError as exc:
                return _error(502, f"parse_failed: {exc}")

    @app.post("/v1/audio/transcriptions")
    async def transcriptions(request: Request) -> Any:
        if transcriber is None:
            return _error(503, "speech_not_loaded")
        served = config.served["speech"]
        body = await _json_object(request)
        _require_model(body, served)
        pcm = _speech_pcm(body.get("audio_wav_base64"))
        async with speech_slot:
            heard = await asyncio.to_thread(transcriber.transcribe, pcm, SPEECH_LANGUAGES)
        language = heard.get("language")
        text = heard.get("text")
        if language not in SPEECH_LANGUAGES or not isinstance(text, str):
            return _error(502, "speech_failed")
        return {"text": text.strip(), "language": language, "model": served["model"],
                "revision": served["revision"], "seconds": round(len(pcm) / 2 / SPEECH_RATE, 2)}

    return app


class ParseError(Exception):
    pass


class DoclingSubprocess:
    """Runs ``docling_worker.py`` in the separate Docling venv (its pins conflict with
    vLLM's) for each document. The file is written to a private temporary directory
    and removed afterwards."""

    def __init__(self, python: str, timeout: float = 900.0) -> None:
        self._python = python
        self._timeout = timeout
        self._worker = str(Path(__file__).resolve().parent / "docling_worker.py")
        self.info = {"model": "docling", "version": self._version()}

    def _version(self) -> str:
        out = subprocess.run(  # noqa: S603 - fixed interpreter and arguments
            [self._python, "-c", "from importlib.metadata import version; print(version('docling'))"],
            capture_output=True, text=True, timeout=120, check=True,
        )
        return out.stdout.strip()

    def parse(self, filename: str, data: bytes) -> dict[str, Any]:
        suffix = Path(filename).suffix.lower() or ".pdf"
        with tempfile.TemporaryDirectory(prefix="eaios-parse-") as tmp:
            path = Path(tmp) / f"input{suffix}"
            path.write_bytes(data)
            done = subprocess.run(  # noqa: S603 - fixed interpreter and worker
                [self._python, self._worker, str(path)],
                capture_output=True, text=True, timeout=self._timeout, check=False,
            )
        if done.returncode != 0:
            tail = done.stderr.strip().splitlines()[-1:] or ["worker failed"]
            raise ParseError(tail[0][:200])
        try:
            return json.loads(done.stdout)
        except json.JSONDecodeError as exc:
            raise ParseError("worker returned invalid JSON") from exc


# --- real models (Colab GPU only) -------------------------------------------------------


class BgeM3Dense:
    """BGE-M3 dense CLS embedding (normalized) and its sparse head, as in the M1
    benchmark (FlagEmbedding's BGEM3FlagModel layout: ``sparse_linear.pt``)."""

    def __init__(self, path: str) -> None:
        import pathlib

        import torch
        from transformers import AutoModel, AutoTokenizer

        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(path)
        self.model = AutoModel.from_pretrained(path, torch_dtype=torch.float16).to("cuda").eval()
        hidden = self.model.config.hidden_size
        self.sparse = torch.nn.Linear(hidden, 1).to("cuda", torch.float16)
        self.sparse.load_state_dict(
            torch.load(pathlib.Path(path) / "sparse_linear.pt", map_location="cuda", weights_only=True)
        )
        self.skip_ids = {
            i for i in (self.tok.cls_token_id, self.tok.eos_token_id, self.tok.pad_token_id,
                        self.tok.unk_token_id) if i is not None
        }

    def _forward(self, texts: list[str]) -> tuple[Any, Any, Any]:
        torch = self.torch
        with torch.inference_mode():
            batch = self.tok(texts, padding=True, truncation=False, return_tensors="pt")
            if int(batch["attention_mask"].sum(1).max()) > 8192:
                raise ValueError("input exceeds 8192 tokens; refusing to truncate")
            batch = {k: v.to("cuda") for k, v in batch.items()}
            hidden = self.model(**batch).last_hidden_state
            dense = torch.nn.functional.normalize(hidden[:, 0].float(), dim=-1)
            weights = torch.relu(self.sparse(hidden)).squeeze(-1).float()
        return batch, dense, weights

    def encode(self, texts: list[str]) -> list[list[float]]:
        _, dense, _ = self._forward(texts)
        return dense.cpu().tolist()

    def encode_with_sparse(self, texts: list[str]) -> list[tuple[list[float], dict[int, float]]]:
        batch, dense, weights = self._forward(texts)
        ids = batch["input_ids"].cpu().tolist()
        mask = batch["attention_mask"].cpu().tolist()
        out = []
        for row_dense, row_ids, row_w, row_m in zip(
            dense.cpu().tolist(), ids, weights.cpu().tolist(), mask, strict=True
        ):
            sparse: dict[int, float] = {}
            for token, weight, m in zip(row_ids, row_w, row_m, strict=True):
                if m and token not in self.skip_ids and weight > 0:
                    sparse[int(token)] = max(sparse.get(int(token), 0.0), float(weight))
            out.append((row_dense, sparse))
        return out


class NliChecker:
    """DeBERTa NLI baseline; refuses inputs over the checker's token limit."""

    def __init__(self, path: str) -> None:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(path)
        self.model = (
            AutoModelForSequenceClassification.from_pretrained(path, torch_dtype=torch.float16)
            .to("cuda")
            .eval()
        )
        self.labels = {int(k): v.lower() for k, v in self.model.config.id2label.items()}

    def score(self, premise: str, hypothesis: str) -> dict[str, Any]:
        torch = self.torch
        enc = self.tok(premise, hypothesis, truncation=False, return_tensors="pt")
        tokens = int(enc["input_ids"].shape[1])
        if tokens > CHECKER_MAX_TOKENS:
            return {"status": "over_token_limit", "tokens": tokens}
        with torch.inference_mode():
            logits = self.model(**{k: v.to("cuda") for k, v in enc.items()}).logits.float()
            probs = torch.softmax(logits, -1)[0].cpu().tolist()
        if any(p != p for p in probs):
            return {"status": "nan_output", "tokens": tokens}
        named = {self.labels[i]: round(p, 6) for i, p in enumerate(probs)}
        normalized = {
            "entailment": next((v for k, v in named.items() if k.startswith("entail")), 0.0),
            "neutral": next((v for k, v in named.items() if k.startswith("neutral")), 0.0),
            "contradiction": next((v for k, v in named.items() if k.startswith("contra")), 0.0),
        }
        return {"status": "ok", "tokens": tokens, "probs": normalized}


def written_language(text: str, detected: str) -> str:
    """The language the text is written in: English spoken with an Arabic accent can be
    detected as Arabic and still come out in English letters."""

    arabic = sum(1 for c in text if "\u0600" <= c <= "\u06ff")
    latin = sum(1 for c in text if c.isascii() and c.isalpha())
    if arabic == latin:
        return detected
    return "ar" if arabic > latin else "en"


class WhisperTranscriber:
    """Whisper on the GPU. The language is the more likely of the allowed ones (English or
    Arabic), read from the first decoder step, so a clip is never transcribed as another
    language or translated."""

    def __init__(
        self,
        path: str,
        *,
        beams: int = SPEECH_BEAMS,
        prompts: dict[str, str] | None = None,
    ) -> None:
        import torch
        from transformers import WhisperForConditionalGeneration, WhisperProcessor

        self.torch = torch
        self.beams = beams
        self.prompts = SPEECH_PROMPTS if prompts is None else prompts
        self.processor = WhisperProcessor.from_pretrained(path)
        self.model = (
            WhisperForConditionalGeneration.from_pretrained(path, torch_dtype=torch.float16)
            .to("cuda")
            .eval()
        )
        tok = self.processor.tokenizer
        self.start = tok.convert_tokens_to_ids("<|startoftranscript|>")
        self.lang_ids = {
            code: tok.convert_tokens_to_ids(f"<|{code}|>") for code in SPEECH_LANGUAGES
        }

    def transcribe(self, pcm16: bytes, languages: tuple[str, ...]) -> dict[str, Any]:
        import numpy as np

        torch = self.torch
        audio = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        features = self.processor(audio, sampling_rate=SPEECH_RATE, return_tensors="pt")
        features = features.input_features.to("cuda", torch.float16)
        with torch.inference_mode():
            first = self.model(
                input_features=features,
                decoder_input_ids=torch.tensor([[self.start]], device="cuda"),
            ).logits[0, -1]
            language = max(languages, key=lambda code: float(first[self.lang_ids[code]]))
            options: dict[str, Any] = {"language": language, "task": "transcribe",
                                       "num_beams": self.beams}
            prompt = self.prompts.get(language, "")
            budget = WHISPER_TARGET_POSITIONS - 8
            if prompt:
                prompt_ids = self.processor.get_prompt_ids(prompt, return_tensors="pt")
                options["prompt_ids"] = prompt_ids.to("cuda")
                budget -= len(prompt_ids)
            out = self.model.generate(features, max_new_tokens=budget, **options)
        text = self.processor.batch_decode(out, skip_special_tokens=True)[0].strip()
        if prompt and text.startswith(prompt):  # older transformers return the hint too
            text = text[len(prompt):].strip()
        return {"text": text, "language": written_language(text, language)}


def colab_app() -> FastAPI:
    """Build the gateway from environment variables inside the Colab kernel."""

    config = GatewayConfig(
        token=os.environ["GATEWAY_TOKEN"],
        vllm_url=os.environ.get("VLLM_URL", "http://127.0.0.1:8000"),
        vllm_api_key=os.environ["VLLM_API_KEY"],
        vllm_version=os.environ.get("VLLM_VERSION", "0.11.0"),
    )
    return create_app(
        config,
        embedder=BgeM3Dense(os.environ["EMBED_PATH"]) if os.environ.get("EMBED_PATH") else None,
        checker=NliChecker(os.environ["CHECKER_PATH"]),
        parser=(
            DoclingSubprocess(os.environ["DOCLING_PYTHON"],
                              float(os.environ.get("DOCLING_TIMEOUT", "900")))
            if os.environ.get("DOCLING_PYTHON") else None
        ),
        transcriber=(
            WhisperTranscriber(os.environ["SPEECH_PATH"]) if os.environ.get("SPEECH_PATH") else None
        ),
    )
