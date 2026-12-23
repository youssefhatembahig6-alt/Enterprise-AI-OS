# Model gateway contract (M2)

The backend knows one gateway **root** (`LLM_BASE_URL`, for example `https://<tunnel-host>`). It must not end in `/v1`; settings reject that, because the chat and embedding paths already contain it. Routes are composed as `root + path`:

| Method | Setting (default) | Served by | Backend method |
| --- | --- | --- | --- |
| `POST` | `MODEL_CHAT_PATH` (`/v1/chat/completions`) | vLLM via the gateway relay, streamed | `chat(messages, purpose, max_tokens, cancel)` |
| `POST` | `MODEL_EMBED_PATH` (`/v1/embeddings`) | BGE-M3 | `embed(texts, cancel)` (dense), `embed_text(texts, cancel)` (dense and sparse; documents) |
| `POST` | `MODEL_CHECK_PATH` (`/check`) | NLI checker | `check(pairs, cancel)` |
| `POST` | `MODEL_PARSE_PATH` (`/parse`) | Docling | `parse_document(filename, data)` |
| `POST` | `MODEL_TRANSCRIBE_PATH` (`/v1/audio/transcriptions`) | Whisper large-v3-turbo | `transcribe(wav)` (voice questions) |
| `GET` | `MODEL_HEALTH_PATH` (`/health`) | gateway | `served_models()` |
| `GET` | `MODEL_READY_PATH` (`/ready`) | gateway → vLLM `/health` + `/v1/models` (token required) | `ready()` (M8 model status) |

Implementation: `backend/app/reporting/model_client.py`; gateway: `ml/model-gateway/gateway.py`.

## Requests

