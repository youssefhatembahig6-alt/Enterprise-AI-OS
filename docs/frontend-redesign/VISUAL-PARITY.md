# Visual parity

How the app compares with `ui-demo/eaios-interactive-prototype.html` after the final refinements.
Since the refinements, the prototype is a **historical reference**. Oasis is the only layout, and
several prototype elements were removed on request (see [UI-REFINEMENTS.md](UI-REFINEMENTS.md)).
None were put back to raise the scores below.

## Method

- **Capture.** An offscreen Electron window at device scale 1 captures the app on :3001 (real API,
  real model, account `finance.reader`; `access.admin` for Activity) and the prototype on :3002. The
  viewports are 1920×1080, 1440×900, 1366×768, 1280×720, 1024×768, 768×1024 and 390×844.
- **Comparison.** Same-size pairs are compared pixel by pixel. A pixel counts as changed when the mean
  RGB difference is over 24. The figure reported is the share of changed pixels.
- **Evidence.** All files are kept outside the repository, under
  `~/Documents/Grad-wt-proto-evidence/`. The 193 captures and comparison of the first pass are in
  `baseline-2026-12-13/`. This pass is in `final-2026-12-13/`: 213 captures, `compare/` composites
  (prototype | app | difference) and `comparison.json`, plus the scripts. A curated set is committed
  in [`screenshots/`](screenshots/).

The two sides never show the same content. The prototype uses invented users, documents and
figures; the app shows the real sign-in, real conversations, real reports and real drafts. A score
of 0% is therefore impossible, and the numbers measure structure and colour, not the text.

## Results

The prototype in Oasis light compared with the app in Oasis light (default colours). Changed pixels, %.

| Viewport | Sign-in | Empty chat | Conversation | Sources panel | Files | Approvals | Activity | Settings |
|---|---|---|---|---|---|---|---|---|
| 1920×1080 | 2.1 | 3.2 | 7.0 | 7.8 | 5.7 | 6.3 | 4.6 | 8.4 |
| 1440×900 | 3.5 | 4.8 | 10.2 | 10.2 | 8.4 | 7.7 | 5.7 | 10.5 |
| 1366×768 | 4.4 | 5.5 | 8.7 | 9.3 | 8.9 | 8.1 | 6.1 | 11.5 |
| 1280×720 | 5.0 | 6.2 | 10.8 | 9.8 | 9.2 | 8.6 | 6.5 | 12.0 |
| 1024×768 | 6.1 | 7.3 | 12.9 | 10.7 | 11.3 | 9.8 | 7.2 | 12.5 |
| 768×1024 | 6.3 | 5.0 | 7.7 | 4.1 | 9.3 | 10.0 | 7.3 | 10.8 |
| 390×844 | 15.0 | 11.7 | 13.1 | 8.7 | 13.8 | 13.1 | 10.0 | 14.6 |

For reference, the first pass compared Oasis light at 1440×900 as: empty chat 4.6, conversation
10.0, sources panel 9.6, settings 4.8.

**Reading the changes:**

- **Empty chat** stayed about the same (4.6 → 4.8 at 1440). The removed suggestion cards were
  balanced by the prototype's own cards now counting as differences.
- **Settings** rose (4.8 → 10.5 at 1440) because the Look cards were replaced by the colour editor.
  This is intended.
- **Sign-in and Settings at 390 px** differ most, because the prototype's demo-account buttons and
  Look cards are absent.

## Inspection

Every capture was opened and checked by eye. Below, intended differences are listed separately from
defects.

### Intended differences (requested or required by real data)

1. Oasis is the only layout. Studio and Atlas captures no longer exist.
2. The welcome has no suggestion cards and no extra note.
3. The sidebar toggle, Back and Forward sit in one group in the top-left corner. The prototype had a
   collapse button inside the sidebar and no history arrows.
4. The dock has Scheduled tasks (calendar icon) between Approvals and Activity. Activity is shown
   only to roles with an admin capability, so it is absent for `finance.reader`.
5. The answer footer has no verification box or chart caption. Checks, the definition and the steps
   are under **Details**.
6. The composer has no paperclip.
7. Settings shows the Appearance colour editor instead of the Look cards.
8. The light muted text is darker (#5D645E instead of #6C7368) to meet 4.5:1 on every surface.
9. Notices appear at the top centre instead of above the dock.
10. The content is real: conversations, reports with server-made charts, real drafts, and the real
    audit log. The sign-in form has no demo-account buttons.
11. Report PDFs keep their own figure caption and definition. They are documents for sending, not
    the chat footer.

### Defects found and fixed during inspection

| Found in | Defect | Fix |
|---|---|---|
| Custom colours, graphite dock on a light page | Avatar initials invisible (light on light) | Initials use the surface colour, which the palette checks against the dock text (commit 4a378bf) |
| Manual check at 744 px | "Queued" notices covered the composer | Notices moved to the top centre (4a378bf) |
| Contrast tests | Muted text 3.85:1 on the secondary surface | Muted colour derived to ≥4.5:1 on all surfaces (d76bba8) |
| Contrast tests | White page with black cards, mid-grey colours | Card colour is moved toward the page until text reads; black or white fallback (d76bba8) |
| Screenshot script | The streaming capture showed the unsent question | Script now waits until Send is enabled; recaptured |

### Remaining known differences (not defects)

- In the sidebar list, long Arabic chat titles are cut at the left edge, as Arabic text runs
  right to left. This is unchanged from the first pass.
- The Copy action reports "clipboard not available" inside the desktop app's preview pane. That
  pane blocks the clipboard; in a normal browser tab the copy works.

## Light, dark and custom colours checked

| Set | Viewports | States |
|---|---|---|
| Oasis light | all 7 | sign-in, empty, conversation, Details open, Sources, sidebar toggled or drawer, search, account menu, Files, Approvals, Scheduled tasks, Settings, Activity (admin) |
| Oasis dark | all 7 | empty, conversation, Sources, Scheduled tasks, Settings |
| Ocean Blue accent + graphite sidebar/dock (light) | 1440, 390 | empty, conversation, Approvals, Settings |
| Rose accent on a custom dark page and cards | 1440, 390 | empty, conversation, Approvals, Settings |
| Yellow accent on all-white page, cards and dock | 1440, 390 | conversation, Settings |
| Navy accent on all-black page, cards and dock | 1440, 390 | conversation, Settings |
| Oasis compact | 1440 | conversation |
| Extras (light, 1440) | — | streaming, answer with citations, citation passage, report, PDF preview, email draft dialog (opened and cancelled; nothing created) |
