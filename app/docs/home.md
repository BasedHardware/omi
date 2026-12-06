# Home

Home is v3 only (David, 2026-11-27; SCA-5226). What it shows is a pure function,
`buildHome` in `lib/pages/conversations/home/home_model.dart`, of plain inputs: the
server's conversation list, the conversation in progress, the capture and call state,
recordings saved on this phone, held audio and pending deletes. The page turns each
`HomeRow` into exactly one widget, so the list of row kinds below is the whole of Home.

## Rows

| Row | Widget | Shown when |
| --- | --- | --- |
| Live | `HomeLiveRowView` | Anything is capturing. At most one, first in Today. The server's conversation in progress is drawn as its own `ConversationListItem` (live tile, "Listening" until titled, its length, no snippet); a call, Transcribe Later or a capture the server has not named yet get their own row. |
| Finishing up… | `HomeFinishingRowView` | After End, until the server's row for it is on Home (listed, or in the processing rows the list has not caught up with) or the finish settles. Follows the live row. Shows only the length and claims no step: the server's row, once there, says its own step in its place. Tapping says it opens when ready. |
| Conversation | `ConversationListItem` | A listed conversation that is done, transcribing or writing. |
| Saved recording | `RecordingListItem` | A recording from this phone while it is being sent or the server is processing it. |
| Locked | `HomeLockedRowView` | A day's conversations and held audio over the plan's limit, as one row with their count and Unlock. |

Today holds at most one prompt after Live or Finishing and before saved conversations: payment, then firmware, then voice profile,
then the device guide, new-owner reminder, free minutes running out, then Review (`HomePromptSlot`). When none of those applies,
the slot can show Connect an Agent (`HomeAgentCard`), followed by "No recordings in 5 days" (`QuietPayerRow`) if the agent card is hidden.
A visible prompt can open Today when there are no recordings today. An empty slot leaves no heading.

The voice and device guide use the same dismissible setup row. Answering or closing voice setup frees the row for “How to Use Your Omi” when a supported pendant is connected. The guide appears during the first 72 hours of a confirmed trial, at most once per day, or once after more than 30 days away. Opening or closing it retires that reminder on this phone.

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
offer waits for a later session, except the offer at the cap. A checkout opened from it that the
reader leaves, or that fails, closes the plans sheet back to Home
(`PaywallCheckout.singleOfferSources`). At the limit the locked row and the cap offer take over.

## Rules

- Days are newest first; rows within a day are newest first by start time.
- A row whose step is still running says that step ("Transcribing…", "Writing summary…",
  "Uploaded") however long it takes, and never shows a warning (David, 2026-12-02): a slow step
  gives the reader nothing to do, and a rewrite that starts when late audio lands is not late.
  The same rows on the day, episode and tasks lists follow this rule too. Server work has no
  client timeout; a step that fails leaves Home for Activity.
- Home holds what is capturing, in progress, done or locked. Anything that needs the reader
  is in Activity instead (`ActivityPage`):
  - **Needs attention** lists a failed conversation with Try Again (`NeedsAttentionSection`).
  - **On this phone** lists recordings kept only on this phone, waiting to be transcribed or
    that could not be sent, in the same rows Home uses, with Transcribe all
    (`OnThisPhoneSection`).
- The Activity row in Settings → Notifications & Display shows a warning dot until Activity has shown a failed
  conversation. The dot also stays lit while a recording exists only on this phone (it may be the only copy).
- A row that fails while Home is on screen leaves with one toast, "Couldn't finish …", whose
  View opens Activity.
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
on Activity (`ActivityPage`). `HomeDailyRecaps` stays only because Activity and the frozen
visual-audit compat suites import it.

Coverage: `test/unit/home_model_test.dart` (the model), `test/pages/conversations/home_v3_test.dart`
(the page, including the `Home rows render` evidence group, written when
`HOME_ROWS_RENDER_OUTPUT` names a directory).
