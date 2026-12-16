# Runbook — Google Drive PDFs and Gmail (ADR 0604)

## Personal Gmail for mapped NileTech users

When Google sign-in is configured, each user connects their own mailbox. Mount the same private sign-in directory on the API and interactive worker. Apply migration `0030_personal_gmail`, enable the Gmail connector for the tenant, and set `GMAIL_LIVE_SEND_ENABLED=true` for live delivery. The connector OAuth project must allow the users to grant Gmail access. Keep the token encryption key stable.

1. Sign in, open New Chat, choose Gmail → Connect and consent with the same Google account. The callback verifies the email and Google subject against the user's sign-in identity. Connecting Gmail gives no authority over shared Drive.
2. Open a published report and choose Send email. Choose a different mapped user who has access to the report. The app rechecks permissions and the mailbox when sending.
3. Review the exact version in Approvals and send it. A Gmail message ID records provider acceptance. Verify receipt with the recipient separately.
4. Disconnecting Gmail revokes the personal grant and blocks queued drafts using that connection. Reconnect and create a new draft to send again.

The operator and demo recipient settings below describe the original shared account deployment. With personal Gmail, the sign-in map defines the possible recipients and report permissions narrow that list. The shared Drive connection stays separate. Scheduled deliveries do not gain automatic permission to send through personal accounts.

### Moving a shared Drive to a different mapped administrator

Keep the original Google connection until the new owner has copied the PDFs into a private folder. Use a Web OAuth client with the connector callback on the new project. Keep the original token encryption key. Set `GOOGLE_DEMO_ACCOUNT` to the mapped address of the tenant administrator, `GOOGLE_DRIVE_ALLOWED_ROOT` to the new folder ID and `GOOGLE_DRIVE_REPLACE_ROOT` to the previous folder ID. Restart the API and workers. The original folder is excluded from search during this transition.

Sign in as that administrator and connect Drive. The migration checks that the new folder and each file are private and owned by that account, and compares PDF names and content fingerprints. On failure the original connection stays in the database. On success the old source is retired and the app attempts to revoke the old grant after commit. Choose **Set up folder and sync** and verify the index. Remove the temporary replacement setting. Share individual files with mapped readers and sync again to apply the new permissions. Application policy continues to apply.

## Shared account setup for deployments without Google sign-in

Everything here is optional. With no Google settings the app runs as before, and New Chat shows both Google cards as **Unavailable**. Mailpit stays the default mail path.

Never paste a client secret, token or key value into chat, a ticket, a screenshot or a log. The commands below never print one.

## 1. Owner setup (done by the owner, once)

1. In Google Cloud, create an OAuth client of type **Web application**. Give it exactly one authorized redirect URI: `http://localhost:8000/connectors/google/callback`. Set up the consent screen in Testing mode and add the demo Google account as a test user. Enable the Drive API and the Gmail API.
2. Keep the downloaded client file outside git. Either leave it where it is (for example `~/.config/niletech/google-client.json`) and set `GOOGLE_SECRETS_DIR` to that folder (an absolute path), or put it in `var/secrets/google/`. Compose mounts that one folder read-only at `/run/secrets/eaios-google`.
3. Add the settings to `.env` (keep every existing line):
   ```
   GOOGLE_SECRETS_DIR=/home/<you>/.config/niletech
   GOOGLE_OAUTH_CLIENT_FILE=/run/secrets/eaios-google/google-client.json
   GOOGLE_TOKEN_KEY_FILE=/run/secrets/eaios-google/token.key
   GOOGLE_REDIRECT_URI=http://localhost:8000/connectors/google/callback
   GOOGLE_DEMO_TENANT=niletech
   GOOGLE_DEMO_ACCOUNT=<google account>
   GOOGLE_DRIVE_ALLOWED_ROOT=<folder id from the folder's URL>
   GOOGLE_DRIVE_DEPARTMENT=finance
   GMAIL_DEMO_RECIPIENTS=<recipient 1>,<recipient 2>
   GMAIL_LIVE_SEND_ENABLED=false
   ```
   `GOOGLE_DEMO_TENANT` is the tenant slug people type at sign-in (`niletech`).
