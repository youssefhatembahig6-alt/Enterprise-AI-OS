# M2 model gateway (Colab GPU)

The backend talks to models through one gateway root URL (`LLM_BASE_URL`). This directory contains that gateway for the Colab T4 runtime. Inference never runs on the laptop.

| Route | Backed by | Used by M2 |
| --- | --- | --- |
| `GET /health` | served models, pinned revisions, engine settings | yes: the backend refuses to run unless the chat model and revision match, and refuses a different checker |
| `GET /ready` | M8, token required: asks the chat server itself (vLLM `/health` and `/v1/models`) whether it is up and serving the pinned Qwen; 503 `chat_server_unreachable`, `chat_server_unhealthy`, `chat_server_error` or `chat_model_not_served` otherwise | the backend's model status ("Connected" in the chat header) requires it |
| `POST /v1/chat/completions` | local vLLM, streamed relay | yes: router fallback, SQL drafts, report sentences |
| `POST /v1/embeddings` | BGE-M3; the response states the served `model` and `revision`, and the backend refuses vectors without the pinned ones | no (M3); separate route so it is never conflated with chat |
| `POST /check` | DeBERTa-v3-base-mnli-fever-anli | yes: narrative claim scores (development baseline, not the M7 checker) |
| `POST /v1/audio/transcriptions` | openai/whisper-large-v3-turbo @ `41f01f3f…`, fp16 in this kernel (about 1.6 GB) | Voice questions: English or Arabic speech to text (16 kHz mono WAV, up to 30 s); enabled when `SPEECH_PATH` is set (`colab_launch.py` always sets it) |
| `POST /parse` | Docling 2.151.1 (M1 pins) in its own venv, `docling_worker.py` per document | M3: PDF ingestion (layout, tables, OCR); enabled when `DOCLING_PYTHON` is set |

