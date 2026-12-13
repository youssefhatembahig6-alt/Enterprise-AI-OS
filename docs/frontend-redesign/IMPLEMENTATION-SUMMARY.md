# Implementation summary

Branch `feat/prototype-frontend-parity`, based on `main` at 76825b3 (Dec 13 review fixes included).
The web frontend now uses the visual design of `ui-demo/eaios-interactive-prototype.html`. All
behaviour still comes from the existing app and API. The backend, `ml/` and the desktop main
process are unchanged.

## Final refinements (Dec 13)

Six changes requested after the first review are now in place; [UI-REFINEMENTS.md](UI-REFINEMENTS.md)
traces each to its screenshot, files, tests and evidence. In short:

1. **Welcome**: greeting and intro sentence only; suggestion cards and the extra note removed.
2. **Navigation controls**: sidebar toggle, Back and Forward form one group in the top-left corner
   (`.navctl`), on desktop and in the narrow drawer layout; shortcuts and history unchanged.
3. **Oasis only**: Studio and Atlas removed. Settings has a new Appearance section with per-mode
   colours (accent, background, cards, sidebar and dock), presets, picker, HEX input, live preview and
   reset. Saved Studio/Atlas choices migrate to Oasis (`eaios-appearance-v3`).
4. **Scheduled tasks** is its own dock page between Approvals and Activity.
5. **Answer footer**: the chart caption, verification box, model name, source counts and query
   explanations are no longer shown; checks, the report definition and the steps are under a collapsed
   Details section. Warnings stay visible.
6. **Composer**: the paperclip is gone; uploading stays on the Files page.

The sections below describe the first pass. Where they mention three skins, the Atlas rail, the
suggestions, the clip button or Scheduled tasks inside Approvals, the refinements above replace them.

## What changed (first pass)

**Design tokens.** `packages/ui/src/styles.css` holds the Oasis tokens and its dark rules, in
`@layer base` (the first pass had all three skins).
Component classes used across the app (`.btn`, `.chip`, `input.f`, `.card`, `.alert`, `.toast`)
are in `@layer components`, so Tailwind utilities in older panels still apply. The fonts the
prototype names are bundled through `@fontsource` (Space Grotesk, Fraunces, JetBrains Mono, IBM
Plex Sans Arabic), because the production CSP allows fonts only from the app's own origin.

**Appearance engine.** `apps/web/src/appearance.ts` (rewritten in the refinements) keeps light,
dark and system modes and comfortable/compact density, and stores up to four colours per mode
(accent, background, cards, sidebar and dock). `palette()` derives every other colour: text, muted
text, borders, hover and selected fills, focus ring, text on the accent, link colour and the
success/warning/error shades. Each is checked against the surfaces it sits on and adjusted until it
reaches WCAG AA (4.5:1 text, 3:1 focus and status). If a card colour cannot carry the background's
text colour, it is moved toward the background. The prototype's light muted grey (#6C7368, 3.9:1 on
the secondary surface) became #5D645E (4.8:1). Fonts, corners and copy/import/reset stay. Saved
preferences of the three-skin version (`eaios-appearance-v2`) and the first version
(`eaios-appearance`) migrate to Oasis, keeping mode, density and the chosen accent. Old keys are
removed on save. Preferences are the only thing stored in `localStorage` (`eaios-appearance-v3`);
the session token stays in memory.

**Shell.** `ChatPage.tsx` renders the Oasis structure: the floating dock; the conversation list
(with delete confirmation and the scheduled tasks mini-list); the top-left navigation controls; the
scope bar; the feed; the composer; and the Sources & Media panel. Changing appearance only sets
variables and data attributes on `<html>` and remounts nothing, so the conversation, a running
answer, the open panel, the view and the unsent draft are kept (checked in the running app).

**New shared pieces** in `apps/web/src/shell/`: `ui.tsx` (icons, modal, toasts), `Composer.tsx`,
`Answer.tsx` (answer card, PDF modal, email modal), `SourcesPanel.tsx`, `citations.ts`, `text.ts`,
`toast.ts`, `initials.ts`.

**Pages.** Files, Approvals (email drafts and scheduled tasks), Activity (audit log and
administration) and Settings use the prototype's page header, lead text, cards, tables, `.draft`
rows and segmented controls. Their logic is unchanged.

**Small behaviour changes.**

- Pressing Enter while an answer is running now queues the question, as in the prototype; before,
  only Ctrl+Enter queued. The queue logic and its limit are unchanged.
- Scheduled tasks first moved into Approvals to match the prototype; the refinements gave it its own
  dock page again.
- The Activity page opens on the Audit tab when the role can read it.
- The welcome suggestions were removed in the refinements.
- Notices (toasts) appear at the top centre, so they never cover the composer or the dock.
- The Checked chip is also withheld from replies marked as not from the real model.
- The browser tab title is "NileTech Assistant", the prototype's name. The desktop window title is
  unchanged.

## Not taken from the prototype

The prototype's demo users, documents, sales and invoice tables, its simulated backend, streaming,
voice, approvals, activity and its client-side permission checks were not used. Where the prototype
shows something the API cannot supply (for example a non-admin activity feed or a "Connected sources"
list for every user), the app shows only what the server returns. Deviations are listed in
[VISUAL-PARITY.md](VISUAL-PARITY.md).

## Security notes

- The session token still lives only in memory (ADR 0101). A browser reload signs the user out, as
  before.
- Only appearance preferences are written to `localStorage`.
- No inline `style` attributes are written as HTML strings; the few dynamic styles go through React
  (CSSOM), which `style-src 'self'` allows. Fonts are bundled, so `font-src 'self' data:` still holds.
- Visibility of nav items (Activity, Approvals badge, upload) is a convenience only; the server
  checks every request.
- Sending email still needs a draft, an approval of that exact version, and Send now.
