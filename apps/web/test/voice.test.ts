// Dec 8 2026: voice questions. The browser sends 16 kHz mono 16-bit WAV; the transcript
// joins the typed draft for the employee to check before sending.
import assert from "node:assert/strict";
import { test } from "node:test";
import { encodeWav, toBase64, withTranscript, VOICE_RATE } from "../src/voice.js";

test("the WAV header is 16 kHz, mono, 16-bit PCM and the samples are clipped", () => {
  const wav = encodeWav(new Float32Array([0, 1, -1, 2, -2, 0.5]));
  const view = new DataView(wav.buffer);
  const tag = (at: number) => String.fromCharCode(...wav.subarray(at, at + 4));
  assert.deepEqual([tag(0), tag(8), tag(12), tag(36)], ["RIFF", "WAVE", "fmt ", "data"]);
  assert.equal(view.getUint32(4, true), 36 + 12);
  assert.equal(view.getUint16(20, true), 1); // PCM
  assert.equal(view.getUint16(22, true), 1); // mono
  assert.equal(view.getUint32(24, true), VOICE_RATE);
  assert.equal(view.getUint16(34, true), 16);
  assert.equal(view.getUint32(40, true), 12);
  const samples = [0, 1, 2, 3, 4, 5].map((i) => view.getInt16(44 + i * 2, true));
  assert.deepEqual(samples, [0, 32767, -32768, 32767, -32768, 16384]);
});

test("30 seconds fit the server's base64 limit", () => {
  const wav = encodeWav(new Float32Array(30 * VOICE_RATE));
  assert.equal(wav.length, 960_044);
  assert.ok(toBase64(wav).length < 1_300_000);
  assert.equal(toBase64(new Uint8Array([104, 105])), "aGk=");
});

test("the transcript joins the typed draft with one space", () => {
  assert.equal(withTranscript("", "  What is the expense policy? "), "What is the expense policy?");
  assert.equal(withTranscript("About travel:  ", "ما هي سياسة المصروفات؟"), "About travel: ما هي سياسة المصروفات؟");
  assert.equal(withTranscript("kept", "   "), "kept");
});
