# ADR 0604 — Google OAuth connection, Drive PDFs and Gmail delivery

Status: Proposed (pending planning review). Base: `origin/main` 76aff39. Relates to: ADR 0401 (Drive sync), ADR 0601 (email outbox), ADR 0303/0304 (retrieval and citations), ADR 0403 (tenant configuration). Implementation: `backend/app/google/`, `backend/app/api/google.py`, migration `0027_google_connections`, `apps/web/src/GoogleCards.tsx`, `apps/desktop/src/googleConsent.ts` (`eaios:open-google-consent`). Operations: [docs/runbooks/google-connectors.md](../runbooks/google-connectors.md).

## Context

The demo tenant needs one dedicated Google account that owns a folder of synthetic PDFs and sends approved emails. ADR 0401 already syncs Drive with an operator credential (`DRIVE_CONNECTOR_CONFIG`). ADR 0601 delivers only to Mailpit and admits only published sales reports. Two gaps follow: there is no in-app way to authorize Google, and the mail gate cannot carry a document answer. Swapping SMTP for Gmail would not close the second gap.

## Decision

### 1. Integration contract

- **Google authorization never signs anyone into NileTech.** The existing app login is unchanged. A Google grant only connects services.
- **One connection per tenant** (`google_connections`, `UNIQUE (tenant_id)`), and only for the tenant named in `GOOGLE_DEMO_TENANT`. It stores the verified Google subject and email, the authorizing app user, the granted scopes, a `generation` counter, the encrypted refresh token, per-service switches (`drive_enabled`, `gmail_enabled`), timestamps and a safe error code.
- **Who may connect.** Only the designated operator may connect, switch or disconnect: an app user whose email equals `GOOGLE_DEMO_ACCOUNT` and who holds `tenant.config` (tenant-wide). That user is also the only bound sender. Regular users never inherit send rights. The provisioning command gives a new operator two narrow roles instead of `access_admin`: `google_operator` (`tenant.config`, tenant-wide) and `google_sources_admin` (`resource.admin` for `GOOGLE_DRIVE_DEPARTMENT` only), so connecting Google never brings user administration or audit reading.
- **Flow.** Server-side authorization code flow in the system browser, with PKCE S256 and `openid email`. The request uses `access_type=offline` and `include_granted_scopes=true`.
- **Scopes.** An explicit allowlist: `openid`, `https://www.googleapis.com/auth/userinfo.email` (the canonical name Google reports for the requested `email`), `drive.readonly` and `gmail.send`. Granted scopes are compared by canonical name. A code exchange reporting any other scope is refused and the grant revoked. A refresh reporting one marks the connection `reconnect_required` and erases its tokens. A refresh that reports no scopes is not used. The stored scopes are always the latest grant Google reported, never merged with an older one, so a scope removed at Google switches its service off at the next refresh or reconnect.
- **Stale sign-ins.** Each sign-in request seals the connection generation it started under. A disconnect expires pending requests, and a callback whose generation no longer matches returns `superseded` without exchanging the code.
- **Allowed root.** Every database connection carries the process's `GOOGLE_DRIVE_ALLOWED_ROOT` and demo tenant (`GoogleScope`). The shared authorization SQL serves a Google source only while its root equals it, so changing or clearing the root denies indexed documents at the next search, citation reopen, approval or delivery, without waiting for a sync.
  - `POST /api/v1/connectors/google/start {service}` stores a pending request: one-use state (only its SHA-256 is stored), actor, session, tenant and service, with a 10-minute expiry. The code verifier and nonce are stored encrypted. The response is the Google URL.
  - `GET /connectors/google/callback` (unauthenticated, the exact registered URI) finds the request through a `SECURITY DEFINER` lookup by state hash. It then works under tenant RLS: it exchanges the code, verifies the ID token with PyJWT and Google's JWKS (issuer, audience, nonce, expiry, `email_verified`), checks that the email equals `GOOGLE_DEMO_ACCOUNT`, records the outcome and returns a minimal page.
  - The app polls `GET /api/v1/connectors/google/status`. Its own session is never redirected.
- **Scopes are incremental and confirmed.** Drive asks for `drive.readonly` only. Gmail asks for `gmail.send` only. There is no mailbox read scope. A service is enabled only when the token response's `scope` lists its scope, so a Gmail-only grant never activates Drive.
- **A grant that will not be used is revoked.** When the callback rejects a grant (wrong account or an unexpected scope), the app revokes the token it just received, so no unused grant stays live at Google.
- **Refresh token handling.** If Google omits a new refresh token, the stored one is kept only when the subject is the same. Otherwise the request fails with `missing_refresh_token`. A different subject fails with `account_mismatch`; replacing the account needs a full disconnect first. Access tokens are refreshed under `SELECT … FOR UPDATE` on the connection row, so concurrent workers refresh one at a time. `invalid_grant` sets `status = reconnect_required` and fails closed. Testing-mode grants commonly expire after seven days.
- **Disabling one service is local.** It stops that service's work at once. Disabling Drive bumps every OAuth source's policy version and marks it not current. Disabling Gmail blocks queued Gmail sends. The UI explains that Google keeps the shared grant until a full disconnect.
- **Full disconnect** disables both services and calls Google's revoke endpoint. Revocation failure is recorded and shown. It erases the stored refresh token, increments `generation` and denies all OAuth Drive content immediately.

