# Final UI refinements

Requested on 13 Dec 2026 after review of the first redesign pass, with six reference screenshots
(`~/Pictures/Screenshots/`, numbered here 1–6 in the order reviewed). These requirements override
the prototype. The prototype is now a historical reference, and nothing it had was put back to raise
visual similarity.

Evidence lives in [`screenshots/`](screenshots/). `before/` holds captures of commit 8693868; `after/`
holds captures of this branch. Test results are in [REGRESSION-RESULTS.md](REGRESSION-RESULTS.md).

## Traceability

| # | Screenshot | Requested change | Implementation details | Files modified | Acceptance criteria | Test evidence | Final status |
|---|---|---|---|---|---|---|---|
| 1 | 1: welcome with suggestion cards | Remove the Sales / Finance / Policy / Arabic cards and the "The assistant picks the right source…" paragraph; keep greeting, intro and input | `SUGGESTIONS`, `INDEPENDENT_NOTE` and the `.sugs` markup removed. `.feed.is-empty` centres the greeting and intro above the composer. `.sugs`, `.sug` and `.empty-note` styles deleted. | `ChatPage.tsx`, `shell.css` | Empty chat shows only greeting, intro and composer; balanced in the space; nothing replaces the cards | `uiRefinements.test.ts` "CHANGE 1"; `after/oasis-light-1440-empty-chat.png`, `after/oasis-light-390-empty-chat.png` vs `before/oasis-light-1440-empty-chat.png` | Done |
| 2 | 2: sidebar toggle, back, forward | Group the sidebar toggle, Back and Forward in the top-left corner, keeping states, shortcuts, history, labels and tooltips, with no duplicates and no overlap | One `.navctl` toolbar, fixed at 12 px / 14 px, in the sidebar-and-dock colours. The toggle hides or shows the sidebar (≥901 px) or opens and closes the drawer (≤900 px), with `aria-expanded` and `aria-controls="eaios-side"`. Back and Forward use the existing trail (disabled at the ends). Tooltips name Ctrl+. and Alt+←/→. The old `menu-btn`, `hide-side` and `side-show` buttons and the scope-bar arrows were removed. The sidebar card starts at 60 px; with the sidebar hidden, and on narrow screens, the page and the drawer are padded 52 px so content is never under the group. | `ChatPage.tsx`, `shell.css`, `shell/ui.tsx` | Works with the sidebar open and closed, with an open chat and an unsent draft, by mouse and keyboard | `uiRefinements.test.ts` "CHANGE 2"; manual checks (REGRESSION-RESULTS: Navigation); `after/oasis-light-1440-sidebar-toggled.png`, `after/oasis-light-390-drawer-open.png` | Done |
| 3 | 3: Settings Look cards | Oasis becomes the only layout; remove Studio, Atlas, the Look cards and "Choose a look"; migrate users; add an Appearance section with accent, background, cards and sidebar+dock colours, presets, picker, HEX, live preview, reset, separate light and dark; derived colours meet WCAG AA; store only validated display preferences; never reload or interrupt work | `appearance.ts` rewritten: `{mode, density, font, radius, colours.{light,dark}.{accent,bg,surface,nav}}`; `palette()` derives text, muted, borders, hover, focus, link, on-accent and status colours and checks each one (4.5:1 text, 3:1 focus and status). Eight accent presets (Oasis Green, Ocean Blue, Purple, Orange, Rose, Teal, Indigo, Graphite), plus presets for the other colours. HEX accepts `#abc`/`abc`/`#aabbcc`/`aabbcc`; anything else shows an inline error and changes nothing. v2 (Studio/Atlas/Oasis) and v1 preferences migrate, keeping mode, density and accent. `AppearanceSettings.tsx` rewritten. Skin CSS, Atlas layout and skin cards removed. The light muted grey was darkened to #5D645E for AA. | `appearance.ts`, `AppearanceSettings.tsx`, `packages/ui/src/styles.css`, `shell.css`, `main.tsx`, `App.tsx` | No Studio/Atlas anywhere; colours change live with no remount; every derived pair is AA; only `eaios-appearance-v3` is stored | `appearance.test.ts` (10 tests incl. extremes); `uiRefinements.test.ts` "CHANGE 3"; manual migration, invalid HEX, reset, and changing colours during a live answer with a draft; `after/oasis-light-1440-settings.png`, `after/custom-*` | Done |
| 4 | 4: dock "Ask, Files, Approvals 4, Settings" | Scheduled Tasks as its own dock item: Ask, Files, Approvals, Scheduled Tasks, Activity, Settings; Activity only for permitted roles; reuse the panel; counters, states and history kept | New view `tasks`, with a calendar icon and the label "Scheduled tasks" (shown when the actions pack is on, like Approvals). The `tasks` page reuses `ScheduledTasksPanel` with its prefill. Removed from Approvals. The sidebar "Scheduled" list and "Schedule this" open the new page. The Approvals badge is unchanged. Loading, empty and error states come from the panel. On narrow screens the dock shows icons only. | `ChatPage.tsx`, `App.tsx`, `shell/ui.tsx` | Dock order as requested; one panel; Back/Forward include the page; Activity hidden for finance.reader | `uiRefinements.test.ts` "CHANGE 4"; manual (REGRESSION-RESULTS: Scheduled tasks, Activity); `after/oasis-light-1440-scheduled-tasks.png`, `after/oasis-light-1440-approvals.png`, `after/oasis-light-1440-activity-admin.png` | Done |
| 5 | 5: answer footer | Hide the figure caption, "Shown as bars…", definitions, "Numbers match query rows", "Every number…checked", "1 source allowed", "Real model", model ids, the verification box and query explanations; keep the answer, table, chart, citations, a Checked chip only when verified, and the actions; keep business context available; presentation only | The visible `figcaption` was removed; the caption stays as the image's alt text. The verification box was removed. The "Real model" and "N sources allowed" items no longer exist. The remaining checks, the verification sentence and the report definition (date basis, statuses, tax, currency) are under a collapsed **Details** that also holds the steps. Warning checks and the "!" warning line stay visible. Check logic moved to `verification.ts` (`answerChecks`, `isChecked`). The Checked chip is also withheld from fake-model replies. Server verification, citations, audit and access checks are untouched. | `shell/Answer.tsx`, `verification.ts`, `ChatPage.tsx`, `shell.css` | Clean footer; context in Details; warnings visible; no Checked chip on unverified answers | `uiRefinements.test.ts` "CHANGE 5" (4 tests); manual (REGRESSION-RESULTS: Answer footer, Refusal, Queue + Stop); `after/oasis-light-1440-conversation.png`, `after/oasis-light-1440-answer-details-open.png` vs `before/oasis-light-1440-conversation.png` | Done |
| 6 | 6: paperclip in composer | Remove the attach button and adjust padding; keep send, stop, queue, multiline, shortcuts, Arabic/English, drafts; keep the Files page, document APIs, report PDFs and email attachments | The button and its `onAttach`/`attachTitle` props were removed, along with the App handler and the `pickRequest` plumbing in `DocumentsPanel`. The composer's padding follows its first child, the textarea. | `shell/Composer.tsx`, `ChatPage.tsx`, `App.tsx`, `DocumentsPanel.tsx`, `shell/ui.tsx` | No paperclip; every other composer function kept; Files upload unchanged | `uiRefinements.test.ts` "CHANGE 6"; manual (Arabic + queue + stop); `after/oasis-light-1440-empty-chat.png` | Done |

