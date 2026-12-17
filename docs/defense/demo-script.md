# Defense demo script (10–15 minutes)

> **Real-model only (M8, PR #23).** The employee-facing chat now sends questions only while the real Qwen model is connected; on the fake-model presentation stack the normal UI shows **Real model offline** and Send is disabled. To run this script live, either use the real model (the private Colab chat preview, notebook cells 1–3 and 7) or a UI built for automated tests with `VITE_TEST_ALLOW_FAKE_MODEL=true` (runbook, "Real-model only"), which shows **FAKE model (test build)** wherever this script says **FAKE model**.

Use the [presentation stack](setup-clean-checkout.md#path-a--presentation-stack) with disposable data. Demonstrate document permissions and citations, a verified sales report and a review-only draft. Keep live Gmail disabled.

**Layout cheat sheet.** Type in the composer and press **Enter**; there is nothing to choose. The small label at the top of each answer names the handler that replied. The small teal numbers in an answer are citations: clicking one opens the **Sources** panel on the right and asks the server for that passage again. The top bar says *"Limited to what <name> can open"* and shows the orange **FAKE model** chip. Sign out from the avatar at the bottom of the rail.

## Before the audience arrives (10 minutes)

1. Reset to clean fixtures ([Reset procedure](#reset-procedure)). Then run the pre-flight `smoke_stack.py` command from the setup guide. It must end with `smoke: all checks passed`.
2. Look up the passwords for `sales.reader`, `finance.reader` (and `access.admin` if you plan the optional extra). The file changes on every reset. Keep the passwords off the shared screen: use a password manager, or type them from a second device.
3. Open http://localhost:13000 in a desktop browser. Sign in again if the session expired.

## 0. Opening (1 minute)

Show the architecture slide ([architecture-and-evidence.md](architecture-and-evidence.md#architecture-at-a-glance)). After the first sign-in, point to the orange **FAKE model (development double)** chip in the top bar, and to the line under the composer: *"Each question is answered on its own…"*.

## 1. Document permissions and exact citations (3 minutes)

| # | Click / type | Expected result |
| --- | --- | --- |
| 1.1 | Sign in: Organization `niletech`, Email `sales.reader@niletech.example`, password → **Sign in** | Chat opens: *"What can I find for you today, Sales Reader?"*; top bar *"Limited to what Sales Reader can open: Sales · up to Internal"* |
| 1.2 | Rail → **Files and sources** | The document list has **no** *Q1 2026 finance commentary* and **no** *Board minutes, March 2026* |
| 1.3 | Rail → **Ask**. Type `Why did collections lag revenue in Q1 2026?` → **Enter** | Label **Documents**; *"I couldn't find information in documents you can access that answers this."* with the pill **No sources used**. Nothing hints that a finance document exists |
| 1.4 | Avatar (bottom of the rail) → **Sign out** | Sign-in card. Sales Reader's chat stays saved for Sales Reader only |
| 1.5 | Sign in as `finance.reader@niletech.example` → rail **Files and sources** | The list now includes *Q1 2026 finance commentary* (confidential · finance) |
| 1.6 | Rail → **Ask**. Same question → **Enter**. **Recents** shows none of Sales Reader's chats | Steps ✓, then *"Collections lagged revenue because 370 open invoices were already past their due date at the reference date."* with citation **1**; pills **Every sentence quotes a source you can open** · **Claims checked (development checker)** |
| 1.7 | Click the teal **1** | **Sources** panel opens: *Q1 2026 finance commentary · finance-q1-commentary.md · version 1*, the sentence highlighted, badge **text hash verified** |

Talking point: retrieval is filtered by the reader's current permissions on every search, and opening a citation asks the server again, so the refusal looks the same whether a document is forbidden or does not exist (ADR 0303, 0304).

## 2. A verified sales report with evidence (2 minutes)

Still signed in as `finance.reader`. Optionally click **New chat** in the sidebar first; the earlier chat stays under **Recents**.

| # | Click / type | Expected result |
| --- | --- | --- |
| 2.1 | Type `What were net (tax-exclusive) fulfilled sales for Q1 2026, in USD?` → **Enter** | Label **Sales report (SQL)**; ten steps (*Drafted a read-only query … Verified figures and claims … Published the verified result*) |
| 2.2 | Read the answer | **Fulfilled sales, Q1 2026** table: Fulfilled orders **291**, Net **USD 80,934,385.00**, Tax **USD 11,330,813.90**, Gross **USD 92,265,198.90**; pills **Numbers match query rows** · **Summary checked (development checker)**; definition line: order-date basis, FULFILLED only, net is tax-exclusive |
| 2.3 | Click **2** next to Net sales | Sources panel: the stored result row (net_sales highlighted), the read-only `SELECT count(*) AS order_count, sum(o.subtotal) AS net_sales …` query, badge **hash verified** |
| 2.4 | Close the panel (✕) | — |

Talking point: figures are compared exactly against the stored query result. The SQL runs under a separate read-only, row-scoped database role (ADR 0201, 0202, 0204).

## 3. Review a verified report draft

From the verified report, choose **Send email**, select an authorized recipient and prepare a draft. Open **Approvals**, verify the PDF, edit the subject and save a new version. Confirm that the draft is marked **Review only** and cannot be sent.

## 4. Optional: contracts with fixed-rule verification (1 minute)

| # | Click / type | Expected result |
| --- | --- | --- |
| 4.1 | Rail → **Ask**. Type `When do our contracts expire?` → **Enter** | Label **Contracts**; Red Sea: *expires on 30 June 2026*; Aswan: initial term ends *31 March 2027*, renewal notice *by 31 December 2026*. The restricted NileCloud licence is not mentioned |
| 4.2 | Read the pills and the note under them | **Exact contract passages** · **Dates re-derived by fixed rules · no model**; *"… Dates, terms and notice periods were re-derived from those passages by fixed rules; no model was used."* |
| 4.3 | Click **2** | The Aswan contract passage in the Sources panel, **text hash verified** |

Note: 30 June 2026 is already in the past on the defense date. The answer says "expires on", not "expired". If asked, say that the date is extracted exactly and that the wording is a known limitation.

Then avatar → **Sign out**.

## 5. Optional extras (only if more than 3 minutes remain)

Not rehearsed in this layout. Both passed in the M7 browser walkthrough ([M7 DEMO.md](../evidence/m7-functional/DEMO.md) §4 and §6); where to click now:

- **Scheduled briefing:** rail → **Approvals** → **Scheduled briefings**. It produces a draft and sends nothing. It needs a one-minute wait for the scheduler; then **Refresh** under **Your drafts**.
- **Upload, answer, revoke:** as `access.admin`, rail → **Files and sources** → upload the memo; in a second tab as `sales.reader`, ask in **Ask** and open the citation; then as `access.admin`, rail → **Activity log** → **Users** and clear Sales Reader's groups. Clicking the citation again shows *"This source is not available to you…"* instead of the passage.
- **Appearance:** rail → **Settings** → **Appearance** (mode, theme, accent, colours, font, corners, density). Choices are remembered on this device; **Reset** restores the NileTech theme.

## 6. Closing: real-model evidence (1–2 minutes)

Use the [evidence guide](architecture-and-evidence.md) to distinguish historical runs from this demonstration.

## If something goes wrong

| Symptom | Do this |
| --- | --- |
| Top bar shows **API unreachable** | `docker compose -p eaios-m7acc ps`. If something is unhealthy, run `python3 scripts/m7_acceptance.py up` (about 1 minute), sign in again |
| Answers or drafts suddenly fail, or the page looks signed out | Session ended (reload, long sleep, or 12 hours). Avatar → **Sign out** (or reload), sign in again, redo the last step |
| A report shows *model unavailable* | The stack was started without `MODEL_MODE=fake`. Check `var/m7-acceptance/.env`, then `up` |
| Nothing works | Switch to the recording ([rehearsal.md § Recording outline](rehearsal.md#recording-outline)) |

## Reset procedure

Full reset (recommended before every run; about 1.5 minutes with a warm Docker cache):

```bash
python3 scripts/m7_acceptance.py destroy        # ONLY eaios-m7acc containers + volumes
rm var/m7-acceptance/dev-credentials.json       # stale passwords
python3 scripts/m7_acceptance.py up
python3 scripts/m7_acceptance.py seed
python3 scripts/m7_acceptance.py seed-legal
```

Look up the newly generated credentials before signing in.
