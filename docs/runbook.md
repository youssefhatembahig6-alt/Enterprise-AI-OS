# Runbook — local development stack (M0–M5)

Prerequisites: Docker Engine with Compose v2, and Python 3 for the helper script. Node 20.19+ is needed only for local frontend work, and 22.12+ for the desktop app. No GPU, model endpoint or paid API key is needed.

On Debian, if your login session is not yet in the `docker` group, wrap commands as `sg docker -c "<command>"`.

## First start (clean machine)

```bash
python3 scripts/dev.py init-env      # writes .env with random secrets (0600); never overwrites
python3 scripts/dev.py up            # docker compose up --build -d --wait
python3 scripts/dev.py seed          # explicit development seed (idempotent)
```

- `up` starts PostgreSQL, Redis, Qdrant and SeaweedFS. The one-shot `migrate` service applies Alembic migrations as the owner role. Then the API, worker, scheduler and frontend start.
- Two Celery workers (2026-12-08): `worker` takes the `interactive` queue (chat answers, reports, email) and the short `default` beat tasks; `worker-background` takes the `background` queue (connector syncs, document ingestion). A backlog of syncs or ingestion therefore never holds the slots chat and reports need (`backend/app/tasks/queues.py`). Messages already queued on `default` for a sync or ingestion before this change still run on `worker`.
- Sales coverage (migration 0025): an uploaded order register moves the sales cutoff only when its control totals reconcile (`coverage = verified` in the document's sales-orders status). Imports made before 0025 are `unverified` until the file is reindexed (Documents → Reindex), so after upgrading, reindex the Q3/Q4 registers to restore their coverage.
- The PostgreSQL first-run hook (`infra/postgres/init-roles.sh`) creates `eaios_owner`, `eaios_app` and the `eaios` database only when the data volume is empty.
- Open http://localhost:3000. API: http://localhost:8000 (`/health`, `/ready`, `/docs`).

## Everyday use: web app, desktop app and the Colab model

The app runs on the laptop. Colab runs only the model. The web app and the desktop app are two separate windows onto the same local API, so either works without the other and both work without the model: sign-in, saved chats, files, approvals and administration stay available, and only sending a new question waits for the model.

| Part | Start it | Needs |
| --- | --- | --- |
| Local services | `python3 scripts/dev.py up` (Docker starts them again after a reboot) | Docker |
| Web app | open http://localhost:3000 | local services |
| Desktop app | `python3 scripts/dev.py desktop-install` once, then **Enterprise AI OS** in the application menu | local services; Node 22.12+ to build |
| Model | the Colab notebook, in its own tab | a GPU runtime and the decision below |

The chat header shows **Connected ·** and the model's name, or **Real model offline** and rechecks every 30 seconds, or at once when clicked. One failed check after a working connection is repeated after 5 seconds before the header changes, so a short break in the tunnel does not stop the chat.

An open app renews your sign-in, for up to 12 hours (`SESSION_MAX_SECONDS`). You sign in again after that, after reloading the page, or when the computer slept for more than 15 minutes.

**Connect the model**, after the hosting decision at the end of "Using the real model" below:
1. Run cells **1 to 5** of [`m8_real_model_chat.ipynb`](../ml/colab-m8-chat/m8_real_model_chat.ipynb). Cell 4 (the tunnel) lists its one-time setup. Cell 5 keeps running: it checks the gateway and the tunnel every 5 minutes, reopens a dropped tunnel, and keeps Colab from treating the notebook as idle. Keep the tab open.
2. The first time, or when the printed URL changed, run on the laptop:

   ```bash
   python3 scripts/dev.py model-connect --url https://<printed gateway URL>
   ```

   It asks for the gateway token the first time, saves it in `.env` (0600) and reuses it later; `--new-token` asks again. If the URL is unchanged there is nothing to run.
3. The first time only, run `python3 scripts/dev.py model-reindex`, so the demo documents are searchable with the real embedding model.

**Which Qwen model.** Cell 3 picks the largest pinned model for the GPU; `CHAT_MODEL` in that cell overrides it. `model-connect` reads the served model and pins the app to it, so run `model-connect` again after changing the model.

| GPU | Model | Status |
| --- | --- | --- |
| T4 (16 GB) | Qwen3-8B-AWQ | measured (M1) and the default outside the notebook |
| L4 (24 GB) | Qwen3-14B-AWQ | the default since 2026-12-04; about 28 tokens/s with `awq_marlin`; the everyday model ([ADR 0901](adr/0901-colab-l4-and-qwen35-candidate.md)) |
| A100 (40 GB or more) | Qwen3-32B-AWQ | served once (2026-12-05); not measured |

Context (4,096 tokens) and the other vLLM settings are the same for all three. The recorded evidence and the browser tests (`run_m8_chat_colab.py all` and `preview`, below) are for the 8B model.

`python3 scripts/dev.py model-status` reports the connection. `model-disconnect` forgets the gateway; the app keeps running and never uses the fake model.

**Desktop app.** `desktop-install` builds from source with the pinned Electron, copies the app to `~/.local/share/enterprise-ai-os` and adds the menu entry. Run it again to update. To remove it, delete that folder and `~/.local/share/applications/enterprise-ai-os.desktop`. On Windows it builds `apps/desktop/release/enterprise-ai-os-windows/`; start `enterprise-ai-os.exe` there. Only one copy runs at a time. **Remember this account on this computer** on the sign-in form saves the password, encrypted by the system's password storage; next time, choose the account from the list. **×** removes it. You can save several accounts. On Linux this needs an unlocked GNOME Keyring or KWallet; with automatic login the keyring may stay locked, and the form then says passwords cannot be saved.

## Development login credentials

`seed` generates a random password for each fixture user it **creates**. It writes them to `var/dev-credentials.json` (git-ignored, mode 0600) and does not print them. Read that file locally, for example:

```bash
python3 -c "import json; print(json.load(open('var/dev-credentials.json'))['niletech']['finance.reader@niletech.example'])"
```

Tenant slugs: `niletech` and `isolation-test`. The users are listed in `backend/fixtures/foundation.toml`. If the file is lost, regenerate the fixture passwords (development only):

```bash
docker compose run --rm --user "$(id -u):$(id -g)" -v "$PWD/var:/app/var" migrate python -m app.cli seed-dev --reset-passwords --credentials-file /app/var/dev-credentials.json
```

**If the seed is interrupted after the database commit.** The database transaction commits first, then the new passwords are written to the credentials file. That file is replaced atomically, using an owner-only temporary file in the same directory followed by `os.replace`, so an interruption keeps the previous valid file. Newly created users would then have hashes in the database but no saved password. Run the `--reset-passwords` command above to issue and save fresh passwords for every fixture user. A reseed that creates no users never touches the file.

Seeding refuses unless `EAIOS_ENV` is `development` (or `test`, for the test suite), and it never runs on startup.

## NileTech business data (M1)

The NileTech sales baseline (`niletech-0.1.6`) is imported explicitly, after the M0 seed. It is never imported on startup and is refused unless `EAIOS_ENV` is `development` or `test`.

```bash
python3 scripts/dev.py business-data-report   # verify source, print fingerprint/counts/anomalies (read-only)
python3 scripts/dev.py import-business-data   # verify, then load into tenant "niletech" (owner role)
```

- Both commands use the vendored subset in `backend/fixtures/business/niletech-0.1.6`, after checking every hash against the original source manifest.
- To verify against the original archive instead, run `python -m app.cli business-data-report --zip ../reference-data/niletech-0.1.6.zip` from `backend/`. That checks all 103 archive entries.
- Re-running the import inserts nothing. It fails without changing anything if the stored rows drift from the source, or if the tenant already holds a different dataset.
- Provenance, ID mapping, the reporting definition and the known source anomalies are in `backend/fixtures/business/niletech-0.1.6/README.md`. The worked Q1 2026 example is in `docs/data/sales-report-q1-2026.md`.

## Verified SQL reports (M2)

**New volume:** `init-env` now generates `EAIOS_REPORT_DB_PASSWORD`, and the first-run hook creates the read-only report role. **Existing volume (created before M2):** run once, before `up`:

```bash
python3 scripts/dev.py add-report-role   # adds EAIOS_REPORT_DB_PASSWORD to .env if missing; creates/updates eaios_report
python3 scripts/dev.py up                # migrate applies 0003_verified_reports and 0004_report_session_identity
python3 scripts/dev.py seed              # inserts only the new M2 fixture rows (role, dataset resource, grants, profile)
python3 scripts/dev.py import-business-data   # if not already imported
```

Then sign in at http://localhost:3000 as `finance.reader@niletech.example` (tenant `niletech`) and ask, for example, “What were net (tax-exclusive) fulfilled sales for Q1 2026, in USD?”.

| Model mode | How | Result |
| --- | --- | --- |
| No gateway (default) | `MODEL_MODE=gateway`, `LLM_BASE_URL` empty | Runs end with “The model service is unavailable” (`model_unavailable`) |
| Labelled fake (development only) | `MODEL_MODE=fake docker compose up -d --wait api worker` | Deterministic double; the UI, every event and the run record say **FAKE INFERENCE**. Not model evidence |
| Real model | Start the Colab gateway ([ml/model-gateway/README.md](../ml/model-gateway/README.md)); set `MODEL_MODE=gateway`, `LLM_BASE_URL=https://<tunnel-host>` (root, no `/v1`), `MODEL_GATEWAY_TOKEN`; `docker compose up -d --wait api worker` | Pinned Qwen3-8B-AWQ at utilization 0.75 / context 4096; the backend refuses other revisions |

On the Colab L4 the gateway serves Qwen3-14B-AWQ instead, and an A100 serves Qwen3-32B-AWQ ([ADR 0901](adr/0901-colab-l4-and-qwen35-candidate.md)); `dev.py model-connect` pins the backend to the served model.

Capture a run (raw SSE frames with arrival times, run diagnostics, evidence) to `var/m2-demo-<timestamp>.json`:

```bash
python3 scripts/m2_demo_capture.py
```

The script prints whether the server labelled the run `gateway` or `fake`; only a `gateway` run with served revisions in its diagnostics is real-model evidence.

## Authorized document answers (M3)

`up` applies `0005_documents`. Then seed the fixture corpus through the API (development only). It uses the department administrators' development credentials and uploads `backend/fixtures/documents` with the permissions in `corpus.toml`:

```bash
python3 scripts/m3_demo.py seed      # uploads, then waits for ingestion; prints status per document
python3 scripts/m3_demo.py capture   # authorized answer + opened citation, and the no-sources response
```

**Reference pack documents instead.** To chat with the NileTech reference pack's own 70 documents (8 policies, 60 contracts, the about page and the payroll register) and nothing else, unpack `niletech-0.1.6.zip` next to the repository (default `../Grad/reference-data/niletech-0.1.6`, or pass `--pack`) and run:

```bash
python3 scripts/reference_pack_documents.py plan    # lists what would be retired, removed and uploaded
python3 scripts/reference_pack_documents.py apply   # then waits until every pack document is searchable
```

**Department demo logins and documents.** `seed` creates one designated Reader and one department Admin per department (`<name>.reader@niletech.example` and `<name>.admin@niletech.example` for `engineering`, `sales`, `support` (Customer Support), `operations`, `finance`, `hr`, `executive` (Executive Management) and `legal`) and the department groups `<department>-team`. A Reader reads its department's private documents through its department group and company-wide documents through `all-staff`; a department Admin administers its own department (documents, users, audit) and reads no content. Each department's documents (`backend/fixtures/departments/documents.toml`: synthetic Markdown plus the Q3 2026 Sales Report read from `../Grad/test-docs`) are uploaded by that department's Admin, private to its group. After the reference pack:

```bash
python3 scripts/department_documents.py plan     # what would be uploaded or reindexed
python3 scripts/department_documents.py apply    # uploads what is missing, reindexes failed ones, waits
python3 scripts/department_access_check.py       # the 16 logins through the API (--no-chat without a model)
```

All three are safe to rerun.

`reference_pack_documents.py apply` deletes every other uploaded NileTech document except the department documents (a tombstone, so it can be restored in the database), deletes the Google Drive test source (its synced file is then denied), and uploads the pack documents with permissions from the pack: policies and the about page for all staff (the expense and security policies still need confidential clearance), contracts for the Legal department in the contract's country, and the payroll register with no grant, because the pack grants it to no one. GitHub code sources are left alone. The pack's files are only read from disk and sent to the local API; they never enter the repository.

Ingestion needs embeddings. With no gateway (the default), documents stay `queued` with `embedding_unavailable` and are retried every 30 s. After three attempts they show `failed`, and an administrator can reindex them (`POST /api/v1/documents/{id}/reindex`, or re-run `seed` after reindexing). For a labelled local demo:

```bash
MODEL_MODE=fake docker compose up -d --wait api worker scheduler
```

In the web UI, administrators (for example `access.admin@niletech.example`) see an upload form; everyone sees the documents they may read. Ask under **Ask** (questions about company policies and documents are routed to the documents handler automatically), and click a citation to open the exact passage of the cited version.

**Retrieval measurement** (dense vs dense + sparse on the frozen dev cases, real Qdrant):

```bash
cd backend
MODEL_MODE=fake .venv/bin/python -m app.cli retrieval-eval --qdrant http://127.0.0.1:6333   # harness check only
MODEL_MODE=gateway LLM_BASE_URL=... MODEL_GATEWAY_TOKEN=... .venv/bin/python -m app.cli retrieval-eval --qdrant <url>
```

Only the gateway run (BGE-M3) is a retrieval-quality result. See `ml/model-gateway/README.md` for running it in Colab next to Qdrant.

## Drive sync, admin console and tenant configuration (M4)

After pulling M4: `python scripts/dev.py up` (runs migration 0007), then `python scripts/dev.py seed` once. The seed adds the new admin capabilities and the tenant settings from `foundation.toml`. NileTech gets both packs, upload and Google Drive, and the 15-minute demo sync. The isolation tenant gets documents and upload only, with a nightly sync.

- Admin console: sign in as `access.admin@niletech.example` (tenant-wide) or `finance.admin@niletech.example` (finance only). The Administration card shows Sources, Documents, Users, Roles & groups, Audit and Organization. Only tabs the caller's capabilities allow are shown; the backend enforces them regardless.
- Google Drive needs operator credentials ([contracts/admin.md](contracts/admin.md#drive-connector-configuration-operator)). Put the JSON and any key file in `./var/connectors/`, set `DRIVE_CONNECTOR_CONFIG=/run/eaios/connectors/drive.json` in `.env`, and run `python scripts/dev.py up`. Without it, creating a source returns `drive_not_configured`.
- The beat task `dispatch-due-connector-syncs` runs every minute; due sources sync every 15 minutes (demo) or nightly after 02:00 UTC. **Sync now** in the Sources tab runs one at once.
- If Redis is down when **Sync now** is pressed, the answer is still `queued` with a run id. Nothing needs to be repeated: the beat task `recover-manual-connector-syncs` (every 30 s, up to 20 runs) publishes the same run once Redis is back, and publishes it again after 5 minutes if it is still queued. Follow it with `GET /api/v1/admin/sources/{source_id}/runs/{run_id}`. After pulling this change, `python3 scripts/dev.py up` applies migration 0018 and restarts the worker and scheduler; manual runs stranded as `queued` before the upgrade then run.
- A Drive share maps to a tenant user only if the emails match exactly. For the live demo, add a reader whose email is a real Google account. The command copies `finance.reader`'s roles, groups and attributes:
  `docker compose run --rm -v "$PWD/var:/app/var" migrate python -m app.cli add-drive-reader --email <google account>`
- Live acceptance: `python3 scripts/m4_drive_acceptance.py --folder <folder id> --file-id <test file id> --reader <google account>`. It waits for the exact run each sync request created, exits nonzero on failure or timeout, and always writes evidence (see `docs/evidence/m4/README.md`).
- Drive **group** shares grant access only with verified Google membership (`group_membership: "directory"`, Workspace only). Otherwise use direct user shares.

## Legal pack, GitHub repositories and the desktop app (M5)

After pulling M5: `python3 scripts/dev.py up` (runs migration 0011), then `python3 scripts/dev.py seed` once. The seed enables the `legal` and `code` packs and the `github` and `local_folder` connectors for NileTech. Add `app://eaios` to `CORS_ALLOWED_ORIGINS` in `.env` if you run the desktop app (the new `.env.example` has it).

- **Legal pack.** Upload the three synthetic contracts in `backend/fixtures/legal/` (permissions in `legal.toml`) as `access.admin`, then ask under **Contracts**, for example "When do our contracts expire?" or "Compare the termination clauses of the Aswan and Red Sea agreements". No model is needed; the answer cites the exact sentences and every value is re-derived from them.
- **GitHub.** Put a fine-grained, repository-scoped token in `./var/connectors/github-token`, write `./var/connectors/github.json` ([contract](contracts/m5.md#operator-configuration)), set `GITHUB_CONNECTOR_CONFIG=/run/eaios/connectors/github.json` and run `up`. In the admin console: **Roles & groups → GitHub logins** links a login to a user; **Sources → GitHub repository** adds the repository; **Sync now**. Ask in the chat; questions that name the repository, a file or a function are routed to **Code repositories**.
- **Live GitHub acceptance** (needs a dedicated test repository with the fixture files, a second GitHub account as read collaborator, and the token above; [setup](evidence/m5/OPEN-ITEMS-SETUP.md#1-dedicated-private-github-test-repository)): `python3 scripts/m5_github_acceptance.py --repo <owner>/eaios-m5-acceptance --login <second-account> --mutate gh`. Read-only response-shape check with your own `gh` login: `backend/.venv/bin/python scripts/m5_github_shape_check.py --repo <owner/name>`.
- **Desktop app** (Node 22.12+; the first start downloads Electron, about 110 MB):

  ```bash
  npm install
  npm run build -w @eaios/web
  EAIOS_API_BASE_URL=http://localhost:8000 npm start -w @eaios/desktop
  ```

  Sign in, then **Local folders → Add a folder**. Only you can read the files until you share the folder with one of your groups. Folder state and the offline queue live in the app-data folder (`~/.config/@eaios/desktop/local-folders` on Linux, `%APPDATA%\@eaios\desktop\local-folders` on Windows); the session is never stored, and saved passwords are encrypted (`accounts.json`, [ADR 0503](adr/0503-desktop-local-folder.md)).
- **Desktop tests.** Engine tests: `npm test -w @eaios/desktop`. Smoke against the mock backend (any OS): `npm run smoke:mock -w @eaios/desktop`. Live smoke against the real backend: against the running stack (any OS, standard-library Python; start the stack with `MODEL_MODE=fake` and seed it) `python3 scripts/m5_desktop_smoke.py --api http://localhost:8000 --out var/m5-desktop-smoke.json`, or on a disposable database with the test services from "Checks" `cd backend && .venv/bin/python ../scripts/m5_desktop_smoke.py --disposable --out ../var/m5-desktop-smoke.json`. Windows: [setup](evidence/m5/OPEN-ITEMS-SETUP.md#2-windows-smoke-against-the-real-backend).

## Approved email and scheduled briefings (M6)

After pulling M6: `python3 scripts/dev.py up` (starts Mailpit and runs migration 0012), then `python3 scripts/dev.py seed` once, which enables the `actions` pack and the `mailpit` connector for NileTech (or enable them as `access.admin` under **Organization**). Mailpit's inbox is at <http://localhost:8025>; nothing leaves the machine.

- **Use.** Ask a sales question (for example "What were NileTech's net (tax-exclusive) fulfilled sales for Q1 2026, in USD?"). When the verified report appears, press **Send email** under it, choose a recipient from your organization and **Prepare draft for approval**: the draft is created for exactly that report and opens in **Approvals** as **Pending approval** (nothing is sent). Edit if needed, **Approve this version**, then **Send now**. Any edit cancels the approval. Recipients must themselves be allowed to see the report.
- **Scheduled tasks** (rail button with the calendar, [ADR 0603](adr/0603-scheduled-tasks.md); migration 0026). **New task**: a sales question with a moving period ("yesterday's sales", "sales for last week"), a person or **My manager**, a time and the days (every day, Sun–Thu, one day a week, or chosen days) in your browser's time zone. By default each run leaves a draft in **Approvals**. Tick **Send automatically** to approve, when you save, sending every run's verified report without a review. The app still checks at every run that you and the recipient may see the report, and otherwise keeps the draft for review and shows why. Each task has **Run now**, **Pause**/**Resume**, **Edit**, **History** and **Delete**. Managers are set by an identity administrator under **Activity log → Users** (the **Manager** list). Typing "every day at 9 send my manager yesterday's sales report" in the chat offers **Set up a scheduled task**, which fills the form for you to save. The sales data must cover the period a run asks for: the NileTech data ends on 30 Sep 2026, so a daily "yesterday" task finds no figures until newer sales are uploaded.
- **Live demo** (stack running with `MODEL_MODE=fake` or a model gateway, seeded): `python3 scripts/m6_demo.py`. It enables the pack and connector as the access admin, publishes the Q1 report, shows the unauthorized-recipient, stale, forged and reused approval rejections, sends the approved version and finds exactly one message in Mailpit by its Message-ID. Evidence goes to `var/m6-demo-<timestamp>.json`.
- **Delivery states.** `uncertain` means Mailpit may have accepted the message but the app could not record it; the scheduler reconciles it by Message-ID every 30 s and never re-sends it blindly. Mailpit keeps messages on the `mailpit-data` volume. An uncertain send is re-sent automatically only when the app recorded that its attempt never reached SMTP. If it may have reached SMTP and its message is not in Mailpit (for example it was deleted from the inbox), it stays `uncertain` (`receipt_missing_after_smtp`) for an operator to resolve. Each scan looks up at most 50 uncertain sends, least recently attempted first, so with a backlog each one is looked up every few scans (`email_outbox.reconcile_attempted_at` and `reconcile_checks` show when it was last tried and how often). Upgrading to migration 0015 marks sends that were in progress, uncertain or re-queued under older M6 code the same way: delivered if Mailpit has them, otherwise uncertain.
- **Tests from the host** need Mailpit too: `TEST_MAILPIT_SMTP_HOST=<mailpit container IP> TEST_MAILPIT_API_URL=http://<mailpit container IP>:8025` in addition to the variables under "Checks"; `python3 scripts/dev.py test-backend` sets them inside Compose.

## Google Drive PDFs and Gmail (ADR 0604)

Optional and off by default: see [runbooks/google-connectors.md](runbooks/google-connectors.md). It covers owner setup, the kill switch, disconnecting, uncertain Gmail deliveries, rolling back to Mailpit and the development fake Google.

## Functional acceptance on a disposable stack (M7)

`scripts/m7_acceptance.py` runs a second, disposable copy of the stack (project `eaios-m7acc`, web :13000, API :18000, Mailpit :18025, its own volumes and secrets in `var/m7-acceptance/`) next to your own. It never touches the `eaios` project. It uses the standard images: the web image's CSP is rendered from `VITE_API_BASE_URL` at build time, so a non-default API origin works without overrides. Commands, the checklist and the reset steps are in [evidence/m7-functional/README.md](evidence/m7-functional/README.md); the UI walkthrough is [evidence/m7-functional/DEMO.md](evidence/m7-functional/DEMO.md).

## Defense package (M8)

Clean-checkout setup, the defense demo script, the architecture and evidence index, and the rehearsal checklist: [defense/README.md](defense/README.md).

**App shell and chat (NileTech Assistant layout, from `ui-demo/eaios-ui-demo.html`).** After sign-in the app opens on **Ask** (the chat). The icon rail on the left switches views:
- **Ask:** chat, with the sidebar's **New chat** and **Recents**.
- **Files and sources:** documents, upload, and local folders.
- **Approvals:** email drafts (prepared from a report in the chat with **Send email**, or by a scheduled task, listed as **Pending approval** until approved), approval and sending. There is no question form here: all questions start in the chat.
- **Scheduled tasks:** questions the assistant answers on a schedule and emails as verified reports, after your review or automatically (shown when the actions pack is enabled).
- **Sidebar width:** drag the sidebar's right edge (wide windows) to make it narrower or wider. Dragging it almost to the rail hides it, and a double-click resets it. The width is remembered on this computer.
- **Activity log:** administration and audit, shown to administrators only.
- **Settings:** API status and your identity. **Sign out** is here and in the avatar menu.

Every question is a separate `POST /api/v1/chat` run with your token. The server also reads the last three questions of the same chat, never the answers, to understand a follow-up. Clicking a numbered citation opens the passage or SQL evidence in the **Sources** panel through the same endpoints as before, so access is checked again. A verified sales report has **Send email**: choose a recipient and **Prepare draft for approval**; the draft is built from that answer's own run (never "the latest report") and opens in **Approvals** as **Pending approval**. Delivery happens only after **Approve this version** → **Send now**. An unauthorized recipient is refused in the chat (*The recipient is not authorized to see this report*).

**Automatic routing (M8).** The composer has no source picker: type and press **Enter**. The server's orchestrator (`backend/app/chat/routing.py`, fixed rules, never the client or model output) picks one handler among the tenant's enabled packs, and each answer shows a small label naming it:

| Label | Gets | Examples |
| --- | --- | --- |
| **General** | greetings and ordinary questions, including definitions and calendar questions | "hello", "What is a contract?", "How many days are in February 2026?" |
| **Documents** | company policies, people, processes and records; "why" questions about figures | "How many leave days can I carry over?", "Why did collections lag revenue in Q1 2026?" |
| **Sales report (SQL)** | sales, revenue and order figures, business figures for a named period, or a request for a transactions report; asks for the month or quarter when none is named | "What were fulfilled sales in Q1 2026?", "the numbers for Q1 2026", "send the manager a report of last month's transactions" |
| **Contracts** | contract clauses and expiry | "When do our contracts expire?" |
| **Code repositories** | the repository, a file path, a function or an endpoint | "Where is the reserve function implemented?" |
| **Clarifying question** | requests too vague to route ("the numbers?"): one short question back, no run | |

A greeting in front of a request is ignored for routing ("Hi, what is our leave policy?" goes to Documents). Each handler keeps its own permission checks, verification and citations, so routing never widens access: a question routed to documents the employee cannot open ends with the no-sources refusal. A company question whose handler is disabled for the tenant falls back to documents or the sales report, never to General. The API still accepts an explicit `mode` (API clients, the **Approvals** report form, briefings); briefings never route to General.

**Sources and Media.** When a new answer uses a document, the side panel opens on **Media** and shows that document's text with the passage highlighted (on a narrow window, open the panel yourself). **Media** lists each document once; **Sources** lists every cited passage and SQL figure. It is the text the system read from the file, not the original layout. Under the text, **View original** shows a PDF at the cited page and **Download original** saves any file type; both use the version the answer quoted. Every open asks the server again, so current access is checked.

**Any wording.** Type questions in your own words: "net sales in first quarter", "how much came in last month", "how many days off do I get". The model reads what is meant, fixed rules check it, and the answer shows *Understood as "…"* when the question was reworded, so check that line if an answer looks wrong. Without a year, the sales report uses the latest whole quarter or month in its data and names it. For a period after the end of the data it says where the data ends. The sales report takes any whole months the data holds (a month, quarter, half year or year) or exact days ("from 3 Feb to 17 Mar 2026", "on 5 March 2026"; write the year), compares two of them, gives the average order value, and confirms or corrects an amount you state ("we sold 90 million in Q1 2026, right?"); it refuses splits by product, customer or region, rankings and forecasts. Follow-ups work in the same chat ("and the month before?", "and in the UAE?"). If one message asks two or three different things, the chat answers them one after another. With the model offline, only the fixed words work.

**Arabic questions.** Type them as usual. A mostly Arabic question is translated into English by the model, then routed by the same rules; the answer shows *Read in English as "…"*, so check that line if an answer looks wrong. The reply is in Arabic. Under a document answer the chat shows the exact English quote and its document, which stay the reference, because the Arabic is a machine translation; fixed rules refuse one that changes a number, month, quarter or negation, and the answer then appears in English only. Sales figures and refusals use fixed Arabic text above the English. If the translation fails, or changes a number, month or quarter, the chat asks you to rephrase and runs nothing. Scheduled briefings and explicit API modes still need English.

**Saved chats (M8).** Conversations are saved by the server for the signed-in employee (migration `0017_chat_history`) and listed under **Recents** after a reload or a new sign-in; the access token itself stays in memory only (ADR 0101). Every time a chat is reopened (from **Recents**, or by returning to **Ask** from another page), even while a newer reply in it is still streaming, its completed answers are hidden at once (*Re-checking your access…*) and replayed from their runs through `GET /api/v1/runs/{id}/events`, which re-checks current access; an answer the employee may no longer see stays hidden (*You no longer have access to this answer*), and citations are re-checked when opened. A reply still streaming is left running and finishes normally. The search button (or **Ctrl+K**) opens a search in the middle of the window: it lists the chats and finds words in their titles and in every question asked in them (`POST /api/v1/conversations/search`, the employee's own chats only). Answers are not stored with the chat, so they are not searched. Each Recents row has a **Delete** button (hover or focus) that asks for confirmation; a deleted chat stays gone after reload. Every history operation (`GET /api/v1/conversations`, `GET`/`DELETE /api/v1/conversations/{id}`, and `conversation_id` on `POST /api/v1/chat`) is scoped to the employee and organization; another employee's or organization's chat returns 404, and the database's RESTRICTIVE `owner_only` row policy enforces the same rule. Deleting a chat removes its history, not the runs (approvals and the audit log refer to them).

The defense demo script (`defense/demo-script.md`) uses automatic routing.

## Real-model chat: General mode and the Colab browser test (M8)

**General mode.** The orchestrator routes greetings and ordinary questions to General (label **General**). The backend sends the question alone (a follow-up as one complete question) to the same chat model, with no documents, SQL results, email or briefing tools and no earlier answers. The reply is published as `general_model_reply_unverified` and shown with the **General** label only: no line under it, because nothing was checked against sources. Only its owner can replay it, and it can never be emailed. Company questions are never routed to General. The tenant pack `general` switches it on. The NileTech seed enables it; the isolation tenant keeps documents only. Applying migration `0016_general_chat` and re-running `seed` enables it on an existing stack.

**Model status and failures.** `GET /api/v1/model/status` (signed-in users) runs the same check as every real run: the gateway's `/health` must report the pinned `Qwen/Qwen3-8B-AWQ@4da05a8edb55c6046cce958586c33b61da07bb79`. The chat top bar shows the result:
- **Connected · Qwen3-8B-AWQ** (pinned revision verified, authenticated readiness);
- **Real model offline**, with the reason in the tooltip (not configured, unreachable, timeout, credentials rejected, revision mismatch, Qwen chat server down), also when the server runs the fake development double.

**Real-model only (M8).** The employee-facing chat sends a new question only while the status says **Connected · Qwen3-8B-AWQ**. Otherwise **Send** is disabled, pressing Enter sends nothing, and the composer says *"Real model offline: sending is paused until the server is connected to the real model. Your saved chats stay available."* Saved chats still open, with the same access checks; an old answer made by the fake double shows **Not from the real model**. The labelled fake model remains a test double for automated tests only: a UI built with `VITE_TEST_ALLOW_FAKE_MODEL=true` (never a normal build) may send to a fake-mode backend and shows **FAKE model (test build)**.

A run that fails on the model ends with `model_unavailable` plus a `detail` class, and the answer shows the reason in words. Document answers now also verify the served model and revision before calling it (SQL reports already did; the legal pack uses no model). The gateway token stays server-side (`MODEL_GATEWAY_TOKEN`).

**Browser test on the real gateway (Colab T4, loopback only).** The notebook [`ml/colab-m8-chat/m8_real_model_chat.ipynb`](https://colab.research.google.com/github/youssefhatembahig6-alt/Enterprise-AI-OS/blob/main/ml/colab-m8-chat/m8_real_model_chat.ipynb) now only serves the model; the test runs from extra cells you add. Choose **Runtime → Change runtime type → T4 GPU**, set `CHAT_MODEL = "Qwen/Qwen3-8B-AWQ"` in cell 3 (the measured configuration), run cells 1–3, then add and run:

| Cell to add | Does | Time |
| --- | --- | --- |
| `subprocess.run(["python", f"{REPO}/ml/colab-m8-chat/run_m8_chat_colab.py", "all"], check=True)` | Starts PostgreSQL/Redis/Qdrant, migrates and seeds the synthetic NileTech data, starts the API (`MODEL_MODE=gateway`) on 127.0.0.1:18000, seeds the document corpus with real BGE-M3 embeddings, imports the synthetic NileTech sales data, builds the web UI with Node 20.19.2 (checksum-verified) and serves it on 127.0.0.1:13000, then runs `scripts/m8_chat_ui_check.py --expect-inference gateway` in headless Chromium (Playwright 1.55.0) | 20–30 min |
| `from google.colab import files; import glob; files.download(sorted(glob.glob("/content/m8-chat-evidence-*.zip"))[-1])` | Downloads **`m8-chat-evidence-<UTC stamp>.zip`** | — |

To test an exact commit, set `COMMIT` in cell 1 to the full 40-character commit (for example the merge commit on `main`); the cell stops if HEAD is not `COMMIT` or the worktree is not clean, so `versions.json` names the commit you meant.

Every browser check writes into a new folder `ui/<run id>/` (the check script refuses a folder that is not empty). The runner accepts a check only when the script **exits 0 and** the report in that folder carries the same run id and says pass; a report left by an earlier run never counts. `versions.json` names the accepted run under `steps.ui_check`. The bundle holds that folder's `m8-chat-ui-check.json`, the screenshots, `gateway-health.json`, `versions.json` (commit, clean worktree, GPU, settings) and the service logs. It is secret-scanned (database, Redis and JWT secrets, the gateway token and fixture passwords) before it is written. With automatic routing (no source is chosen), it passes only if every check passes:

1. **Status badge:** **Connected · Qwen3-8B-AWQ**; the composer has no Source control.
2. **Hello:** "hello" gets a natural reply labelled **General**, without citations.
3. **General:** a fresh open-ended question in the same chat: labelled **General**, non-empty, uncited, no FAKE label.
4. **Documents:** a fresh annual-leave question: labelled **Documents**, published with a citation whose passage opens with **text hash verified** (`GET …/citations/{id}` returns 200).
5. **Sales report:** *"What were fulfilled sales in Q1 2026?"*: labelled **Sales report (SQL)**, a verified table.
5a. **Email draft:** **Send email** → recipient → **Prepare draft for approval**: Approvals shows a draft for exactly that report's run as **Pending approval**, nothing sent, and no question form. With `--mailpit <url>` (the local stack), the check also presses **Approve this version** → **Send now** and requires delivery and exactly one new Mailpit message; Colab has no Mailpit, so it stops at Pending approval.
6. **Clarify:** *"the numbers?"* gets one short clarifying question and starts no run.
7. **Revalidation (same session):** a cited finance answer, a newer question in flight in the same chat, switch away, an administrator removes finance.reader from `finance-team`, reopen: while the replay is held the old answer, citation and passage are hidden; afterwards the answer stays hidden (`access_revoked`) and the citation returns 404; the newer reply keeps working and finishes; after the membership is restored, the next reopen shows it again.
8. **Saved chats:** after a reload and a new sign-in the chats are under **Recents**; the first chat reopens with both answers replayed and labelled; a second employee gets 404 when listing, opening or deleting it and sees none of the first employee's chats; **Delete** with confirmation removes it, also after another reload.
9. **Refusal:** sales.reader asks *"Why did collections lag revenue in Q1 2026?"*: routed to **Documents**, the no-sources refusal, and none of the restricted figures on the page.

For the published answers, the run record (`GET /api/v1/runs/{id}` with the user's own token) must show:
- `inference_mode = gateway`;
- the pinned chat model and revision in `served_models`;
- an actual model call (purpose `general` / `answer` / `sql`, with a measured duration and a token count).

The runner then checks the real-model-only gate with the gateway unavailable, without touching the gateway: a second API on 127.0.0.1:18001 (same database, `LLM_BASE_URL` pointing at a loopback port nothing listens on) behind the preview UI on 127.0.0.1:13101, checked with `--expect-inference offline` (**Real model offline**, Send disabled, nothing sent, saved chats open). Both processes are stopped afterwards; the bundle holds `offline/<run id>/`.

Locally, against the disposable stack (fake model; UI evidence only, never model evidence):

- **Real-model-only gate** on the normal UI (the stack runs the fake double, which counts as offline):

```bash
PLAYWRIGHT_BROWSERS_PATH=<browsers> <venv>/bin/python scripts/m8_chat_ui_check.py --web http://localhost:13000 --api http://localhost:18000 --credentials var/m7-acceptance/dev-credentials.json --out <new empty dir> --expect-inference offline
```

- **Answering checks with the fake test double:** build a test UI that may send to the fake backend and serve it next to the API, then run the check on that origin:

```bash
VITE_API_BASE_URL="" VITE_TEST_ALLOW_FAKE_MODEL=true npm run build -w @eaios/web -- --outDir dist-testfake
```
```bash
python3 ml/colab-m8-chat/preview_proxy.py --dist apps/web/dist-testfake --port 13101 --api 127.0.0.1:18000
```
```bash
PLAYWRIGHT_BROWSERS_PATH=<browsers> <venv>/bin/python scripts/m8_chat_ui_check.py --web http://127.0.0.1:13101 --api http://127.0.0.1:13101 --credentials var/m7-acceptance/dev-credentials.json --out <new empty dir> --expect-inference fake
```

**Model status button.** The chat header's status is a button. It checks on sign-in, every 30 s, and when clicked (a click skips the backend's 15 s cache):

| Shows | Means |
| --- | --- |
| **Checking…** | A check is in flight |
| **Connected · Qwen3-8B-AWQ** | The backend confirmed the pinned `Qwen/Qwen3-8B-AWQ@4da05a8…` in the gateway's `/health` **and** the gateway's authenticated `/ready`, which asks the actual Qwen chat server (vLLM `/health` and `/v1/models`) behind it. So the token was accepted and Qwen itself is up; a gateway whose vLLM stopped shows Real model offline. **Send is enabled only in this state** |
| **Real model offline** | Gateway mode, but the gateway is unreachable, timed out, rejected the token, serves another revision, or its Qwen chat server is not ready; or the server runs the fake double. The tooltip says which. Send is disabled; saved chats stay available |
| **Backend offline** | The API itself does not answer |
| **FAKE model (test build)** | Only in a UI built with `VITE_TEST_ALLOW_FAKE_MODEL=true` for automated tests |

**Using the real model from the laptop chat UI.** For the everyday app use `dev.py model-connect` ("Everyday use" above); the steps here are for the disposable test stack. Both need a connection: this needs the laptop backend to reach the Colab gateway, which is blocked on a decision (next paragraph). Once that is decided:
1. In Colab, create the Secrets `EAIOS_GATEWAY_TOKEN` (a long random string you also keep on the laptop) and `NGROK_AUTHTOKEN`. Run cells 1–5 of `ml/colab-m8-chat/m8_real_model_chat.ipynb`. Cell 4 prints the gateway URL and the laptop command.
2. On the laptop, in the repository, with the disposable stack up (`python3 scripts/m7_acceptance.py up`):

   ```bash
   python3 scripts/m8_connect_gateway.py connect --url https://<printed gateway URL>
   python3 scripts/m8_connect_gateway.py reindex    # first time only: re-embeds the synthetic fixtures with BGE-M3
   ```

   The gateway URL must be `https` (plain `http` only for loopback or a private network). No request that carries the token follows a redirect. `reindex` re-embeds only the synthetic demo fixtures (the NileTech documents in `backend/fixtures/documents/corpus.toml` and the contracts in `backend/fixtures/legal/legal.toml`). A document is sent only if every check passes:
   - its title, department and permission state (and classification, where the fixture has permissions) match a fixture;
   - its **current** version holds that fixture file's exact bytes (same filename, same SHA-256 from the admin document view);
   - exactly one document matches.

   Same-title uploads and fixtures replaced by an edited version are listed as "NOT sent" with the reason. Each reindex request carries `expected_version` and `expected_byte_sha256`, and the backend re-checks them under a row lock (`409 document_changed` otherwise). So nothing but the verified fixture bytes reaches the gateway.

   It then waits for the exact jobs it queued (`GET /api/v1/documents/{id}/jobs/{job_id}`), not for the document list: while a worker is slow, the old generation keeps documents looking searchable. A fixture counts only when its job ended `active` in the current model's embedding space with chunks, and the document is searchable. The exit status is 1 for any rejected request (409, 503, unreachable), a failed or superseded job, a generation in another embedding space, or a timeout (`--timeout`, default 1800 s). It reports each one's status and whether it is searchable: 13 are expected to be. The draft strategy memo (no permissions) and the scanned delivery note (needs Docling OCR) are expected not to be. It exits 1 if an expected one is not searchable.
   `connect` asks for the token without echo (or reads `EAIOS_GATEWAY_TOKEN`). It checks the gateway's pinned model and the token, then writes `MODEL_MODE=gateway`, `LLM_BASE_URL`, `MODEL_GATEWAY_TOKEN` and the remote timeouts (read 180 s, deadline 360 s) into `var/m7-acceptance/.env` (0600). It restarts only the disposable API, worker and scheduler, and prints the backend's own status. The token stays server-side. Without `--stack main`, the normal `eaios` stack is never touched.
3. Open http://localhost:13000, sign in (organization `niletech`, for example `finance.reader@niletech.example`, password from `var/m7-acceptance/dev-credentials.json`). The header should read **Connected · Qwen3-8B-AWQ**. Type your question and press **Enter**; the label on each answer shows which handler replied.
4. **After Colab restarts:** run cells 1–5 again (cell 3 reuses the `EAIOS_GATEWAY_TOKEN` Secret), then `connect --url <new URL>` again. No reindex is needed while the embedding model stays the same. Click the status button to recheck.
5. **Back to the fake model:** run `python3 scripts/m8_connect_gateway.py disconnect`. Documents re-embedded with BGE-M3 are then not searchable with the fake model until `reindex` runs again.

**Private chat preview in Colab (no tunnel).** This is how to type your own questions on the real Qwen today, without a laptop connection:
1. Open [`ml/colab-m8-chat/m8_real_model_chat.ipynb` in Colab](https://colab.research.google.com/github/youssefhatembahig6-alt/Enterprise-AI-OS/blob/main/ml/colab-m8-chat/m8_real_model_chat.ipynb) and choose **Runtime → Change runtime type → T4 GPU**.
2. Set `CHAT_MODEL = "Qwen/Qwen3-8B-AWQ"` in cell 3 and run cells 1–3 (clone, vLLM environment, gateway). The full browser test above is optional.
3. Add and run a cell with the preview steps:

   ```python
   import json
   subprocess.run(["python", f"{REPO}/ml/colab-m8-chat/run_m8_chat_colab.py", "preview"], check=True)
   creds = json.load(open("/content/m8-run/secrets/dev-credentials.json"))["niletech"]
   print("finance.reader@niletech.example password:", creds["finance.reader@niletech.example"])
   from google.colab import output
   output.serve_kernel_port_as_iframe(13100, height="800")
   ```

   The preview step:
   - builds the UI with a relative API base and `VITE_FETCH_CREDENTIALS=same-origin`. Colab's port window admits a request only with your Colab session cookie, so this build lets the browser send cookies to its own origin; every other build sends none. Sign-in is still the bearer token, and the proxy drops cookies before the API;
   - starts `ml/colab-m8-chat/preview_proxy.py`, which serves the UI and the API together on 127.0.0.1:13100 (loopback only);
   - starts the services and API itself if the browser test did not run, and warms the gateway;
   - checks in headless Chromium on that origin: the badge **Connected · Qwen3-8B-AWQ**, a fresh General question (reply, no citations), a fresh annual-leave question in Documents (cited answer whose citation opens the verified passage), and the sales-reader refusal. For both answers, the run records must show `gateway`, the pinned revision and an actual model call.

   The check passes only on exit status 0 and a passing report from that run (`preview/<run id>/m8-chat-ui-check.json`); the cell stops otherwise. The iframe works in Brave, where the window link is blocked.

   The cell then prints the sign-in (organization `niletech`, `finance.reader@niletech.example` and that runtime's synthetic password) and shows the port with Colab's `serve_kernel_port_as_iframe`, visible only in your Colab session.
4. Sign in in that window and ask your own questions; the label on each answer shows which handler replied, and your chats are listed under **Recents**.
5. `files.download` of the newest `/content/m8-chat-preview-evidence-*.zip` gives the evidence. Results go in [`docs/evidence/m8-chat/README.md`](evidence/m8-chat/README.md).
6. **After a runtime restart or disconnect:** run cells 1–3 and the preview cell again. The database, documents and password are recreated for that runtime.

**Still required: the hosting decision.** The Colab browser test needs no tunnel: app, browser and gateway share one runtime on loopback. Interactive use from the laptop needs a URL that reaches the gateway, and that is a policy decision, not a technical one. Colab's FAQ lists *"connecting to remote proxies"* among the activities restricted on **all** managed runtimes, paid included. It restricts *"web service offerings not related to interactive compute with Colab"*. On free runtimes without a compute-unit balance, it also restricts *"bypassing the notebook UI to interact primarily via a web UI"*. It does not name tunnels or ngrok. The project roadmap already says a successful tunnel test does not settle acceptable use, and that changing hosts needs an explicit project decision. The options:
- **Accept a tunnel from Colab.** The owner judges it permitted for their plan (for example Colab Pro or Pay As You Go with a positive compute-unit balance) and records that decision. Then use cell 4 and the steps above. **Decided 2026-12-04:** the owner accepted the tunnel for their Colab plan, so cell 4 no longer asks for a flag.
- **Host the gateway elsewhere:** an approved GPU host, Colab Enterprise, a GCP VM, or a local runtime you control. Then run `connect --url https://<that host>` (the gateway code in `ml/model-gateway/` is the same).
- **Colab's own port window:** implemented as the **private chat preview** below. It needs no tunnel and no decision about remote proxies, but it is reachable only from the notebook owner's Colab session.

## Business Consultant and business sources (ADR 1001, 1002)

Off by default. Consultant mode (decision briefs from the documents and verified reports an employee can already read) needs migration `0033` and the tenant's `consultant` pack; business sources (Google Docs, Odoo, Jira, Slack, web search) are added in PRs 2–6. Setup, demonstrations, evaluation, external infrastructure status and rollback: [runbooks/consultant-integrations.md](runbooks/consultant-integrations.md).

## Restart

```bash
python3 scripts/dev.py down    # stops containers; named volumes are kept
python3 scripts/dev.py up      # data, users and sessions persist; migrations are a no-op at head
```

## Checks

```bash
python3 scripts/dev.py check          # Ruff, Mypy, unit tests, ESLint, tsc, Vite build, compose config
python3 scripts/dev.py test-backend   # full backend suite in Compose against real PostgreSQL/Redis (creates its own report role)
python3 scripts/smoke_stack.py        # end-to-end checks against the running stack
```

`test-backend [pytest args]` first stages a temporary build context with `scripts/test_context.py`, then builds `backend/Dockerfile.test` from it. The context holds only git-indexed files of `backend/`, `scripts/`, `ml/` and `docs/` (working-tree contents, so uncommitted edits to tracked files are tested). It drops anything git would ignore even if force-added, private names whatever the ignore rules say (`.env*` except `.env.example`, `*.pem`, `*.key`, `var/`, `venv/`, `.venv/`, `node_modules/`) and human-label submissions. Every path must resolve to itself inside the checkout; a symlinked parent directory stops staging. The context contains **no git repository**, because the tests need only the git binary. Git is only read, with `GIT_*` variables scrubbed and without index writes, so the checkout's HEAD, refs and index are untouched. **New files must be `git add`-ed to be tested.** It works the same from a normal clone and from a linked worktree. The disposable stack's equivalent is `python3 scripts/m7_acceptance.py test-backend`.

**Web image API origin.** The frontend image renders its nginx CSP from the same `VITE_API_BASE_URL` build argument the bundle uses (`apps/web/render-nginx.mjs`). `connect-src` allows exactly that origin, plus the other loopback spelling for `localhost`/`127.0.0.1`. Anything other than a plain http(s) base URL (a wildcard, another scheme, `http:host`, credentials, a query or trailing `?`/`#`, extra sources) fails the build with the reason; the rejected value is never printed. To serve the UI against another API address, set `VITE_API_BASE_URL` in `.env` and rebuild (`python3 scripts/dev.py up`).

Local backend tooling: `cd backend && python3 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements-dev.lock`. To run integration tests from the host, point `TEST_DATABASE_ADMIN_URL` and `TEST_REDIS_URL` at disposable services; each run creates and drops its own database and roles.

## Destructive reset (separately labelled)

```bash
python3 scripts/dev.py DESTROY-LOCAL-DATA --yes-delete-my-local-eaios-data
```

This deletes this project's containers **and named volumes**: all local tenants, users, sessions and audit events. It refuses without the confirmation flag. Never run it against a database you want to keep. Tests never touch the development database; they create a disposable one.
