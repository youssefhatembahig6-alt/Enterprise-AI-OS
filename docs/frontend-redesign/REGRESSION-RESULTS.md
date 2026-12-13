# Regression results

Branch `feat/prototype-frontend-parity`, run on 13 Dec 2026 after the final UI refinements
(commit d76bba8 and the follow-ups listed in [UI-REFINEMENTS.md](UI-REFINEMENTS.md)). All numbers
are from actual runs on this machine; nothing below is estimated.

## Automated suites

| Suite | Command | Result | Before the refinements (8693868) |
|---|---|---|---|
| Lint, type check, build (all workspaces) | `npm run check` | **pass** (exit 0) | pass |
| Web unit tests | `npm run test:web` | **163 / 163 pass** (incl. text-direction test) | 152 / 152 |
| Desktop unit tests | `npm run test:desktop` | **108 / 108 pass** | 108 / 108 |
| Desktop smoke against the mock backend | `npm run smoke:mock -w @eaios/desktop` | **pass, 15 / 15 steps** | 15 / 15 |
| Backend unit tests (disposable container, no network) | `docker run --rm --network none … pytest -q tests/unit` | **1960 passed, 5 skipped** | 1960 passed, 5 skipped |

The 5 backend skips need the original reference export (`/reference-data/niletech-0.1.6.zip`),
which is not mounted in the test container. The backend was not changed.

### Web tests: what changed

- `test/appearance.test.ts` was rewritten for the Oasis-only model (10 tests, replacing 9 tests of the
  three-skin model). It covers:
  - defaults and the validated storage record (no skin, token or other keys survive);
  - HEX parsing (valid short and long forms; 12 invalid inputs rejected);
  - migration of Studio, Atlas and Oasis v2 preferences and of v1 preferences;
  - WCAG AA for Oasis and every curated preset in light and dark;
  - very light, very dark, mid-grey and clashing custom colours (white page with black cards, accent
    equal to the background);
  - distinct status colours;
  - separate light and dark colours;
  - CSS variables that are only `#RRGGBB` values.
- `test/uiRefinements.test.ts` is new (9 tests, one or more per requirement):
  - answer checks never name the model or count sources;
  - warnings (withheld summary, unknown verification, fake model, no sources) are kept;
  - the Checked chip only for verified answers;
  - no visible chart caption or verification box, while Details and the warning line remain;
  - no suggestion cards;
  - one top-left control group with labels and shortcuts;
  - no Studio or Atlas in code or styles;
  - dock order with Scheduled tasks and role-gated Activity, and one Scheduled tasks panel (not in
    Approvals);
  - no attach button in the composer, while Files keeps its upload input.
- No other test was removed or weakened.

## Manual checks in the running app

Real API at 127.0.0.1:8000, real model (Qwen on Colab) through the gateway, web preview on :3001.
Accounts: `finance.reader` and `access.admin` (tenant `niletech`).

**Rules followed throughout:**

- No email was sent and no draft was approved.
- No scheduled task was run, resumed or activated (the one existing task stayed paused).
- No data was deleted.

| Area | Check | Result |
|---|---|---|
| Auth | Wrong password | "Sign-in failed. Check your organization, email and password." No session. |
| Auth | Right password | Shell opens. |
| Auth | Reload while signed in | Signed out (memory-only token, ADR 0101). Only `eaios-appearance-v3` in `localStorage`; `sessionStorage` empty. |
| Migration | Saved v2 Atlas preference (`accent #0891B2`, compact) then reload | Oasis layout, accent #0891B2 in both modes, compact kept. Old key removed; v3 written. |
| Welcome | New chat | Greeting and intro sentence only, centred; no cards, no extra note. |
| Navigation | Sidebar toggle with an open chat and an unsent draft (1440 px) | Hides and shows; label and `aria-expanded` follow; draft and answers kept. |
| Navigation | Ctrl+. | Toggles hidden/shown/hidden/shown. |
| Navigation | Alt+← / Alt+→ after visiting Settings | Ask → Settings → Ask. Forward is disabled at the end of history. |
| Navigation | Narrow layout (744 px, 390 px) | The same button opens and closes the drawer. Controls stay above the drawer; content is padded clear of them. |
| Scheduled tasks | Dock → Scheduled tasks | Own page with the real (paused) task and New task; Back returns to Ask. Approvals has no scheduled-task card. |
| Activity | finance.reader | No Activity in the dock. |
| Activity | access.admin | Shown, with real audit rows (screenshot pass). |
| Streaming + appearance | Asked a policy question, typed a draft while it streamed, opened Settings, chose the Purple accent (light) and Dark mode, returned | No reload (`window` marker kept). Answer completed; draft intact. Dark mode applied at once; light and dark colours stored separately. |
| Appearance | Invalid HEX `#12zz45` | Inline error "Use a hex colour such as #2F7D5B.", `aria-invalid=true`; accent unchanged. |
| Appearance | Short HEX `000` as dark background | Applied as #000000. Text #E9EBF0 and muted #919295; lowest contrast on the page 5.2:1. |
| Appearance | Reset dark colours | Oasis dark restored; the light purple accent kept; button then disabled. |
| Appearance | Reset everything | Defaults stored. |
| Arabic | Arabic Q2 2026 net sales question | Sales report, Checked, Arabic summary line "USD 89,841,424.00", English table, three citations. |
| Queue + Stop | Arabic question, then two English questions queued with Enter | Both shown as queued. Stop on the second gave "Stopped"; the third started on its own and finished Checked with one citation. |
| Answer footer | Report and document answers | Chips: handler, Checked, source count. No caption, verification box, model name or "Numbers match…" text outside Details. Details opens to show the definition, the checks and the steps. |
| Refusal | Expense question with no matching passage | "limited by your access" warning chip, no Checked chip; Details has the steps. |
| Composer | — | No paperclip; send, stop, queue, voice and multiline kept. |
| Notices | "Queued" and Copy notices | Notices first overlapped the composer at 744 px. Fixed: they now show at the top centre (58–93 px; the composer starts at 716 px). |
| Copy | Copy in the browser pane | "Could not copy: the clipboard is not available here". The pane has no clipboard; this is the app's honest failure path. |

### Not tested, and why

- **Backend unavailable / network interruption.** This would mean stopping the shared live API
  containers, which other work depends on. The client paths are unchanged by the refinements, and the
  unit tests in `fetchPolicy`, `resumeRetry` and `modelStatus` still pass.
- **Session expiry after 15 minutes.** Not waited out. The renewal logic is unchanged (PR 45).
- **Desktop app window.** The Electron shell is covered by the desktop tests and the mock smoke. The
  packaged app was not rebuilt or installed in this pass.
