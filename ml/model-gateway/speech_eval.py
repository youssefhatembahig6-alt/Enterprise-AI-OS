"""Voice-question accuracy on the Colab GPU: Whisper variants on spoken NileTech questions.

Run in the serve notebook's kernel after cell 3 (the gateway keeps running):

    %run /content/Enterprise-AI-OS/ml/model-gateway/speech_eval.py

The questions are spoken by neural voices (edge-tts: Egyptian and Saudi Arabic, US and
British English; only these fixed sentences are sent to the voice service), mixed with
quiet room noise at 20 dB SNR, and transcribed by each variant through the gateway's own
``WhisperTranscriber``. Reported: language picked, word error rate (WER) and character
error rate (CER) after normalisation (punctuation, Arabic diacritics and letter variants,
Arabic-Indic digits). One model is loaded at a time next to the running stack.
"""

from __future__ import annotations

import gc
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

import numpy as np

import importlib.util

HERE = Path(__file__).resolve().parent
# A fresh copy: the notebook kernel already imported the running gateway's version.
_spec = importlib.util.spec_from_file_location("gateway_speech_eval", HERE / "gateway.py")
assert _spec and _spec.loader
gateway = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = gateway
_spec.loader.exec_module(gateway)

CLIPS = Path("/content/speech-eval")
SNR_DB = 20.0

AR_EG = ("ar-EG-SalmaNeural", "ar-EG-ShakirNeural")
AR_SA = ("ar-SA-HamedNeural",)
EN = ("en-US-AriaNeural", "en-GB-RyanNeural")

# (expected language, voices, sentence). Egyptian colloquial, standard Arabic, English, mixed.
QUESTIONS: list[tuple[str, tuple[str, ...], str]] = [
    ("ar", AR_EG + AR_SA, "أريد مبيعات الربع الأول 2026"),
    ("ar", AR_EG, "عايز أعرف صافي المبيعات في الربع التاني 2026"),
    ("ar", AR_EG, "مين أكبر عميل في النص الأول من 2026"),
    ("ar", AR_EG + AR_SA, "ما هي سياسة المصروفات للسفر"),
    ("ar", AR_EG, "كام طلب اتلغى في الربع الرابع 2025"),
    ("ar", AR_SA, "ما هي الضريبة المحصلة على المبيعات في 2025"),
    ("ar", AR_EG, "إيه المنطقة اللي عندها أعلى مبيعات في أوروبا"),
    ("ar", AR_EG, "فوق كام دولار لازم إيصال"),
    ("ar", AR_EG + AR_SA, "قارن مبيعات الربع الأول والربع التاني في 2026"),
    ("ar", AR_SA, "ما هو الحد الأقصى لمصروفات الضيافة"),
    ("en", EN, "What were net sales in Q1 2026"),
    ("en", EN, "Above what amount is a receipt required"),
    ("en", EN, "Who was our top customer in the first half of 2026"),
    ("en", EN, "Compare fulfilled orders in Europe and the Gulf for Q3 2025"),
    ("en", AR_EG[:1], "What is the expense policy for travel"),  # English, Egyptian voice
]

_HINT_V1 = {  # the first hint (8.6 % Arabic WER on 2026-12-08), kept for comparison
    "ar": "أسئلة لشركة NileTech عن المبيعات وصافي المبيعات والطلبات والعملاء والمصروفات "
    "والضرايب، في الربع الأول والربع التاني والربع التالت والربع الرابع، والنص الأول من "
    "السنة، سنة 2025 و2026.",
    "en": "Questions to NileTech about sales, net sales, orders, customers, expenses and tax, "
    "in Q1, Q2, Q3 and Q4, the first half of the year, 2025 and 2026.",
}
_HINT_V2 = {  # colloquial words added: 10.0 % Arabic WER on 2026-12-08
    "ar": "أسئلة لشركة NileTech بالعامية والفصحى: عايز أعرف، مين، كام، إيه، اللي. عن المبيعات "
    "وصافي المبيعات والطلبات والعملاء والمصروفات والسفر والضيافة والإيصالات والضرايب، في "
    "الربع الأول والربع التاني والربع التالت والربع الرابع، والنص الأول من السنة، في مصر "
    "والخليج وأوروبا، سنة 2025 و2026.",
    "en": "Questions to NileTech about sales, net sales, orders, customers, expenses, travel, "
    "receipts and tax, in Q1, Q2, Q3 and Q4, the first half of the year, in Egypt, the Gulf "
    "and Europe, 2025 and 2026.",
}
VARIANTS = [
    # (label, model key, beams, hint per language)
    ("turbo, greedy, no hint (first PR 74 version)", "turbo", 1, {}),
    ("turbo, beam 5, hint v1", "turbo", 5, _HINT_V1),
    ("turbo, beam 5, hint v2", "turbo", 5, _HINT_V2),
    ("turbo, beam 5, gateway hint (served)", "turbo", 5, None),
]
MODELS = {
    "turbo": ("openai/whisper-large-v3-turbo", "41f01f3fe87f28c78e2fbf8b568835947dd65ed9"),
    "large-v3": ("openai/whisper-large-v3", "06f233fe06e710322aca913c1bc4249a0d71fce1"),
}

