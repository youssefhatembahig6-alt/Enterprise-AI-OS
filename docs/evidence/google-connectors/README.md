# Evidence — Google Drive PDFs and Gmail (ADR 0604)

Branch `feat/google-connectors`, base `origin/main` 76aff39. Recorded on 13 Dec 2026.

Most of this file used a fake Google: the in-process fake in the tests, or the `fake-google` Compose service. The section **Real Google (live stack, 13 Dec)** below is the exception: it ran against the owner's real Google account, real Drive folder and the real model on Colab. No real email was sent at any point (`GMAIL_LIVE_SEND_ENABLED=false`).

## Planner review fixes (review of bcca155, 13 Dec)

All of these were tested with the fake Google only. No real email was sent, the owner's Google account was not touched, and the live `.env` was not changed.

"Fails without the fix" means the test was run with the fix stashed and failed.

| Finding | Commit | Regression tests | Fails without the fix |
|---|---|---|---|
| CI: `mypy app tests` (4 errors) | 1421f42 | narrowed with `isinstance`/`is not None`, no ignores; 314df05 also removes the file's older `type: ignore` lines | n/a: mypy is clean on 255 files |
| P1: changing or clearing `GOOGLE_DRIVE_ALLOWED_ROOT` | 7dddd61 | `test_changing_the_allowed_root_denies_indexed_documents_before_any_sync[changed, cleared]`. With no sync in between: search abstains for the operator and a reader, citation reopen is refused, approval is refused, an already-queued delivery is not delivered, and nothing is sent. Restoring the root restores access | yes (2/2) |
| P1: pending OAuth after disconnect | 05ea5af | `test_a_full_disconnect_expires_a_pending_sign_in`, `test_a_stale_callback_cannot_restore_a_disconnected_connection` (the code is never exchanged), `test_a_callback_racing_a_disconnect_never_leaves_google_connected` (3 rounds) | yes for the first two. The race test is a guard (no deadlock, never connected) and also passed before |
| P2: OAuth scopes | 4ed751c | an outside scope at sign-in is refused and revoked (full Drive, `profile`, `gmail.readonly`); canonical identity scopes are stored; a scope removed at Google is dropped at refresh and at reconnect; a broader scope at refresh means `reconnect_required` with tokens erased; a refresh with no scopes is not used; a unit test for canonical names and the allowlist | 5 of 9 (the others were covered by the old blocklist) |
| P2: Gmail message id | f3ce13a | 11 unit cases (null, empty, number, list, object, non-ASCII digits, space, 129 characters, a non-object body, non-JSON); an integration test where Google takes the message but the id is null, a number, empty or missing: the email is `uncertain` and never sent twice; a real id is accepted | unit 3/11, integration 2/4 (null, number) |
| P2: demo account permissions | 314df05 | an admin `--like` template is refused; a widened existing `google_operator` role is refused, not reused; an empty department is refused; each refusal changes nothing | yes (3/3) |

## Real Google (live stack, 13 Dec)

Live stack `eaios` (localhost:3000/8000), branch deployed at 0b8eab5, Qwen3-14B-AWQ on a Colab L4 through the gateway. Tenant `niletech`. The owner did the Google consent in the browser; nothing else was done by hand.

| Check | Result |
|---|---|
| OAuth: Drive, then Gmail, as niletech.assistant.demo@gmail.com | **real, pass**. Connection active; granted scopes exactly `openid`, `userinfo.email`, `drive.readonly`, `gmail.send`; refresh token stored sealed; audit `connected` ×2 |
| Folder setup and sync of folder `1Myxa9p7…` | **real, pass**. 2 PDFs indexed (Travel-Policy, Expense-Guide), 0 skipped, source `ready` |
| Automatic sync (tenant sync mode `demo`, every 15 min) | **real, pass**. Manual setup sync 07:04 UTC; the scheduler synced again on its own at 07:20, `succeeded`, nothing changed |
| Test 1, travel deadline (Drive only) | **real, pass**. "14 calendar days after the trip ends", cites Travel-Policy p1 with the exact quote; quotes verified, checker 0.98 |
| Test 2, receipt rule | **real, pass**. "750 EGP or more", cites Expense-Guide p1 |
| Test 3, both facts | **real, pass**. Two sentences, citing Travel-Policy p1 and Expense-Guide p1 |
| Test 4, the Arabic question | **real, failed first, then fixed, pass**. Before 0b8eab5 it abstained (`no_sources`): the Drive branch skipped translation, so the word-overlap filter compared Arabic with English. After the fix: both facts in Arabic beside the exact English quotes, both citations. One Arabic sentence is awkwardly worded by the model; the numbers are right |
| Test 5, missing information ("daily hotel allowance for Dubai") | **real, pass**. Abstained, `no_sources`; nothing invented |
| Test 6, "Prepare an email summarizing both … for the manager" | **real, pass**. The chat produces a cited Drive answer and sends nothing. Prepare email lists only the manager (marked "your manager") and the operator as able to receive, because only they can open both PDFs. A Gmail draft (`source_kind=drive_answer`) with both citations was created and left unapproved. Outbox afterwards: 15 Mailpit rows from before, **0 Gmail rows** |
| Test 7, regressions on the live stack | **real, pass**. Company scope: "total sales in Q1 2026" published (report, figures verified); an Arabic leave question published (documents) |
| Access: finance.reader, who is not shared on the folder, asks Drive-only | **real, pass**. Abstained, nothing from the PDFs |
| Test 8, destructive and failure cases (revoke at Google, deleted or edited file, token refresh failure, uncertain Gmail send) | **mocked only**, by design: these would modify the owner's real Drive or send real mail |