4. Create the token key in that folder, let the containers read the folder, the client file and the key, and check. The key is never overwritten, because replacing it makes stored tokens unreadable. Only an ACL entry for the container user (uid 10001) is added; the files stay private otherwise. The status prints `ok`/`MISSING` per item and never a value. It also checks that the client is a Web client listing the exact redirect URI.
   ```bash
   python3 scripts/dev.py google-key
   ```
   ```bash
   python3 scripts/dev.py google-allow
   ```
   ```bash
   python3 scripts/dev.py google-status
   ```
5. Apply the migration and restart. `migrate` runs 0027 on start; it only adds tables and columns. Take a backup first.
   ```bash
   docker compose exec postgres pg_dump -U postgres -d eaios -Fc > var/backups/eaios-before-google.dump
   ```
   ```bash
   docker compose up -d --build --wait
   ```
6. Create the app users whose emails exactly match the Google accounts. Passwords go to the owner-only credentials file and are never printed:
   ```bash
   docker compose run --rm --user "$(id -u):$(id -g)" -v "$PWD/var:/app/var" migrate python -m app.cli google-demo-users --tenant niletech --operator <google account> --recipient <manager> --manager <manager> --like finance.reader@niletech.example --credentials-file /app/var/google-demo-credentials.json
   ```
   - New users copy `--like`'s department, clearance, roles and groups (here finance, reader access).
   - The new operator also gets two narrow roles and nothing else administrative: `google_operator` (`tenant.config`, tenant-wide: connect, switch, disconnect) and `google_sources_admin` (`resource.admin` for `GOOGLE_DRIVE_DEPARTMENT` only: set up and sync the folder). No user administration and no audit reading.
   - `--manager` records that user as the operator's manager, so "my manager" and the email dialog's preselected recipient point at them.
   - An existing user is never changed. The command also turns on the `google_drive` and `gmail` connectors for the tenant.
   - The command refuses, and changes nothing, when:
     - the `--like` user holds anything beyond reading content (`resource.read`, `dataset.query`), because its roles and groups would be copied;
     - a role named `google_operator` or `google_sources_admin` already exists with any other capability;
     - the department is empty.
7. In Drive, keep the folder owned by the demo account, with General access *Restricted*, and share it (Viewer) with each person who should read it, by the same email as their app account. Sharing decides who may read each PDF; link or domain sharing grants nobody. For a test fixture, `python -m app.cli google-demo-pdfs` writes two synthetic PDFs.

## 2. Connecting (in the app)

1. Sign in to NileTech as the operator. Open **New Chat**, then choose **Google Drive → Connect**.
2. Google's consent page opens in a separate window. On desktop it opens in the system browser. Approve **drive.readonly** for the demo account.
3. The card moves from *Waiting for Google…* to *Connected · set up the folder*. Click **Manage → Set up folder and sync**. The card then shows *Sync pending…*, then *Ready · 2 PDFs*. Later syncs run automatically: every 15 minutes when the tenant's sync mode is *demo* (Admin → Configuration), nightly otherwise, plus **Sync now**.
4. **Gmail → Connect** asks for **gmail.send** only. Until `GMAIL_LIVE_SEND_ENABLED=true`, the card reads *Connected · live sending is off*, and Gmail approval and sending are refused.
5. In the composer, **Sources → Google Drive only** is available only while the folder is ready. A Drive-only answer cites only that folder's PDFs that the user can open. If the user can open none, the answer is an abstention, never a wider search.

### Error states the cards show

| Card text | Meaning | Fix |
|---|---|---|
| Not set up on this server | No client or key file, or `GOOGLE_DEMO_TENANT` is empty | Repeat section 1 |
| Not available for this workspace | The signed-in tenant is not `GOOGLE_DEMO_TENANT` | — |
| Access was not granted / The permission was not granted | Consent was cancelled, or the scope box was unticked | Connect again |
| That Google account is not allowed here | A different Google account was chosen | Pick `GOOGLE_DEMO_ACCOUNT`. The wrong grant is revoked automatically. |
| Google access was revoked | `invalid_grant`: revoked in Google, or a Testing-mode grant expired after about 7 days | **Reconnect** |
| Limited access · sync needed | The source fence is stale | **Sync now** |

