import { useEffect, useRef, useState } from "react";
import {
  encodeWav,
  MAX_VOICE_SECONDS,
  MIN_VOICE_SECONDS,
  toVoiceSamples,
  transcribe,
  type Transcription,
  VOICE_RATE,
  voiceErrorText,
} from "./voice";
import { type RecorderLike, VoiceCapture } from "./voiceCapture";

export type VoicePhase = "idle" | "requesting" | "recording" | "transcribing";

export interface VoiceInput {
  phase: VoicePhase;
  seconds: number;
  error: string | null;
  start: () => void;
  /** Stop recording and transcribe what was said. */
  finish: () => void;
  /** Stop recording and throw the clip away. */
  discard: () => void;
}

/** Microphone recording for the question box; ``onText`` gets the transcript. */
export function useVoiceInput(token: string, onText: (heard: Transcription) => void): VoiceInput {
  const [phase, setPhase] = useState<VoicePhase>("idle");
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const onTextRef = useRef(onText);
  onTextRef.current = onText;
  const tokenRef = useRef(token);
  tokenRef.current = token;
  const live = useRef(true);

  const transcribeClip = async (chunks: Blob[], mimeType: string, forToken: string) => {
    setPhase("transcribing");
    try {
      const samples = await toVoiceSamples(new Blob(chunks, { type: mimeType }));
      if (samples.length < MIN_VOICE_SECONDS * VOICE_RATE) {
        setError("The recording was too short. Hold on a little longer.");
        return;
      }
      // Never send a clip recorded under one sign-in with another (or after sign-out).
      if (!live.current || tokenRef.current !== forToken) return;
      const heard = await transcribe(forToken, encodeWav(samples));
      if (!live.current || tokenRef.current !== forToken) return;
      if (heard.text.trim()) onTextRef.current(heard);
      else setError("No speech was heard. Try again a little closer to the microphone.");
    } catch (err) {
      setError(voiceErrorText(err));
    } finally {
      if (live.current) setPhase("idle");
    }
  };

  const capture = useRef<VoiceCapture | null>(null);
  const recordingToken = useRef(token);
  if (capture.current === null) {
    capture.current = new VoiceCapture(
      {
        getUserMedia: (c) => navigator.mediaDevices.getUserMedia(c),
        // A BlobEvent carries ``data``, which is all RecorderLike reads.
        createRecorder: (stream) =>
          new MediaRecorder(stream, { audioBitsPerSecond: 128_000 }) as unknown as RecorderLike,
        setInterval: (fn, ms) => window.setInterval(fn, ms),
        clearInterval: (id) => window.clearInterval(id),
        now: () => Date.now(),
      },
      {
        onRecording: () => {
          setSeconds(0);
          setPhase("recording");
        },
        onTick: setSeconds,
        onClip: (chunks, mimeType) => void transcribeClip(chunks, mimeType, recordingToken.current),
        onIdle: () => setPhase("idle"),
        onError: (err) => {
          setPhase("idle");
          setError(voiceErrorText(err));
        },
      },
      MAX_VOICE_SECONDS,
    );
  }

  const start = () => {
    const c = capture.current;
    if (!c || phase !== "idle" || c.busy) return;
    setError(null);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setError("This browser cannot record audio.");
      return;
    }
    recordingToken.current = token;
    if (c.start()) setPhase("requesting");
  };

  const finish = () => capture.current?.finish();
  const discard = () => capture.current?.discard();

  // A new sign-in (or sign-out) stops any request or recording made under the old one.
  useEffect(() => {
    if (recordingToken.current !== token && capture.current?.busy) {
      capture.current.cancel();
      setPhase("idle");
    }
  }, [token]);

  // Leaving the page (or signing out) never leaves the microphone on, even while the
  // browser is still asking for permission.
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
      capture.current?.cancel();
    };
  }, []);

  return { phase, seconds, error, start, finish, discard };
}
