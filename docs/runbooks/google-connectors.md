# Runbook — Google Drive PDFs and Gmail (ADR 0604)

Everything here is optional. With no Google settings the app runs as before, and New Chat shows both Google cards as **Unavailable**. Mailpit stays the default mail path.

Never paste a client secret, token or key value into chat, a ticket, a screenshot or a log. The commands below never print one.

## 1. Owner setup (done by the owner, once)

1. In Google Cloud, create an OAuth client of type **Web application**. Give it exactly one authorized redirect URI: `http://localhost:8000/connectors/google/callback`. Set up the consent screen in Testing mode and add the demo Google account as a test user. Enable the Drive API and the Gmail API.
2. From the main checkout, create the secret folder and the token key. The key is never overwritten, because replacing it makes stored tokens unreadable.
   ```bash
   python3 scripts/dev.py google-key
   ```
3. Move the downloaded client file to `var/secrets/google/client.json` yourself. Then give the container user (uid 10001) read access:
   ```bash
   setfacl -m u:10001:r var/secrets/google/client.json
   ```
4. Create the operator and the demo recipients. The passwords go to the owner-only credentials file and are never printed:
   ```bash
   docker compose exec api python -m app.cli google-demo-users --tenant niletech --operator <google account> --recipient <recipient 1> --recipient <recipient 2>
   ```
   - A new operator gets the `access_admin` role, which includes `tenant.config`. New recipients are copied from `finance.reader@niletech.example` (change this with `--like`).
   - An existing user is never changed. The output says whether that user already holds `tenant.config`.
   - The command also turns on the `google_drive` and `gmail` connectors for the tenant.
5. Make the demo PDFs and put them in one Drive folder owned by the demo account. Share them with the recipients' exact email addresses.
   ```bash
   docker compose exec api python -m app.cli google-demo-pdfs --out /tmp/google-demo
   ```
   - Travel Policy: 14-day claim deadline, on page 2.
   - Expense Guide: 750 EGP receipt threshold, on page 2.
6. Add these lines to `.env`, then run `docker compose up -d api worker worker-background`:
   ```
   GOOGLE_OAUTH_CLIENT_FILE=/run/secrets/eaios-google/client.json
   GOOGLE_TOKEN_KEY_FILE=/run/secrets/eaios-google/token.key
   GOOGLE_DEMO_TENANT=niletech
   GOOGLE_DEMO_ACCOUNT=<google account>
   GOOGLE_DRIVE_ALLOWED_ROOT=<folder id from the folder's URL>
   GMAIL_DEMO_RECIPIENTS=<recipient 1>,<recipient 2>
   GMAIL_LIVE_SEND_ENABLED=false
   ```
7. Check the setup. This prints true or false for each item and never shows a value:
   ```bash
   python3 scripts/dev.py google-status
   ```

## 2. Connecting (in the app)

1. Sign in to NileTech as the operator. Open **New Chat**, then choose **Google Drive → Connect**.
2. Google's consent page opens in a separate window. On desktop it opens in the system browser. Approve **drive.readonly** for the demo account.
3. The card moves from *Waiting for Google…* to *Connected · set up the folder*. Click **Set up folder and sync**. The card then shows *Sync pending…*, then *Ready · 2 PDFs*.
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
