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

export type VoicePhase = "idle" | "recording" | "transcribing";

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

interface Recording {
  recorder: MediaRecorder;
  stream: MediaStream;
  chunks: Blob[];
  timer: number;
  started: number;
  discarded: boolean;
}

/** Microphone recording for the question box; ``onText`` gets the transcript. */
export function useVoiceInput(token: string, onText: (heard: Transcription) => void): VoiceInput {
  const [phase, setPhase] = useState<VoicePhase>("idle");
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const current = useRef<Recording | null>(null);
  const onTextRef = useRef(onText);
  onTextRef.current = onText;
  const tokenRef = useRef(token);
  tokenRef.current = token;

  const done = async (r: Recording) => {
    window.clearInterval(r.timer);
    r.stream.getTracks().forEach((t) => t.stop()); // the microphone light goes off
    if (current.current === r) current.current = null;
    if (r.discarded) {
      setPhase("idle");
      return;
    }
    setPhase("transcribing");
    try {
      const samples = await toVoiceSamples(new Blob(r.chunks, { type: r.recorder.mimeType }));
      if (samples.length < MIN_VOICE_SECONDS * VOICE_RATE) {
        setError("The recording was too short. Hold on a little longer.");
        return;
      }
      const heard = await transcribe(tokenRef.current, encodeWav(samples));
      if (heard.text.trim()) onTextRef.current(heard);
      else setError("No speech was heard. Try again a little closer to the microphone.");
    } catch (err) {
      setError(voiceErrorText(err));
    } finally {
      setPhase("idle");
    }
  };

  const start = () => {
    if (phase !== "idle" || current.current) return;
    setError(null);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setError("This browser cannot record audio.");
      return;
    }
    void navigator.mediaDevices
      // The browser's noise suppression smears speech for recognition; Whisper copes with
      // room noise itself. Loudness levelling stays on.
      .getUserMedia({ audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: true } })
      .then((stream) => {
        const recorder = new MediaRecorder(stream, { audioBitsPerSecond: 128_000 });
        const r: Recording = { recorder, stream, chunks: [], timer: 0, started: Date.now(), discarded: false };
        recorder.ondataavailable = (e) => {
          if (e.data.size) r.chunks.push(e.data);
        };
        recorder.onstop = () => void done(r);
        recorder.start();
        r.timer = window.setInterval(() => {
          const s = (Date.now() - r.started) / 1000;
          setSeconds(s);
          if (s >= MAX_VOICE_SECONDS && recorder.state === "recording") recorder.stop();
        }, 200);
        current.current = r;
        setSeconds(0);
        setPhase("recording");
      })
      .catch((err: unknown) => setError(voiceErrorText(err)));
  };

  const finish = () => {
    const r = current.current;
    if (r && r.recorder.state === "recording") r.recorder.stop();
  };

  const discard = () => {
    const r = current.current;
    if (!r) return;
    r.discarded = true;
    if (r.recorder.state === "recording") r.recorder.stop();
  };

  // Leaving the page (or signing out) never leaves the microphone on.
  useEffect(
    () => () => {
      const r = current.current;
      if (!r) return;
      r.discarded = true;
      if (r.recorder.state === "recording") r.recorder.stop();
      r.stream.getTracks().forEach((t) => t.stop());
    },
    [],
  );

  return { phase, seconds, error, start, finish, discard };
}