## 3. Kill switch and stopping things

- **Stop real email at once:** set `GMAIL_LIVE_SEND_ENABLED=false` and run `docker compose up -d api worker worker-background`. Approving and sending Gmail drafts is refused, and queued Gmail rows become blocked at claim. Nothing is re-routed to Mailpit.
- **Stop one service:** open **Manage** on the card and choose **Disconnect Google Drive** or **Disconnect Gmail**.
  - Drive content is denied at once (policy versions are bumped).
  - Queued Gmail sends are blocked.
  - Google keeps the shared grant until a full disconnect.
- **Disconnect entirely:** choose **Disconnect Google entirely**.
  - The app revokes the grant at Google. A failure is shown as `revocation_status = failed`; if that happens, also remove access at myaccount.google.com.
  - The app erases the stored token and bumps the connection generation. Every Google Drive document is then denied immediately, in search, citation reopen, replay and email checks.
- **Stop syncing but keep the connection:** in Admin → Sources, pause "Google Drive · company PDFs".

## 4. Uncertain Gmail deliveries

A Gmail send whose outcome is unknown (timeout, a 5xx error, or a worker that died after starting the request) stays **uncertain** (`gmail_outcome_unknown`). The app never re-sends it and never checks Mailpit for it. To review:

1. Open the sender's Gmail **Sent** folder and look for the subject or the Message-ID.
2. List the uncertain rows:
   ```bash
   docker compose exec postgres psql -U postgres -d eaios -c "SELECT outbox_id, status, last_error_code, provider_message_id, attempts FROM email_outbox WHERE provider='gmail' AND status='uncertain'"
   ```
3. There is no in-app resolution action yet (a known limitation). Leave the row as it is and record the decision outside the app. **Do not** requeue it or change its provider.

A send that provably never started (no attempt marker) is retried automatically, up to `EMAIL_MAX_ATTEMPTS`. A 429 response is retried the same way. A 401 or 403 response blocks the send and marks the connection *reconnect needed*.

## 5. Going back to Mailpit (rollback)

1. Set `GMAIL_LIVE_SEND_ENABLED=false` and restart the API and workers.
2. Disconnect Google in New Chat.
3. Pause the Drive source.

New drafts default to **Local test inbox (Mailpit)**. Existing Mailpit rows were never touched.

**Downgrading migration 0027** refuses while any Gmail outbox row is pending, dispatching or uncertain. Resolve those rows first. Then run:
```bash
docker compose run --rm migrate alembic downgrade 0026
```

Rotating the key works like this: disconnect entirely, delete `token.key`, run `python3 scripts/dev.py google-key`, restart, and reconnect.

### Taking this branch off a running stack

Do the steps in this order: the downgrade needs the branch's code, which knows migration 0027.

1. Disconnect Google entirely in New Chat (this revokes the grant at Google).
2. While still on the branch, downgrade. It refuses while a Gmail send is pending, dispatching or uncertain.
   ```bash
   docker compose run --rm migrate alembic downgrade 0026
   ```
3. Check out main again and rebuild:
   ```bash
   git checkout main
   ```
   ```bash
   docker compose up -d --build --wait
   ```
4. Remove the `GOOGLE_*`/`GMAIL_*` block from `.env`. The secret folder and the two app users can stay; they are inert without the settings.

