// Review Dec 10 2026 (F1): the microphone must never start after the view is left or the
// session ends, even when the browser grants permission late.
import assert from "node:assert/strict";
import { test } from "node:test";
import { type CaptureDeps, type RecorderLike, VoiceCapture } from "../src/voiceCapture.js";

class FakeTrack {
  stopped = 0;
  stop() {
    this.stopped += 1;
  }
}

class FakeRecorder implements RecorderLike {
  state = "inactive";
  mimeType = "audio/webm";
  ondataavailable: ((event: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  start() {
    this.state = "recording";
  }
  stop() {
    if (this.state !== "recording") return;
    this.state = "inactive";
    this.ondataavailable?.({ data: new Blob(["x"]) });
    this.onstop?.();
  }
}

function at<T>(items: T[], i: number): T {
  const item = items[i];
  if (item === undefined) throw new Error(`no item ${i}`);
  return item;
}

function harness() {
  const track = new FakeTrack();
  const stream = { getTracks: () => [track] } as unknown as MediaStream;
  const requests: { resolve: (s: MediaStream) => void; reject: (e: unknown) => void }[] = [];
  const recorders: FakeRecorder[] = [];
  let timers = 0;
  const cleared: number[] = [];
  const deps: CaptureDeps = {
    getUserMedia: () =>
      new Promise<MediaStream>((resolve, reject) => {
        requests.push({ resolve, reject });
      }),
    createRecorder: () => {
      const r = new FakeRecorder();
      recorders.push(r);
      return r;
    },
    setInterval: () => ++timers,
    clearInterval: (id) => cleared.push(id),
    now: () => 0,
  };
  const events: string[] = [];
  const capture = new VoiceCapture(
    deps,
    {
      onRecording: () => events.push("recording"),
      onTick: () => undefined,
      onClip: (chunks) => events.push(`clip:${chunks.length}`),
      onIdle: () => events.push("idle"),
      onError: () => events.push("error"),
    },
    30,
  );
  const grant = async (i = 0) => {
    at(requests, i).resolve(stream);
    await new Promise((r) => setTimeout(r, 0));
  };
  return { capture, track, requests, recorders, events, grant, cleared };
}

test("a permission granted after cancel (left Ask / signed out) never records", async () => {
  const h = harness();
  assert.equal(h.capture.start(), true);
  assert.equal(h.capture.busy, true);
  h.capture.cancel(); // unmount while the browser is still asking
  assert.equal(h.capture.busy, false);
  await h.grant();
  assert.equal(h.recorders.length, 0, "no recorder was created");
  assert.equal(h.track.stopped, 1, "the late stream's tracks were stopped at once");
  assert.deepEqual(h.events, []);
});

test("a second start while permission is pending is refused", async () => {
  const h = harness();
  assert.equal(h.capture.start(), true);
  assert.equal(h.capture.start(), false);
  assert.equal(h.requests.length, 1);
  await h.grant();
  assert.equal(h.recorders.length, 1);
  assert.deepEqual(h.events, ["recording"]);
});

test("cancel during recording stops the microphone and reports nothing", async () => {
  const h = harness();
  h.capture.start();
  await h.grant();
  h.capture.cancel();
  assert.equal(at(h.recorders, 0).state, "inactive");
  assert.equal(h.track.stopped, 1);
  assert.deepEqual(h.cleared, [1]);
  assert.deepEqual(h.events, ["recording"]);
  assert.equal(h.capture.busy, false);
});

test("finish keeps the clip; discard throws it away", async () => {
  const h = harness();
  h.capture.start();
  await h.grant();
  h.capture.finish();
  assert.deepEqual(h.events, ["recording", "clip:1"]);
  assert.equal(h.track.stopped, 1);
  h.capture.start();
  await h.grant(1);
  h.capture.discard();
  assert.deepEqual(h.events, ["recording", "clip:1", "recording", "idle"]);
});

test("a refused permission reports an error and allows a new try", async () => {
  const h = harness();
  h.capture.start();
  at(h.requests, 0).reject(new Error("NotAllowedError"));
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(h.events, ["error"]);
  assert.equal(h.capture.busy, false);
  assert.equal(h.capture.start(), true);
});

test("a refusal after cancel is silent", async () => {
  const h = harness();
  h.capture.start();
  h.capture.cancel();
  at(h.requests, 0).reject(new Error("NotAllowedError"));
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(h.events, []);
});