| Live Gmail send (owner approved in chat) | **real, pass**. Live sending turned on, the Test 6 draft approved and sent to niletech.manager.demo@gmail.com at 07:36 UTC: outbox `delivered`, Gmail accepted it in 1 s and returned a message id. Live sending was turned off again right after; the owner found it in the manager's **Spam** folder (new sender account), then asked for live sending to stay on |
| Live Gmail send with a PDF (owner asked in chat) | **real, pass**. Operator ran "total sales in Q1 2026" (published, figures verified), made a Gmail draft to the manager with the report PDF (`verified-report-net-sales-orders-and-tax-q1-2026-fulfilled-orders.pdf`, 17,339 bytes), approved and sent it: `delivered`, Gmail message id returned at 07:41 UTC. The owner confirmed it arrived and the PDF opens |

Not run against real Google: Drive change/delete propagation (would modify real documents), disconnect/reconnect (left connected for the owner).

## Labels

- **mocked**: automated test against the fake Google, real PostgreSQL/RLS, Redis, Qdrant, the storage service, Mailpit and Celery workers.
- **app (fake)**: the rebuilt app run as a separate Compose project (`eaios-gapp`, ports 33000/38000/38025/38090, its own image tags). The browser pane and Electron talked to it, with the fake Google and the labelled fake model.
- **not tested**: needs the owner's Google account or the real model.

## Commands and counts

| Check | Command | Result |
|---|---|---|
| Lint, types, build | `npm run lint && npm run typecheck && npm run build` | pass |
| Evaluation check | `.venv/bin/python -m app.evaluation check --base origin/main --git-history` (CI uses `--ci-base`) | passed |
| Web tests | `npm run test:web` | 169 / 169 pass (includes `google.test`) |
| Desktop tests | `npm run test:desktop` | 112 / 112 pass (includes `googleConsent.test`) |
| Backend lint | `cd backend && .venv/bin/ruff check app tests && .venv/bin/ruff format --check app tests` | pass |
| Backend types (CI command) | `.venv/bin/mypy app tests` | no issues, 255 files |
| Full backend suite | `.venv/bin/pytest -q tests` (needs the test PostgreSQL, Redis, Qdrant and Mailpit) | 2783 passed, 6 skipped, 15 min 15 s (at 314df05) |
| Google units | `.venv/bin/pytest -q tests/unit/test_google_units.py` | 37 passed |
| Google integration | `.venv/bin/pytest -q tests/integration/test_google_connectors.py` | 65 passed |
| Compose | `docker compose --env-file .env.example config --quiet` | pass |

The six skips in the full suite were there before this branch: the Mailpit restart test needs `TEST_MAILPIT_RESTART_CMD`, and five source-data tests need the original export, which is not on this machine.

## Acceptance matrix

