// Microphone capture for voice questions, without React so its lifecycle can be tested.
//
// Review Dec 10 2026 (F1): the hook only remembered a recording once the browser had
// granted the microphone. Leaving Ask or signing out while the permission request was
// still pending left nothing to cancel, so the late grant started recording anyway (up to
// the 30-second limit) and a second click started a second request. One attempt now covers
// the pending request and the recording that follows it: cancelling either stops the
// microphone, and a request that resolves after it was cancelled never records.

/** The part of MediaRecorder this module uses. */
export interface RecorderLike {
  readonly state: string;
  readonly mimeType: string;
  ondataavailable: ((event: { data: Blob }) => void) | null;
  onstop: (() => void) | null;
  start(): void;
  stop(): void;
}

export interface CaptureDeps {
  getUserMedia: (constraints: MediaStreamConstraints) => Promise<MediaStream>;
  createRecorder: (stream: MediaStream) => RecorderLike;
  setInterval: (fn: () => void, ms: number) => number;
  clearInterval: (id: number) => void;
  now: () => number;
}

export interface CaptureHandlers {
  /** The microphone is on and recording. */
  onRecording: () => void;
  onTick: (seconds: number) => void;
  /** Recording ended and was kept: transcribe these chunks. */
  onClip: (chunks: Blob[], mimeType: string) => void;
  /** Recording ended without a clip (discarded or cancelled). */
  onIdle: () => void;
  onError: (err: unknown) => void;
}

interface Attempt {
  cancelled: boolean;
  discarded: boolean;
  stream: MediaStream | null;
  recorder: RecorderLike | null;
  timer: number | null;
  chunks: Blob[];
}

// The browser's noise suppression smears speech for recognition; Whisper copes with room
// noise itself. Loudness levelling stays on.
export const VOICE_CONSTRAINTS: MediaStreamConstraints = {
  audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: true },
};

function stopTracks(stream: MediaStream | null): void {
  stream?.getTracks().forEach((t) => t.stop());
}

export class VoiceCapture {
  private attempt: Attempt | null = null;

  constructor(
    private readonly deps: CaptureDeps,
    private readonly handlers: CaptureHandlers,
    private readonly maxSeconds: number,
  ) {}

  /** True from the permission request until the microphone is off again. */
  get busy(): boolean {
    return this.attempt !== null;
  }

  /** Ask for the microphone and record. Returns false if an attempt is already running. */
  start(): boolean {
    if (this.attempt) return false;
    const a: Attempt = { cancelled: false, discarded: false, stream: null, recorder: null, timer: null, chunks: [] };
    this.attempt = a;
    this.deps.getUserMedia(VOICE_CONSTRAINTS).then(
      (stream) => this.granted(a, stream),
      (err: unknown) => {
        if (this.attempt === a) this.attempt = null;
        if (!a.cancelled) this.handlers.onError(err);
      },
    );
    return true;
  }

  private granted(a: Attempt, stream: MediaStream): void {
    if (a.cancelled || this.attempt !== a) {
      // Left Ask or signed out while the browser asked: never record.
      stopTracks(stream);
      return;
    }
    a.stream = stream;
    let recorder: RecorderLike;
    try {
      recorder = this.deps.createRecorder(stream);
    } catch (err) {
      this.end(a);
      this.handlers.onError(err);
      return;
    }
    a.recorder = recorder;
    recorder.ondataavailable = (e) => {
      if (e.data.size) a.chunks.push(e.data);
    };
    recorder.onstop = () => this.stopped(a, recorder.mimeType);
    recorder.start();
    const started = this.deps.now();
    a.timer = this.deps.setInterval(() => {
      const s = (this.deps.now() - started) / 1000;
      this.handlers.onTick(s);
      if (s >= this.maxSeconds && recorder.state === "recording") recorder.stop();
    }, 200);
    this.handlers.onRecording();
  }

  private end(a: Attempt): void {
    if (a.timer !== null) this.deps.clearInterval(a.timer);
    a.timer = null;
    stopTracks(a.stream); // the microphone light goes off
    a.stream = null;
    if (this.attempt === a) this.attempt = null;
  }

  private stopped(a: Attempt, mimeType: string): void {
    this.end(a);
    if (a.cancelled) return; // the view is gone: nothing to report
    if (a.discarded) this.handlers.onIdle();
    else this.handlers.onClip(a.chunks, mimeType);
  }

  /** Stop recording and transcribe what was said. */
  finish(): void {
    const r = this.attempt?.recorder;
    if (r && r.state === "recording") r.stop();
  }

  /** Stop recording and throw the clip away. */
  discard(): void {
    const a = this.attempt;
    if (!a?.recorder) return;
    a.discarded = true;
    if (a.recorder.state === "recording") a.recorder.stop();
  }

  /** Leaving Ask or signing out: stop everything, including a pending request. */
  cancel(): void {
    const a = this.attempt;
    if (!a) return;
    a.cancelled = true;
    a.discarded = true;
    if (a.recorder && a.recorder.state === "recording") a.recorder.stop();
    this.end(a);
  }
}