### 2. Secrets

- The client JSON (`GOOGLE_OAUTH_CLIENT_FILE`) and a 32-byte key (`GOOGLE_TOKEN_KEY_FILE`, base64) are read-only files mounted from `var/secrets/google`. They are mounted only into api, worker and worker-background. The host folder is `GOOGLE_SECRETS_DIR` (default `./var/secrets/google`), so the owner's existing folder outside the checkout can be mounted as it is; the container user reads it through an ACL entry, not world-readable permissions.
- Refresh tokens, code verifiers and nonces are sealed with AES-256-GCM. The associated data is `tenant_id | connection or request id | generation | purpose`, so a ciphertext copied to another row or tenant does not decrypt.
- No secret goes to the frontend, browser storage, logs or audit details. Callback query strings are never logged: uvicorn's access log is filtered for this path.
- **Rotation.** Disconnect, replace the key file, restart and reconnect. A ciphertext that no longer decrypts reads as `reconnect_required` and is never served.
- **Backup.** Keep the key separate from database backups. Without the key, a database backup holds no usable Google credentials.

### 3. Drive

- A source created through the New Chat or admin "Set up Google Drive" flow has `auth_mode = 'google_oauth'` and `content_filter = 'pdf_only'`. Legacy sources (`auth_mode = 'operator'`) and `DRIVE_CONNECTOR_CONFIG` are unchanged.
- **Allowed root.** An OAuth source's only allowed root is `GOOGLE_DRIVE_ALLOWED_ROOT`, and only for `GOOGLE_DEMO_TENANT`. It is rechecked at the start of every run, before any Google request. Traversal is limited to that folder tree. Shortcuts (`application/vnd.google-apps.shortcut`) are never followed. Non-PDF files are recorded as unsupported and never downloaded.
- **Repeated setup is idempotent.** It returns the existing source for the root. The New Chat "Set up folder and sync" button calls `POST /api/v1/connectors/google/drive/sync`. Only the operator may call it, and only while Drive is connected. It creates (or reuses) the single source "Google Drive · company PDFs" for `GOOGLE_DRIVE_ALLOWED_ROOT`, owned by `GOOGLE_DRIVE_DEPARTMENT` (default `finance`), with internal classification. It then starts a sync through the same admin service as Admin → Sources.
- **Connection generation fences the source.** The source records the generation that last verified it. `PERMISSIONS_CURRENT_SQL` requires that generation to equal the active connection's generation, with `drive_enabled` true. Disconnect, Drive disable or an account replacement therefore denies all OAuth Drive content at the next authorization point: search, publication, citation reopen, replay and email checks. A worker that started before the change writes only through the source fence. Disabling Drive bumps `policy_version`, so the stale run ends `superseded`.
- **Access mapping is ADR 0401's.** A user share maps by exact app email. Link and domain shares grant nobody. The 10 MiB limit, parser checks, OCR-needed state, versions, tombstones and freshness are unchanged. A sharing change in Drive becomes visible at the next verified sync: demo mode runs every 15 minutes, and a manual "Sync now" is also available.
- **Drive-only questions.** `ChatRequest.sources = "drive"` runs the documents pack with `report_runs.source_scope = 'drive'`. Eligibility (`access.eligible`) is then limited, before retrieval, to documents whose resource belongs to a `google_oauth` + `pdf_only` source, that is, the connected folder. A legacy operator-credential Drive source is not part of the Drive-only scope. If the caller has no eligible Drive document, the run abstains with `no_sources`; it never falls back to other data. The scope is stored on the run, so retries with the same `client_request_id`, queued turns and replays keep it. The default (`company`) routing is unchanged.

### 4. Gmail for approved reports

- **Provider choice.** `DraftCreate.provider` is `mailpit` (default) or `gmail`. A Gmail draft version stores `provider`, `sender_email` and `connection_generation`, and all three are part of `draft_sha256`. A Mailpit version keeps the legacy hash exactly, so stored hashes still verify.
- **What Gmail needs at draft, approval, send, claim and handoff:**
  - the tenant `gmail` connector is enabled;
  - `GMAIL_LIVE_SEND_ENABLED` is true (this is the kill switch);
  - the connection is active with `gmail_enabled`, and its generation and email are unchanged since the draft;
  - the owner is the designated sender;
  - the recipient's address is in `GMAIL_DEMO_RECIPIENTS`;
  - the action is not scheduled (a scheduled task always uses Mailpit).
  A changed sender or generation blocks the send and needs a new draft.