| Area | Case | Evidence | How |
|---|---|---|---|
| Setup | No Google settings: the app works, Google shows as unavailable | mocked | `test_without_google_settings_…`, `test_a_missing_key_file_…`, web `google.test` |
| OAuth | Operator only; other tenants never see the connection | mocked | `test_only_the_designated_operator_…`, `test_another_tenant_…` |
| OAuth | Denied consent, wrong account (grant revoked), partial grant, no offline access | mocked | four tests: `test_denied_consent_…`, `test_a_different_google_account_…`, `test_a_partial_grant_…`, `test_a_first_connection_without_offline_access_…` |
| OAuth | State works once; expired, superseded or signed-out requests fail | mocked | three tests: `test_a_state_works_once_…`, `test_an_expired_or_superseded_…`, `test_a_signed_out_operator_…` |
| OAuth | PKCE S256, nonce, `aud` and `email_verified` checks | mocked | `test_google_units.py` |
| OAuth | Drive then Gmail share one connection; incremental scopes | mocked + app (fake) | `test_drive_then_gmail_…`; screenshots 02, 05 |
| Tokens | Sealed at rest; refresh; revocation leads to reconnect; disconnect erases tokens and bumps the generation | mocked + app (fake) | tests; on the app, `disconnect all` gave `revoked`, generation 1→2 and both sealed tokens NULL |
| Tokens | The callback query is never logged | mocked | `test_the_callback_query_is_never_logged` |
| Drive | Only PDFs under the root: the Markdown note is skipped and the PDF in a sibling folder is never imported | mocked + app (fake) | `test_only_pdfs_under_the_allowed_root_…`; screenshot 02 ("2 PDFs · 1 skipped") |
| Drive | Drive-only answer with PDF and page citation | mocked + app (fake) | `test_a_drive_only_answer_…`; screenshots 03, 04 (Travel Policy, page 2, text hash verified) |
| Drive | Drive-only never falls back; an unanswerable question abstains; a user without access gets nothing | mocked | three tests |
| Drive | Edit, remove, unshare and restore follow Drive; stale permissions deny | mocked | `test_edit_remove_unshare_and_restore_…`, `test_stale_permissions_…` |
| Drive | Disconnect denies at once; a sync that outlives a reconnect is superseded | mocked + app (fake) | tests; screenshot 16 (the reader's scope fell back to Company by itself) |
| Drive | Answer from two PDFs in one reply | **not tested** | The fake model quotes one passage per answer. This needs the real model. |
| Gmail | Approved report sent once with the exact PDF (raw MIME and attachment SHA-256) | mocked | `test_an_approved_report_goes_through_gmail_once_…` |
| Gmail | Concurrent dispatch sends once; the provider never changes; never falls back to Mailpit | mocked | three tests |
| Gmail | Kill switch, allowlist, bound sender, disconnect or reconnect block | mocked | four tests |
| Gmail | Timeout or 5xx → uncertain and never resent; refused connection or 429 → retried once; 401/403 → blocked and reconnect | mocked | three tests plus the units' outcome parametrize |
| Gmail | Worker dies after the request started | mocked (shared path) | Gmail rows use ADR 0601's attempt marker and recovery. There is no Gmail-specific worker-kill test. |
| Drive answer email | Cited answer emailed with sources, no attachment | mocked + app (fake) | `test_a_cited_drive_answer_…`; screenshots 05, 06; the fake received exactly one `text/plain` message from the operator to finance.reader with "Sources: [c1] NileTech Travel Policy, page 2" |
| Drive answer email | Changing the PDF from 14 to 21 days blocks the old draft, and the new answer says 21 | mocked + app (fake) | `test_a_changed_pdf_blocks_…`; screenshots 07, 08 and 14 (Electron) |
| Drive answer email | A recipient who lost Drive access is refused; a company answer cannot be sent as a Drive answer | mocked + app (fake) | tests; in the dialog only people the files are shared with can be picked |
| Provisioning | Demo users added once; existing users never changed | mocked + app (fake) | test; `google-demo-users` output in the PR |
| UI | All card states (unavailable, off, connect, connecting, ready, sync pending, limited, reconnect, error) | mocked (web unit) + app (fake) | `google.test`; screenshots 01, 02, 09, 16 |
| UI | Keyboard: the Sources picker opens, arrow keys select, Escape returns focus | app (fake) | checked in the browser pane |
| UI | Screen-reader labels (cards, picker radios, Manage button) | app (fake) | accessible names read from the page |
| UI | 390 px and 1440 px, light and dark | app (fake) | screenshots 09–12 |
| UI | Arabic question | app (fake) | screenshot 10: a safe, Drive-scoped refusal. The fake model cannot match Arabic to English PDFs, so an Arabic answer needs the real model (**not tested**). |
| UI | Pop-up blocked in the browser | app (fake) | The card shows "The browser blocked the Google window…". The browser pane blocks pop-ups that automation starts, so consent was completed in a second tab. |
| Desktop | Bridge exposes `openGoogleConsent`; renderer has no Node; main refuses non-Google URLs | app (fake) + unit | five bad URLs returned `false` in Electron; `googleConsent.test` |
| Desktop | Cards and a Drive-only answer in Electron, light and dark | app (fake) | screenshots 13–15 |
| Desktop | Consent opens in the system browser | **not tested** | not run, to avoid opening the owner's browser; the validator and IPC are covered above |
| Live | Real Google consent, Drive sync, Gmail delivery to an inbox | **not tested** | the owner's live demo (runbook section 1) |

## Screenshots

These are the files in this folder. Test accounts only (`*.niletech.example`); no secrets appear.

1. `01-cards-drive-ready-sources-picker.jpg` — operator, Drive ready, picker open
2. `02-manage-drive-ready.jpg` — Manage dialog after "Set up folder and sync"
3. `03-drive-only-answer-14-days.jpg`
4. `04-citation-page-2.jpg`
5. `05-prepare-email-gmail.jpg`
6. `06-accepted-by-gmail.jpg`
7. `07-old-draft-blocked-after-edit.jpg`
8. `08-answer-21-days-after-sync.jpg`
9. `09-reader-390px-cards-readonly.jpg`
10. `10-reader-390px-dark-arabic-refusal.jpg`
11. `11-reader-390px-dark-750-egp.jpg`
12. `12-reader-1440px-dark.jpg`
13. `13-electron-cards.png`
14. `14-electron-drive-answer.png`
15. `15-electron-dark-cards.png`
16. `16-reader-after-disconnect-scope-reset.jpg`

## Found while testing (outside this change)

The scheduler's start-up memory peak is about 177 MiB, above its 160 MiB `mem_limit`. This reproduces with main's `eaios-backend:m4` image too (exit 137, OOMKilled). Running schedulers settle near 50 MiB, so the problem appears only when a scheduler container is started again. The isolated test stack raised the limit in its own override; `compose.yaml` is unchanged here.
