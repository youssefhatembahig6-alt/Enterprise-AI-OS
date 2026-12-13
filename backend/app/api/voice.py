"""Voice questions: a short recording becomes text in the composer (English or Arabic).

The browser records, converts the clip to 16 kHz mono 16-bit WAV and sends it here; the
server checks it and asks Whisper on the model gateway for the words. Nothing is stored
or logged: neither the audio nor the transcript. The employee reads the text in the
question box and sends it like a typed question, so every access check is unchanged.
"""

from __future__ import annotations

import base64
import binascii
import io
import re
import wave

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.api.deps import CurrentContext
from app.api.errors import ApiError
from app.reporting.model_client import ModelClient, ModelError, SpeechNotServed

router = APIRouter(prefix="/api/v1", tags=["voice"])

SPEECH_RATE = 16_000
MAX_SECONDS = 30
MIN_SECONDS = 0.3
# 30 s of 16 kHz 16-bit mono is 960,044 bytes of WAV; base64 adds a third.
MAX_BASE64_CHARS = 1_300_000


class TranscriptionIn(BaseModel):
    audio_wav_base64: str = Field(min_length=1, max_length=MAX_BASE64_CHARS)


class TranscriptionOut(BaseModel):
    text: str
    language: str  # "en" or "ar"


def checked_wav(content: str) -> bytes:
    """The WAV bytes, if they are 16 kHz mono 16-bit PCM and 0.3 to 30 seconds long."""

    try:
        data = base64.b64decode(content, validate=True)
        with wave.open(io.BytesIO(data)) as wav:
            shape = (wav.getnchannels(), wav.getsampwidth(), wav.getframerate())
            frames = len(wav.readframes(wav.getnframes())) // 2
    except (binascii.Error, ValueError, EOFError, wave.Error) as exc:
        raise ApiError(422, "invalid_audio", "The recording is not a readable WAV file.") from exc
    if shape != (1, 2, SPEECH_RATE):
        raise ApiError(422, "invalid_audio", "The recording must be 16 kHz mono 16-bit WAV.")
    if frames > MAX_SECONDS * SPEECH_RATE:
        raise ApiError(422, "audio_too_long", f"Recordings are limited to {MAX_SECONDS} seconds.")
    if frames < MIN_SECONDS * SPEECH_RATE:
        raise ApiError(422, "audio_too_short", "The recording is too short to transcribe.")
    return data


@router.post("/transcriptions", response_model=TranscriptionOut)
def transcribe(body: TranscriptionIn, request: Request, _ctx: CurrentContext) -> TranscriptionOut:
    """Speech to text for the signed-in employee's question box."""

    wav = checked_wav(body.audio_wav_base64)
    model: ModelClient = request.app.state.model
    try:
        heard = model.transcribe(wav)
    except SpeechNotServed as exc:
        raise ApiError(
            503, "speech_unavailable", "Voice input is not available: no speech model is loaded."
        ) from exc
    except ModelError as exc:
        raise ApiError(
            503, "speech_unavailable", "Voice input is not available right now."
        ) from exc
    # A failed decode can repeat a short phrase until the generation limit.
    # Never put such output in the question composer, or log the recording.
    words = re.findall(r"\w+", heard.text.casefold())
    for width in range(1, 6):
        if len(words) >= width * 8 and words[-width * 8 :] == words[-width:] * 8:
            raise ApiError(
                422,
                "invalid_audio",
                "The transcript repeats unexpectedly. Please record the question again.",
            )
    return TranscriptionOut(text=heard.text, language=heard.language)
