# Mobile UX contract

The Flutter app's interaction rules, and the one primitive that implements each. Read this before
adding a page, a sheet, a control, a dialog, a toast, a date, a speaker name or a prompt. If the
primitive you need does not exist, extend the shared one under `lib/ui/` and update this file in
the same PR; do not draw a local variant.

Primitives live in `lib/ui/` (`omi_tokens.dart`, `components/`, `feedback/`, `format/`,
`prompts/`). This is the mobile twin of the macOS contract (`desktop/macos/.../ux-contract.md`,
INV-UI-2): same rules where the platforms agree, platform-correct where they do not.

Frame cost (UI-isolate work, rebuild cascades, blur, image decode) has its own rules and guard:
[performance.md](performance.md), `INV-PERF-1`.

Guard: `INV-UI-3` ([`product/invariants/mobile-ux-contract.md`](../../product/invariants/mobile-ux-contract.md))
runs `.github/scripts/check_mobile_ux_contract.py`, a per-file no-increase ratchet over the
hand-rolled patterns named below (rule ids in `code`). A deliberate exception ends its line with
`// omi-ux-allow: <rule> -- <reason>`. Run it on your files before you push:

```bash
python3 .github/scripts/check_mobile_ux_contract.py --report app/lib/pages/foo.dart
```

## 1. Leaving a surface

There are exactly two ways out, and they mean different things.

| The surface… | Control | Where | Primitive |
|---|---|---|---|
| **replaced** the page you were on (pushed page, detail, settings page) | back | leading edge of its app bar | `OmiBackButton()` (`OmiBackButton.circled()` when the header floats over content) |
| **floats over** the page (sheet, full-screen modal, viewer, tutorial) | close (X) | trailing edge of its header | `OmiCloseButton()`, plus swipe-down where the platform offers it |

- One glyph family: `OmiBackButton` draws the platform's back glyph (iOS chevron, Android arrow).
  Never `Icons.arrow_back*`, `FontAwesomeIcons.arrowLeft` / `chevronLeft` or a leading
  `Icons.chevron_left` (`raw-back-glyph`).
- Never an X on a pushed page, never a back chevron on something that floats.
- **System back and the iOS edge swipe always do what the on-screen control does.** A multi-step
  flow makes each step a real route (or a nested `Navigator`) so the swipe steps back one step;
  `PopScope(canPop: false)` that disables the swipe is a bug unless it guards unsaved input (§4)
  or holds a sheet nothing may dismiss: a required update or a progress sheet that cannot be
  cancelled (§2).
- Push with `routeToPage(context, page)`, or `omiPageRoute(builder)` when you need a `Route`
  (`pushReplacement`). Never `PageRouteBuilder` for a push: it has no iOS back swipe
  (`page-route-builder`).
- **Chat is one surface with one entry point and one close button** (D1, revised 2026-12-24). It
  floats as a blurred sheet when there is no room beside the page, and docks cleanly beside the
  active pane (without full-screen `BackdropFilter` blur/dim) when two panes fit. Every entry point
  (home chat bar, mic, deep link, app detail, quick action, "Ask Omi") calls
  `openChatSheet(context, ChatPage(...))` (`lib/pages/chat/chat_route.dart`). It carries an
  `OmiCloseButton`; the sheet also closes on a swipe down on its header, the docked chat on a swipe
  from its edge, and both on system back.
- **Custom non-opaque routes** (chat sheet, global search) get the iOS back gesture through
  `OmiEdgeSwipeRoute` (`lib/ui/navigation/omi_edge_swipe.dart`): a 32 pt strip on the left edge
  tracks the finger horizontally and pops on platform-style distance/velocity thresholds; it never reacts to centre or
  right-edge drags, honours `PopScope`, and does nothing on Android.
- **Conversation detail has no body-wide horizontal swipe to another conversation** (D2).
  Transcript / Summary tabs are swipeable where that does not fight a row's `Dismissible`. No
  prev/next controls replace it.
- **Android system back on a non-Home tab returns to the Home tab** before it exits the app (D6).
- Deep links and notification taps open inside the existing Home: pop to the first route, then push
  the destination (parent before child) — `HomeNavigation.openRoute(route)`
  (`lib/pages/home/home_navigation.dart`); a flow's final Done returns with
  `HomeNavigation.returnHome(context)`. Never push or `pushReplacement` a second `HomePageWrapper`.
  A missing target says so (`OmiFeedback.info`).

### Two panes

An unfolded phone (iPhone Duo, Android foldables) has room for two pages. The app keeps one
navigator and one path; a phone shows the last step of it and two panes show the last two
(`lib/ui/navigation/omi_panes.dart`).

- `OmiPaneGeometry` decides: two panes when each half is at least 340 pt wide (more at larger text)
  and the window at least 480 pt high, split at an upright fold or hinge, else in the middle. A large
  window too narrow for two centres one page in a 600 pt column. Folding and unfolding change
  rectangles only: nothing is pushed, popped or rebuilt.
- **Nothing opens on its own.** Beside Home rests Ask Omi (`ChatPage(resting: true)`), never a
  conversation, and Home hides its own Ask Omi bar while the other pane shows it.
