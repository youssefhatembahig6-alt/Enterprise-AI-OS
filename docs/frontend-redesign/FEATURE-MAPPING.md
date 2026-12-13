# Feature mapping: prototype → real app

Branch `feat/prototype-frontend-parity`, from `main` at 76825b3 (after the Dec 13 review fixes, PR 87).

The visual source is `ui-demo/eaios-interactive-prototype.html`. The functional source is the app on
`main`: every row below keeps the existing API call, permission check and state handling. The
prototype's mock data and fake behaviour (USERS, DOCS0, SALES, INVOICES, REFUND, HIRING, `backend()`,
fake streaming, fake voice, fake approvals, fake activity and client-side permission decisions) were
not copied.

"Visibility" flags in the client (for example showing the Activity tab) only hide controls. The server
still checks every request; a hidden control is never the only protection.

| Feature | Prototype component | Real API | Frontend change | Missing in prototype / kept from app | Risk | Acceptance check |
|---|---|---|---|---|---|---|
| Sign-in | `renderSignin`, `.sbox`, demo-account buttons | `POST /auth/login`, `GET /me`, `POST /auth/renew` | `SignInForm` restyled to `.sbox`, `label.l`, `input.f`, `.btn.p`; status line under the form | Real form (organization, email, password), remember-me and saved desktop accounts kept; demo buttons not copied | Token handling unchanged (memory only, ADR 0101) | Wrong password shows the server's error; right password opens the shell; reload signs out in the browser |
| Shell (top bar / rail / dock) | `#app`, `.top`, `#nav`, `.badge`, `#modelChip`, `.avatar` | `GET /model/status`, `actions.drafts` count | `ChatPage` renders `.eaios-shell.app` with skin-driven layout; badge counts real pending drafts | Back/forward buttons, hide-sidebar button, API-unreachable chip kept | Layout differs per skin; tested in all three | Nav switches views without losing chat state; badge equals pending drafts |
| Conversations sidebar | `.chats`, `.ci`, `.sched-mini`, New chat, Search | `GET /conversations`, `DELETE /conversations/{id}`, briefings list | `.ci` rows with delete confirm, Scheduled mini-list from real schedules | Resizable width kept; on ≤900 px the list is a drawer (prototype hides it) | Delete is server-side; confirm row prevents accidents | Delete asks Keep/Delete; list refreshes from server |
| Ask: welcome and suggestions | `.empty`, `.sugs` | none until asked | Greeting from identity name; four suggestions that the reference pack can answer | Suggestions use real policy/sales wording, not prototype mock questions | A suggestion may be refused for a role without access (server decides) | Finance reader gets a checked expense-policy answer |
| Scope indicator | `.scope` "Limited to what X can open" | identity (departments, clearance, roles) | Chips from the identity the server returned | — | Display only | Chips match `/me` |
| Streaming and stop | composer `.ib.stop`, cursor | `POST /chat` stream, `GET /runs/{id}/events`, `POST /runs/{id}/cancel` | `runStream` unchanged; `.cursor` while live, steps list | Queue while busy (Enter queues), resume/replay kept | none new | Stop reaches cancelled state; queued question starts after |
| Answer card | `.ans`, `.hd` chips, `.stp`, `.txt`, `.check`, `.acts` | run view from stream/replay | `shell/Answer.tsx` | Report table, server-drawn chart image, definition note, Arabic original quotes, refusal labels | "✓ Checked" only when published and the verification tone is ok | Refusal shows "limited by your access" and no Checked chip |
| Copy / Quote / Ask again | `.acts` buttons | none | Real clipboard; quote first sentence into composer; retry | Selection quote menu kept | — | Copied text toast only after the copy succeeded |
| Citations and Sources panel | `.panel`, `.seg` Sources/Media, `.src` | `GET /runs/{id}/citations/{cid}`, `/file`, `GET /evidence/{id}` | `shell/SourcesPanel.tsx`; citation click opens and flashes the card | Passage detail with character span and hash check; SQL evidence | Opening a source re-checks access on the server | Citation opens the exact passage; hash verified label shown |
| Make PDF | PDF modal | `GET /runs/{id}/report.pdf` | `PdfModal` with iframe preview, Remake, Save | Only for report runs (the server makes PDFs for reports) | none | Preview shows the server PDF |
| Send email | email modal | `GET /actions/recipients`, `POST /actions/email-drafts`, `PUT …/{id}` | `EmailModal` creates a draft (then edits subject/note as a new version) | Nothing is sent from the modal; approval happens on Approvals | Two calls when subject/note changed | Draft appears as Pending approval |
| Voice | mic button, rec state | `POST /transcriptions` | Composer mic/discard/check states | Real recorder and Whisper transcription | Microphone permission is the browser's | Recording fills the composer; discard clears |
| Attachments | clip button | `POST /documents` (Files) | Clip opens the Files upload picker for document admins; otherwise explains | Upload is a document-admin action, not a chat attachment | Non-admins cannot upload (server 403) | Finance reader sees the explanation |
| Keyboard | Enter, Shift+Enter, Ctrl+K | — | Same; Alt+←/→ history; Ctrl+. stop | — | — | Ctrl+K opens search |
| Search | search modal | `POST /conversations/search` | `SearchDialog` restyled (`.mbox.searchbox`) | Arabic/English search kept | — | Typing filters; Enter opens chat |
| Arabic / RTL | `dir=rtl` on Arabic text | — | `isArabic` on titles, questions, composer | Arabic answers and quotes from the server | — | Arabic question renders RTL |
| Files | `renderFiles`, upload card, table | `GET/POST/DELETE /documents`, jobs | `DocumentsPanel` restyled (`.card.upload`, `table.docs`) | Classification, department, sharing groups, progress, versions | Delete only for admins (server) | Finance reader sees only permitted files |
| Local folders (desktop) | — | `/local-folders/*` | `LocalFoldersPanel` in a card on Files | Desktop-only feature kept | Electron bridge unchanged | Shown only in desktop app |
| Approvals | `renderApprovals`, `.draft` | `/actions/email-drafts/*` | Draft rows `.draft`; editor with approve → send | Exact-version approval, expiry, attachment hash check | Never auto-sends | Approve then Send now required |
| Scheduled tasks | Scheduled briefings card | `/actions/briefings/*` | `ScheduledTasksPanel` inside Approvals card | Activation, review-each-time, run now | Tests never activated tasks | New task opens; nothing saved in tests |
| Activity | `renderActivity` table | `GET /admin/audit` | Activity page opens on the Audit tab | Only roles with an admin capability (no non-admin audit endpoint) | — | Admin sees real audit rows |
| Administration | admin table | `/admin/*`, tenant settings | `AdminPanel` tabs as `.seg` | Sources, documents, users, roles, organization tabs kept | Server enforces every change | Tabs match capabilities |
| Settings / appearance | `renderSettings`, `.skins`, `.sw`, `.seg` | — (localStorage, visual only) | `AppearanceSettings`: skin, mode (Light/Dark/System), accent swatches, density; "More options" keeps presets, custom colours, font, corners, import/export | System mode, custom colours, fonts, corners kept | Only appearance stored | Skin switch keeps chat and draft |
| Account | user menu | `POST /auth/logout` | `.menu` from avatar; Account card in Settings | Server identity details | — | Sign out returns to sign-in |