- **Outbox rows.** `email_outbox.provider` is copied from the version when the send is queued. Existing rows default to `mailpit`, and nothing ever changes a row's provider.
- **The send.** `users.messages.send` with `userId=me` and a base64url-encoded raw MIME message, built by the same `build_message`: the stable Message-ID, Unicode headers and the stored PDF bytes. httpx has no automatic retries, and every call has bounded connect, read and write timeouts.
- **Outcome classification:**
  - connect failure before any byte was sent, or `429` → not sent; retried with backoff up to `EMAIL_MAX_ATTEMPTS`;
  - `400`/`404` → failed;
  - `401`/`403` → blocked (`gmail_auth_failed`), and the connection is marked `reconnect_required`;
  - a read timeout, write timeout, broken connection or `5xx` → **uncertain**;
  - `200` with an id → stored as `provider_message_id` and `provider_accepted_at`, and shown as "Accepted by Gmail". Inbox receipt is verified separately.
- **Recovery.** The SMTP-start record (ADR 0601) is reused as the provider-attempt marker. An attempt with no marker is provably unsent and is requeued. An attempt with a marker is never resent. `gmail.send` cannot search Sent mail, and Mailpit is never consulted for a Gmail row. Such a row stays `uncertain` (`gmail_outcome_unknown`) until an operator decides. A Gmail row is never re-routed to Mailpit.

### 5. Emailing a cited Drive answer

- **Eligible source.** The answer must be published (kind `documents`, run `source_scope = 'drive'`). It must have at least one citation and every sentence must be cited. Every cited document must come from an active `google_oauth` PDF source. Streaming, abstained, failed, uncited, partially cited and mixed-source answers are refused (`unsupported_source`). This is a separate branch of the gate, `source_kind = 'drive_answer'`, not a new value in the report list.
- **Lineage.** The immutable `answer_sources` rows (document, version, generation, point, character span and quote hash) are the reference, together with the published `result`. Its SHA-256 is the draft's `source_sha256`. At draft, preview, approval, queue, claim and handoff, every cited document must not be deleted, its current version and active generation must still equal the cited ones, and both sender and recipient must pass `resource.read` (which includes freshness and the connection rule above). Otherwise: `evidence_changed`, `source_access_revoked` or `recipient_not_authorized`. Missing lineage fails closed (`evidence_incomplete`). Reopening a draft whose evidence the viewer can no longer read withholds its content.
- **The email.** A short plain-text body: a header saying it is a document answer from cited Google Drive PDFs and not a verified database report, the cited sentences, and a "Sources" list of file name and page. There is no attachment, Drive link or token. The sales report PDF path is unchanged.
- **The web.** "Prepare email" appears under an eligible answer (a Drive-only answer with every sentence cited). The dialog offers "Send with": Gmail (only when this user may send with it) or the local test inbox. Recipients not on the Gmail list are disabled for Gmail. The draft then opens as the existing draft card in Approvals. A chat request never picks a recipient, approves or sends.

### 6. Migration and rollback

`0027_google_connections` adds:
- `google_connections` and `google_oauth_requests`, with RLS, column-level grants and a policy-epoch trigger on the switches and generation;
- `connector_sources.auth_mode`, `connection_generation` and `content_filter`;
- `report_runs.source_scope`;
- `email_draft_versions.provider`, `sender_email` and `connection_generation`;
- `email_outbox.provider`, `provider_message_id` and `provider_accepted_at`;
- `gmail` in the tenant connector vocabulary.

Existing rows take the defaults: `operator`, `company` and `mailpit`. No pending Mailpit row changes provider.

**Downgrade** refuses while any Gmail outbox row is not final (`pending`, `dispatching` or `uncertain`): those rows must be resolved first, never silently rerouted. Otherwise it drops the new tables and columns.

**Operational rollback** needs no migration:
- set `GMAIL_LIVE_SEND_ENABLED=false`;
- disconnect Google in New Chat;
- pause the Drive source;
- new drafts default to Mailpit.

Uncertain Gmail rows are preserved for review.

## Consequences

- External revocation in Drive becomes effective after the next verified sync. An in-app disconnect takes effect immediately.
- The demo is limited to one Google account, one tenant, one folder tree and an allowlist of recipients. It is not a production multi-account design.
- Exactly-once delivery to Gmail is not guaranteed. The outbox prevents duplicate application sends, and a possibly-sent message is surfaced as uncertain instead of being resent.