- Pushing moves the last page to the leading side and puts the new one beside it; back reverses that.
  A page opened from the **leading** pane takes the place of the one beside it, asking first when
  that one has unsaved edits. `routeToPage`, `openChatSheet` and `showGlobalSearch` do this; a raw
  push of a `Route` uses `OmiPanes.push(context, route)`.
- **Close your own page with `omiPop(context)`**, never `Navigator.pop(context)`: that closes the
  top page, which may be the one beside yours. Replace it with `omiReplace(context, route)`. Inside a
  dialog or sheet `Navigator.pop` is still right.
- **"Can the reader see me" is `OmiPanes.isVisible(context)`**, not `ModalRoute.isCurrent`, which is
  false for the leading page.
- Calls, paywalls, checkout, device tutorials, firmware updates and viewers cover both panes: pass
  `fullWindow: true`. A `fullscreenDialog` route does already.
- Pages that share state (two conversations, two chats) name the same `OmiPanePage.paneGroup` and
  never stand side by side; the later one covers both panes.
- A page sizes itself from `MediaQuery.sizeOf`, which is its pane, never from `View.of`.
- iPhone Duo keeps its island, clock and Control Center in a column down one side, reported as a side
  safe area. The panes take side safe areas out of every page and sheet and run the background under
  them, so a page never pads for `MediaQuery.padding.left` or `right`: both are 0. A pane counts only
  its width beside the column towards the 340 pt. `ios/Runner/OmiFlutterViewController.m` makes sure
  the safe area covers the column. Open every page through `omiPageRoute`; a bare route runs under it.