## Found and fixed during validation

- **Muted text contrast.** The prototype's light muted grey was 3.85:1 on the secondary surface
  (chips, hover rows). It is now derived to reach at least 4.5:1 on every surface (#5D645E with the
  defaults).
- **Clashing custom colours.** With a white page and black cards, no single text colour can be
  readable on both. The card colour is now moved toward the background until the text reads. Mid-grey
  colours fall back to pure black or white text.
- **Notices over the composer.** On narrow windows, notices overlapped the composer. They now appear
  at the top centre.

## Follow-up: text direction

Requested after review: English on the left, Arabic on the right.

- Arabic questions stay on the right like every other question (they were moved to the left side),
  with right-aligned text.
- In the sidebar, only the title text changes direction. The whole Arabic row was mirrored, which
  moved its delete button to the left.
- Free text (inputs, answer paragraphs, quotes, drafts, task titles, search results) uses
  `unicode-bidi: plaintext` with `text-align: start`, so each line reads in the direction of its
  first letter: English from the left, Arabic from the right. The composer still switches as you
  type.
- Checked in the running app with the Arabic Q2 report chat and by typing in each language.
  Covered by the "Text direction" test in `uiRefinements.test.ts`.

## Intentional differences from the prototype

- **One layout.** Oasis only; the prototype's Studio and Atlas are gone.
- **No welcome suggestions.** The prototype had four cards.
- **Navigation controls.** The sidebar toggle and history arrows sit in one top-left group. The
  prototype had no history arrows.
- **Scheduled tasks** has its own dock page. The prototype put it in Approvals.
- **Answer footer.** The prototype's verification box and figure caption are not shown; the same
  information is under Details.
- **Composer.** There is no attach button. The prototype had a paperclip.
- **Colours.** The prototype had four accent swatches per skin. The app has per-mode colour choices,
  every pair is contrast-checked, and the light muted grey is darker.
- **Notices** sit at the top centre. In the prototype they sat above the dock.
