# Recording-derived conversations v3

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx). See [outline cache controls](../runbooks/conversation-flex-replay.md#outline-cache-controls) for the gateway wire contract and rollback.

## Deleting the final claim on a recording

The [source cleanup change](changes/2026-12-23-v3-source-erasure.md) is disabled. When enabled, a new cascade tombstone carries `v3_source_cascade`. Only removal of an actual last claim marks the recording with `v3_go_source_release`. Processing may finish later. The audio purge transaction rechecks that the source is complete, unclaimed and outside pending work, then records `v3_source_notice` and a separate `go_source_due_at` obligation. An authenticated POST to `/internal/batch/privacy/v3-source-delete` carries the owner and source ID. Only a 204 acknowledges durable SQL enqueue.

## Day pagination and reconcile reads

Both Python `FIRESTORE_READ_LEVERS` keys default to 100. Set either key to 0 to restore its previous read path. With `conversation_day_list_cursor` enabled, the day list echoes the client's `X-Omi-Day-Cursor: 1` header. Only then may the app resume with `X-Omi-Next-Cursor`. It also sends the cumulative storage offset for fallback. If the day switch is off, the route ignores cursors from this opt-in client. Home keeps its existing cursor policy.

With `conversation_reconcile_snapshot_reuse` enabled, the first live reconcile load under `lean_builder_pass` can use full pending scan snapshots for linked sources. Retries read fresh documents. Commit still validates the lease, source revisions and tombstones. [Rollout and checks](changes/2026-12-19-firestore-origin-reads.md).

## Correcting an early title from the first notes

[`CONVERSATIONS_V3_NOTES_RETITLE`](changes/2026-12-15-v3-first-notes-title.md) defaults on. First notes can correct a locked title when the overview supports the new title. Manual edits win. [Wrong-language and repeated titles, unowned junk](changes/2026-12-21-v3-unowned-junk-and-titles.md).

## Daily synthesis coverage

`CONVERSATIONS_V3_DAILY_RECALL` (default on): omitted runs of 3+ episodes, episodes of 30+ minutes and money episodes get a free highlight or an overview mention; extra threads fold into the last of ten highlights. `off` restores the old guard and cutoff. [Note](changes/2026-12-15-v3-daily-recall.md).

`CONVERSATIONS_V3_DAILY_OWNER_SHARE` (default on): an episode with recognised owner speech carries the owner's share of its words, and a share below 0.30 is attributed neutrally. `off` restores the previous prompt. [Note](changes/2026-12-21-owner-attribution-quality.md).

## Manual End and builder lock contention

The per-account `end_lock_priority` rule defaults off and applies to manual End deliveries on the `stage_queues` user lane. On its first pass, an admitted delivery that finds the builder lease held may make 8 more claim attempts at one-second intervals over an eight-second retry budget. An already-started Firestore claim can finish later. A two-second Redis marker identifies the waiting End. Before an outline model call, a background pass may yield the lease and schedule a next-minute wake. It retains previously completed outlines. The first yield opens a 60-second window per account. Up to four passes can yield in that window, and later yields do not extend it. Once capped, the next background pass ignores the marker for the rest of its run. A Redis fault leaves the ordinary builder lease authoritative. The task retry response remains the existing route contract.

## Recording-derived conversations v3

`CONVERSATIONS_V3_STAGE` defaults to `beta` (`cohort`, `beta`, `all`);
`CONVERSATIONS_V3=off` stops marking new pendant captures. Admission is per owner
and needs the 14-day `conversations_v3:client_capable:{uid}` marker, refreshed by any
channel's call to `/v1/conversations/live` (only v3-capable builds make it); beta also
needs the 14-day `episodes:client_seen:{uid}` marker, refreshed by beta calls to
episode routes and `/v1/conversations/live`.
Recording documents (`recording: true`) retain capture IDs, socket payload shape,
WAL/finalization semantics and audio custody. Their `v3_pending` obligation drives
one named task per owner-minute. Derived conversations own copied transcript
windows, stable titles and recording-file pieces. See the
[v3 runbook](../runbooks/conversations-v3.md) for query budgets, queue identity,
summary leases, counters, rollout, rollback and deletion criteria.

`CONVERSATIONS_V3_HOLDOUT` defaults to `on`; `off` skips the check and its membership read.
Owners in the `conversations-v3-holdout` rollout cohort (empty by default) keep legacy intake
for new captures at every stage: `mark_new` leaves new rows unmarked, except a v3 rotation
successor, which continues the capture in flight. Stage admission is unchanged, so Finish and
builders drain existing v3 work. A held-out owner's `/v1/conversations/live` still serves an
active v3 window and answers `v3:false` only after a complete window lookup (a capped lookup
keeps `v3:true` and records a `lookup_cap` fallback). Their Home list reads legacy mode, which
shows existing `v3_derived` cards and new legacy pieces held for notes. Unknown membership
admits and records a `feature_flags`/`v3_holdout` fallback.

Finished background with uncertain wearer recognition needs 150 words in its own card.
Set `CONVERSATIONS_V3_UNCERTAIN_BACKGROUND_MIN_WORDS=0` to disable this floor.
With `CONVERSATIONS_V3_HOME_LIST_SHORT=on`, an isolated finished short conversation keeps its title,
notes and Home listing. An automatic uncertain-background fragment below 20 of its own word units stays
hidden while the uncertain-background floor is active. A validated manual End keeps its existing visibility.
A short card beside a listed full conversation within five minutes stays hidden. If the full card arrives
later, the builder also updates eligible short cards already loaded in that pass. The full card must
be complete and have at least 150 of its own word units for that update. A short card keeps its
classification reason and owes no conversation-created delivery. Media and recognized background stay hidden.
Set `CONVERSATIONS_V3_HOME_FRAGMENT_FILTER=off` to restore the previous short-card rules on subsequent passes.
A completed titled automatic card that Home has listed for more than 24 hours stays listed when its window is
rebuilt, whatever these rules say, unless other listed cards show at least half of its words
([note](changes/2026-12-14-v3-settled-cards-stay.md); off: `CONVERSATIONS_V3_KEEP_SETTLED_CARDS=off`).

Late speech can join a published card under `CONVERSATIONS_V3_ABSORB_LATE_SPEECH`. Estimated times need a
shared original WAL or an explicit relative clock run, except for a corroborated safety copy wholly inside
one eligible live card. With `CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE` enabled, the builder compares receipt words
with same-device live speech in the planned window. It hides only words supported by unique, time-consistent
exact matches. Unmatched receipt words, including a single word in a live gap, remain on the transcript.

Trusted device-sync speech at least five minutes late can extend a card across a touching file edge (two
seconds). Distinct recordings may also join across a recorded pause under two minutes if both transcripts
landed at least five minutes late and their landing times are less than two minutes apart, in order.
They must share a device clock, source and lock setting. Closed batch-live captures also require the same
explicit producer origin. A manual End, another published interval or the two-hour cap bounds the extension.
A qualifying burst can finish appending speech after the card's single late notes rewrite has been used.
See the [change note](changes/2026-12-04-home-receipts-and-late-bursts.md).
With `pending_audio_card` enabled, the phone's first default Home page shows one unstored `processing`
row (`tile_state: transcribing`) for queued, untranscribed audio captured in the last 2 hours. A stretch
qualifies with at least 60 s of audio ending at least 120 s ago. Omit it if a conversation overlaps it
or an open conversation's last speech falls within 5 minutes of it.
`GET /v1/conversations/{id}` shares [4 s](changes/2026-12-17-pending-audio-detail-budget.md) across unit pages
and overlap checks. Only confirmed absence returns 404 and removes the card. Failed reads return 503 with
`Retry-After: 2`. The list keeps its 1.5 s timeout per read and still serves stored rows on failure.
The app times "Taking longer than usual" from `finished_at`, the later of the audio end and queue arrival.
A validated manual Finish shows its card on Home unless the normal delete, discard, failed-summary
or privacy filters apply.

`CONVERSATIONS_V3_BATCH_MANUAL_END` defaults to `on`. A user finish of an audio-only
v3 recording (server-batch capture, no transcript yet) stores `v3_manual_end_requested` in the
terminal transaction. Record admission promotes it to `v3_manual_end` for a single-unit
recording, or when the fast first transcript covers the whole recording. Set it to `off` on
`backend` and `backend-integration` to restore the silence and lock timers for later finishes.

`CONVERSATIONS_V3_CAPTURE_CONTINUITY` defaults to `on`. When two recordings prove a reconnect (same
capture origin `external_data.recording_origin_id`, a new `recording_session_id`, same device when both
name one), the stream gap between them, up to 10 minutes, is missing audio, not silence, for v3 grouping.
A manual-end cut waits, at most 5 minutes after the cut, while its own recording or a preceding batch
recording sealed by the Finish that joins the finished speech has no transcript yet. A held cut stays a
boundary: its window stays open and unlocked, and later speech waits. A recording whose server seal
(`record_sealed_at`, else `home_transcription_pending_at`) came within 90 s of its last line cut live speech,
such as a reconnect; a quiet seal comes at least 120 s after the last speech. The last stretch holding such a
recording stays open while the next batch recording from the same `client_device_id`, opened within 90 s of
that line, is still capturing (at most 15 minutes after it opened) or closed inside that window and not yet
fully transcribed (at most 15 minutes after its first close, 5 after the Finish request `v3_finish_requested.at`).
Fully transcribed means proven silent, or `record_units_landed_seal_at` equal to the latest `record_sealed_at`: batch
projection writes that seal with the sibling completion, once every unit landed. A seal completed before that proof
existed can still show its ledger `transcribed` transition. A Finish on that recording fences later captures off,
even once it is discarded. A rotation seal (`v3_rotation_cap_seconds`) is never such a cut: rotation keeps its own
wait under either setting, and a processing successor holds until 15 minutes after `finished_at`.
Set it to `off` on the v3 builder
to restore the previous cut and silence rules; rows already written keep their boundaries.

Server-only reliability flag `manual_end_landing_wake` defaults off. An admitted owner's earliest
held cut can get one immediate wake when its last awaited batch transcript projects. The
authenticated reconcile task carries optional `finish_landed_at` (UTC timestamp of the triggering
speech commit); it uses `conversations-v3-user` (falling back to `conversations-v3` on enqueue failure).
Timed wakes and the sweep still cover missing signals. Deactivate the flag to stop new landing-wake dispatches. See [the change note](./changes/2026-11-30-v3-manual-end-landing-wake.md).

`CONVERSATIONS_V3_FINISH_NO_POINTER` defaults to `on`. When the existing in-progress
recording lookup misses, an authenticated v3 owner's Finish can acknowledge the
live derived window in the existing processing response. An optional
`live_conversation_id` selects an owner-visible live window when eligible. A
transaction rechecks its live state and persists the cut or deferred batch
request on its recording. A multi-unit batch request can cut only after the full
native binding has projected. Set the switch to `off` on the API service to restore the lookup-miss 404.

`CONVERSATIONS_V3_FINISH_NEWER_CAPTURE` defaults to `on`. When that Finish resolves to a live
window, the same transaction reads at most `RECENT_FINISH_LIMIT` (8) recent sources. The newest sealed
Listen capture that ended after the window's `finished_at`, is not one of its sources, carries
`has_content`, is unclaimed and passes the recording-Finish checks is the newer capture. If its speech
has landed, it takes the recording-scoped cut instead of the window tail and the response names it. If
it is a server-batch capture whose speech has not landed (it may hold only silence), the transaction
stores the window-tail cut and the capture's recording-scoped request together (two writes, both ledger
reads first) and the response names the window. An exact tie, a capture already known empty, or one the
cut declines keeps the window-tail cut. A retry never cuts the tail twice; a finished capture that can
no longer answer leaves the tail cut rather than a 404. These outcomes count as `newer_*` (and
`newer_dual_*`) in `omi_conversations_v3_finish_no_pointer_total`. A newer capture that was selected but
declined the cut counts in `omi_conversations_v3_finish_newer_declined_total{reason}`, and the tail cut that
answers counts as the tail's outcome. Each live-window Finish stamps its response target (the card the
answer names; only the window tail in the stored-both case), and that card's first visible manual-end
settlement observes `omi_conversations_v3_finish_to_visible_seconds{path=tail|newer|newer_dual}` once;
a stamp older than 2 hours is dropped. Set it to `off` on the API service to restore the window-tail cut
and skip the read.

