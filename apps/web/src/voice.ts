/**
 * Voice questions: record a short clip, turn it into 16 kHz mono 16-bit WAV in the
 * browser and ask the server for the words (Whisper on the model gateway, English or
 * Arabic). The text goes into the question box; the employee checks it and sends it.
 */

import { API_BASE_URL, ApiError, type ApiErrorBody, FETCH_CREDENTIALS } from "./api.js";
import { bearer } from "./sessionToken.js";

export const VOICE_RATE = 16_000;
/** Whisper's window; the server refuses longer clips. Recording stops by itself here. */
export const MAX_VOICE_SECONDS = 30;
export const MIN_VOICE_SECONDS = 0.3;

export interface Transcription {
  text: string;
  language: "en" | "ar";
}

/** 16-bit PCM WAV of mono samples in [-1, 1] (values outside are clipped). */
export function encodeWav(samples: Float32Array, rate = VOICE_RATE): Uint8Array {
  const bytes = new Uint8Array(44 + samples.length * 2);
  const view = new DataView(bytes.buffer);
  const text = (at: number, s: string) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  text(8, "WAVE");
  text(12, "fmt ");
  view.setUint32(16, 16, true); // PCM header size
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true); // bytes per second
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  text(36, "data");
  view.setUint32(40, samples.length * 2, true);
  samples.forEach((v, i) => {
    const s = Math.max(-1, Math.min(1, v));
    view.setInt16(44 + i * 2, s < 0 ? Math.round(s * 0x8000) : Math.round(s * 0x7fff), true);
  });
  return bytes;
}

export function toBase64(bytes: Uint8Array): string {
  let out = "";
  for (let i = 0; i < bytes.length; i += 0x8000) out += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(out);
}

/** The recorded clip (any format the browser recorded) as 16 kHz mono samples, cut to 30 s. */
export async function toVoiceSamples(blob: Blob): Promise<Float32Array> {
  const context = new AudioContext();
  try {
    const decoded = await context.decodeAudioData(await blob.arrayBuffer());
    const seconds = Math.min(decoded.duration, MAX_VOICE_SECONDS);
    const length = Math.max(1, Math.floor(seconds * VOICE_RATE));
    const offline = new OfflineAudioContext(1, length, VOICE_RATE); // mixes channels down
    const source = offline.createBufferSource();
    source.buffer = decoded;
    source.connect(offline.destination);
    source.start();
    return (await offline.startRendering()).getChannelData(0);
  } finally {
    void context.close();
  }
}

/** Plain words for a voice failure (microphone or server). */
export function voiceErrorText(error: unknown): string {
  if (error instanceof DOMException && (error.name === "NotAllowedError" || error.name === "SecurityError")) {
    return "Microphone access was refused. Allow it for this app and try again.";
  }
  if (error instanceof DOMException && error.name === "NotFoundError") return "No microphone was found.";
  if (error instanceof ApiError) {
    if (error.code === "audio_too_short") return "The recording was too short. Hold on a little longer.";
    if (error.code === "speech_unavailable") return "Voice input is not available right now (the speech model is not loaded).";
    return error.message || "The recording could not be transcribed.";
  }
  return "The recording could not be transcribed.";
}

export async function transcribe(token: string, wav: Uint8Array): Promise<Transcription> {
  const response = await fetch(`${API_BASE_URL}/api/v1/transcriptions`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: bearer(token) },
    body: JSON.stringify({ audio_wav_base64: toBase64(wav) }),
    credentials: FETCH_CREDENTIALS,
    cache: "no-store",
  });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error =
      body && typeof body === "object" && "error" in body
        ? (body as { error: ApiErrorBody }).error
        : { code: "http_error", message: `Request failed (${response.status})`, request_id: null };
    throw new ApiError(response.status, error);
  }
  return body as Transcription;
}

/** Joins the transcript to what is already typed, with one space between. */
export function withTranscript(draft: string, text: string): string {
  const heard = text.trim();
  if (!heard) return draft;
  return draft.trim() ? `${draft.replace(/\s+$/, "")} ${heard}` : heard;
}
