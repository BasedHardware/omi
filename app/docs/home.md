# Home

Home is v3 only (David, 2026-11-27; SCA-5226). What it shows is a pure function,
`buildHome` in `lib/pages/conversations/home/home_model.dart`, of plain inputs: the
server's conversation list, the conversation in progress, the capture and call state,
recordings saved on this phone, held audio and pending deletes. The page turns each
`HomeRow` into exactly one widget, so the list of row kinds below is the whole of Home.

## Rows

| Row | Widget | Shown when |
| --- | --- | --- |
| Live | `HomeLiveRowView` | A connected Omi waiting for audio verification says “Checking recording…” without a live mark. At most one row, first in Today. The server's conversation in progress is drawn as its own `ConversationListItem` (live tile, "Listening" until titled, elapsed window time and latest transcript line); a call, Transcribe Later or a capture the server has not named yet get their own row. |
| Finishing up… | `HomeFinishingRowView` | After End, until the server's row for it is on Home (listed, or in the processing rows the list has not caught up with) or the finish settles. Follows the live row. Shows only the length and claims no step: the server's row, once there, says its own step in its place. Tapping says it opens when ready. |
| Conversation | `ConversationListItem` | A listed conversation that is done, transcribing or writing. |
| Saved recording | `RecordingListItem` | A recording from this phone while it is being sent or the server is processing it. |
| Locked | `HomeLockedRowView` | A day's conversations and held audio over the plan's limit, as one row with their count and Unlock. |

One prompt sits above the list at most: payment, then recordings at risk on this phone, then voice profile,
then free minutes running out, then Review (`HomePromptSlot`). When none of those applies,
the slot may hold the quiet-payer row ("No recordings in 5 days", `QuietPayerRow`), which
decides for itself. While `mobile-home-quiet-owner-row-v2` is on, the same row also shows to every other
owner in the same situation ([closed test](../../product/experiments/home-quiet-owner-row.md)).

The free-minutes row (`FreeMinutesRow`, "150 of 300 free minutes used") shows to a free Omi
owner at 50% and again at 70% of the month's cloud minutes. It is a plain row on the page, not a
card. The server decides who sees it and what it says: the subscription read carries an optional
`free_minutes_warning` object (`backend/utils/free_minutes_warning.py`), and the row shows only
from that object after a successful read. No object, an older server or a failed read: no row.

- The server sends it only to a free owner with no billing relationship of any kind (no Stripe
  customer, no Google Play purchase bound, granted, on hold or pending), no payment issue and
  nothing held, on a plan allowance with minutes left.
- `used_seconds` and `limit_seconds` are the seconds live and batch admission count. When the
  response's own allowance says something else (the funded legacy speech figure), nothing is sent.
- `period_end` is the usage month of that same usage read (the start of the next UTC month) and
  `as_of` is the server's clock at the read. The row shows `period_end` as a local day and times
  its end from the read (`period_end - as_of`), not from the phone's date. When it passes, the row
  leaves and one read follows; a failed read shows nothing.
- The phone adds only what the server cannot know: Google Play telling this phone the trial is
  used, recordings waiting in the cloud (`cloud_held_audio`), and Omi ownership: an Omi among the
  wearables saved on this phone, whichever is selected, or a conversation an Omi captured.

Upgrade opens the native plans sheet directly, never an experiment's paywall page, because the
sheet has a code entry right above its paid button ("Have a code?" with no card where the server
offers it, the promo code field otherwise). Upgrade or the X puts that step away for the
month, stored on this phone by account and usage month. Writes run one at a time per account and
each stores the newest answer, so a slow or failed write never lowers a stored step. It never
shows within `PaywallPacing.window` of a paywall, leaves when one appears, and waits while the
automatic Home trial offer is pending. A surface that decides to open a paywall holds the screen
until that paywall appears (`PaywallPacing.present`), so the row and an automatic offer
(`ValueMomentPaywall`) never open in the same moment. Once the row has been seen, an automatic
offer waits for a later session, except the offer at the cap. A Pro moment follows the reader's own
tap: it waits for a later session once this row, or the new-owner row or its sheet, was put away
without buying (`PaywallPacing.markOfferDeclined`). A checkout opened from it that the
reader leaves, or that fails, closes the plans sheet back to Home
(`PaywallCheckout.singleOfferSources`). At the limit the locked row and the cap offer take over.

## Rules

- Days are newest first; rows within a day are newest first by start time.
- A row whose step is still running says that step ("Transcribing…", "Writing summary…",
  "Uploaded") however long it takes, and never shows a warning (David, 2026-12-02): a slow step
  gives the reader nothing to do, and a rewrite that starts when late audio lands is not late.
  The same rows on the day, episode and tasks lists follow this rule too. Server work has no
  client timeout; a step that fails leaves Home for the Activity log.
