# ADR 0901 — Colab L4 GPU, Qwen3.5-9B candidate and a reranker

Status: Proposed (pending planning review). On hold until the team buys the compute units: free Colab gives only a T4, so the test below waits. The code still pins the measured M1 configuration, Qwen3-8B-AWQ on a T4, until the test below passes. Relates to: ADR 0105 (pinned versions), ADR 0303 (retrieval), the [M1 T4 report](../../ml/gpu-feasibility/reports/2026-11-20-target-t4.md), the [gateway README](../../ml/model-gateway/README.md). Recorded on 2026-12-02.

## Context

The team budgets 200 Colab compute units. Community-measured burn rates (Colab doesn't publish them; check in a session before relying on them):

| GPU | VRAM | Units per hour | Hours from 200 units |
| --- | --- | --- | --- |
| T4 | 16 GB | ~1.2 | ~165 |
| L4 | 24 GB | ~1.7 | ~115 |
| A100 40 GB | 40 GB | ~5.4 | ~37 |

The T4 has no bf16 or FP8 and holds the current stack only at utilization 0.75 with a 4,096-token context. The L4 costs about 40% more per hour, holds every model at once with room for an 8,192-token context, and runs FP8 natively.

## Decision

1. **The L4 is the default Colab GPU** for development, evaluation runs and the demo. The A100 is used only for short fine-tuning runs. The T4 stays acceptable for DeBERTa fine-tuning, which is small.
2. **Qwen3.5-9B is the candidate chat model**, served by vLLM with online FP8 quantization (`--quantization fp8 --max-model-len 8192 --gpu-memory-utilization 0.6`). It replaces Qwen3-8B-AWQ only if it passes the test below. Otherwise Qwen3-8B-AWQ stays, moved to the L4.
3. **bge-reranker-v2-m3 is added to retrieval** after BGE-M3 and the eligible-id filter (ADR 0303), reordering the top chunks before the model sees them. It runs on the gateway beside vLLM. Qwen3-Reranker-0.6B is its challenger. It is kept only if recall@5 on the 50 NileTech questions improves.
4. **Budget rules.** Disconnect the runtime after each run (units drain while connected). Cache weights on Google Drive. Test UI, SQL and prompts against the labelled fake model on the laptop. Keep about 30 units for the defense, beside the Pay As You Go fallback. Units expire 90 days after purchase.

## Test before switching (one L4 session, about 2–3 hours, about 5 units)

1. Install a vLLM version that supports Qwen3.5 in a new env pin file next to `ml/gpu-feasibility/vllm-env-pins.txt`. Record the version.
2. Pin `Qwen/Qwen3.5-9B` to an exact Hugging Face revision.
3. Start it with the flags in Decision 2, beside BGE-M3, the reranker and the DeBERTa checker. Pass: all four load and serve together, with no out-of-memory error at `--max-num-seqs 8` under the M1 concurrency check.
4. Run 20 NileTech questions (router, SQL drafts, report sentences, cited document answers) on both models. Pass: Qwen3.5-9B is at least as good on verified answers and tool calls, and its p95 latency isn't worse.

## If it passes — files to change in one PR

- Pins and flags: `backend/app/config.py` (`MODEL_CHAT_NAME`, `MODEL_CHAT_REVISION`, expected utilization 0.6, context 8192), `ml/model-gateway/gateway.py`, `ml/model-gateway/colab_launch.py`, `scripts/m8_connect_gateway.py`, `scripts/m8_chat_ui_check.py`, `ml/colab-m8-chat/run_m8_chat_colab.py`.
- Tests that assert the pins: `backend/tests/unit/test_model_gateway_contract.py`, `backend/tests/unit/test_model_client.py`, `apps/web/test/modelStatus.test.ts`.
- Docs: the gateway README's measured configuration, [runbook](../runbook.md) (status badge text, model table, Colab steps), the new L4 report under `ml/gpu-feasibility/reports/`.
- Evidence already recorded on the T4 (`docs/evidence/`, the defense bundle, M7 baselines) stays as it is. It records what was run.

## Consequences

- About 40% fewer GPU hours than the T4, in exchange for a longer context, a stronger model and a reranker that all fit on one runtime.
- Qwen3.5-9B also writes the answers, so it should not be the only M7 judge (the same bias noted for Qwen3-8B).
- Colab's GPU availability is not guaranteed. If no L4 is free, the T4 configuration still works with Qwen3-8B-AWQ.
