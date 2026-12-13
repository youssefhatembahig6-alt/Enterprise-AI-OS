"""Voice questions (Dec 8 2026): POST /api/v1/transcriptions checks the recording, needs a
signed-in employee and returns Whisper's English or Arabic text; nothing is stored."""

from __future__ import annotations

import base64
import io
import wave
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import voice
from app.api.deps import get_access_context
from app.api.errors import install_error_handlers, unauthenticated
from app.reporting.model_client import (
    FAKE_TRANSCRIPT,
    FakeModelClient,
    GatewayUnavailable,
    SpeechNotServed,
    Transcript,
)


def wav(seconds: float, rate: int = 16_000, channels: int = 1) -> str:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(b"\x00\x01" * int(seconds * rate) * channels)
    return base64.b64encode(buffer.getvalue()).decode()


class Model:
    def __init__(self, result: Transcript | Exception) -> None:
        self.result = result
        self.calls = 0

    def transcribe(self, data: bytes) -> Transcript:
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def client_for(model: Any, *, signed_in: bool = True) -> TestClient:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(voice.router)
    app.state.model = model

    def context() -> Any:
        if not signed_in:
            raise unauthenticated()
        return object()

    app.dependency_overrides[get_access_context] = context
    return TestClient(app)


def post(client: TestClient, audio: str) -> Any:
    return client.post("/api/v1/transcriptions", json={"audio_wav_base64": audio})


@pytest.mark.parametrize(
    "heard",
    [Transcript("What is the expense policy?", "en"), Transcript("ما هي سياسة المصروفات؟", "ar")],
)
def test_english_and_arabic_come_back_as_text(heard: Transcript) -> None:
    reply = post(client_for(Model(heard)), wav(2.0))
    assert reply.status_code == 200
    assert reply.json() == {"text": heard.text, "language": heard.language}


def test_signed_out_is_refused_before_the_model() -> None:
    model = Model(Transcript("x", "en"))
    assert post(client_for(model, signed_in=False), wav(1.0)).status_code == 401
    assert model.calls == 0


@pytest.mark.parametrize(
    ("audio", "code"),
    [
        ("not base64!", "invalid_audio"),
        (base64.b64encode(b"RIFF nonsense").decode(), "invalid_audio"),
        (wav(1.0, rate=48_000), "invalid_audio"),
        (wav(1.0, channels=2), "invalid_audio"),
        (wav(30.2), "audio_too_long"),
        (wav(0.1), "audio_too_short"),
    ],
)
def test_bad_recordings_never_reach_the_model(audio: str, code: str) -> None:
    model = Model(Transcript("x", "en"))
    reply = post(client_for(model), audio)
    assert (reply.status_code, reply.json()["error"]["code"]) == (422, code)
    assert model.calls == 0


def test_thirty_seconds_is_accepted() -> None:
    assert post(client_for(Model(Transcript("ok", "en"))), wav(30.0)).status_code == 200


@pytest.mark.parametrize("error", [SpeechNotServed("off"), GatewayUnavailable("502")])
def test_model_failures_are_a_typed_503(error: Exception) -> None:
    reply = post(client_for(Model(error)), wav(1.0))
    assert (reply.status_code, reply.json()["error"]["code"]) == (503, "speech_unavailable")


def test_fake_mode_returns_a_labelled_placeholder() -> None:
    reply = post(client_for(FakeModelClient()), wav(1.0))
    assert reply.json() == {"text": FAKE_TRANSCRIPT, "language": "en"}


@pytest.mark.parametrize("phrase", ["yes, ", "مرحبا بكم ", "run this again. "])
def test_repeating_decoder_output_is_not_returned(phrase: str) -> None:
    transcript = Transcript("A question " + phrase * 20, "en")
    reply = post(client_for(Model(transcript)), wav(3.0))
    assert reply.status_code == 422
    assert reply.json()["error"]["code"] == "invalid_audio"
    assert phrase not in reply.text
