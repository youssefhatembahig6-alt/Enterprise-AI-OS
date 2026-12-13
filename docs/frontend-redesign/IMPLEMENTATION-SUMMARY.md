# Implementation summary

Branch `feat/prototype-frontend-parity`, based on `main` at 76825b3 (Dec 13 review fixes included).
The web frontend now uses the visual design of `ui-demo/eaios-interactive-prototype.html`. All
behaviour still comes from the existing app and API. The backend, `ml/` and the desktop main
process are unchanged.

## What changed

**Design tokens and skins.** `packages/ui/src/styles.css` holds the prototype's tokens for the three
skins (`.skin-studio`, `.skin-atlas`, `.skin-oasis`) and their dark rules, in `@layer base`.
Component classes used across the app (`.btn`, `.chip`, `input.f`, `.card`, `.alert`, `.toast`)
are in `@layer components`, so Tailwind utilities in older panels still apply. The fonts the
prototype names are bundled through `@fontsource` (Space Grotesk, Fraunces, JetBrains Mono, IBM
Plex Sans Arabic), because the production CSP allows fonts only from the app's own origin.

**Appearance engine.** `apps/web/src/appearance.ts` adds `skin` (Studio by default), keeps light,
dark and system modes, and adds the skin's four accent swatches and the comfortable/compact
density. The older options remain under "More appearance options": colour presets, custom
background and text colours per mode, fonts, corners, and copy/import/reset. Old saved preferences
are migrated to Studio without losing mode, density or custom colours. Preferences are the only
thing stored in `localStorage` (`eaios-appearance-v2`); the session token stays in memory.

**Shell.** `ChatPage.tsx` renders the prototype structure: top bar (Studio), labelled side rail
(Atlas) or floating dock (Oasis); the conversation list with delete confirmation and the scheduled
tasks mini-list; the scope bar; the feed; the composer; and the Sources & Media panel. One set of
components serves every skin, with skin differences in CSS only. Switching skins changes classes on
`<html>` and does not remount anything, so the conversation, open panel, view and unsent draft are
kept.

**New shared pieces** in `apps/web/src/shell/`: `ui.tsx` (icons, modal, toasts), `Composer.tsx`,
`Answer.tsx` (answer card, PDF modal, email modal), `SourcesPanel.tsx`, `citations.ts`, `text.ts`,
`toast.ts`, `initials.ts`.

**Pages.** Files, Approvals (email drafts and scheduled tasks), Activity (audit log and
administration) and Settings use the prototype's page header, lead text, cards, tables, `.draft`
rows and segmented controls. Their logic is unchanged.

**Small behaviour changes.**

- Pressing Enter while an answer is running now queues the question, as in the prototype; before,
  only Ctrl+Enter queued. The queue logic and its limit are unchanged.
- The Scheduled tasks page moved into Approvals, matching the prototype. The separate view was
  removed, and every function of the panel is kept.
- The Activity page opens on the Audit tab when the role can read it.
- The welcome suggestions are questions the reference pack (niletech-0.1.6) can answer.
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