_AR_DIACRITICS = re.compile(r"[ً-ْٰـ]")
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


def normalise(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).lower()
    text = _AR_DIACRITICS.sub("", text)
    text = text.translate(str.maketrans("أإآٱىة٠١٢٣٤٥٦٧٨٩", "اااايه0123456789"))
    text = _PUNCT.sub(" ", text).replace("_", " ")
    return text.split()


def edit_distance(a: list[str] | str, b: list[str] | str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def synthesise() -> list[tuple[str, str, str, bytes]]:
    subprocess.run([sys.executable, "-m", "pip", "-q", "install", "edge-tts==7.2.3"], check=True)
    CLIPS.mkdir(exist_ok=True)
    rng = np.random.default_rng(0)
    out = []
    for n, (lang, voices, text) in enumerate(QUESTIONS):
        for voice in voices:
            mp3 = CLIPS / f"{n:02d}-{voice}.mp3"
            if not mp3.exists() or mp3.stat().st_size < 1000:
                part = mp3.with_suffix(".part.mp3")
                for attempt in range(4):  # the CLI: the notebook kernel runs an event loop
                    done = subprocess.run(
                        [sys.executable, "-m", "edge_tts", "--voice", voice, "--text", text,
                         "--write-media", str(part)], capture_output=True, text=True,
                    )
                    if done.returncode == 0 and part.exists() and part.stat().st_size >= 1000:
                        part.replace(mp3)  # never leave a half-written clip behind
                        break
                    print(f"voice service failed for {mp3.name} ({attempt + 1}/4): "
                          f"{done.stderr.strip().splitlines()[-1:]}")
                    time.sleep(3 * (attempt + 1))
                else:
                    raise RuntimeError("the voice service keeps failing; try again later")
            raw = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(mp3), "-ar", "16000", "-ac", "1", "-f", "s16le", "-"],
                check=True, capture_output=True,
            ).stdout
            x = np.frombuffer(raw, dtype="<i2").astype(np.float32)
            noise = rng.normal(0, 1, x.size).astype(np.float32)
            noise *= np.sqrt(np.mean(x**2) / 10 ** (SNR_DB / 10)) / (np.std(noise) or 1)
            pcm = np.clip(x + noise, -32768, 32767).astype("<i2").tobytes()
            out.append((lang, voice, text, pcm))
    return out


def load(key: str) -> str:
    from huggingface_hub import snapshot_download

    name, revision = MODELS[key]
    return snapshot_download(
        name, revision=revision, local_dir=f"/content/models/eval-{key}",
        allow_patterns=["*.json", "*.txt", "model.safetensors"],
    )


def main() -> None:
    import torch
    import transformers

    transformers.logging.set_verbosity_error()

    clips = synthesise()
    print(f"{len(clips)} clips; GPU free {torch.cuda.mem_get_info()[0] / 2**30:.1f} GiB")
    results: dict[str, list[tuple[str, str, str, str, int, int, int, int]]] = {}
    for key in dict.fromkeys(v[1] for v in VARIANTS):
        path = load(key)
        model = None
        for label, vkey, beams, hint in VARIANTS:  # hint None: the gateway's own
            if vkey != key:
                continue
            if model is None:
                model = gateway.WhisperTranscriber(path)
            model.beams, model.prompts = beams, (gateway.SPEECH_PROMPTS if hint is None else hint)
            rows = []
            started = time.monotonic()
            for lang, voice, text, pcm in clips:
                heard = model.transcribe(pcm, gateway.SPEECH_LANGUAGES)
                ref, hyp = normalise(text), normalise(heard["text"])
                rows.append((lang, voice, text, heard["text"], edit_distance(ref, hyp), len(ref),
                             edit_distance(" ".join(ref), " ".join(hyp)), len(" ".join(ref))))
                rows[-1] = (*rows[-1][:3], f"[{heard['language']}] {heard['text']}", *rows[-1][4:])
            results[label] = rows
            took = (time.monotonic() - started) / len(clips)
            print(f"{label}: {took:.2f} s/clip, GPU free {torch.cuda.mem_get_info()[0] / 2**30:.1f} GiB")
        del model
        gc.collect()
        torch.cuda.empty_cache()

    print("\nvariant                     | WER ar | WER en | CER ar | CER en | wrong language")
    for label, rows in results.items():
        def rate(lang: str, e: int, n: int) -> float:
            sel = [r for r in rows if r[0] == lang]
            return 100 * sum(r[e] for r in sel) / max(1, sum(r[n] for r in sel))
        wrong = sum(1 for r in rows if not r[3].startswith(f"[{r[0]}]"))
        print(f"{label:27} | {rate('ar', 4, 5):5.1f}% | {rate('en', 4, 5):5.1f}% | "
              f"{rate('ar', 6, 7):5.1f}% | {rate('en', 6, 7):5.1f}% | {wrong}")
    for label, rows in results.items():
        print(f"\n== {label}")
        for lang, voice, text, heard, e, n, *_ in rows:
            if e:
                print(f"  {voice:20} {text}\n  {'':20} -> {heard}")


if __name__ == "__main__":
    main()