- The space beside a page is `OmiColors.surface0`. A page over the whole window on anything else (a
  paywall's paper, artwork) puts that in `OmiEdgeToEdge(background:, child:)`, so it reaches the edge.

### Side rail

The rest of that column, below the system's items, holds a page's own controls: `OmiSideRail`
(`lib/ui/navigation/omi_side_rail.dart`; David, 2026-12-27). It is nearest the thumb of the hand
holding a closed Duo.

- One order on every page: leave (Back or Close) at the top, the page's actions below it, and Ask Omi
  at the foot, in the same place everywhere. In chat the foot is the mic. Home and Tasks stand as
  symbols above Ask Omi, also on pushed pages (David, 2026-12-28), where a tap closes every page down
  to Home, asking first about unsaved edits. They are gone while Home is in sight in the other pane.
- **A pushed page's bar is `OmiPageBar`, never a plain `AppBar`** (`plain-app-bar` in the ratchet). It
  is that `AppBar` on an ordinary phone and fills the rail beside the column: `leading` and actions
  that are symbols go there, the title and actions with words stay. Wrap a symbol that is not an
  `OmiIconButton` in `OmiSymbol`, and one that belongs beside its title in `OmiStaysInPage`.
- One step of a flow (a setup, a form, leaving Omi) passes `isStep: true`: Back and the page's own actions, without Home, Tasks and Ask Omi.
- Symbols only. A control that needs its word stays in the page: a recording's Finish, so reaching for
  Ask Omi never ends a recording.
- A page with no such bar (Home, a conversation, chat, recording, search) opts in with
  `OmiPanePage.sideRail` and puts an `OmiSideRail` around everything it builds, loading and empty states too; its content is no longer inset for it. Where
  `OmiSideRail.shownIn(context)` is true it leaves those controls out of its header and footer.
- A sheet has no rail, so beside the column Settings opens as a page.
- Only the page beside the column has a rail. There is none on an ordinary phone, on a Duo held
  upright and unfolded, on Android, or with the panes' kill switch on; the page then draws its usual
  bars. It stays on the hardware's side in right-to-left languages.
- `OmiFlutterViewController.m` reports where the system's items end (iOS 27.1 SDK and later), since a
  Live Activity makes the island taller. Built with an older SDK, the rail starts at measured places.
- A sheet stays in the pane it was opened from, and is at most 600 pt wide over a single pane. That
  comes with `showOmiSheet`, `showOmiSurfaceSheet` and `showOmiEditSheet`; do not size one by hand.
- A page that covers the window keeps its text and buttons in `OmiReadableWidth`, inside the
  background, not around it. `OmiButton(expand: true)` already stops at 440 pt.
- The `mobile-adaptive-panes-disabled` kill switch returns every phone to one pane.

## 2. Sheets

- Every bottom sheet is `showOmiSheet(...)`, or `OmiSheetScaffold` around content that is already a
  widget. It owns the top radius (`OmiRadius.xl`), the 36×4 drag handle, the optional title row
  with a trailing `OmiCloseButton`, safe-area and keyboard insets, and `isScrollControlled`. Never
  a raw `showModalBottomSheet` (`raw-bottom-sheet`) and never a hand-drawn handle.
- A sheet nothing may dismiss (a required update) passes `isDismissible: false, enableDrag: false`
  and blocks back with `PopScope`, and has no handle that promises a swipe: `showOmiSheet` drops it
  itself; `showOmiSurfaceSheet` takes `showDragHandle: false`.
- A sheet that edits something is `showOmiEditSheet(...)` / `OmiEditSheet(isDirty:, ...)`, with
  explicit Save and Cancel. It owns the swipe-down itself, because the framework's sheet drag pops
  without consulting `PopScope`. Swipe-down, tap-outside, the close X and system back on a **dirty**
  sheet ask first (`confirmDiscardChanges`): `showOmiConfirm(title: l10n.discardChangesTitle, message:
  l10n.discardChangesMessage, confirmLabel: l10n.discard, cancelLabel: l10n.keepEditing,
  destructive: true)`. A clean sheet just closes.
- A progress sheet that cannot be cancelled blocks back with `PopScope` and pops with its **own**
  context, never the page's.
- **Every editor guards unsaved input, not only sheets.** An inline editor (a summary or title
  being edited in place) and a full-page form (create or edit an app, a profile page with Save)
  ask the same `confirmDiscardChanges` question on back, the iOS edge swipe and system back while
  dirty. A full page wraps its body in `OmiUnsavedChangesGuard(isDirty:, child:)`
  (`lib/ui/components/omi_edit_sheet.dart`). A clean editor just closes.

## 3. Controls

| Need | Use | Not |
|---|---|---|
| Text action | `OmiButton` — `.primary` (white fill and black label in dark mode; inverse in light mode), `.secondary`, `.destructive`, `.tertiary`; size regular (48) or compact (36 visual, 44 target); `isLoading`; `maxLines: null` on every variant lets a long label wrap at large text instead of cutting off | `ElevatedButton.styleFrom(...)` with a local colour, height or radius |
| Icon-only action | `OmiIconButton(icon, label: …)` — `label` is required and is the tooltip and the screen-reader name | a bare `GestureDetector`/`InkWell` around an `Icon`, an `IconButton` with no tooltip |
| Header circle button | `OmiIconButton` filled-circle style (`HeaderCircleButton` is an alias) | a 36 pt circle with a 36 pt target |
| On/off setting | `OmiSwitch` in an `OmiSettingsRow` | a checkbox, a purple/green/indigo switch |
| Settings list | `OmiSettingsGroup` of `OmiSettingsRow`s under an `OmiSectionHeader` | a hand-built row per page |
| A connection's state under a row title | `OmiSettingsRow(subtitle:, subtitleLeading: OmiStatusDot(color))` — `success` works, `warning` needs the person, `textTertiary` waiting; the words carry the state | a dot or coloured text on its own |
| Search | `OmiSearchField(placeholder: l10n.searchConversations)` | a styled `TextField` per page |
| Filters over a list | a row of `OmiFilterChip(label:, selected:, onSelected:, count:)` — one selected, accent-filled; 44 pt target; an icon-only "+" chip is `icon:` with an empty `label` and a `semanticsLabel` | a local chip with its own colours per page |
| A choice among people or answers (tag a speaker, a likely-speaker Yes / Not) | `OmiFilterChip` as above, with an optional leading `icon:` ("+ Add Person") | a Material `ChoiceChip` on a grey slab that reads as disabled |
| A removable **date** filter | `OmiDateFilterChip(start:, end:, onClear:)` — calendar glyph, localized date or `start – end`, ×; remove semantics `removeFilter` + the date | a raw `InputChip`, a filter with no way off |
| A level (how sure Omi is, how close a voice is) | `OmiLevelMeter(level: 0–3, semanticsLabel:)` — three neutral steps; a newly filled step animates in (`OmiMotion.standard`) | a percentage, a coloured or traffic-light bar |
| Loading indicator | `OmiSpinner` (small / regular / large) | `CircularProgressIndicator(` with a local colour and stroke (`raw-spinner`) |
| Something happening live (Omi listening, work running quietly) | `OmiLiveDot(live:)` — a small dot in the accent (`OmiColors.live`, never red or green) that pulses while live and holds still otherwise (reduced motion: still); `OmiActivityRing(active:, child:)` — a thin spinning ring around a glyph, no text, hidden when idle, and never around the pendant or another device's image | a local `AnimationController` pulse per page, a "Syncing…" label in a header |
| Words that name work still running ("Writing summary…", "Generating title…") | `OmiLightSweepText` — a neutral band of light over the words, still under Reduce Motion; `OmiLoop` drives a breathing placeholder | a coloured or gradient "AI" glow, a local `AnimationController` per page |
| A summary being written, on any path | `SummaryEditorialProgress` (`lib/pages/conversation_detail/widgets/summary_editorial_progress.dart`) — the streamed text, or `.stages` when the server answers all at once. "Safe to leave" only where the server writes it regardless | a second spinner or skeleton for the same wait |
| A paired device's link state (Home header pill, phone mic sheet) | `DeviceGlyph(image:, size:, away:)` (`lib/pages/home/widgets/device_glyph.dart`) — the product image itself: full colour while connected, greyed and faded while away. Header pill labels are one line (`maxLines: 1`, `softWrap: false`) | a ring, a red slash or a badge on the device image (David, 2026-12-05) |
| Locked card preview | `OmiLockedPreview(child:, label:, onPressed:)` — clips a child-only blur and a translucent surface beneath an `OmiButton.tertiary`; excludes the obscured content from touch and semantics | a dark strip with readable content overlapping its upgrade label |

- Every tappable control is at least **44×44 pt** (48 dp on Android is fine), including the label
  next to a checkbox (`OmiCheckboxRow`).
- A compact pill action uses `OmiButton(size: OmiButtonSize.compact, pill: true)` with `OmiRadius.pillAll`.
- A button label is a verb in Title Case ("Save", "Delete Task", "Try Again"). A button that is
  busy keeps its size and shows a spinner in place of or beside its label.
- A disabled control looks disabled. A Send that cannot send is not white.
- Cloud audio has one account-owned save across Settings and People. Voice setup and voice-blocker
  buttons show the shared save as busy and cannot start another consent dialog or write until it
  settles. A failed save leaves the confirmed state unchanged and the buttons available for retry.
- The accent is neutral: white in dark mode, black in light mode (INV-UI-1, no purple). Colour is for state (danger, success), not
  decoration.

## 4. Destructive actions

One policy, and never neither:

| The delete… | Pattern |
|---|---|
| can be deferred and restored — a **memory**, a **task**, a goal | delete at once, `OmiFeedback.undo(...)` for 5 s; **no** confirmation dialog |
| is a **conversation** | confirm (`showOmiConfirmWithOptOut`, or `showOmiConfirmMenu(offerOptOut: true)` from a swiped row's delete button; "Don't ask again" allowed) **and** always an Undo toast backed by the provider's pending-delete window, which is at least `OmiFeedbackTiming.undo` (D5) |
| cannot be undone — a local recording file, forget/unpair device, clear chat, sign out, account deletion, bulk delete | `showOmiConfirm(..., destructive: true)` every time; **never** "Don't ask again" |

- The confirm button is a verb naming the action — "Delete", "Forget Device", "Clear Chat",
  "Sign Out" — never "OK", "Confirm" or "Yes". The message names the consequence.
- `destructive: true` makes the button red (Material) or `isDestructiveAction` (iOS), and makes
  Cancel the default choice.
- An undo toast has no close button. Nothing in it means "destroy this sooner"; a replaced or
  swiped-away undo commits.
- "Don't ask again" only where an Undo backs the action.
- A bulk delete (several conversations) confirms every time and, when the provider can defer it,
  also offers Undo.
- A row's long-press opens `showOmiRowMenu(context, title:, actions: [OmiMenuAction(...)])` — the
  same menu shape on conversations, memories and tasks (Open first, Delete last and destructive);
  multi-select is a "Select" entry in that menu, not the long-press itself.
- Swipe-to-delete follows the same table: the confirm shows for things that cannot be undone;
  restorable things dismiss and show Undo. A swipe means the same thing on every row of a list. A
  conversation row swipes open to a round delete button and asks with `showOmiConfirmMenu` from that
  button; a long swipe asks straight away.

## 5. Dialogs

`lib/ui/feedback/omi_dialogs.dart` is the only dialog system (`raw-dialog` counts
`AlertDialog(` / `CupertinoAlertDialog(`):

| Need | Call |
|---|---|
| a question with two answers | `await showOmiConfirm(context, title:, message:, confirmLabel:, destructive:)` → `bool` |
| the same with "Don't ask again" (only when Undo backs it, §4) | `await showOmiConfirmWithOptOut(...)` → `OmiConfirmResult(confirmed, dontAskAgain)` |
| a destructive confirm from the button that asked (a row's delete button) | `await showOmiConfirmMenu(context, anchor:, title:, message:, confirmLabel:, offerOptOut:)` → `OmiConfirmResult` |
| information with one button | `await showOmiAlert(context, title:, message:, okLabel:)` |
| a widget for `showDialog(builder:)` | `OmiAlertDialog(title:, message:, content:, actions: [OmiDialogAction(...)])` |
| a dialog that holds a control ("Don't ask again") | `OmiDialogCard(title:, message:, content:, actions:)` |

- Adaptive: `CupertinoAlertDialog` with `CupertinoDialogAction`s on iOS, `AlertDialog` elsewhere.
  Cancel is always present (localized) and always closes. Titles are Title Case questions
  ("Delete Conversation?").
- A dialog with a control is `OmiDialogCard` on every platform (`showOmiConfirmWithOptOut` uses it):
  the system alert is a fixed 270 pt and has no room for one. Its width follows the screen (32 pt
  side margins, at most 400 pt) and its text is centred like the system alerts. Its buttons are
  plain text in a hairline-split bar, destructive in red, the default bold, and they stack when a
  label does not fit.
- Legacy entry points (`ConfirmationDialog`, `OmiConfirmDialog`, `AppDialog`) are thin
  adapters over the same widget; they accept `destructive`. New code calls the functions above.

## 6. Feedback (toasts)

`OmiFeedback` (`lib/ui/feedback/omi_feedback.dart`) is the only toast (`raw-snackbar` counts
`SnackBar(`). One at a time; a new one replaces the current.

| Kind | Call | Stays | For |
|---|---|---|---|
| confirm | `OmiFeedback.confirm(context, msg)` | 1.5 s | the reader just did it ("Saved", "Copied") |
| info | `OmiFeedback.info(context, msg)` | 4 s | something the reader did not directly cause |
| error | `OmiFeedback.error(context, msg, actionLabel: l10n.tryAgain, onAction:)` | 8 s, with close | a failure; offer Try Again when retrying can help |
| undo | `final undone = await OmiFeedback.undo(context, msg, onUndo:, icon:)` | 5 s, no close | deferred deletes (§4) and other deferred commits (a voice-card answer, with its own `icon`); commit when it resolves `false` |
| progress | `OmiFeedback.progress(context, msg)` | until replaced (≤ 1 min) | ongoing work, replaced by its result |
| offer | `final taken = await OmiFeedback.offer(context, msg, actionLabel:, onAction:, icon:)` | 6 s, no close | an unrequested offer worth one tap now (a new app version, §14); repeats only on its owner's schedule (§14 for updates) |

- Neutral surface with a small coloured status icon; never a red or green slab (white on red fails
  contrast). Floating, above the root screen's bottom controls (Home's chat bar, the sign-in buttons;
  `OmiFeedback.claimBottomClearance`). A pushed page with a pinned bottom action (conversation
  detail's Ask Omi bar) wraps its body in `OmiFeedbackClearance(bottom:)` so toasts float above it.
- Code without a `BuildContext` uses `AppSnackbar` (same toasts on the global navigator).
- An informational toast has no "OK" action.

## 7. Copying

`await OmiClipboard.copy(context, text, what: l10n.transcript)` (`raw-clipboard` counts
`Clipboard.setData(`). Empty text is not copied and nothing is shown. It confirms with "Copied" /
"Transcript copied" — except on Android 13+, where the system chip already confirms. A copy made by
something else (a selection toolbar) calls `OmiClipboard.confirmCopied(context)`.

## 8. Dates, times, durations

`OmiDateFormat.of(context)` (locale and the device's 24-hour setting) and `OmiDuration`. Never a
pattern string: `DateFormat('h:mm a')`, `dateTimeFormat('MMM d', …)` (`date-pattern`) force English
order and a 12-hour clock on everyone.

| Style | en_US example | Use |
|---|---|---|
| `time` | 10:43 AM (10:43 on a 24-hour clock or locale) | a row inside a day group |
| `dayHeader` | Today · Yesterday · Wed, Sep 23 · Wed, Sep 23, 2025 | group headers (today gets a header too) |
| `date` | Sep 23, 2026 | a date standing alone |
| `dateTime` | Sep 23, 2026 10:43 AM | an absolute moment (details, exports) |
| `timestamp` | 10:43 AM · Yesterday at 10:43 AM · Sep 21 10:43 AM | a moment in a feed or chat |
| `timeRange` | 10:17 – 11:19 AM | a span; across days both ends carry the date |
| `dayRange` | Nov 20 · Nov 20 – Nov 22 | a span of whole days (calendar selections) |
| `monthYear` / `weekdayShort` / `narrowWeekdays` | November 2026 · Fri · S M T W T F S | calendar headings |
| `OmiDuration.offset` | 0:05 · 3:38 · 1:02:05 | a position in a recording, time remaining |
| `OmiDuration.compact` | 8s · 4m 10s · 42m · 1h 5m | a length — the list row and the detail page use the same one |
| `OmiDuration.live` | 8s · 10m 1s · 1h 5m 1s | an elapsed live length that keeps ticking every second |
| `OmiDuration.long` | 12 mins 34 secs | screen-reader labels and sentences |

A row inside a day group shows only the time. Group rows by the same date the row displays.

## 9. Speakers

`SpeakerNames.forSegments(segments, people:, l10n:)` (`lib/ui/format/speaker_names.dart`) is the
only way to name a transcript speaker — bubbles, the edit-segment and tag-speaker sheets,
participant lists, the speaker filter and every copied, shared or exported transcript
(`TranscriptSegment.segmentsAsString` uses it).

- Server-projected Review excerpts use `SpeakerNames.excerptLabel` for stored names and localized owner/unnamed labels.
- The owner is **You** in the app; exports use the owner's given name, else "You".
- A speaker assigned to a person shows the person's name (live people list first).
- Omi's own speaker is **Omi**, never "Speaker 100".
- Everyone else is **Speaker N**, N dense per conversation (1, 2, 3… in order of first
  appearance, skipping the owner and Omi). Never a raw id, never a gap. Naming a person does not
  renumber the others. `TranscriptSegment.getDisplaySpeakerId` returns the same N.
- Live capture passes `deferShortVoices: true`: unnamed voices remain plain **Speaker** until five seconds of non-overlapping placed speech. Unplaced text cannot qualify. Number at qualification time so a short earlier voice cannot renumber an established voice; owner and known-person names still use their existing authority. This display floor does not identify or merge voices.
- When the server could not resolve speakers across the conversation (`speaker_resolution.status`
  is `unavailable`), raw ids from different recordings are not comparable, so an unnamed voice is
  the plain **Speaker** (`l10n.unnamedSpeakerLabel`), never "Speaker ?" and never a number, and the
  transcript heading omits its speaker count. A saved transcript names each speaker once per turn
  (consecutive lines from the same voice), so a change of voice is still visible.
- When diarization splits into more than eight unnamed voices, group tiny-evidence voices as **Others** and omit exact counts in conversation headers and the transcript heading. `DiarizationLabel` keeps storage ids out of display text.
- Speech the batch diarizer placed with no voice (`TranscriptSegment.isUnplacedSpeech`) is the plain **Speaker**: no number, no share of **Others**, and not one more speaker in a count. Naming one such line, or marking it "Not a Person", touches that line only, and it starts its own turn beside a voice whose speaker id it shares.
- On-device overflow transcripts (`stt_provider=on_device:<engine>`) have one **unlabeled** voice: omit speaker names and the speaker count. Local engines never imply diarization or identity.
- The speaker filter is "Filter by speaker" (`l10n.filterBySpeaker`), never the loudspeaker string
  `phoneSpeaker`.

## 10. Tokens

`lib/ui/omi_tokens.dart` has light and dark palettes; System follows OS brightness. Where you touch code, replace literals with tokens
(`color-literal`, `font-size-literal`, `radius-literal`); new code has none.

- **Colour** `OmiColors`: `surface0` (black in dark mode, grouped #F2F2F7 in light mode), `surface1/2/3` (card / elevated / pressed),
  `border`, `textPrimary` / `textSecondary` / `textTertiary` (tertiary no darker than ~#8E8E93, ≥ 4.5:1
  on surface1), `accent` (white in dark mode, black in light mode — INV-UI-1) / `onAccent`, `success`, `warning`, `danger`,
  `dangerSurface`. `AppStyles` and `ResponsiveHelper` palettes are legacy.
- **Type** `OmiType`: an iOS-like ramp (11 / 13 / 15 / 17 / 20 / 24 / 28 / 34) as `TextStyle`s.
- **Radius** `OmiRadius`: sm 8 · md 12 · lg 16 · xl 24 · pill. **Spacing** `OmiSpacing`: 4 · 8 · 12 · 16 · 20 · 24 · 32.
- **Motion** `OmiMotion`: quick 150 ms (a control answering a press), standard 250 ms (content
  changing in place), emphasized 400 ms (a surface arriving or leaving). Read durations through
  `OmiMotion.of(context)`, which is zero under Reduce Motion.
  Motion rules (David, 2026-11-19). New and changed motion follows them; existing motion moves to
  them as its code is touched:
  - *Direction is meaning.* A deeper page slides in from the side, something over the page rises
    from below, and content changing in the same place cross-fades. There are no other route
    transitions.
  - *Nothing teleports.* A thing that changes state changes in place; a thing that moves is seen
    moving.
  - *The control answers first.* Press feedback lands within `OmiMotion.quick`, before any network.
  - *Loading keeps the shape.* Placeholders match the final layout. A full-page spinner is for first
    launch only.
  - *Leaving is faster than arriving.* An exit runs at about two thirds of its entrance.
  - *One thing moves at a time.* Reduce Motion turns every movement into a fade.
- **Haptics** `OmiHaptics`: `selection()` for tabs, segments and navigation, `light()` for
  toggles, `medium()` for record start/stop and completions, `success()` / `error()` for outcomes.
- The theme (`buildOmiTheme()`) sets the app bar (black, centred title, white icons), the spinner,
  snackbar, dialog and switch colours, so an unstyled widget already looks right.

## 11. Words

All user-facing text is `context.l10n.<key>`, added with `scripts/l10n.py` with real translations
for every locale (`hardcoded-text` counts `Text('…')` with letters in it).

| Say | Not |
|---|---|
| **Omi** | omi, OMI |
| **Tasks** (D3) | Action Item(s), To-Do(s), except the meeting-note section of extracted items is **Action items** |
| **Memories** | Facts |
| **Try Again** | Retry, Try again |
| **Not Now** (postpone) | Later, Maybe Later, No |
| **Sign Out**, **Forget Device**, **Clear Chat**, **Delete** (the verb for the action) | OK, Confirm, Yes |

- **Title Case** for buttons, menu items, tabs, navigation titles, dialog titles ("Delete Task?",
  "Copy Transcript"). **Sentence case** for descriptions, messages, placeholders, tooltips and
  toasts ("Task deleted").
- "…" (one character) for ongoing states ("Saving…") and an action that asks for more input; never
  "..." (`three-dot-ellipsis`).
- A search placeholder says what it searches, without an ellipsis: "Search conversations".
- A count says what it counts ("5 conversations · 3 tasks") or has a semantic label; never a bare
  number next to an icon.
- Emoji are not punctuation in titles or buttons.

## 12. Settings

- At text scales of 1.6 and above, `OmiSettingsRow` wraps the value below the title and any subtitle.
  The chevron stays at the trailing edge.

- Everyday settings live in top-level Settings (D4): data & privacy, export/import, transcription,
  conversation display and timeout, payment methods, phone calls. Developer Settings keeps only
  developer tools (webhooks, MCP, API keys, firmware channels, experiments).
- A setting applies when it changes. A page with a Save button is an editor (§2): it guards unsaved
  edits. Developer webhook saves acknowledge only the values submitted; newer edits made during
  the request remain unsaved and retain the Save/discard guard.
- Saving an unrelated webhook leaves the cached audio URL and interval unchanged. The default
  audio interval is applied only when the audio webhook itself is being saved.
- Developer webhook loads, toggles and saves belong to the login session that opened the editor.
  Account changes (including signing back into the same account) or page disposal stop new sends
  and 401 replays; late responses cannot update cached fields, saved baselines or show a toast.
  Verify this boundary with `test/providers/developer_mode_webhook_session_test.dart`.
- Language is chosen in one place.

## 13. Page states

| State | Primitive | Carries |
|---|---|---|
| first load | `OmiLoadingState` (or a skeleton that previews the layout, with a timeout) | one `OmiSpinner` |
| load failed | `OmiErrorState(message:, onRetry:)` | the cause in words and **Try Again** |
| partially loaded / truncated | `OmiPartialNotice(onRetry:)` | a quiet notice above the kept rows and **Try Again** to reload |
| nothing here / nothing matches | `OmiEmptyState(icon:, title:, message:, action:)` (`glyph: FaIcon(…)` instead of `icon:` where the screen's glyphs are FontAwesome) | Title Case title, one action when it is how the page gets its first row |

- Pull-to-refresh refreshes what the page shows. A failed load always offers Try Again.
- Home and Tasks use `OmiEmptyState(titleLayoutReference:, messageLayoutReference:)` to reserve enough room for either tab’s title and guidance, keeping their empty-state icons and titles aligned when the text wraps differently. The reference is measured at the available width and text scale; only the current title and message are displayed or announced. Empty Home displays only its icon and title; its reserved guidance space is not displayed or announced. Empty Tasks points to conversation capture and has no creation button.

## 14. Prompts

`PromptQueue.instance.enqueue(id, PromptPriority.x, show: (context) => …)`
(`lib/ui/prompts/prompt_queue.dart`) presents every startup and background prompt: upgrade alert,
announcements, changelog, device tutorial, firmware notice, plan sheet, review request, Bluetooth
guidance.

- One modal prompt at a time, by priority (critical › high › normal › low), deduplicated by id.
- **Never while recording, on a call or during a firmware update.** The home shell sets
  `PromptQueue.instance.blocked` and calls `pump()` when that changes.
- A prompt is marked seen only on an explicit answer (a button or the close X), never on a stray
  barrier tap. Postpone is **Not Now**, and it postpones; it does not silence forever.
- **App updates are quiet first.** A newer store version puts a dot on Home's Settings gear and an
  **Update Omi** row at the top of Settings. After two days behind (or two versions), one `offer`
  toast with Update, at most every three days. Only a required update gets a modal sheet. TestFlight
  builds get none of this except a required update (`lib/widgets/upgrade_alert.dart`).

## 15. Permissions

- Ask with a pre-prompt that says why — `OmiPermissionRow` (`lib/ui/components/omi_permission_row.dart`):
  title, one-sentence reason, and one action for its state (Allow → the system prompt; Allowed;
  Open Settings) — then the system prompt. The first-run step asks for notifications and
  while-in-use location when askable, then shows any permissions still off.
- Permanently denied → the row says so and offers **Open Settings** (`l10n.openSettings`).
- Ask when a feature needs the permission ("Always" location only when a feature requires it).

### Connect-first onboarding

`onboarding_connect_first` ([retention-tuning.md](retention-tuning.md)) puts an account in it (`DeviceGateFlow`).
Everyone else keeps the previous order.

- Order: permissions, language, Connect, the button training, the first recording, then what is not needed
  to record (name, about you, how did you find us, AI tools). Back goes one page back and never out of the
  flow; nothing after the first recording leads back into it.
- A new account goes past Connect only with an Omi, or an Apple Watch, connected. **Connect Apple Watch** is
  there only while a Watch is paired with the iPhone, which alone passes nobody: the Watch counts once the
  microphone is allowed and its sound arrives. **Don't have your Omi yet?** opens the waiting
  room (get one, or wait for the parcel), kept across launches until an Omi connects.
- **Not Now** there is only for a reader who already connected an Omi on this phone, for an account that
  already uses Omi, and for everyone once the switch is off. A server that did not answer says nothing about
  the account: the step asks again until it does.
- A held reader keeps **Help** (plan, support, sign-out, deletion): Settings is behind Home.
- A page that explains something waits for Continue ("What the light means"); only a page that watches the
  Omi goes on by itself.
- Its pages, sign-in and the data notice are drawn with `omi_fresh.dart` (`OmiFreshPage`), always light.

## 16. Accessibility

- Every icon-only control has a label (`OmiIconButton` requires one); decorative icons are excluded
  from semantics.
- Targets ≥ 44 pt (§3).
- Text scales: containers of text use **min-height**, not fixed height; test at 200 %.
- Contrast: body text ≥ 4.5:1 on its surface; no grey darker than `textTertiary` for text.
- Motion honours Reduce Motion (`OmiMotion.of`); live status changes (toasts, recording state) are
  announced (`OmiFeedback` marks its text as a live region).

## 17. Outcomes

Every tap ends in something the reader can see. §1–§16 cover what a control looks like; these
rules cover what happens after it is tapped. Guards: `silent-catch`, `generic-error`,
`material-page-route` and `pop-before-await` in the ratchet, and the outcome tests beside each
primary action (Finish: `test/widgets/finish_outcome_test.dart`).

1. **A finishing action lands on its result.** Finish, Save, Submit and Import open the thing they
   made, in a processing state until it is ready. On Home, the Finishing up… row under Today
   (after the live row) is the visible result of a manual finish until the conversation's own row
   takes its place; tapping it opens that conversation once it exists. For
   other finishing actions, opening Home is the reader's choice. Finish from the live page,
   Home's Wrap Up or the record button returns one typed `FinishOutcome` (`lib/services/capture/finish_outcome.dart`)
   and is presented by `presentFinishOutcome`, so no caller can receive a bare null.
2. **A failure is never a value.** A request that failed is not "empty", "up to date", "Free plan"
   or "no change". A function a page calls separates *nothing there* from *could not find out*,
   and the page shows `OmiErrorState` or `OmiPartialNotice` for the second.
3. **Nothing is cleared before the request that could fail.** The transcript, form, selection or
   sheet stays until the server has answered. On failure the reader is still looking at what they
   made, with Try Again. Close a sheet after its request succeeds, not before (`pop-before-await`).
4. **A write that fails says so where the reader is looking.** An optimistic change that rolls
   back shows `OmiFeedback.error(…, actionLabel: l10n.tryAgain, onAction:)`. A rollback with no
   message is a bug, and so is a `catch` that only logs (`silent-catch`).
5. **A guard that refuses says why.** If an action cannot run now, the control is disabled with a
   stated reason, or the tap answers with `OmiFeedback.info`. A bare `return` after the reader
   chose is a bug.
6. **Quiet unless they must act, never silent.** Work the app retries on its own shows a small
   persistent status where the thing lives (the row, the header) and no toast. The app interrupts
   only when the reader has to do something or data is at risk.
7. **One job, one path.** Two controls that do the same thing call the same function and give the
   same feedback (Finish and Wrap Up; Share and the visibility menu). The phone mic has one Start
   (Record with Phone Mic in the sheet behind a disconnected or unpaired device pill, offered while
   the capture layer says it may start; while it records the pill reads Phone and its running length)
   and no Stop of its own: Finish on its Listening page, or End on its conversation, is one Finish request that
   stops the phone, seals its audio and processes it, sent even when nothing was heard
   (`finishLiveCapture`, `finishPhoneCapture`). A failed Finish reports failed; it never offers to
   record again. A denied microphone says `micBlockedCannotRecord` with Open Settings.
8. **The message names the cause.** `somethingWentWrong` is the last resort for a cause the app
   does not know, and then it carries Try Again (`generic-error`). A known cause has its own
   sentence and its own next step: offline, mic blocked (Open Settings), locked, timed out, and a
   target that no longer exists (`OmiMissingTarget.message`, `lib/ui/feedback/omi_missing_target.dart`).
9. **A busy control shows it on itself**, stays the same size, and ignores a second tap. A wait
   with no end has a timeout that leads to an error state.

Push a page with `routeToPage` / `omiPageRoute`, never `MaterialPageRoute(` (`material-page-route`):
the shared route keeps the platform transition and back swipe in one place.

## Adding to this contract

Changing a rule here is a product decision: update the primitive, migrate its callers in the same PR,
and add or tighten a rule in `check_mobile_ux_contract.py` (with a failing case in
`test_check_mobile_ux_contract.py`) so the old pattern cannot come back.

Closed episode headers use `OmiDateFormat.weekdayDate` with `timeRange` and `OmiDuration.compact`.

Home's rows follow [home.md](home.md): one model (`buildHome`), one row shape (`HomeRowShell`), one swipe-delete.


### Import cancellation

Import history lets a pending/processing import be cancelled. The action is disabled while its
request is pending. An accepted cancellation with `cancellation_pending=true` displays Cancelling
until the owning worker acknowledges its final counters. Poll every three seconds, at most twenty
settlement reads per visit; then retain Cancelling and the last known counts with an explicit Refresh
control. A failed refresh never replaces history with an empty list. Once acknowledged, display
Cancelled and stop polling. Old receipts without the additive field retain their legacy behavior.
A stale read cannot restore Processing. If cancel fails, refresh to distinguish a worker that already
finished; on an unsuccessful refresh or still-active job, retain the row and offer Try Again. Count
badges wrap below the status so cancellation and refresh remain visible on narrow screens.
