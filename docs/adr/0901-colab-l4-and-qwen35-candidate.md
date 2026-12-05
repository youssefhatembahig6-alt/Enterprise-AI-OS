# ADR 0901 — Colab L4 GPU and a chat model chosen by GPU size

Status: Accepted by the project owner (pending planning review). Revised on 2026-12-05 to record what was adopted; the first version (2026-12-02) proposed Qwen3.5-9B and a reranker, which were not adopted (see "Not adopted" below). Relates to: ADR 0105 (pinned versions), ADR 0303 (retrieval), the [M1 T4 report](../../ml/gpu-feasibility/reports/2026-11-20-target-t4.md), the [gateway README](../../ml/model-gateway/README.md).

## Context

The project owner bought 200 Colab compute units on 2026-12-03. Community-measured burn rates (Colab doesn't publish them; check in a session before relying on them):

| GPU | VRAM | Units per hour | Hours from 200 units |
| --- | --- | --- | --- |
| T4 | 16 GB | ~1.2 | ~165 |
| L4 | 24 GB | ~1.7 | ~115 |
| A100 40 GB | 40 GB | ~5.4 | ~37 |

The T4 holds the measured M1 stack (Qwen3-8B-AWQ, BGE-M3, DeBERTa checker) only at utilization 0.75 with a 4,096-token context. The L4 costs about 40% more per hour and has room for a larger chat model next to the embedder and checker.

## Decision

1. **The L4 is the default Colab GPU** for development, evaluation runs and the demo. Colab does not always have one free; then the owner waits for an L4 or, for short sessions, accepts a T4 or an A100.
2. **The chat model follows the GPU.** Each model is pinned to one exact revision in `ml/model-gateway/gateway.py` (`CHAT_MODELS`), with the same vLLM settings otherwise (context 4,096, `--max-num-seqs 8`, utilization 0.75). Cell 3 of the [Colab notebook](../../ml/colab-m8-chat/m8_real_model_chat.ipynb) picks the largest that fits (`CHAT_MODEL = "auto"`); it can be overridden:

   | GPU | Chat model | Revision |
   | --- | --- | --- |
   | T4 (16 GB) | `Qwen/Qwen3-8B-AWQ`, `--quantization awq` | `4da05a8edb55c6046cce958586c33b61da07bb79` |
   | L4 (24 GB) | `Qwen/Qwen3-14B-AWQ`, `--quantization awq_marlin` | `31c69efc29464b6bb0aee1398b5a7b50a99340c3` |
   | A100 (40 GB or more) | `Qwen/Qwen3-32B-AWQ`, `--quantization awq_marlin` | `0499c3ac83fdef8810b907a23894ba91e95eddd8` |

3. **The backend is pinned to whatever the gateway serves.** `scripts/dev.py model-connect` reads the served model and revision from the gateway and writes them into `.env` (`MODEL_CHAT_NAME`, `MODEL_CHAT_REVISION`); the backend refuses any other model (`model_mismatch`). Changing GPU therefore means running `model-connect` again.
4. **Budget rules.** Disconnect the runtime after each session (units drain while connected). Test UI, SQL and prompts against the labelled fake model on the laptop where possible. Keep about 30 units for the defense, beside the Pay As You Go fallback. Units expire 90 days after purchase.

## What was measured

- **L4, Qwen3-14B-AWQ (2026-12-04):** loads and serves beside BGE-M3 and the checker. Naming `awq` forced vLLM's slow AWQ path (about 3.3 tokens/s); `awq_marlin` gave about 28 tokens/s. The 8B keeps `awq` because that is how M1 measured it.
- **Everyday use since 2026-12-04:** the laptop app runs on the 14B. The third round of hard chat questions passed 20 of 20 on it (2026-12-05); the failures before that came mostly from the app's own rules, not from model size.
- **A100, Qwen3-32B-AWQ (2026-12-05):** served and connected for one session; not measured further.
- vLLM 0.11.0 with the pins in `ml/gpu-feasibility/vllm-env-pins.txt` serves all three; opentelemetry is pinned because 1.46.0 broke the server (PR 40).

## Not adopted

- **Qwen3.5-9B** (proposed 2026-12-02: FP8, context 8,192, utilization 0.6): never tested. Its test plan needed a vLLM newer than the pinned 0.11.0, and the 14B on the L4 met the need with the existing pins. Revisit only with a new ADR and the comparison the first version described (20 NileTech questions on both models; verified answers and p95 latency).
- **bge-reranker-v2-m3** after BGE-M3 (ADR 0303): not added. It stays a candidate if recall@5 on the 50 NileTech questions becomes the bottleneck.
- **Caching weights on Google Drive:** not done; a fresh runtime downloads them.

## Consequences

- About 40% fewer GPU hours than on a T4, for a stronger chat model that fits with the embedder and checker on one runtime.
- Recorded evidence (`docs/evidence/`, M7 baselines, the M8 browser tests) was produced on the 8B and stays as it is: it records what was run. The M8 browser tests still use the 8B (`CHAT_MODEL = "Qwen/Qwen3-8B-AWQ"` in cell 3).
- The chat model also writes the answers, so it should not be the only M7 judge (the same bias noted for Qwen3-8B).