Every route except `/health` requires `Authorization: Bearer $GATEWAY_TOKEN`. Closing a chat stream closes the upstream vLLM stream, which aborts the request (measured in M1). The checker refuses inputs longer than 512 tokens instead of truncating them; the backend then withholds the narrative and publishes only the deterministically verified table. Malformed requests and requests for another model get a 400 with an error code before any model runs ([codes](../../docs/contracts/model-gateway.md#request-errors)).

**Update order:** restart the gateway from the new commit before deploying a backend that requires the embedding identity ([rollout](../../docs/contracts/model-gateway.md#rollout-of-the-embedding-identity)).

## Measured configuration

> **GPU and chat model ([ADR 0901](../../docs/adr/0901-colab-l4-and-qwen35-candidate.md)):** the L4 is the default Colab GPU and serves `Qwen/Qwen3-14B-AWQ` @ `31c69efc29464b6bb0aee1398b5a7b50a99340c3` with `--quantization awq_marlin`; an A100 serves `Qwen/Qwen3-32B-AWQ` @ `0499c3ac83fdef8810b907a23894ba91e95eddd8`. `GATEWAY_CHAT_MODEL` (notebook cell 3) picks one. The table below is the measured M1 T4 configuration; the other settings are the same for all three.

Pinned in [`gateway.py`](gateway.py) and in the backend settings (`MODEL_*_REVISION`), from the [M1 T4 report](../gpu-feasibility/reports/2026-11-20-target-t4.md):

| Setting | Value |
| --- | --- |
| Chat | `Qwen/Qwen3-8B-AWQ` @ `4da05a8edb55c6046cce958586c33b61da07bb79`, `--quantization awq --dtype half` |
| Context and batch | `--max-model-len 4096 --max-num-seqs 8` |
| GPU memory | `--gpu-memory-utilization 0.75` (0.85 ran out of memory under concurrent load) |
| Embedder | `BAAI/bge-m3` @ `5617a9f61b028005a4858fdac845db406aefb181` (fp16) |
| Checker | `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli` @ `6f5cf0a2b59cabb106aca4c287eed12e357e90eb` (fp16), threshold 0.5, uncalibrated |
| vLLM environment | `ml/gpu-feasibility/vllm-env-pins.txt` (vllm 0.11.0, transformers 4.56.2, fastapi 0.165.1, opentelemetry 1.45.3) |

## Running it (manual, owner-operated)

1. Open a Colab T4 runtime and install the pinned vLLM environment into `/content/vllm-env`, exactly as cells 1–5 of the [M1 notebook](../gpu-feasibility/m1_gpu_feasibility.ipynb) do.
2. In the kernel: clone this repository to `/content/Enterprise-AI-OS`, `pip install -r /content/Enterprise-AI-OS/ml/model-gateway/requirements.txt`, then:

   ```python
   import os, secrets
   os.environ["GATEWAY_TOKEN"] = secrets.token_urlsafe(32)
   print(os.environ["GATEWAY_TOKEN"])  # copy once into the backend .env, then clear the output
   %run /content/Enterprise-AI-OS/ml/model-gateway/colab_launch.py
   ```

3. Expose `127.0.0.1:8100` through a tunnel (the specification names ngrok). **Usage gate:** Google's Colab FAQ restricts remote proxies and unrelated web services on managed runtimes. Confirm that this interactive, short-lived demonstration is acceptable before opening a tunnel; if it is not, record that as a blocker rather than working around it (planning roadmap, "Colab feasibility has two gates").
4. On the laptop, set in `.env`: `MODEL_MODE=gateway`, `LLM_BASE_URL=https://<tunnel-host>` (the root, no `/v1`) and `MODEL_GATEWAY_TOKEN=<token>`. Restart the API and worker.
5. Capture the demonstration: `python3 scripts/m2_demo_capture.py` (see [docs/runbook.md](../../docs/runbook.md)).

## M3: embeddings and the retrieval measurement

`POST /v1/embeddings` with `"return_sparse": true` returns BGE-M3's dense vector and its sparse lexical weights (`{"indices", "values"}`), using the M1 notebook's sparse head. The backend uses them for ingestion and for dense or hybrid (RRF) retrieval.

To produce the real retrieval comparison without a tunnel, run Qdrant in the same Colab runtime and the harness over loopback, as the M2 demonstration did with the API:

```bash
# in Colab, after colab_launch.py is serving on 127.0.0.1:8100
wget -q https://github.com/qdrant/qdrant/releases/download/v1.15.4/qdrant-x86_64-unknown-linux-gnu.tar.gz
tar xzf qdrant-x86_64-unknown-linux-gnu.tar.gz && (./qdrant >/content/qdrant.log 2>&1 &)
cd /content/Enterprise-AI-OS/backend && pip install -r requirements.lock --no-deps -q
MODEL_MODE=gateway LLM_BASE_URL=http://127.0.0.1:8100 MODEL_GATEWAY_TOKEN=$GATEWAY_TOKEN \
  python -m app.cli retrieval-eval --qdrant http://127.0.0.1:6333 --out /content/retrieval-eval.json
```

These Colab steps have not been exercised yet; Colab's Python version may need the backend dependencies installed without `--require-hashes`. The JSON records the embedding space and revisions, Qdrant version, corpus and case hashes, per-case ranks, and recall@1/@5, MRR@5 and document recall@5 for dense and hybrid.

## M3: Docling

`POST /parse` takes `{filename, content_base64}` (up to 10 MB; the route alone accepts bodies up to 14 MB) and returns `{parser: "docling-<version>", elements: [...], notes: {...}}`, one conversion at a time. The worker runs on the CPU by default (`DOCLING_DEVICE`), because vLLM holds 0.75 of the T4. `/health` lists the parser and its version. The full acceptance run, with the application next to the gateway over loopback, is [`ml/colab-m3`](../colab-m3/README.md).

## Tests

`backend/tests/unit/test_model_gateway_contract.py` loads this exact file with stub models on CPU and drives it with the backend's `GatewayModelClient`: route composition, auth, streaming relay, checker refusal of over-long input, the vLLM command flags, request validation on every `POST` route, the embedding identity, the `/parse` contract into the backend parser, the fallback signal when Docling is not loaded, and the Docling subprocess runner.

### Everyday notebook on T4

The M8 notebook selects `GATEWAY_PROFILE=t4` for the pinned 8B model on a GPU
with at most 20 GiB. This sets the vLLM memory fraction to 0.65 and enables
`--enforce-eager`. The ordinary profile keeps 0.75. L4 and A100 continue to use
their existing model choices. Run cell 3 in a fresh runtime after changing
profiles. The laptop's `model-connect` checks the announced model and memory
fraction, then updates the backend setting. Cell 5 retries a tunnel failure
before replacing that tunnel only. It cannot restart a terminated runtime.
