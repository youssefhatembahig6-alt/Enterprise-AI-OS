# NileTech Google sign-in for the local app

Both interfaces use one server-side OAuth client. The web app returns to the same tab. The desktop app opens the system browser, then asks for the two-minute code shown by NileTech Assistant. Paste it only into the app or the local gateway command you started. Never send passwords, sign-in codes or client secrets in chat.

## Google Cloud Console

1. In [Google Auth Platform](https://console.cloud.google.com/auth/overview), create a separate project for NileTech sign-in or select a dedicated sign-in project. Under Branding, enter NileTech Assistant, a support email and a developer contact.
2. Set Audience to External because the accounts are personal Gmail addresses. For Testing, add the approved accounts under Test users. The backend enforces a separate private list of 19 accounts.
3. Under Data Access, use only OpenID and email (openid and https://www.googleapis.com/auth/userinfo.email). No Drive or Gmail API permissions are needed.
4. Under Clients, create a Web application client called NileTech Local Sign-In. Leave JavaScript origins blank. Add this exact authorized redirect URI without a trailing slash.

   `http://localhost:8000/api/v1/auth/google/callback`

5. Download the client JSON at creation. Keep it outside source control. A desktop OAuth client is unnecessary because the backend owns the callback and exchanges the code.

See Google's [consent setup](https://developers.google.com/workspace/guides/configure-oauth-consent), [web credentials](https://developers.google.com/workspace/guides/create-credentials) and [OpenID Connect reference](https://developers.google.com/identity/openid-connect/openid-connect).

## Operator checklist for an approved rollout

- Keep the existing Drive/Gmail connector client and callback unchanged. The login client has a separate secret directory mounted read-only into the API. Place the downloaded file as `client.json` in a dedicated directory outside the repository. Set `GOOGLE_SIGNIN_DIR` to the directory's absolute path. Compose defaults to `./var/secrets/signin`. Permit the API container user (UID 10001) to traverse the directory and read the file, without making the secret publicly readable. Direct API runs use `GOOGLE_SIGNIN_CLIENT_FILE` with the full path.
- Place a private `accounts.json` beside `client.json` with the same restricted read permissions. Use one JSON object with exactly the 19 [role keys](../../backend/app/security/google_accounts.py) and one unique verified address per key. For example, the entry for a reader could be `"finance.reader": "reader@example.invalid"`. Never commit either file. The API reads the mapping at startup and disables Google sign-in if it is missing, malformed or incomplete. Restart the API only as part of an approved rollout. Existing subject bindings still apply.
- Open the web app at http://localhost:3000 on the machine running the API. The desktop app uses app://eaios. Both origins must be allowed in CORS. The localhost callback assumes the browser and API run on the same machine.
- Back up first. Apply the additive migration `0029_google_signin` before enabling the new builds. Existing local email keys, IDs, groups, access policies, conversation ownership, connector grants and stored data stay in place. The first verified sign-in pins the Google subject to the corresponding existing active account. A changed subject or an attempt to reuse the same subject for a different role is refused. Never reassign a binding solely on an email request.
- Check access admin, reader and denied reader in each interface and verify an unlisted account cannot enter. Signing out ends the application session and leaves the Google browser session alone. Existing password tokens use a different audience and cannot be renewed. Password authentication is registered only in isolated EAIOS_ENV=test fixtures. Never run the app in test mode.
- Previous installations may retain unused password files and encrypted desktop accounts. This patch does not erase them. Older password-based helper scripts will not work against the Google-only API. For the main model gateway helper, sign in as the approved access admin in the browser when prompted.
- Roll back the app builds together if needed. Retain the binding table. Downgrading the schema would discard subject pins. Restoring a password-enabled build also restores its previous authentication policy.
