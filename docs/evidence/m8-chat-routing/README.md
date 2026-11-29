# M8 automatic chat routing and private chat history: evidence

Branch `feature/m8-chat-routing-history`, stacked on PR #22 (`feature/m8-real-model-chat`), whose General mode it routes to. Synthetic NileTech fixtures only.

## Merged commit `5d7db37` (main after PR #23): closeout validation, 29 November 2026

Fresh clone of `origin/main` at `5d7db3781f4f255cf0d36046cc52e9eca1bc6db5`, clean worktree. Disposable Compose project `eaios-m8cc` (web :33000, API :38000, Mailpit :38025, own volumes and image tags, override and secrets outside the repository), seeded with `seed`, `import-business-data` (fingerprint matches source), the document corpus and the 3 legal contracts. The owner's `eaios` and `eaios-m7acc` stacks were not touched. Host: Debian 13, Python 3.13.5, Node 20.19.2, Playwright 1.55.0 (headless Chromium).

| Run (13:26–13:34 UTC) | Inference | Result |
| --- | --- | --- |
| `scripts/dev.py check` (Ruff, format, Mypy, unit tests, ESLint, tsc, Vite build, compose config) | none | **PASS**; unit tests 752 passed, 5 skipped |
| `npm run test:web` / `npm run test:desktop` | none | **46/46** / **26/26** pass |
| `scripts/dev.py test-backend -q` (Compose, real PostgreSQL 17.6 + Redis + Mailpit) | Fake | **1239 passed, 6 skipped**, exit 0 (4 min 54 s) |
| `smoke_stack.py`, `m2_demo_capture.py`, `m6_demo.py` | Fake | **PASS**: 13 smoke checks; 291 orders, net USD 80,934,385.00 verified; exactly one Mailpit message ([m2](2026-11-29-merged-5d7db37-local-fake/m2-demo-capture.json), [m6](2026-11-29-merged-5d7db37-local-fake/m6-demo.json)) |
| Browser check, test build (`VITE_TEST_ALLOW_FAKE_MODEL=true`) on :33101 → :38000, `--expect-inference fake --mailpit http://localhost:38025` | **Fake** (UI and plumbing only, never model evidence) | **PASS**, 11/11 ([JSON](2026-11-29-merged-5d7db37-local-fake/ui-check-fake-mailpit.json)) |
| Real-model-only gate, normal UI :33000 against the fake-mode backend, `--expect-inference offline` | Fake backend = **Real model offline** | **PASS**, 3/3: Send disabled, 0 requests sent, saved chats open ([JSON](2026-11-29-merged-5d7db37-local-fake/ui-check-offline-gate.json)) |
| **Real Qwen, Colab T4, at `5d7db37`** | Real | **PENDING** (owner's run; notebook cell 1 now pins `COMMIT`, see `fix/m8-colab-pin-commit`) |

**Email draft from the selected report (fake test double).** The report run `6c2898ef-8b30-4911-8ebd-57c1a261a56d` (Fulfilled sales, Q1 2026) → **Send email** → finance.reader → **Prepare draft for approval** created exactly one new draft, `a8771bb7…`, whose `source_run_id` is that same run, status `draft`, no delivery, Approvals row **Pending approval** with **Approve this version** and no question form ([screenshot](2026-11-29-merged-5d7db37-local-fake/5-email-pending-approval.png)). After **Approve this version** → **Send now**: `delivered`, 1 attempt, Mailpit 0 → **1**, the one message's subject *Verified report: Fulfilled sales, Q1 2026* to finance.reader ([screenshot](2026-11-29-merged-5d7db37-local-fake/5b-email-delivered.png)). Checked again afterwards through `GET /api/v1/actions/email-drafts` (one draft, same `source_run_id`, Message-ID equal to the single Mailpit message's).

The browser check's draft scenario has one report in the chat, so it proves "that answer's own run", not a choice between two reports; the choice between several reports is covered by the web tests (`emailDraft.test.ts`).