`omi_conversations_v3_end_to_summary_seconds{end=manual|auto}` observes every conversation's first stored
summary once, measured from the conversation's end: the End a person pressed (`manual`), otherwise its last
speech (`auto`, so the silence that closed it is included). Rewrites and backfilled rows are not observed.
It leaves backend-sync with the other builder metrics; `finish_to_visible` above covers only a Finish that
named a live window, this one covers every way a conversation ends.

`omi_conversations_v3_end_request_to_summary_seconds` and `omi_conversations_v3_end_request_to_title_seconds`
measure a user-ended conversation from the arrival of its End request at the server, by one rule for every
account whatever its experiments: `POST /v1/conversations` and a client's finalize by id store the arrival as
one small document in `users/{uid}/conversation_v3_end_requests` (`at`, `tapped_at` when a tap was accepted,
`expires_at` seven days later; `utils/conversations/v3/end_requests.py`,
`database/conversations_v3_end_requests.py`), one write with a 1 s deadline and no retry before the rest of the
End, and the summary pass that stores the first summary takes, in one one-row range read on `at` with the same
bound, the earliest request no earlier than 60 s before the last speech, no earlier than the first speech and no
later than 10 min after the last speech. A failed write or read leaves that conversation unmeasured and changes
nothing else. `deploy/conversations-v3-end-requests-retention.json` declares the TTL on `expires_at`; an operator
applies it with `scripts/batch_pipeline_ttl.py --policy`, and until then the documents stay.
`omi_conversations_v3_end_request_matches_total{result=matched|missing}` is the coverage of the two series.
The `_by_arm` twins carry an experiment arm as a label only. The row keeps both instants
(`v3_end_requested_at`, `v3_first_title_at`); each is written once, in a write that happens anyway, and is read
by nothing but measurement.