- Home holds what is capturing, in progress, done or locked. Home has no bell (David,
  2026-12-05). The history lives in Settings › Activity log (`ActivityLogPage`): **Changes Omi
  made** (Dream's passes, batched, with Review and Undo) and a quiet **Processing history**
  (failed conversations with Try Again, capture problems, recordings kept only on this phone
  with Transcribe all, older processing). A failed conversation is also listed, with Try Again,
  on its Day page.
- A conversation whose summary failed stays on Home as a plain row (time and length, no red
  "Summary failed", no Retry; David, 2026-12-06). Its Try Again is in the Activity log's
  Processing history and on its Day page, both labelled "Summary failed".
- Home's gear carries one dot (`SettingsAttentionBuilder`, David, 2026-12-06). It is orange when
  something in Settings needs the reader: a failed conversation or summary the Activity log has not
  shown yet, or recordings kept only on this phone. The Activity log row in Settings carries the
  same orange dot. It is the accent colour for news: an app update (the Update Omi row) or a
  firmware update for the paired device (the firmware row, first in Settings; firmware is no longer
  a Home prompt). Audio waiting on the server never lights it.
- Recordings kept only on this phone are normal and stay off Home, except for one row in the
  prompt slot (`PhoneOnlyAlertCard`, a `HomeRowShell` with a chevron) when waiting has become a
  problem: a send failed and trying again can help, the oldest recording that can still be sent
  is 45 to 59 days old, or storage paused recording. Never while one is sending or processing or
  on-device transcription works through them. A failed send and paused recording are problems:
  no swipe, no ×, the row stays until fixed. Old audio alone swipes away; that, or Remind Me in 3
  Days in its sheet, hides it for 3 days unless a new trigger appears, and never past the day
  before the oldest recording's 60-day limit. Recordings 60 days old or older never show on Home
  and never count in the row; its sheet and the Activity log list them as "Too old to
  transcribe" with Save and Delete (no Transcribe or Try Again). Save shares WAV files through the
  system share sheet (one per recording, or Save All in one sheet) and never changes custody. Save All
  also saves the phone's `owner_unknown` files (REQ-004) and files no recording lists that are too old
  for recovery, never another account's, after one confirm
  when some can't be matched to the signed-in account. Activity's On this phone offers Download all
  when nothing there can be sent, including when the only available audio has no proven owner.
  Nothing is deleted on its own. Recordings made before 2026-10-22 (the WAL custody migration
  turned that backlog into held recordings; `phoneOnlyAgingBacklogCutoff`) never bring back the
  old-audio row or count in it; they are listed and failed-send and storage rows apply as usual.
- The calendar opens Your days (`YourDaysPage`): Week day cards and a Month heat map whose day or
  range opens recaps, chat scoped to those dates (a run of days opens with "Summarize this week" or
  "Summarize these days" typed), or Home filtered to them. A finished day's count comes from its
  recap; conversations are listed only for today and recap-less days, one bounded call per day
  (`YourDaysSource`). The last answer (recap previews and counts, never transcripts) is kept per
  account on the phone and drawn at once while it refreshes. Swipe or the arrows change the week
  or month; a page that fits only pulls down to refresh.
- A row that fails while Home is on screen leaves with one toast, "Couldn't finish …", whose
  View opens the Activity log.
- Live, Finishing up…, saved recordings and locked rows show only in Home's own view: no
  search, filter or selection. Showing short or discarded conversations widens the list;
  it is not a filter.
- Every row has one geometry: one card, one 36 pt tile, title, one subtitle line in one
  style, and an optional trailing action (`HomeRowAction`). Most rows are a `HomeRowShell`;
  conversation rows (`ConversationListItem`) draw the same geometry themselves. No row
  carries a chevron. Exceptions that add height: a conversation adds
  a line for a search or discarded snippet, an on-device provenance chip, a deferred marker
  or a pending-transcription note.
- Every row deletes with one swipe (`HomeSwipeDelete`): a conversation confirms and offers
  Undo; a recording on this phone confirms and cannot be undone, and cannot be swiped while
  the server is working on it.
- The page shell does not rebuild for a list update: a `Selector2` over an identity snapshot
  rebuilds the list below it (`test/perf/home_after_detail_perf_test.dart`).

## Not on Home any more

The compact card feed (`/v1/home/feed`), the episode projection and the legacy list
fallback are gone from the client; it no longer reads the feed endpoint. Background-recap
hiding and the offline-sync "adding from your Omi" label only ran with episodes on, and
v3 suppresses episodes, so neither had run since v3 reached every account.

The opt-in Daily Recaps row on Home and its Developer Settings toggle are gone; recaps are
reached from Your days and their notifications.

Coverage: `test/unit/home_model_test.dart` (the model), `test/pages/conversations/home_v3_test.dart`
(the page, including the `Home rows render` evidence group, written when
`HOME_ROWS_RENDER_OUTPUT` names a directory).