| Run | Inference | Result |
| --- | --- | --- |
| Browser check, answering checks: automated-test UI build (`VITE_TEST_ALLOW_FAKE_MODEL=true`) on :13101 → disposable API :18000, with `--mailpit`, 29 Nov 2026 00:30 UTC | **Fake** (labelled test double; UI and routing evidence only, never model evidence) | **PASS**, all 11 checks incl. `email_draft` (Pending approval → Approve → Send now → delivered, Mailpit 5 → 6) and the history-loading race ([JSON](2026-11-28-local-routing-history-fake-model.json)) |
| **Real Qwen, Colab T4**, 29 Nov 2026 00:02–00:06 UTC, commit `e57dbda` | **Real Qwen3-8B-AWQ** | **PASS** 10/10 + offline gate 3/3 (section below) |
| Real-model-only gate, **normal** UI (:13000) against the fake-mode backend, 14:10 UTC | Fake backend = **Real model offline** | **PASS**, 3/3: badge **Real model offline**, Send disabled and nothing sent on Enter, saved chat opens ([JSON](2026-11-28-local-offline-gate-fake-mode.json)) |
| Real-model-only gate, normal UI against a **gateway-mode** API whose gateway is unreachable (`error: unavailable`), 14:12 UTC | Gateway unavailable | **PASS**, 3/3 ([JSON](2026-11-28-local-offline-gate-gateway-unavailable.json)) |
| Backend integration tests (`tests/integration/test_m8_chat_history.py`), real PostgreSQL 17.6 + Redis | Fake | **10 passed** |
| Routing unit tests (`tests/unit/test_chat_routing.py`) | none (rules only) | **71 passed** |
| Web tests: reopening hides saved answers every time, also during a live reply; real-model-only `canSend` (`apps/web/test/chat.test.ts`, `modelStatus.test.ts`) | none | **pass** (web 47/47) |

## Colab T4 on the real Qwen gateway (owner's run, 29 November 2026)

`m8-chat-evidence-20261129T000656Z.zip` (SHA-256 `c592601de3fcf6127d16fda316c89db8c21bee01e54da9baa2f2403a76cbd462`), notebook cells 1–5 on a Tesla T4. Application commit `e57dbda` (clean worktree); gateway `Qwen/Qwen3-8B-AWQ@4da05a8edb55c6046cce958586c33b61da07bb79`, BGE-M3, vLLM 0.11.0; everything on loopback. Both checks passed (exit 0 and a passing report from that run). Reports, `versions.json` and key screenshots: [2026-11-29-colab-t4-real-model/](2026-11-29-colab-t4-real-model/); service logs stay in the bundle.

| Check (real Qwen) | Result |
| --- | --- |
| status_badge | **Connected · Qwen3-8B-AWQ** (verified, authenticated) |
| hello | **General**: *"Hello! How can I assist you today?"*; `general` call 30.8 s, 10 tokens |
| general | **General**, uncited; `general` call 33.1 s, 129 tokens |
| documents_leave | **Documents**: *"Up to five unused days may be carried into the first quarter of the next year. Carried days expire on 31 March."* with 2 citations; the citation opened (`GET …/citations/c1` 200, *text hash verified*); `answer` call 61.8 s, 100 tokens |
| sales_report | **Sales report (SQL)**: net USD 80,934,385.00, tax USD 11,330,813.90, gross USD 92,265,198.90; `sql` 24.7 s / 88 tokens, `report` 42.0 s / 147 tokens; the email form opened for that report (revision before "Send email") |
| clarify | One short clarifying question, no run |
| revalidation | Older cited answer hidden during the re-check (*Re-checking your access…*, no citation) and after it (`access_revoked`, citation 404) while the newer reply ("hello") finished on real Qwen; restored after the membership came back |
| history | Second employee: not listed, open 404, delete 404; deleted chat gone from the API and after reload |
| sales_refusal | **Documents**, `no_sources`, no restricted figures |
| **offline gate** (second API on :18001 with an unreachable gateway, `error: unavailable`) | **Real model offline**; Send disabled and **0** requests sent on Enter; the offline notice shown; a saved chat (cited Documents answer) still opened |

This run is the headless browser check of cells 1–5; the cell 7 preview window (a person typing in it) was not part of this bundle. It predates "Send email" drafting and the history-loading race fix (revision after `e57dbda`), which are verified locally below.

## Browser check (fake model)

`scripts/m8_chat_ui_check.py --expect-inference fake`. There is no source picker; every question was typed and sent, and the server routed it.

| Check | What happened |
| --- | --- |
| status_badge | **FAKE model (test build)** (only in the automated-test build; normal builds show **Real model offline** for a fake backend and **Connected · Qwen3-8B-AWQ** on the gateway) |
| no_source_picker | The composer has no Source control |
| hello | Routed to **General** (`route_reason: greeting`); reply published, no citations |
| general | *"Explain in plain words what a confusion matrix is."*: **General**, uncited, saved to the same chat |
| documents_leave | *"How many unused leave days can I carry into next year, and when do they expire?"*: **Documents**, cited; the citation opened the passage (`GET …/citations/c1` 200, *text hash verified*) |
| sales_report | *"What were fulfilled sales in Q1 2026?"*: **Sales report (SQL)**, verified table (291 orders, net USD 80,934,385.00), **Numbers match query rows**; **Email this report for approval** opened the approval form for *Fulfilled sales, Q1 2026* (nothing drafted or sent) |
| clarify | *"the numbers?"*: **Clarifying question** — *"Could you say a little more? Is this about a company policy or document, sales figures for a period, a contract, company code or a general question?"*; no run started |
| revalidation | Same session, no reload. A newer question ("hello") was sent in the same chat and held in flight before the switch; during the re-check the older answer was hidden while the newer reply still showed *Working…*, and after the older answer's replay ended with `access_revoked` the newer reply finished normally (**General**). finance.reader first asked *"Why did collections lag revenue in Q1 2026?"* (**Documents**, cited from the finance commentary) and opened the citation; switched to a new chat; access.admin removed finance.reader from `finance-team`; the chat was reopened from Recents with its replay held open. **During** the re-check: only the question, the **Documents** label and *Re-checking your access…*; no text, no citation, no passage, old text absent from the page. **After**: *"You no longer have access to this answer, so it is hidden. (access_revoked)"*, no citation, no restricted marker; the citation endpoint returned **404**. Membership was restored (in a `finally`) and the next reopen showed the answer again |
| history | After a reload and a new sign-in, all three chats were under **Recents**; the first reopened with both answers replayed and labelled **General**; sales.reader got `listed: false`, open **404**, delete **404**, and saw none of finance.reader's chats; **Delete** with confirmation removed it from Recents and the API, and it stayed gone after another reload |
| sales_refusal | sales.reader: *"Why did collections lag revenue in Q1 2026?"* routed to **Documents**, the no-sources refusal, no restricted figures on the page |