- **Chat**: OpenAI-compatible body with `model = MODEL_CHAT_NAME`, `temperature 0`, `stream true`, `chat_template_kwargs.enable_thinking = false`. The stream must end with a `finish_reason`; an `error` chunk or a missing finish reason is a failure. `finish_reason = length` is treated as malformed output.
- **Check**: `{"model", "pairs": [{"premise", "hypothesis"}]}` → `{"results": [{"entailment", "neutral", "contradiction"}], "model", "revision", "status"}`. Over-long pairs (> 512 checker tokens) are refused with HTTP 422, never truncated.
- **Embed**: `{"model", "input": [...], "return_sparse"?}` → `{"object": "list", "model", "revision", "data": [{"index", "embedding", "sparse"?}]}`. At most 64 inputs; the backend sends 32 at a time. `model` and `revision` are required in the response (see [Embedding identity](#embedding-identity)).
- **Parse**: `{"filename"?, "content_base64"}` → `{"parser", "elements", "notes"}`.
- **Transcribe**: `{"model"?, "audio_wav_base64"}` (16 kHz mono 16-bit WAV, 0.3 to 30 s) → `{"text", "language", "model", "revision", "seconds"}`. The language is English (`en`) or Arabic (`ar`), whichever Whisper finds more likely; the text is never translated. The backend requires `MODEL_SPEECH_NAME`/`MODEL_SPEECH_REVISION` in the response. Called by `POST /api/v1/transcriptions` (signed-in users); neither audio nor text is stored.
- **Health**: `{"models": {"chat": {"model", "revision"}, "embed": {...}, "checker": {...}}, "engine": {"gpu_memory_utilization", "max_model_len", ...}}`. The backend refuses to run unless the chat model and revision equal `MODEL_CHAT_NAME`/`MODEL_CHAT_REVISION` and the engine reports utilization `0.75` and context `4096` when present; a checker, if listed, must be the pinned one. The served payload is recorded in the run's diagnostics.

### Request errors

The gateway checks the token first, then whether the capability is loaded (503), then the body. A refused request never reaches a model. The body is always `{"error": {"code": "<code>"}}`.

| Status | Code | Routes | Cause |
| --- | --- | --- | --- |
| 400 | `invalid_json` | all `POST` | Not JSON, or a value no model input can hold (`NaN`, a number that overflows, a lone surrogate) |
| 400 | `invalid_body` | all `POST` | JSON, but not an object |
| 400 | `model_mismatch` | chat, embed, check | `model` is not the served model. Chat requires it. Embed and check accept a request without `model`, because their response names what was served |
| 400 | `unsupported_request` | chat | `stream` is not `true` |
| 400 | `invalid_messages` | chat | `messages` is not a non-empty list of objects with a string `role` and a string `content` (content parts, `null` and tool calls without text are not supported) |
| 400 | `invalid_input` | embed | `input` is not a string or a list of 1 to 64 strings, or `return_sparse` is not a boolean |
| 400 | `invalid_pairs` | check | `pairs` is not a list of 1 to 16 objects, each with a string `premise` and `hypothesis`. All pairs are checked before any is scored |
| 400 | `invalid_audio`, `invalid_audio_format`, `audio_too_long`, `audio_too_short` | transcribe | Not a base64 WAV; not 16 kHz mono 16-bit; over 30 s; under 0.3 s |
| 400 | `invalid_content`, `invalid_filename` | parse | `content_base64` is missing, not base64, empty or over 10 MB; `filename` is not a string or contains a NUL |
| 401 | `unauthorized` | all but `/health` | Missing or wrong token |
| 413 | `body_too_large` | all `POST` | Over 256 KB (`/parse`: 14 MB; transcribe: 1.5 MB) |
| 422 | `over_token_limit` and other checker statuses | check | The checker refused the pair |
| 429 | `busy` | chat | All chat slots in use |
| 503 | `embedder_not_loaded`, `checker_not_loaded`, `parser_not_loaded`, `speech_not_loaded` | embed, check, parse, transcribe | Capability disabled (the backend reports `speech_unavailable`) |

The backend raises `GatewayRevisionMismatch` for `model_mismatch` and `GatewayProtocolError` with the status and code (for example `400 invalid_pairs`) for the other 400s, 413 and 422.

### Embedding identity

Vectors are stored and searched per embedding space (`{prefix}__{model}_{revision}_{size}`), and two models can have the same vector size. So the backend checks the response that carries the vectors, not only `/health`:

- Every embedding response must state `model` and `revision` equal to `MODEL_EMBED_NAME` and `MODEL_EMBED_REVISION`. The comparison is exact: an abbreviated commit or a branch name does not match.
- `GatewayModelClient` checks this for each batch, dense and hybrid, before it looks at the vectors. One wrong batch fails the whole call, so no vector of that call is returned, and neither an upsert nor a search runs.
- A different or absent identity is `GatewayRevisionMismatch` (`revision_mismatch`). The right identity with a wrong count, size or structure is `GatewayProtocolError` (`protocol_error`).
- `embedding`, `sparse.indices` and `sparse.values` must be JSON arrays. Vector values and weights are finite numbers in float32 range. Indices are unique unsigned 32-bit integers, one per weight. Booleans, numeric strings, `null`, `NaN` and infinities are `protocol_error`, never converted.
- **Ingestion**: the job is retried and the document shows `embedding_unavailable`, as for any model failure. The `retry_scheduled` audit event names the exception class in `details.error`. The active generation stays searchable.
- **Document answers**: the run fails with `model_unavailable` and detail `revision_mismatch`.

The identity is what the gateway declares: `colab_launch.py` downloads the pinned revision and `gateway.py` reports that pin. It is not a hash of the loaded weights.

### Rollout of the embedding identity

The request format did not change. `revision` is an added response field, which older backends ignore.

| Gateway | Backend | Result |
| --- | --- | --- |
| old | old | Works, identity unchecked |
| **new** | old | Works, identity unchecked. The intermediate step |
| new | new | Works, identity enforced |
| old | **new** | Embedding calls fail with `revision_mismatch`: documents wait, then end `failed` after `INGESTION_JOB_MAX_ATTEMPTS`, and document answers fail. Chat, reports, the checker and `/parse` still work |

1. Restart the gateway from a commit with this contract. In the Colab notebooks that is cell 1's `REF`/`COMMIT`.
2. Check the response, then check that the backend already running still indexes and answers a document:

   ```bash
   curl -sS "$LLM_BASE_URL/v1/embeddings" -H "Authorization: Bearer $MODEL_GATEWAY_TOKEN" -H "Content-Type: application/json" -d '{"model": "BAAI/bge-m3", "input": ["identity check"]}' | python3 -c 'import json, sys; r = json.load(sys.stdin); print(r["model"], r["revision"])'
   ```

   It must print `BAAI/bge-m3 5617a9f61b028005a4858fdac845db406aefb181`.
3. Deploy the backend (API and worker).

Roll back in the reverse order: the backend first, then the gateway. No stored data changes in either direction. If the order was wrong, restart the gateway from the new commit. Waiting documents recover on their next retry; those already `failed` need a reindex (`POST /api/v1/documents/{id}/reindex`).

## Transport (M8)

`LLM_BASE_URL` must use `https` unless its host is loopback (`localhost`, `127.0.0.0/8`, `::1`) or a private-network address. The bearer token goes with every request, and settings refuse plain HTTP to anything else. The client never follows redirects (`follow_redirects=False`), and any 3xx is a `GatewayProtocolError`, so a redirect cannot carry the token to another host. `GET /ready` (token required) answers 200 with `{"chat": {"model", "revision", "ready": true}}` only when vLLM itself is up and serving the pinned chat model. Otherwise it answers 503 and the backend raises `GatewayChatServerDown` (`chat_server_down`).

## Service authentication and limits

`Authorization: Bearer $MODEL_GATEWAY_TOKEN` on every request (the gateway compares in constant time; `/health` is public and carries no content). The token is server-side only (`SecretStr`, never logged, never sent to the browser). The gateway receives only the prompt text, never database credentials, signing keys or session tokens, and vLLM listens on `127.0.0.1` behind it.

Timeouts: connect `MODEL_CONNECT_TIMEOUT_SECONDS` (5), per-chunk read `MODEL_READ_TIMEOUT_SECONDS` (60), whole-call deadline `MODEL_CALL_DEADLINE_SECONDS` (240; the measured 400-token report took 113.5 s).

**The deadline of a chat** is one moment, fixed when the call starts. Every attempt, the pause after an outage, the waits for a busy gateway and the attempts to open a connection happen before it, in any mix. A repeat has only the time that is left, and each of its timeouts is cut to that. The deadline is checked with every chunk, so an answer that falls silent is noticed by the read timeout, which can end a little after the deadline.

**Opening a connection** is tried up to seven times, with pauses of 0, 0.5, 1, 2, 4 and 8 s (nothing was sent, so this is safe). For a chat, no attempt starts after its deadline, and cancelling ends a pause at once.

## Cancellation

The workflow passes a `CancelToken`; a watcher thread sets it when `cancel_requested` is stored. The chat loop checks it per chunk and leaves the `httpx` stream context, closing the connection; the gateway then closes its upstream vLLM stream, which aborts the request (M1 measured `num_requests_running` returning to 0 within 0.28 s).

## A busy gateway

`429 busy` means that the gateway is up and every chat slot is in use. It ran nothing, so the backend asks again (`GatewayBusy`, never `GatewayUnavailable`):

- **Waits**: about 1, 2, 4 and 8 s, then every 8 s, each up to a quarter shorter or longer. At most 8 repeats of one call.
- **Budget**: one question waits for at most 30 s in all, the time of its refused requests included. All its model calls share the budget, from reading the question to the last stage of its run, and a request that the gateway takes does not renew it. A run taken over from a dead worker keeps what is left; a wait that was cut short counts as the whole budget. Once it is used up, each later call asks once and does not wait.
- **Deadline**: a wait never goes past the deadline of its call.
- **`Retry-After`** (seconds or an HTTP date) is optional. The backend never asks sooner than it says, and gives up at once when it is longer than what is left of the budget. The gateway does not send it now. A gateway or tunnel that starts to send it needs no backend change, and older backends ignore it.
- **Cancelling** ends a wait at once.
- **Not repeated**: an answer that has started. A tunnel failure keeps its own single repeat, which busy waiting does not multiply.

When the budget ends, an optional stage falls back as it does for an outage: the question's rules, the calculated sentences, the Consultant's fixed rules, a report without its summary (`withheld_model_busy`), an English answer. Otherwise the run ends with `model_busy`.

**Statistics.** `report_runs.stats.model_busy` is `{rejected, waited_seconds}` for the whole question: every refused request and all the waiting, also from before the run existed and from an earlier attempt at the run. It is absent when nothing was refused. `model_calls` holds only answered calls. A question that ends before it has a run stores nothing; each refusal is in the log as `model_busy` with its purpose.

Only chats wait. A 429 on another route is classed as busy and handled as that stage handles any model failure.

## Typed failures

| Exception | Cause | Run outcome |
| --- | --- | --- |
| `GatewayNotConfigured` | No `LLM_BASE_URL` or token in gateway mode | `failed`, `error: model_unavailable` |
| `GatewayUnavailable` | Connect error, 5xx, 404, engine error chunk | same; during drafting only the narrative is withheld |
| `GatewayTimeout` | Connect/read timeout or deadline | same |
| `GatewayAuthError` | 401/403 | same |
| `GatewayProtocolError` | Malformed JSON, missing finish reason, wrong result count or vector size, a request the gateway refused | same (checker: narrative withheld) |
| `GatewayRevisionMismatch` | Served model/revision/engine differs from the pinned configuration; an embedding response states another identity or none; the gateway answers `model_mismatch` | `failed`, `model_unavailable` |
| `GatewayBusy` | 429 until the waiting budget ended | `failed`, `error: model_busy`; during drafting only the narrative is withheld |
| `InferenceCancelled` | User cancelled | `cancelled` |

## Fake mode

`MODEL_MODE=fake` selects `FakeModelClient`, a deterministic double for development and tests. It is refused when `EAIOS_ENV=production`. `/ready` reports `model_inference: "fake"`; every run stores `inference_mode = fake`; every status event and the final verification carry `inference_label = "FAKE INFERENCE (deterministic development double, not model output)"`; the web UI shows that label. Fake runs are integration evidence only.