If anything goes wrong, restore the backup taken before the upgrade (`pg_restore --clean` into the stopped stack's database). It replaces all data with the state at backup time.

## 6. Development: the fake Google

The fake Google lets you exercise the full flow with no Google account. It is refused when `EAIOS_ENV=production`.

```bash
python3 scripts/dev.py google-fake-client
```

Then add these lines to `.env`:
```
GOOGLE_OAUTH_CLIENT_FILE=/run/secrets/eaios-google/fake-client.json
GOOGLE_FAKE_BASE_URL=http://fake-google:8090
GOOGLE_FAKE_AUTH_BASE_URL=http://localhost:8090
```

Then start the fake and the services:
```bash
docker compose --profile fake-google up -d fake-google api worker worker-background
```

Set `GOOGLE_DRIVE_ALLOWED_ROOT=googleDemoRoot001` (or any folder id): the fake starts with that folder holding the two demo PDFs and a Markdown file (skipped as unsupported), plus a PDF in a sibling folder outside the root, which is never imported. The files are owned by `GOOGLE_DEMO_ACCOUNT` and shared with `GOOGLE_FAKE_DEMO_READER` (default `finance.reader@niletech.example`). The consent page on `localhost:8090` lets you pick the account (the demo account, or a wrong one) and **Allow** or **Deny**. The fake keeps its state in memory: restarting it forgets connections and edits. New Chat shows a *Fake Google · development* chip while the fake is in use.

## 7. Tests

```bash
cd backend && .venv/bin/pytest -q tests/unit/test_google_units.py tests/integration/test_google_connectors.py
```

```bash
npm run test:web && npm run test:desktop
```

The integration tests need the test PostgreSQL, Redis, Qdrant and Mailpit (see `docs/runbook.md` → Checks). They use only the in-process fake Google and never contact Google.

## Google Sheets and Calendar

1. Use the existing web OAuth client and connector callback above. Enable the Sheets and Calendar APIs. Add the scopes under `https://www.googleapis.com/auth/` named `spreadsheets.readonly`, `calendar.events.freebusy` and `calendar.events.owned`. Calendar requests both permissions during connection. Test-mode accounts must be on the Google OAuth test-user list.
2. Rebuild from the repository root with `docker compose up -d --build`. The migrate service applies `0031_google_workspace`. In **Admin → Organization → Connectors**, enable **sheets** and **calendar** for the intended tenant. Enable the **actions** pack for meetings and **sales_reports** for sales comparisons.
3. Open **New Chat** and connect each card. Mapped accounts use their own encrypted Google grant, shared with their personal Gmail service. In the legacy setup only the designated Google operator can use these tools. Disconnecting a single service can leave the underlying Google consent active for the other services. A workspace Drive connection is separate from personal grants.

### Analyze a quarter

In **Google Sheets → Analyze**, paste a spreadsheet link or ID and choose the tab, year and quarter. With an empty `GOOGLE_SHEET_IDS`, the caller can supply any workbook they can read in Google. Set this variable to comma-separated IDs to restrict the deployment further. Use separate workbooks for different audiences. The connector reads columns A through G of the specified template on demand, up to 2 MB per response. It does not index the workbook or edit any cells.

Generate the demonstration CSVs from the private reference pack into a fresh directory with this command.

```sh
python3 scripts/google_sheet_templates.py ../reference-data/niletech-0.1.6/tables var/sheet-demo
```

Import the files as **Targets** and **Budgets** tabs, preserving the first row. Use unique text IDs, date cells or ISO dates, a region or department, nonnegative amounts with up to two decimal places, a three-letter currency code and the basis. Each record must cover a full calendar quarter.

```csv
record_id,period_start,period_end,group,amount,currency,basis
demo-01,2026-04-01,2026-06-30,NORTH_AFRICA,1000.00,USD,unverified
```

Use Q2 2026 for the sample. Budget rows use `allocated`. The reference targets have no validated revenue definition. Keep `unverified` until the data owner confirms the basis. Only quarters with every target marked `fulfilled_net` are compared against sales. This means fulfilled orders only, before tax. The caller also needs current sales dataset access and full register coverage. The difference is actual minus target. Blank values indicate an unavailable comparison or no matching region and currency.

### Review a meeting

Open **Google Calendar → Schedule**. Enter the title, date, earliest Cairo time, duration and optional mapped guests. Guests must share availability with the organizer. The app checks up to eight hours on that Cairo date and proposes the first matching time in 15-minute increments. Unknown availability blocks scheduling.

Review the exact proposal and choose **Approve and schedule** within ten minutes in the same session. This creates a real event on the organizer's primary calendar and requests guest notifications independently of the Gmail live-send switch. Availability is checked again before insertion. For an uncertain outcome, use **Check delivery** while the dialog is open. It only retrieves the event using the original ID. If the dialog is gone, check Google Calendar before creating another proposal. Calendar uses an inline approval and a dedicated database record, separate from the email outbox.
