# Feature mapping: prototype → real app

Branch `feat/prototype-frontend-parity`, from `main` at 76825b3 (after the Dec 13 review fixes, PR 87).

The visual source is `ui-demo/eaios-interactive-prototype.html`. The functional source is the app on
`main`: every row below keeps the existing API call, permission check and state handling. The
prototype's mock data and fake behaviour (USERS, DOCS0, SALES, INVOICES, REFUND, HIRING, `backend()`,
fake streaming, fake voice, fake approvals, fake activity and client-side permission decisions) were
not copied.

**Final refinements (Dec 13).** The prototype is now historical. Oasis is the only layout; the
rows below describe the app as it is now. Each change is traced in [UI-REFINEMENTS.md](UI-REFINEMENTS.md).

"Visibility" flags in the client (for example showing the Activity tab) only hide controls. The server
still checks every request; a hidden control is never the only protection.

| Feature | Prototype component | Real API | Frontend change | Missing in prototype / kept from app | Risk | Acceptance check |
|---|---|---|---|---|---|---|
| Sign-in | `renderSignin`, `.sbox`, demo-account buttons | `POST /auth/login`, `GET /me`, `POST /auth/renew` | `SignInForm` restyled to `.sbox`, `label.l`, `input.f`, `.btn.p`; status line under the form | Real form (organization, email, password), remember-me and saved desktop accounts kept; demo buttons not copied | Token handling unchanged (memory only, ADR 0101) | Wrong password shows the server's error; right password opens the shell; reload signs out in the browser |
| Shell (floating dock) | Oasis `.top` dock, `#nav`, `.badge`, `#modelChip`, `.avatar` | `GET /model/status`, `actions.drafts` count | `ChatPage` renders `.eaios-shell.app` in the Oasis layout only; dock: Ask, Files, Approvals, Scheduled tasks, Activity, Settings; badge counts real pending drafts | API-unreachable chip kept; Studio and Atlas layouts removed | One layout to test | Nav switches views without losing chat state; badge equals pending drafts |
| Sidebar toggle, Back, Forward | — (app's own) | — | `.navctl` group fixed in the top-left corner: sidebar toggle (desktop: hide/show; ≤900 px: drawer), Back, Forward | Alt+←/→, Ctrl+., aria-expanded/aria-controls, tooltips with shortcuts | Fixed position kept clear of content by padding | Toggle, history and shortcuts work with a draft and an open chat |
| Conversations sidebar | `.chats`, `.ci`, `.sched-mini`, New chat, Search | `GET /conversations`, `DELETE /conversations/{id}`, briefings list | `.ci` rows with delete confirm, Scheduled mini-list from real schedules | Resizable width kept; on ≤900 px the list is a drawer (prototype hides it) | Delete is server-side; confirm row prevents accidents | Delete asks Keep/Delete; list refreshes from server |
| Ask: welcome | `.empty` (`.sugs` removed) | none until asked | Greeting from identity name and one intro sentence, centred above the composer | Suggestion cards and the "picks the right source" note removed (refinement 1) | none | Empty chat shows greeting, intro and the input only |
| Scope indicator | `.scope` "Limited to what X can open" | identity (departments, clearance, roles) | Chips from the identity the server returned | — | Display only | Chips match `/me` |
| Streaming and stop | composer `.ib.stop`, cursor | `POST /chat` stream, `GET /runs/{id}/events`, `POST /runs/{id}/cancel` | `runStream` unchanged; `.cursor` while live, steps list | Queue while busy (Enter queues), resume/replay kept | none new | Stop reaches cancelled state; queued question starts after |
| Answer card | `.ans`, `.hd` chips, `.txt`, `.acts` | run view from stream/replay | `shell/Answer.tsx`: answer, table, chart, citations, Checked chip, actions; checks, definition (currency, tax, statuses, date basis) and steps under a collapsed **Details** | Chart caption kept as image alt text; model names, source counts and the verification box no longer shown | Checked chip logic in `verification.ts` `isChecked` (published, ok verification, not a fake-model reply); warnings stay visible | Refusal shows "limited by your access"; withheld or unverified answers show a warning and no Checked chip |
| Copy / Quote / Ask again | `.acts` buttons | none | Real clipboard; quote first sentence into composer; retry | Selection quote menu kept | — | Copied text toast only after the copy succeeded |
| Citations and Sources panel | `.panel`, `.seg` Sources/Media, `.src` | `GET /runs/{id}/citations/{cid}`, `/file`, `GET /evidence/{id}` | `shell/SourcesPanel.tsx`; citation click opens and flashes the card | Passage detail with character span and hash check; SQL evidence | Opening a source re-checks access on the server | Citation opens the exact passage; hash verified label shown |
| Make PDF | PDF modal | `GET /runs/{id}/report.pdf` | `PdfModal` with iframe preview, Remake, Save | Only for report runs (the server makes PDFs for reports) | none | Preview shows the server PDF |
| Send email | email modal | `GET /actions/recipients`, `POST /actions/email-drafts`, `PUT …/{id}` | `EmailModal` creates a draft (then edits subject/note as a new version) | Nothing is sent from the modal; approval happens on Approvals | Two calls when subject/note changed | Draft appears as Pending approval |
| Voice | mic button, rec state | `POST /transcriptions` | Composer mic/discard/check states | Real recorder and Whisper transcription | Microphone permission is the browser's | Recording fills the composer; discard clears |
| Attachments | clip button (removed) | `POST /documents` (Files) | No attach button in the composer (refinement 6); uploading stays on the Files page | Upload is a document-admin action, not a chat attachment | Non-admins cannot upload (server 403) | Composer has send, stop, queue, voice; Files upload unchanged |
| Keyboard | Enter, Shift+Enter, Ctrl+K | — | Same; Alt+←/→ history; Ctrl+. shows or hides the conversations | — | — | Ctrl+K opens search |
| Search | search modal | `POST /conversations/search` | `SearchDialog` restyled (`.mbox.searchbox`) | Arabic/English search kept | — | Typing filters; Enter opens chat |
| Arabic / RTL | `dir=rtl` on Arabic text | — | `isArabic` on titles, questions, composer | Arabic answers and quotes from the server | — | Arabic question renders RTL |
| Files | `renderFiles`, upload card, table | `GET/POST/DELETE /documents`, jobs | `DocumentsPanel` restyled (`.card.upload`, `table.docs`) | Classification, department, sharing groups, progress, versions | Delete only for admins (server) | Finance reader sees only permitted files |
| Local folders (desktop) | — | `/local-folders/*` | `LocalFoldersPanel` in a card on Files | Desktop-only feature kept | Electron bridge unchanged | Shown only in desktop app |
| Approvals | `renderApprovals`, `.draft` | `/actions/email-drafts/*` | Draft rows `.draft`; editor with approve → send | Exact-version approval, expiry, attachment hash check | Never auto-sends | Approve then Send now required |
| Scheduled tasks | Scheduled briefings card | `/actions/briefings/*` | Own dock page **Scheduled tasks** (calendar icon), `ScheduledTasksPanel` reused; removed from Approvals; sidebar "Scheduled" list and "Schedule this" open it | Activation, review-each-time, run now; shown when the actions pack is on | Tests never ran or activated tasks | Page lists real tasks; Back returns to the previous view |
| Activity | `renderActivity` table | `GET /admin/audit` | Activity page opens on the Audit tab | Only roles with an admin capability (no non-admin audit endpoint) | — | Admin sees real audit rows |
| Administration | admin table | `/admin/*`, tenant settings | `AdminPanel` tabs as `.seg` | Sources, documents, users, roles, organization tabs kept | Server enforces every change | Tabs match capabilities |
| Settings / appearance | `renderSettings`, `.sw`, `.seg` (`.skins` removed) | — (localStorage, visual only) | `AppearanceSettings`: mode (Light/Dark/System), density; Colours per mode (accent, background, cards, sidebar and dock) with presets, picker, HEX, live preview, reset; font, corners, copy/import, reset everything | Derived text, muted, border, focus and status colours meet WCAG AA | Only validated display values stored (`eaios-appearance-v3`) | Changing colours during a live answer keeps the answer and the draft |
| Account | user menu | `POST /auth/logout` | `.menu` from avatar; Account card in Settings | Server identity details | — | Sign out returns to sign-in |