The app sends the instant the person asked for the End with every `POST /v1/conversations`, whatever its
experiments, as `X-Omi-End-Tapped-At` (seconds since the epoch on the phone's clock; hidden from the schema,
measurement only, and not the End time of `X-Omi-Ended-At`). The route reads it for every account and stores it
in the request's document when it is no more than 5 s after the arrival and no more than 10 min before it;
`omi_conversations_v3_end_request_taps_total{result=accepted|absent|malformed|ahead|stale}` counts every End
request. `omi_conversations_v3_end_tap_to_request_seconds` is the wait from an accepted tap to the arrival;
`omi_conversations_v3_end_tap_to_summary_seconds` and `omi_conversations_v3_end_tap_to_title_seconds` are
observed where the End request series are, only when the matched request carried a tap, and the same settle
write stamps the tap (`v3_end_tapped_at`). An app build from before the header sends none: its requests are
`absent` and only the End request series cover it.

`omi_batch_pipeline_capture_to_text_seconds{rollout=all|some|none}` observes each batch unit part whose
transcript was just committed into a conversation, measured from the end of its captured audio, so it spans
the phone's upload, admission, transcription and the write. Silence, replays, holds and quarantines are not
observed. `rollout` is how many of the recording-reliability rollouts
(`config/reliability_experiments.py`) the owner is admitted to; the flag store buckets each rule separately,
so a partial percentage reads mostly `some`, and an allow-list stage or a full rollout reads `all` against `none`.