## What the integration tests add (real PostgreSQL)

- "hello" → General; a sales question → the verified SQL report with SQL-evidence citations; a vague request → a clarifying question with **no run row**; an explicit API `mode` still runs that handler.
- Conversations persist across sign-ins, list most-recent first, and reopen through the run (the first replayed event carries the handler label).
- Retrying with the same `client_request_id` adds no second turn.
- Another employee in the same organization and an employee of another organization both get 404 on open, append (`conversation_id` on `POST /chat`, which also creates **no run**) and delete; unknown ids look the same.
- The owner's delete returns 204, removes the turns, is audited (`chat.conversation.delete`), and the chat stays gone (404 on open, delete and append).
- The database's RESTRICTIVE `owner_only` policy: a query **without** an owner filter, in another employee's session, sees and deletes nothing, and planting a row for another owner is refused by row-level security.
- After the employee loses access (finance team membership removed), the saved chat still lists the run, but replaying it ends with `access_revoked` and no content, and its SQL evidence returns 404.

## Routing revision (PR #23 review)

- A greeting in front of a request keeps the request's intent: *"Hi, what is our leave policy?"* → Documents, *"Good morning, what were fulfilled sales in Q1 2026?"* → Sales report, *"hello, when do our contracts expire?"* → Contracts. A greeting alone ("hello", "thanks, that helped") → General.
- Ordinary questions → General: *"What is a contract?"*, *"What's an NDA?"*, *"Define a termination clause."* (definitions that do not name the company's own), *"How many days are in February 2026?"*, *"What day of the week is 1 March 2026?"* (a period without business-figure words).
- Unchanged: *"What were fulfilled sales in Q1 2026?"* → Sales report (`sales_terms`); *"What is our contract with Red Sea Logistics?"* → Contracts.

## Revision: record requests, reopen during a live reply, real-model only

- *"Help me find our board minutes"* → Documents (small talk now matches only a whole message, so "help" alone is still General); *"What is a customer in the board memo?"* → Documents (a definition that points at a specific company record is about that record). *"What is a customer?"*, *"What is a memo?"*, "hello" stay General.
- Reopening a chat hides and re-checks every completed answer even while a newer reply is streaming; the live reply is not replaced or replayed and finishes normally.
- The employee-facing chat is real-model only: Send is enabled only while the backend has verified the pinned Qwen (authenticated readiness); a fake-mode backend or an unavailable gateway shows **Real model offline**. The fake model stays a test double behind `VITE_TEST_ALLOW_FAKE_MODEL=true`.
- **Real Qwen:** the owner's Colab T4 run at `e57dbda` passed the routed check and the offline gate (section above).

## Revision: chat-only questions, email drafts from chat, reopen race

- The Approvals page has no question form any more (the report form was removed): every question starts in the chat.
- **Send email** under a verified report → recipient → **Prepare draft for approval** creates the draft from that answer's own run (`source_run_id` = the report's run) and opens Approvals on it as **Pending approval**. Delivery still needs **Approve this version** → **Send now**. Locally (fake test double, disposable stack): draft for run `2de53f4e…` = the report's run, status `draft`, no delivery; after Approve → Send now: `delivered`, Mailpit 5 → 6. An unauthorized recipient is refused in the chat's form.
- **Reopen race.** A newer reply that finishes while the reopened chat's history is still loading was replaced by a hidden placeholder that was never replayed (left at *Re-checking your access…*). It is now kept as it is. The web reducer test reproduces it and fails on the previous code; the browser check's revalidation scenario now holds the history request and lets the newer reply finish first (it passes on both builds there because a request held before reaching the server has no run id yet, so the old code replayed it; the reducer test covers a reply that already streams with a run id).