`omi_batch_pipeline_admitted_to_text_seconds{arrival=on_time|late|backlog, rollout, served}` is the server's share of
that wait for the same units: admission of the upload (`enqueued_at` on the job row) to the commit. `arrival` is
the age of the audio at admission: `on_time` within the 10-minute fresh bar, `late` up to 6 hours, `backlog`
older. Read `late` and `backlog` to see how fast audio that a phone or pendant held and then sent together
becomes text; capture-to-text cannot show it, because for such audio it is almost all time on the device.
`served` is the queue class on the unit's job row when its transcript is written (`fresh`, `recent`, `deep`), or
`promoted` for a unit put in the fresh ring while admitted as recent, including one whose promotion ended at a
retry (see [Fresh class for new audio](batch-pipeline.md#fresh-class-for-new-audio)). It does not say who transcribed the unit: a
unit on the vendor route, or one the vendor overflow pump moved out of the GPU queue, keeps the class of its row,
so a promoted unit that a vendor transcribed still reads `promoted`.

`CONVERSATIONS_V3_FAST_FINISH` defaults to `cohort` (the `v3-fast-finish` rollout cohort, empty
until a member is added). For a member, or for every v3 owner with `on`, a manually
finished v3 recording of up to 20 minutes is transcribed once through the prerecorded provider
when record admission stages its sealed audio, and written as a provisional transcript that the
batch record projection later replaces. `CONVERSATIONS_V3_FAST_FINISH_CHUNKED` (default `on`, an
ops kill switch) splits every unit into chunks of at most five minutes, sends them concurrently inside
a 45 s end-to-end deadline and stitches them in order, for recordings of up to 36 chunks (about 2 h
58 min). Recordings over 20 minutes take that path only for `CONVERSATIONS_V3_FAST_FINISH_LONG_PERCENT`
(default 25) of owners and up to `CONVERSATIONS_V3_FAST_FINISH_LONG_DAILY_SECONDS` (default 7200) of
their audio per UTC day across the fleet; each chunk retry reserves its own seconds before it sends and
is skipped (`retry_cap`) when they do not fit. `off` restores one serial request per unit and the 20-minute bound.
`CONVERSATIONS_V3_FAST_FINISH_SONIOX_PERCENT` (default 0, production 100 on `backend-integration`) sends
those chunks to the Soniox file API first, which answers in about half the time; after a pass's first
Soniox failure the rest of that pass uses the default provider.

For a native explicit Finish (`v3_native_manual_stop`), the provisional writer is deliberately skipped:
notes require the canonical whole-record ledger proof. For `config.server_batch.UNSUPPORTED` languages only
(Parakeet and auto languages keep the GPU lane unless `BATCH_NATIVE_FINISH_PARAKEET_FIRST_ENABLED=false`), the
same mode and Soniox owner bucket select canonical Soniox jobs, split into five-minute units at admission.
The ordinary provider-STT outbox, consent/funding checks, privacy fences, ordered merge and all-sibling
completion still own the transcript and readiness proof. This replaces GPU transcription rather than
paying for a duplicate provisional pass. Automatic and partial captures keep their existing route.
The long-owner canary and three-hour ceiling apply; canonical paid attempts use provider funding and
vendor caps rather than the provisional duplicate-audio daily budget. Failures follow the canonical
provider attempt ledger and configured vendor failover/held redrive, never the provisional pass retry.
The provisional CHUNKED switch does not affect this canonical native route.
Setting the Soniox percent to zero restores GPU routing for new unsupported-language native admissions; admitted jobs keep
their immutable provider route. The provider-stt queue is served by backend-integration, so its image
must contain this change. Measure End to the persisted notes, not the outline's one-line preview.

`CONVERSATIONS_V3_MAX_WINDOW_SECONDS` defaults to 10800. A transcript line
starting at or after that elapsed time starts a separate v3 stretch. Set the
value to `0` or `off` to disable the cap. See the
[v3 runbook](../runbooks/conversations-v3.md) for bounds and rollout readback.

`CONVERSATIONS_V3_LIVE_TITLE=on` is the default for v3 builder runtimes.
Set it to `off` to stop new automatic title previews. An open, untitled derived
row becomes eligible after 180 seconds of transcribed speech, with overlapping
segments counted once. Its durable claim limits it to one title-only provider
attempt. The builder publishes the preview through `structured.title` while the
row is live. User titles and the final outline take precedence.

`CONVERSATIONS_V3_BATCH_COMMIT_READS=on` is the default. The projection commit uses
transactional BatchGet chunks for input revisions, tombstones, and new-target existence
checks. Set it to `off` to restore serial point reads.

`CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES` defaults to on. The builder compares its final
payloads against existing transaction snapshots before writing. Set it to `off` to
restore unconditional projection and pending writes. `omi_conversations_v3_projection_rows`
measures skipped and written rows by caller. `omi_conversations_v3_reconcile_billed_writes`
measures confirmed builder writes, including leases and Home feed writes. Downstream notes
processing has separate write attribution.

`CONVERSATIONS_V3_WAKE_COALESCE` unset/off restores every wake. Both `passes` and `on` enable C2/C3.
`CONVERSATIONS_V3_WAKE_COALESCE_ON_PERCENT` selects C1 when SHA-256(UTF-8 conversation ID) modulo 100
is below the integer percent (unset, invalid or outside 0–100 means zero). C1 names speech, batch-commit
and sync-assignment wakes pending at least 90 s `-owed-<epoch>-<300 s slot>` instead of by minute.
Refused writes keep the independent `instant_live_text` slot wake even if a task is due but busy (#29397).
Ends, native ready, held Finish landings and keyed wakes keep their names. C2 keeps the earliest ordinary
wake per committed pass and every settlement deadline. An earlier settlement replaces the ordinary wake.
C3 names continuations `-<minute>-unvisited` or `-backoff-<expiry second>`.
Write wakes and slot follow-ups carry optional `c1_cohort` (`on` or `passes`) and `c1_wake_ms` (Unix ms at enqueue)
for [C1 telemetry](changes/2026-12-20-c1-guard-inputs.md). Retries keep both. Budget continuations keep only the cohort.

At first lock, device-sync commits check source speech timestamps and content revisions against transaction reads.
Changed sources stay pending for retry. `CONVERSATIONS_V3_SETTLE_ON_LANDING=off` disables this check.

`CONVERSATIONS_V3_SETTLE_ON_LANDING` defaults to on. Live stretch cohesion at the default
timing settles from the later of recorded speech end and `v3_speech_landed_at`, so a late
batch of short topics joins its sit-down instead of locking on arrival. For owners listed in
`CONVERSATIONS_V3_SETTLE_OLDER_OWNERS` (default empty: off), an older stretch
of device-sync recordings from one device, followed by newer speech from that same device,
whose speech is older than the lock delay and whose wait after its latest landing has not
passed, with no transcribed audio covering the silence gap after it, and that no conversation
has placed yet, is left out of live passes and its recordings stay pending until that wait has
passed. The wait is 10 minutes (`policy.SETTLE_OLDER_SYNC_WINDOW`, never less than the lock
delay) after the latest valid landing of its own recordings when that landing came at least the
lock delay after its speech ended (a synced backlog), so the next file of an offline-synced
talk joins it even when its batch transcription takes minutes. A stretch that landed while its
speech was fresher than that, or that has no readable landing stamp, waits the lock delay as
before (`outline.settle_older_due`, the one rule the plan and the loader share; a stored stamp
that is no instant is counted as a `record_fallback` and logged `event=v3_settle_older
outcome=landing_unreadable`). The window slides and has no cap: every file landing inside the
wait restarts it, and a held stretch with a pending same-device sibling off the loaded pending
page waits for it up to `policy.TRANSCRIPT_WAIT` (15 minutes) past its deadline, so a stretch
can stay pending more than 20 minutes after its first landing. The decision reads one clock the
pass takes before it reads its recordings, so a file landing while the pass runs is not
released on the deadline it just moved. On a full pending page the loader's off-page sibling
query (16 documents a query) is issued for a late-landed file through that same wait, so it can
run in more passes than under the lock delay. The lookups for stored waits and fresh landings
keep the pass's 32 documents, 10 seconds and failure flag to themselves, through every bounded
load attempt and a batch-cap retry. The lookup for a file only the window still holds runs after
the page's closure checks, in a scope of its own (`SiblingReads.widened`: 16 documents and 3
seconds a pass, never more documents than the 32 have left); when it fails or runs out the file
is planned as before, logged `event=v3_settle_siblings outcome=window_unread` and counted as a
`record_fallback`.
The combined sibling lookup budget of a pass is therefore: main's lookups keep 32 documents and
10 seconds for every owner; a pass for an allowlisted owner reads at most 32 documents through an
ordinary load ladder (32, 8, 1 rows), at most 48 when it re-enters after a commit-time batch cap,
and spends at most 13 seconds on lookups in all. An owner off the allowlist issues no widened
lookup, so the 32-document and 10-second ceiling is unchanged for them.
The loader judges each file by its own capture end and the plan judges the whole stretch, so a
sibling found only through that wider wait (no stored deadline, past the lock delay after the
file's landing) defers a stretch only when the whole stretch waits the window; a stretch too
fresh for it is planned as before.
Only when the held
stretch is planned moves, never its boundaries. Every other capture keeps its schedule. The deadline is stored on each recording as `v3_settle_until` (cleared
once the stretch is planned), and the builder is woken at it by a Cloud Task with payload
`trigger: "settlement_deadline"`, which answers 503 while the builder lease is busy so the
queue retries it; for an owner off the allowlist that payload is refused with the same 422 main
gives an unknown trigger. Set it to `off` to
restore the recorded clock at the default timing; custom timing always uses landing. `off` also
turns the older-stretch settlement off at any timing, custom timing included. See the
[short-topic sit-down change note](./changes/2026-11-25-v3-short-topic-sitdown.md)
and the [older-stretch note](./changes/2026-11-30-v3-older-stretch-settles-on-landing.md)
and the [sync window note](./changes/2026-12-01-v3-older-sync-window-ten-minutes.md).

`CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS` defaults to empty (off). It lists owner tags
(`sha256(uid)[:12]`, the `owner=` tag of the blocked log) or `*`. This repository is public, so the list
never goes in Git: every loader binds it from the Secret Manager secret of the same name, pinned to one
version (version 1 `none` admits nobody; later versions list the admitted tags). It is read by every runtime
that runs builder passes (`store.load()`): the on-open builder on `backend` and `backend-integration`, and
builder tasks on `backend-sync` and `backend-sync-backfill`. `pusher` and `backend-listen` only mark
pending and enqueue. The sizes, cap and daily budget below must have one value on all four loaders
(`deploy/activation/conversations-v3.yaml`, `v3-locked-closure-*`). Only builder passes get the
allowance; derive and re-derive keep their bounds.

For a listed owner, the live closure's locked claimants (rows `preserve_finished_windows` keeps fixed)
may go past the origin bound:
- past `CONVERSATIONS_V3_DERIVED_LIMIT` (1024) by `CONVERSATIONS_V3_LOCKED_DERIVED_ALLOWANCE` rows
  (default 2048);
- past `CONVERSATIONS_V3_DERIVED_BYTES` (16 MiB) by `CONVERSATIONS_V3_LOCKED_DERIVED_BYTES` (default 8 MiB).

The row room never exceeds what the batch cap can commit: at most `LOCKED_MAX_BATCHES` x (449 - loaded
sources) rows in all, so 2,694 at the defaults, and fewer as sources load. At production's 16 batches the allowance
is the bound: 3,072 rows. This is an upper bound from sources and the lease only: removals, absorption redirects (up to 16 writes),
retire, retired and settle writes, and the byte and pointer splits on prepared rows are not known at load
time. A closure that needs more batches for those reasons still parks at the commit's batch cap
(`LockedBatchCap`, before any transaction), which stays the backstop. The load
also reads at most twice its row bound of derived documents, plus the one sentinel document that detects an
overflow, counting a row each time a claim read or an interval query returns it. The attempt is charged to the
pass's own builder lease token; a stale pass charges nothing and gets the origin bound.

Rewritable rows keep the original bound. Such a closure may commit in at most
`CONVERSATIONS_V3_LOCKED_MAX_BATCHES` (default 6; production sets 16) projection batches. Otherwise the commit raises
`LockedBatchCap` (`v3_derived_budget`) before any transaction and before anything is uploaded to the object
lake, so a capped attempt leaves no uploaded copy behind. Preparation runs once with uploads deferred: a row the
real offload test would offload carries a stand-in pointer at least as large as the real one, so the cap (and the
partition's settle refusal) is decided on the exact pointer count, and the uploads run only after it passes. The
builder then retries down the load
ladder below the seeds it read (pending + unlocked: 32 + 8, 8 + 8, 1 + 1, then one of either kind). It
re-enters at most three times and parks only at one seed.

`CONVERSATIONS_V3_LOCKED_DAILY_PASSES` (default 20) is the owner's daily budget of allowance attempts.
Every builder load of a listed owner charges one in `v3_locked_day` and `v3_locked_passes` on the builder
lease, under the held lease and before it reads, whatever the pass does next. A spent day, or a charge
that cannot be written, loads with the origin bound. Ceiling: 20 attempts x about 78k reads (a load of at most
5,389 fetched derived documents plus 400 sources and the seeds, an on-open load reading at most 400 seed ids,
each once, plus a commit whose batches each run their body at most three times: contention retries and
transcript-pointer replays alike, with each batch's pointers loaded from the lake before its transaction, for any
listed owner's commit with pointer rows, inside the origin bound too), about 1.6M Firestore reads per listed owner per day. Lake object reads are
separate: about one GET per decoded pointer row in the load (about 5.8k) plus at most 192 for the commit's preload,
so about 0.12M per owner per day, and none while rows stay inline (prod admits no lake writes today).
Those are the default's figures. At 16 batches an attempt reads at most about 166k, 3.3M per listed owner per day, or
4.1M if every stored row is new (runbook, "Production is set to 16 batches").

An empty list, or `CONVERSATIONS_V3_LOCKED_DERIVED_ALLOWANCE`, `CONVERSATIONS_V3_LOCKED_DERIVED_BYTES`,
`CONVERSATIONS_V3_LOCKED_MAX_BATCHES` or `CONVERSATIONS_V3_LOCKED_DAILY_PASSES` set to `0`, restores the origin
bound. A negative or unparseable value keeps the default.

`CONVERSATIONS_V3_COMMIT_LEASE_RENEWAL` defaults to on. A multi-batch projection commit renews the
pass's lease (`builder`, or `backfill-builder` for a derive pass) before each batch after the first.
Set it to `off` to restore the single renewal before the commit. See the
[locked-closure allowance change note](./changes/2026-11-26-v3-locked-closure-allowance.md).

`POST /v1/conversations-v3/reconcile` returns HTTP 409 with
`{"status":"retry","reason":"dependency_warming"}` for exhausted Firestore contention,
expiry, or retry deadlines. Confirmed processing fences use `persistence_fenced` in the
same response. `CONVERSATIONS_V3_RECONCILE_RETRY_RESPONSE` defaults to on. Set it to
`off` on backend-sync to restore the prior HTTP error mapping. See the
[reconcile retry change note](./changes/2026-11-25-v3-reconcile-retry-contract.md)
for retry metrics and processing settlement.

An explicit detail open that finds the builder lease busy can queue a scoped outline recovery with
`stage: outline_open` and the target conversation's `cid`. This task answers 409 `locked` while
the lease is held and rechecks the stored fallback under the lease before retrying Standard.
See the [outline recovery follow-up](./changes/2026-12-10-v3-outline-recovery-retry.md).
Its reconcile deliveries use `name_class="outline_open"` in the
[delivery counter](./changes/2026-12-11-v3-outline-recovery-delivery-attribution.md).

The `/v1/conversations-v3/reconcile`, `/v1/conversations-v3/memory` and `/v1/conversations-v3/backfill`
Cloud Tasks routes answer retryable provider faults with HTTP 409 `dependency_warming`; Cloud Tasks
uses queue backoff and ignores `Retry-After`. A typed retryable 503 from the shared
composition boundary is translated without a second metric. Owner-busy on native
manual-ready reconcile, memory (`lock`/`claim`) and backfill answers 409 `locked`; ordinary background
reconcile acknowledges `busy` with HTTP 200 while another pass owns the work. The
`CONVERSATION_PROCESSING_RETRYABLE_PROVIDER_FAILURE_ENABLED` switch defaults to on;
off restores the generic 500 provider-failure path. Synchronous mobile processing
continues to use typed 503 + `Retry-After` while the switch is on. See the
[provider retry change note](./changes/2026-11-23-v3-outline-retryable-503.md).
