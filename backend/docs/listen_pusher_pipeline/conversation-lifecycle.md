# Conversation lifecycle

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

## Empty recording retention log

After the empty conversation transaction commits, photo cleanup still runs.
The [retention log](changes/2026-12-18-record-read-cost.md) reports
`retained_raw_objects=unmeasured` without listing object versions.
`RECORD_READ_CUT_ENABLED=off` restores the exact diagnostic count.
Neither mode deletes audio.


## Conversation ownership after End

For accounts with `end_open_conversation`, a locked conversation carries its owner's End instant.
Its stored transcript and recording claims retain priority. It can also take unclaimed speech from
up to one silence gap before its start, bounded by the previous End and the end of an earlier
conversation. Its reach stops at its End or the start of a later row that begins at or after
its last stored line, whichever comes first. If historical End records overlap, the earliest
eligible End owns unclaimed speech. Equal Ends use conversation start and then ID as tie-breaks.
Before creating a conversation from live words, the builder checks nearby derived conversations,
any existing owner of the exact End (including a deleted owner), the target ID and its tombstone.
An incomplete ownership read defers creation.

A newly created live-word record keeps the last live-word time and up to 600 expected speech
timestamps, without word text. Its final summary becomes due once the stored transcript reaches
the last live word and covers all expected timestamps within the two-second recogniser tolerance.
Silence between expected words needs no transcript. The builder clears those timestamps and
the completion marker together, so replaying a chunk cannot schedule another final summary.

## End checkpoint

An opted-in Finish sends the same UUIDv4 on the audio lane and in the HTTP End headers.
The ordered live frame flushes the current provider utterance and waits for the transcript
write before returning `end_checkpoint_ack`. The next audio frame opens the successor
recording. HTTP waits up to five seconds for live audio or thirty seconds for a sealed
batch. Lane `pending` proceeds without waiting when the app has no receipt to expect. That lane and
a missing receipt both leave `end_tail_pending` on the recording.
A request with no checkpoint or lane `none` takes the existing Finish path. Set
`END_CHECKPOINT_ENABLED=false` to disable checkpoint handling.
See the [wire contract](changes/2026-11-30-end-checkpoint.md).

## Summary vectors during durable finalization

The finalizer writes summary vectors only after successful lifecycle persistence
and a winning fanout claim, after smart-merge donor handling. It indexes every
structured, non-discarded, non-deleted conversation it processes, including
already-completed replays and rows whose intelligence bundle is suppressed.
A separate first-open processing path no longer defers this write; indexing
runs in the normal conversation processing pass and does not mutate processing
receipts.
A persistence loss or losing fanout claim emits no vector or other canonical
side effect. Completed fanout replays do not repeat the write.

## Duplicate captures across devices

Dream's verified `merge_conversations` cleanup is separate from ingest merging.
It requires completed, uncurated captures with overlapping time and matching
speech. The journal atomically adds `dream_duplicate_of` to the redundant row;
current/default visibility hides that row without changing lifecycle status,
moving segments, or deleting either recording's audio. Review preserves the two
labels and surrounding speech. Exact row and account-generation fences protect
Undo/Redo, which removes/restores the link. A later user edit conflicts. Existing
capture ownership, finalization, relevance discard and compliance remain with
their current writers.

An Omi device paired to the phone app and the macOS app in the same room open
two independent `/v4/listen` streams, and each stream owns its own
conversation — cross-source sockets never share one, because the two captures
can legitimately hold different audio (a pendant in the room plus a headphone
meeting on the laptop, #5388). Multi-device recording therefore stays fully
enabled on every client; nothing is toggled off.

The durable `finalize_persisted_conversation` service attaches an advisory link
once completion is persisted and the fanout claim is owned (including completed
replays). Sync/REST callers use the same helper after successful completion
persistence in `process_conversation`. `duplicate_capture.link_duplicate_captures` reads completed conversations
for the same user through the existing `(status, finished_at)` query/index. Different,
known sources qualify, and so does the same source when both captures share one
non-empty `client_device_id` (one physical device cannot record two different
conversations at once). An unknown device, or the same source on two devices, stays
separate. Neither side may be discarded, and both windows must be positive. Overlap must be strictly greater than 60 seconds and greater than 0.5 of
the shorter window. Override with `CROSS_DEVICE_DEDUP_MIN_OVERLAP_SECONDS` and
`CROSS_DEVICE_DEDUP_MIN_OVERLAP_RATIO` (finite, nonnegative; ratio at most 1).
These wall windows compare simultaneous capture, not user-visible content duration.

The longer capture is primary, with lexicographic document ID breaking duration
ties. Either finalization order can link the shorter capture, even when it finished
first. Same-source pairs do not receive this cross-device pointer; they are grouped
only when the shared-speech confirmation below passes. A transaction rereads both documents and fences deletion, discard, status,
source, or window changes before updating only the secondary's `external_data`:

- `duplicate_capture_of`: the existing primary-conversation pointer.
- `cross_device_duplicate`: `primary_conversation_id`, `method=wall_clock_overlap`,
  `overlap_seconds`, and `overlap_ratio` (relative to the shorter window).

Existing external metadata is preserved. A preexisting duplicate pointer is left
alone, making retries idempotent. The primary is untouched. Unlike #13703's earlier
content-similarity policy, overlapping capture no longer triggers auto-discard or
suppresses summaries/derived effects. Overlap is a possible shared meeting; distinct
or complementary speech remains independently available. `processing_conversation_id`
is a lifecycle identity and the meeting receipt is a treatment verdict, so neither
is repurposed as a cross-capture group.

**Capture groups (one event, several surfaces).** A window match only proposes a
pair. For up to six window matches per finalization, the helper re-reads the
other capture's decrypted transcript and measures shared speech
(`utils/conversations/shared_speech.py`). Word trigrams are compared, and
containment is taken against the smaller transcript. Confirmation requires
all three of these, each overridable:

- at least 30 words on each side (`CROSS_DEVICE_GROUP_MIN_WORDS`);
- at least 15 shared trigrams (`CROSS_DEVICE_GROUP_MIN_SHARED_TRIGRAMS`);
- containment of at least 0.25 (`CROSS_DEVICE_GROUP_MIN_CONTAINMENT`).

**Complementary containment (`CAPTURE_GROUP_CONTAINMENT_MODE`, default `off`; retired 2026-11-28, was `shadow`).**
Sparse ASR substitutions and interleaved turns can break enough exact trigrams
to reject a complementary pair. The
containment detector (`utils/conversations/capture_containment.py`) covers that
complementary case: within the intersection of both wall windows it takes the
capture with fewer in-window words, aligns each of its `is_user` utterances
(8+ tokens) to a chronological bundle of one to three contiguous user segments
on the other side (both ends within 12 seconds, and each member must end no
later than the next begins), and accepts a pair only when
a bounded ordered longest-common-subsequence match covers at least 0.8 of the
utterance tokens and shares at
least two distinct adjacent bigrams. Overlapping same-track variants remain
competing candidates that can each be selected on their own; they are simply
never concatenated into one bundle. Only ordered subsequences count as
coverage — a fully reversed transcript still fails — while a partial reorder
keeps whatever ordered subsequence survives; this is not bag-of-words overlap.
The ordered LCS is optimal rather than the previous greedy difflib alignment,
so it can resolve some ambiguous token alignments more optimally; every
threshold remains shadow-mode and uncalibrated. A join additionally requires 40+ matched
words, 20+ distinct matched tokens, 3+ distinct matched utterances, 45+ seconds
of union duration of matched utterance intervals (not wall-span gaps), and
matched coverage of at least 0.8 of the smaller side — always exact matched
words divided by all in-window smaller-side words for the full population that
authorizes a join; only the shadow path extrapolates from the strided sample
described below. Every threshold is a deliberately conservative heuristic, not
calibrated on real account data. All inputs are bounded and every bound fails
closed with a specific label. The raw scan caps at 4,096 segments including
out-of-window text (`bounds_segments`); character and word totals
(524,288 / 64,000, `bounds_chars` / `bounds_words`) count only text wholly
inside the intersection, and valid out-of-window text is skipped before any
tokenization or accounting. Per-segment caps stay 2,048 characters, 128 words,
and 90 seconds (`bounds_segment_chars`, `bounds_segment_words`,
`bounds_segment_seconds`); candidate discovery fails at 16 bundles per
utterance (`bounds_candidates`). Layout violations report separately:
`layout_shape` for a malformed segment list, `layout_timing` for missing,
non-numeric or boolean times, `layout_non_finite` for NaN/inf or oversized
ints, `layout_out_of_window` for intervals wholly outside the capture window,
`layout_window_slop` beyond a ±2 s tolerance (within it, endpoints clamp to the
window), `layout_unplaced` for `audio_alignment` `unplaced` text, and
`layout_overlap_ratio` when one track's redundant overlap exceeds half its
placed duration — own-voice is one track, non-user tracks key on speaker id or
bounded spelling, and exact time+word duplicates dedup after the ratio counts
(one copy allowed, triples reject). Degenerate durations drop and count in the
clamped `dropped_segments` log field. Every in-window
string, including whitespace-only text, counts toward the character
budgets; missing or non-`is_user` attribution, malformed timing, and speech
outside the shared window are never evidence. Work per pair is additionally
bounded end to end: candidate windows are located by index lookups over the
sorted target starts rather than a full rescan, the two-shared-bigram half of
the acceptance conjunction (the pair still needs the 0.8 ordered-LCS coverage)
is evaluated before any alignment so lexically disjoint candidates never reach
the DP, and four pair-wide budgets — 4,096 bundle-check span attempts, 128
matcher calls, 16,384 summed compared tokens, and 262,144 summed LCS cells —
bound discovery and all alignments together, so even candidates that never
qualify cannot rescan the target; any projected overflow returns its specific
bound label (`bounds_bundle_checks`, `bounds_matcher_calls`, `bounds_tokens`,
`bounds_cells`) with no partial evidence. In `shadow` mode only, when the
smaller side carries more than 32 eligible utterances, the matcher inspects a
deterministic sample of at most 32 unique utterances strided evenly by
cumulative eligible word mass — quantile positions over the running word total,
including both endpoints, never a first-N prefix; repeated quantile hits on one
utterance retain their multiplicity as its coverage weight — and extrapolates
coverage as (sum of weight × per-utterance matched fraction / sum of weights) ×
(eligible/total in-window words); rejected matches contribute zero. When the
matcher inspects every eligible utterance, each weight equals the utterance's
word count and the estimator reduces to the original matched/total ratio. The
sampled coverage is a weighted heuristic estimate, not whole-transcript proof
and not a raw matched/smaller ratio. The numeric evidence keeps `smaller_words`
as the full in-window denominator while the matched fields count actual matched
words in the sampled utterances only. Modes: `off` runs nothing new, `shadow`
computes and logs the fixed content-free line
`event=capture_group_containment mode=… phase=rule would_join=… reason=… basis=… dropped_segments=…`
(labels and numbers only — never transcript, identifiers, or errors), and `on`
authorizes the same `join_capture_group` writer with the detector's numeric
evidence and the existing expected windows and transcript fingerprints — but
only on a full-population decision: `on` never samples, so the matcher sees
every eligible utterance (the unchanged pair-wide budgets can still abstain),
the `basis` log label records `full` versus `sampled`, and the join condition
requires `basis=full` so a sampled estimate can never authorize membership. The
symmetric shared-speech path, its evidence, and its events are unchanged, and a
detector fault cannot inhibit it. The mode is declared `shadow` on all six
processing hosts — Cloud Run `backend`, `backend-sync`, `backend-sync-backfill`,
`backend-integration`, and GKE `backend-listen` and `pusher`.

### Default-off deterministic shared speech

`CAPTURE_SHARED_SPEECH_MODE=off|shadow|on`, the UID allowlist and stable percentage
cohort gate a bounded overlap-only sentence matcher at the existing duplicate
capture seam. Off preserves incumbent behavior. Shadow emits identifier-only
verdicts; on requires ordered, time-aligned shared sentences and sufficient
matched duration, including same-source duplicates. Group writes remain
metadata-only and preserve Separate exclusions and transactional fences.
The current authorized rollout deploys Cloud Run dark then shadow only; Pusher
and listen keep mode off and receive code through their regular train. No on
activation is qualified. Design, calibration, bounds and rollback details are in
[the shared speech runbook](../operational/capture-shared-speech.md).

EXP-003's Jev capture shadow concluded no-go on 2026-10-17: 3 of 14 “same” calls
were wrong (79% precision, below the preregistered 90% bar), and its re-summary
half was dropped. The log-only shadow has been removed. Its deterministic
replacement is the overlap shared-speech matcher described in the
[shared-speech runbook](../operational/capture-shared-speech.md); the experiment
record remains in `docs/experiments/EXP-003-jev-capture-shadow.md`.

In production, unrelated pairs of the same user from different surfaces
peaked at a containment of 0.13 (p99), while pairs that heard the same speech
landed between 0.2 and 0.8. Confirmed pairs join one group through
`database/capture_groups.py`, which is the only writer of:

- `capture_group`: `id`, `primary_id`, `revision`, and `members[]` (`id`,
  `source`, window, numeric evidence), identical on every member.
- `capture_group_exclusions`: the conversations a person separated this one
  from.

The group `id` is minted independently of any member, so the primary (the
longest window) can move without changing the event identity. A capture joins
an existing group through any member. Two different groups are never bridged
by one pair. The group is capped at 12 members. Every member is re-read inside
the transaction, so a discard, a deletion, a separation or a stored-window
change after the confirming read fences the join. A recorded span that moved
since discovery abstains before the join (`abstained`).

Processing writes (`upsert_conversation_with_lifecycle`,
`persist_processing_result_with_lifecycle`) strip `capture_group`, so a stale
in-memory conversation cannot clobber membership. Deleting a conversation
removes it from its group first. `POST
/v1/conversations/{id}/capture-group/separate` leaves the group stickily; a
pair dissolves when one member leaves.

Grouping is presentation metadata only. Transcripts, discard state
and membership stay per capture. Clients render one row per group from
the members they have loaded and keep every member reachable.
`omi_product_event_total{event="capture_group_joined"}` counts the outcomes:
`applied`, `none` (window match without shared speech), `abstained` (a
member's recorded span moved after discovery, so the pair is not grouped on
stale evidence) and `conflict`. A
failure records `duplicate_capture_check → separate_captures` and never blocks
finalization.

**Primary notes can include shareable meeting evidence from a confirmed shared
speech group** (owner meeting 2026-10-28). The primary is usually finalized
before its group exists, while a desktop meeting member's
`calendar_meeting_context` and approved screen frames describe the event the
rendered row must summarize. Both enrichment seams are on unless
`CAPTURE_GROUP_PRIMARY_NOTES_REFRESH_ENABLED` is set off. They fail closed for
legacy call groups and groups without shared-speech evidence. Members contribute
only while their visibility is `shared` or `public` and the row is not deleted.

- Summarization-time context resolution merges eligible members' stored meeting
  context below the conversation's own stored/direct context and above a Google
  Calendar overlap read. The merged member context is kept in the server-only
  `capture_group_member_context` field; it never overwrites the conversation's
  own `external_data.calendar_meeting_context`. Reprocessing after separation or
  exclusion recomputes the group evidence and clears that separate field when it
  no longer applies. `load_capture_group_frame_evidence` joins up to three
  desktop members' approved frames into roster names, screen moments and frame
  images. Each member must have meeting role, shareable visibility, and
  screenshot sharing enabled (including the existing enabled default for older
  rows that lack the setting); frame bytes are fetched from that member's path.
- `capture_group_notes_refresh.refresh_primary_notes` runs after the
  duplicate-capture step in the durable finalizer and after inline sync/REST
  completion. A refresh requires a new evidence fingerprint from an eligible
  desktop meeting member with calendar context or approved frames. Evidence
  fingerprints deduplicate repeated calls, and durable per-group state caps
  refresh attempts at three. The conversation's processing claim coordinates
  refresh against user reprocessing and live writers. The notes persistence
  transaction rechecks the exact current group id and revision, then commits its
  refresh receipt with the notes. A newer revision that arrives during an older
  attempt is re-queued after the old write is fenced. Derived fanout is deferred:
  the refresh does not rerun apps, rewrite task records or re-extract memories.
  A user reprocess or live writer can make the refresh skip. The entry read is
  field-projected, and the full document loads only after a candidate is found.
  Membership, transcripts, discard state and audio are untouched, and the step
  never fails finalization.

The candidate read is bounded to 100 rows ordered by finish time; dense histories
or delayed finalization may exceed it. Saturation and lookup/write/config failures
emit shared degraded fallback telemetry. Successful new links log only numeric
overlap measurements, never UID, document IDs, or transcript. There is no backfill,
no index migration, and no automatic clearing of historical discard flags or links.
UI grouping, transcript merging, multi-capture chain consolidation, and link
reconciliation after later user edits/discards remain follow-ups.


## Occasion conversations (retired)

Episodes were retired and their engine deleted (SCA-5535, 2026-11-29). `/v1/episodes*` keep their paths for released clients: list, live and by-conversation reads answer `enabled: false`, and by-id and write routes answer 404; `episode_links` still holds the Home feed's dirty receipts and control document. The occasion cohort's longer silence window and reconnect attach went with it; every session uses the normal split.

## Same-occasion folding across a silence split (smart merge)

The two-minute silence split can turn one occasion into several pendant
conversations. With `CONVERSATION_MERGE_BEFORE_PROCESSING` (default on),
`utils/conversations/merge_before_processing.py` is the shared pre-notes boundary
for persisted live (`CAPTURE_END`), sync (`SYNC_UPDATE`) and untitled self-heal
(`SERVER_RECOVERY`) rows. Budget and relevance admission run first; only a kept
raw row can become a donor, before notes/title/tasks/memories or derived effects.
The absorb transaction rechecks the live job binding, generation, lease epoch
and expiry, or the enrichment owner, as well as both content revisions. A
completed row with rich notes is never newly absorbed on this path. Explicit
client ends, user reprocessing and manual merges keep their immediate paths.
The flag is independent of the sync hold switch, registered with owner
rollout-meetings and review date 2026-11-28 in the flag budget. Setting it to
`false/0/off/no` restores the post-notes `CAPTURE_END` fanout-claimed merge path;
committed donors always resume cleanup even after either switch is disabled.
`CONVERSATION_SMART_MERGE_MODE` selects `merge` (the default when the
variable is unset or blank), `shadow` (decide and record, never merge) or `off`
(the kill switch: one env read, no I/O; an unrecognized value also means `off`);


The candidate is the newest visible conversation of the same source created
before this one, then the first row of the same device partition; a busy
immediate predecessor blocks the pair instead of being skipped. Deterministic
gates (source `omi`, recorded gap 120 s-60 min, speech gap at least 120 s, 25
words per side, no user-managed row, no wake word, no user-ended predecessor,
no custom-STT row, 3 h span, 4,000 segments, 12 fragments) run before one Jev question on the
`conversation_smart_merge` lane (3 s, one attempt). `p_same >= 0.35` merges;
any error keeps both. Every answered pair stores a server-only
`smart_merge_decision` (numbers and ids, no text) on the new conversation.
For a merge verdict, the decision is persisted before the absorb transaction
so a retry reuses the same score.

Before the absorption transaction stages survivor, donor or ancestor writes,
sync assignment and smart merge bound the fully encoded projected documents at
`CONVERSATION_ABSORPTION_BYTE_CAP` (800 KiB), including retained fields,
compression/encryption and redirect patches. Over-cap donors remain separate;
assignment rechecks every replan against excluded and already-existing anchors
so a late/retried chunk cannot replace its donor's earlier speech. When removing
a bridge strands that anchor, assignment keeps the old survivor separate and
appends or deduplicates at the existing donor. The cap limits donor absorption;
incoming speech that still fits under the append budget can remain on the
canonical. The 900 KiB sync append preflight
and size-limit backstop remain. Incoming speech that cannot fit uses the usual
new/neighbouring-row rollover without truncation. Smart-merge absorption also
uses the size-limit backstop: a rejected absorb leaves the durable donor intact
and its normal finalization continues independently, producing a separate
summary. Users can see adjacent conversations with separate summaries.
`size_cap_stop` and content-free `projected_size_bucket` tokens expose this
boundary; the sync architecture documents the size bands and counter label.

The absorb transaction also refuses either parent when
`has_transcript_corrections` is set. User and agent corrections live in an
encrypted overlay anchored to captured segments; folding their source rows would
invalidate those anchors and Undo receipts. The live-parent check runs before
planning or writing inside the transaction, including when a correction races a
previously computed merge verdict. Both captures and their original speech stay
intact. Dream's duplicate-capture correction uses a reversible hide-with-link
instead of this ingest absorb path.

One more deterministic gate never reaches Jev: a discarded capture of the same
source and `client_device_id` whose `started_at`/`finished_at` interval
intersects the open gap — survivor `finished_at` to the donor's
`max(started_at, created_at)`, so the wall-clock rescue gap is covered too —
refuses the fold with `event=smart_merge decision=skip
reason=intervening_discarded`. Endpoint touches and rows wholly outside the
gap do not block, so a tombstone ending exactly at the survivor's finish still
lets future chains merge. One verified exemption: a deleted donor tombstone
that already redirected into this survivor, carries the donor ledger entry for
it, and is listed in the survivor's own fragment ledger or `sync_merged_from`
set is a constituent of the predecessor — its absorbed content is not an
independent discarded capture, and a drifted finish on it cannot fence the
survivor off forever. Every other discarded row, deleted or not, counts. The
scan reuses the same registered preceding query (and its
`conversations_discarded_source_status_created` index) with `discarded=True`,
no page limit, and a `created_at` upper bound of `datetime.max`, so barriers
older than the predecessor page still count and a capture whose ingestion
landed after the donor's `created_at` cannot hide — the gate never assumes
`created_at` ordering matches speech times.
The absorb transaction re-runs the identical interval check on its freshly
read rows before planning or any write, so a discard committed between the
decision and the absorb still rejects with the same reason. No flags or
thresholds changed.

For a pair proven to share a client recording, the wall-clock rescue now runs
unconditionally when the legacy gate skips it. The legacy gate runs first and
keeps its exact verdict when it accepts; otherwise the rescue uses the new row's
`created_at` and newest fragment's own `finished_at`. The absorb transaction
rechecks that same legacy-first decision on fresh rows. Existing smart-merge
logs retain `gap_path=legacy|wallclock`; the shadow-only log and metric were
removed. This admits about 800 additional merges per day fleet-wide. The
`CONVERSATION_SMART_MERGE_MODE=off` kill switch still stops merging.

A merge keeps the earlier conversation's id. One transaction appends the new
transcript on the survivor's absolute timeline and turns the new row into the
sync bridge's redirect tombstone (`deleted`, `discarded`, `sync_merged_into`),
so the listen `memory_created` event for it carries `discarded=true`, detail
reads redirect to the survivor, and the survivor's deletion purges it. The new
conversation's own derived effects never run; the donor's search/vector rows
are retracted through the sync bridge seam, retained audio is copied when the
survivor keeps cloud audio, and the survivor is reprocessed once per merge
(`ProcessingTrigger.SMART_MERGE`) under a revision lease. A committed merge whose
cleanup or refresh fails fails the finalization attempt; every retry resumes the
donor, whatever the mode, before the fanout claim (which fences the discarded
donor and so closes the job), after checking its job epoch/generation/binding.
Stale or terminal jobs never resume. A failed refresh releases its unique invocation
lease; even same-job refreshes are exclusive. A processing receipt tied to both
merge and sync revisions lets a failed vector write retry without rerunning the
completed processing bundle. Deferred retraction keeps cleanup retryable. Late
repair WALs that target a donor append to its survivor (`utils/sync/assignment.py`). The absorb advances the survivor's
`sync_content_revision` to fence an older processor, and the refresh write
requires the current lease owner and revision.

`CONVERSATION_SMART_MERGE_FLATTEN_ENABLED` (unset or blank = on; only
true/on/1/yes enable it, everything else = off) lets a donor that already
absorbed sync-bridge ancestors merge: the same transaction re-points each
inherited tombstone one hop at the survivor, unions the ancestry into the
survivor's `sync_merged_from` under the twelve-fragment budget, and bumps each
re-pointed tombstone's `sync_content_revision` to fence in-flight receipts.
Any ancestor that is missing, foreign, malformed, cyclic, over budget, or
user-managed rejects the absorb with no writes; the decision-time
`sync_content_revision` snapshots fence a transcript that changed before
commit. An explicit sync target carrying `sync_merged_into` resolves in one
hop inside the assignment transaction only when the row is smart-merge
lineage (a smart-merge donor tombstone or a redirect to a smart-merge
survivor); ordinary sync tombstones keep the prior temporal fallback — a
deleted or discarded survivor supersedes, a longer chain or cycle conflicts —
so late uploads land on the survivor. Bridge cleanup and the flattened ancestors' transfer, retraction
and audio copy finish on the donor marker's persisted count even after the
flag is off. Absorbs and bounded rejection reasons count in
`omi_conversation_smart_merge_flatten_total`; the audit sibling carries the
content-free `flattened_ancestor_count` when the donor marker records one.
Apply the kill switch to the six hosts that run the finalizer or sync
assignment: Cloud Run backend, backend-sync, backend-sync-backfill,
backend-integration, and GKE backend-listen and pusher.

The same absorb transaction writes a content-free audit sibling,
`users/{uid}/smart_merge_audit/{donor_id}` (ids, decision numbers, model and
question version, ledger position; `expire_at` 60 days out with no TTL policy
active), outside every conversation cascade so the record of a merge survives
the survivor's deletion. Identifiers are bounded slash-free tokens; source, model,
question version and mode match server-known values. It costs two extra reads
(durable account-deletion marker and destructive-operation gate, only on the
absorbing path) and one extra write. Blocking/malformed authority or an invalid
projection commits the merge without the sibling. An authority RPC or audit
staging error rolls back and restarts the absorb without audit I/O; it never
continues on a transaction with a failed read. Merge policy stays unchanged.
`CONVERSATION_SMART_MERGE_AUDIT_ENABLED` (unset or blank = on; only
true/on/1/yes enable it, everything else = off) removes the extra I/O.
Apply the kill switch to GKE pusher and Cloud Run backend-sync, which host the
finalizer. Outcomes are logged as `event=smart_merge_audit outcome=...` and counted in
`omi_conversation_smart_merge_audit_total`; purged survivors are counted by age
since their last merge in `omi_conversation_smart_merge_survivor_deleted_total`.
This counts purges, including manual-merge source deletion, not user-confirmed
false merges. Account wipes/raw database deletes bypass this counter. The
`last_merged_at` stamp and deletion counter remain active when audit I/O is off.

## Conversation start location

Mobile clients may send one bounded `X-Omi-Conversation-Geolocation` header on
the authenticated WebSocket upgrade. It contains the position captured at
recording start, its capture timestamp/source, and optional accuracy. The
backend validates the coordinates and persists the snapshot on the initial
conversation document; it never logs the header. A last-known position is used
only when the client cannot obtain a fresh fix and the OS timestamp is no more
than 15 minutes old.

The same snapshot is stored with local WAL metadata and sent on a later
`/v2/sync-local-files` upload, so delayed/offline processing uses the recording's
own location instead of whichever user location happens to be newest. Existing
conversation location always wins. The 30-minute Redis user-location cache is
retained only for compatibility with older clients. Missing permission, invalid
coordinates, stale fixes, upload failure, and reverse-geocode failure all fail
open; raw valid coordinates remain usable even without an address.

## 2. Conversation Lifecycle (Silence Timeout Path)

This is the normal path when the client stays connected but stops speaking.

Desktop can persist a transcript-only conversation as `processing` with
`deferred=true` and postpone LLM enrichment until the first open. That first
open claims the row with a Firestore transaction that clears `deferred`, sets
`status=processing`, and renews `processing_admitted_at` together. The flag is
the ownership fence: concurrent opens cannot both launch enrichment. If
enrichment fails, the lifecycle service atomically publishes
`status=completed, deferred=true`; the UI stops polling, and a later open can
claim the row for one clean retry. Routers must not split either transition
into independent field writes.

Listen persists a Firestore finalization job before dispatch. Python owns
live-capture finalization. In inline mode, pusher claims the job and runs it at
process scope after opcode 104, so the listener can disconnect after handoff.
Cloud Tasks passes only the job ID and dispatch generation to backend-sync.
A gated, key-bearing listener can run the same Python claim and finalizer at
process scope using its validated BYOK keys. The Firestore job is authoritative
for each path. The listener's pending requests provide bounded legacy retries.

When the external close notice is enabled, the listener sends opcode 104 with
`finalization_route: "external"` after flushing the ordered relay tail for a
`cloud_tasks`, `queued`, `blocked_byok`, or `listen_local` route. The
record-close v2 cohort continues to use its negotiated close protocol. Python
pusher applies its usual custody flush and close bookkeeping and sends no 201
for the external notice. Inline legacy frames keep their 201 result protocol.
pushd counts external notices and handles close bookkeeping through the custody
lane once it is available. An unexpected legacy request gets a Python-compatible
`job_queued` result or `durable_job_required` when job coordinates are missing.
The Python replay and BYOK recovery paths retain ownership.

Pusher is therefore a canonical-memory mutation host, not only an audio relay.
The deployable-to-capability roster in
`backend/scripts/runtime_env_capability_contracts.py` declares every host that
can run persisted finalization. Runtime-manifest validation rejects a missing,
unknown, or disabled memory mode for those hosts, and Pusher repeats the same
static admission check at process startup before it serves traffic or starts
background work. A deploy that omits `MEMORY_ENABLED=on` is invalid even when
its image, readiness probe, and WebSocket protocol are otherwise healthy.

Before a job can become `completed`, the finalizer atomically claims a durable
fanout boundary with a persistent idempotency key. It passes that key to the
integration endpoint and records `fanout_status=completed` only after the
call returns. Lease recovery retries the same key, so a crash after an
integration call cannot silently drop fanout or create an unkeyed duplicate.

Zero-preview server-batch captures use a narrower boundary after successful
`register_recording`: one transaction completes the processing conversation
(with terminal relevance), fanout handoff and finalization job, including the
terminal projection deltas. Dispatch generation, lease epoch, job binding and
revision, capture ownership/marker and privacy are checked from transactional
reads before writes. Same-generation redelivery reuses the committed terminal
without repeating projection deltas. Quiet-check retirement, people-cache
invalidation and enabled search synchronization run after commit. This does
not change the completed-before-external-fanout ordering for normal processing.
See [the atomic completion note](changes/2026-11-05-atomic-server-batch-completion.md).

An ordinary capture end also uses this metadata handoff for a native
`batch_live_v1` recording with a full upload seal, recorded audio references
and an empty, readable live transcript. The handoff compares the Firestore
snapshot revision against the current row. It rechecks consent and registers
the batch obligation in the same transaction that closes capture. Newly arrived
text or photos send the leased job back through finalization. Home shows the
existing transcription wait until batch delivery. The batch workers still own
allowance admission, transcription and projection.

```mermaid
sequenceDiagram
    participant Client
    participant Backend as Backend
    participant Pusher
    participant OpenAI as OpenAI (LLM)
    participant Firestore

    Note over Client: Client stops sending audio<br/>(silence keepalive OK — doesn't update finished_at)

    loop conversation_lifecycle_manager (every 5s)
        Backend->>Firestore: Check finished_at on current conversation
        Note over Backend: If now() - finished_at >= conversation_timeout (120s)
    end

    Backend->>Backend: _process_conversation(conversation_id)
    alt Finalizer configured
        Backend->>Firestore: Transaction: finalization job queued + status=processing
        alt LISTEN_FINALIZATION_DISPATCH_MODE=inline
            Backend->>Pusher: Send process_conversation request + job lease (opcode 104)
        else LISTEN_FINALIZATION_DISPATCH_MODE=cloud_tasks
            Backend->>Cloud Tasks: Named task {job_id, dispatch_generation}
            Cloud Tasks->>Finalizer: OIDC-protected run handler
        end
        Backend->>Firestore: Create new stub conversation
    else Pusher not configured (HOSTED_PUSHER_API_URL unset)
        Note over Backend: Skip processing — conversation stays in_progress permanently.<br/>Pusher is required for conversation processing in production.
    end

    alt Pusher connected
        Pusher->>OpenAI: Generate title, overview, category, emoji, action_items
        OpenAI-->>Pusher: Structured data
        Pusher->>Firestore: Write structured data + set status=completed
        Pusher->>OpenAI: Extract memories
        Pusher->>Firestore: Save embedding vector
        Pusher-->>Backend: Opcode 201 (conversation processed callback)
        Backend-->>Client: {type: "memory_processing_started", recording_session_id, conversation_id, lifecycle_version, lifecycle_phase, lifecycle_sequence, memory: {...}}
        Backend-->>Client: {type: "memory_created", recording_session_id, conversation_id, lifecycle_version, lifecycle_phase, lifecycle_sequence, memory: {...}}
    else Pusher disconnected (RECONNECT_BACKOFF / DEGRADED)
        Note over Backend: Live request buffered in pending_conversation_requests;<br/>durable job remains recoverable by the reconciler
    end
```

The [short-recording floor](../short-recording-floor.md) precedes paid notes. Before discard and structured extraction, the finalizer renders a separate
segment-ID-labelled task transcript. A pure matcher marks evidence-backed
English `Hey Omi` / `Hey Omie` / `Hey Omni` forms inline, including adjacent segments within
two seconds and tokens welded to following words. The discard model still
adjudicates whether a short marked utterance is meaningful, and the structured
extractor still decides whether it is a concrete command; the marker never
creates a task by itself.

The shared prompt prefix separately reports whether the capture carries model-usable source content: transcript text beyond the compact `[<segment-id> <cluster>]` turn headers, or a nonblank described photo. `get_conversation_notes` returns an empty `Structured` without constructing the notes model when a capture is metadata- or header-only; actual screen frames under the rich-context flag still count as content on their own. The volatile task instructions travel as a user message, not system — Vertex maps system messages to `systemInstruction`, so an all-system request would reach Gemini with empty `contents`. Ordinary empty captures are rule-discarded before this point; a restored blank capture keeps `relevance_discarded=False` and falls back to the deterministic minimum title without a model call.

When and only when the matcher found a phrase, a separately framed, extended-reasoning classifier receives the full marked transcript, matched segment IDs, content-free extraction references, and speaker labels. Its validated discrete verdict and the extractor must agree before an intersecting item keeps `explicit_command`; rejection demotes the item to the confidence floor and review path.
A `task_command` verdict can promote an intersecting non-explicit extraction, but it never synthesizes a missing item or changes capture confidence. Non-intersecting ambient items are untouched.
Question verdicts are measured but deliberately produce nothing in v1 because the task extractor and capture policy have no question-routing destination. This path has no realtime wake-word state or notification surface.

After `_write_action_items` persists extracted tasks, its background
`auto_sync_action_items_batch` worker exports them to the configured default
task integration. Cloud exports are independent: each item retains one result
in input order, and a read, OAuth refresh, or export-marker failure does not
erase earlier successes or skip later items. Per-item exceptions emit bounded
degraded telemetry and a generic failure; shared configuration failures still
stop the batch and cancellation propagates. Apple Reminders retains its single
push. This is best-effort export, not a durable retry queue: the worker does not
automatically repeat an uncertain provider create after a failed marker write.

Reminder effects read the saved task lifecycle after persistence rather than
using extraction state. Cancelled, superseded, completed, deleted and undated
tasks do not arm reminders. An unavailable post-create reminder read emits
degraded telemetry and skips that reminder step without failing the committed
extraction or blocking vector/export continuation. This is not a durable
reminder retry; transport and offline-device delivery remain best effort.

Before initial task writes, automatic refreshes and desktop candidate capture,
`utils/conversations/action_item_extraction.py` rejects named owners only when
their first name differs from the account profile (NFKC/casefolded, with
possessives and punctuation stripped). User/me aliases remain admitted. Surname
differences and surname initials stay kept because STT can mangle them. Empty or
unknown ownership, including an unavailable profile name, stays compatible.
A conservative English post-filter drops clear third-person ongoing-status
sentences. Both rejection reasons increment `omi_action_item_extraction_dropped_total`
and emit bounded count logs without names or task text. The notes task-specific user
suffix receives the account profile identity. Universal ownership/status instructions
live in the notes-only mount after the shared baseline, independent of episode/title flags;
shared conversation context and baseline static/volatile prompt bytes stay unchanged.
It asks for only the owner's commitments/direct requests;
another attendee asking/emailing the owner is that attendee's task, while the owner's
agreement to deliver becomes a verb-led Send task. Observations are excluded.

Automatic `SMART_MERGE` and `SYNC_UPDATE` refreshes with prior tasks use
`utils/conversations/action_item_refresh.py`: existing documents (including Apple
links, completion, edited descriptions/dates, folders, manual assignments and
provenance) are untouched, even when extraction omits them. Exact duplicates and
conservative near-duplicates are skipped, including matches against completed or
deleted rows and earlier additions in the same refresh. Token-set Jaccard similarity
must be at least 0.8 after filler removal and a small verb synonym map; substitutions
are refused and extra content is limited to final/latest/updated/revised modifiers.
Numbers, codes, negation and directional/time qualifiers stay distinct. No model or
embedding call is added. Matching remains scoped to one conversation;
segment-anchor shadow pairs never act. Accepted rewordings become receipt aliases.
A bounded conversation receipt (`action_item_refresh`, generation + hashed keys
and task ids) retains aliases after edits and suppresses recreation after hard
deletion. Soft-deleted rows also suppress recreation. **Hard deletions and original
titles edited before the first receipt are unknowable**; a delete-time identity
tombstone would close that historical gap, but is outside this change.

Before smart-merge or sync-bridge donor cleanup, an atomic transaction transfers donor task ids
to the survivor without delivery. Exact matches are annotated with
`refresh_duplicate_of`; ordinary unedited generated duplicates are soft-hidden,
keeping the survivor ID. Completion transfers atomically to an active survivor
only when their current descriptions match exactly. Manual, edited, curated or
externally linked donor rows stay visible; timestamps or receipt aliases indicating
possible edits are protected, as are historical rows without usable timestamps.
Donor provenance and user/external fields stay on their own rows.
Pending donor delivery markers are retired atomically on transfer, so survivor refresh
cannot export or reschedule them. Donor deletion receipts transfer too. Existing
duplicate external objects are not deleted or reconciled.
Transactions read current rows before writes and retry conflicts, check the
conversation sync revision and account generation, and never fall back to replace
on error. Bounds are 200 task documents, 200 identity hashes and 400 alias slots;
overflow fails closed for that conversation: further automatic additions or donor
cleanup can remain blocked until explicitly resolved. Manual task creation and other
conversations are unaffected; rollback restores the destructive legacy behavior and
must not be treated as a lossless capacity recovery. No receipt pruning is introduced.
Pure planning and database/orchestration live in separate small modules.

New tasks persist atomically with the receipt, then receive vectors, then a durable
one-time delivery claim. Exported, completed, deleted, Apple-linked or pending
Apple tasks are not delivered. The worker rereads current rows before delivery.
Retries before a claim recover pending tasks; **a crash after a claim or ambiguous
provider failure can leave an unexported task**. This is at-most-once submission,
not provider exactly-once delivery; no new outbox sweeper is introduced. Other task
export paths and a user mutation after the final read remain outside this fence.

`ACTION_ITEM_REFRESH_PRESERVE_ENABLED` is default on (blank/unset/on/true/yes/1/enabled);
false or any unknown value restores legacy replacement and donor cleanup for future
work. It does not undo prior transfers. Declare it on backend, backend-sync,
backend-sync-backfill, backend-integration, pusher and backend-listen. The content-free
`event=action_item_identity mode=preserve` log and `omi_action_item_refresh_total`
count kept_existing, added_new, transferred_from_donor, skipped_duplicate and disabled.

Automatic export on first processing and on refresh skips conversations that ended more
than 3 days ago, judged by the conversation's own clock (`recorded_end`, else
`finished_at`, else `started_at`), never processing time. Tasks stay in Omi; manual
creation and manual export are unaffected; an untrusted or unreadable clock exports as
before. `ACTION_ITEM_AUTO_EXPORT_AGE_GUARD_ENABLED` (default on) turns the guard off.
Skips log `event=task_auto_export outcome=skipped_old` and count
`omi_task_auto_export_skipped_total{path}`.

For N existing rows and A additions, reconciliation reads two control/conversation
documents, N projected query results and N full rows, plus A collision reads; it writes
A new tasks and one receipt. An empty query is billed at least one read. Pending P
rows add P vector-payload reads, P+2 transactional claim reads, up to P claim writes,
and up to P worker reads (plus unchanged external integration reads/writes). Donor
transfer adds one donor conversation read and a second query/full-read pair, and
writes one patch per donor plus the survivor receipt. Retries multiply these counts;
cache invalidation is unchanged infrastructure. Unscoped triggers and flag-off add
no Firestore reads. First-time scoped processing probes for existing rows, then uses
the unchanged legacy writer/delivery order.

Legacy processing (`USER_REPROCESS`, `SERVER_RECOVERY`, first processing without
prior rows/receipt, or preservation disabled) replaces the conversation's tasks. A new item whose description has the
same exact canonical form (width/typography normalized, ordinary text case-folded,
sentence punctuation and whitespace collapsed; internal punctuation, numeric signs,
numeric compatibility symbols and Unicode joiners retained; code-bearing descriptions
retain case) as a prior
row of the same conversation keeps that row's id and export
marker (`utils/conversations/action_item_identity.py`), so its cloud task-app
copy (Todoist, Asana, ClickUp, Google Tasks) is not created again; reworded or
new items are delivered as before. Apple Reminders keeps the previous behavior:
an Apple-linked or pending row (`apple_reminder_id` set, `export_platform` =
`apple_reminders`, or `sync_requested` set) never lends its id, so a reprocess
pushes a second reminder. Pending pushes use fresh ids too, so a delayed client
callback cannot attach an old Apple copy to the replacement row. The old Omi
local notification is cancelled; the old Apple Reminders copy is left alone,
as on main.
The Reminders sync is last-writer-wins on Omi `updated_at` vs the reminder's
`lastModifiedDate`, and the replaced row has no edit timestamp, so a kept link
would let the extraction overwrite a title or due date the user edited in
Reminders; the duplicate keeps that edited copy. With prior rows, delivery is
queued only after the task vectors are written. Always on (graduated); planner errors fall back to fresh ids.
`event=action_item_identity` logs the per-replace counts and the processing `trigger`. The measurement-only anchor shadow
and its extra prior-task provenance read were removed per DEC-PRD-005 on
2026-10-20; exact task identity, reminders and deliveries are unchanged.

Notes, memory, and app prompts share
a normalized meeting roster in the CONVERSATION METADATA prefix: participant
names and organizations come from the resolved calendar or screen-derived
meeting context, and `spk` cluster binding follows the stricter roster guard.
A desktop meeting capture treats the remote audio channel as mixed — when more
than one remote participant could share it, that cluster stays `spk ?` rather
than attributing several people's words to one name. Background context (prior
meetings, people facts, goals, memories, and screen text) is gathered
best-effort and appended only to the notes volatile suffix as BACKGROUND
CONTEXT; it never enters the shared prefix, the memory extractor, or app
prompts, and no single source failure can block the note.

The default-off `MEETING_NOTES_EPISODE_EVIDENCE_ENABLED` switch also requires
sticky percentage admission (default0). Kept captures gather the existing rich
inputs only after relevance; discard behavior and consent gates stay unchanged.
Typed speech, screen/OCR, messages and background evidence share source IDs,
times and actors. Connected non-speech evidence can explain the episode but
must never be presented as speech; unrelated screen content stays excluded.
Claims are optional and default off; sharing is the owner's whole-note decision.
David locked deterministic selection with C7/no effort override and C6/xhigh at
1500 speech words and two admitted source kinds. One bounded repair addresses
vacuity/provenance/presentation; residual violations retain the best usable note.
Detail reads filter stale claim spans; list/search omit the metadata. Memory and
app prompts retain their existing gates. The episode evidence writer and its rollout docs were deleted
with Episodes (SCA-5535).
Extended writer budgets apply only in existing leased finalizers; synchronous
requests keep their prior bound. C6 is clamped115s by the shared gateway, with
one C7 fallback. No outer lifecycle, lease or request deadline changes; see
[`EPISODE_DEADLINES.md`](../../utils/conversations/EPISODE_DEADLINES.md).

Meeting-context merges retain `participant_sources` alongside the legacy combined
participant list. Shaped notes consume its separate `expected_calendar` and
`observed_screen_listing` sets, including after context serialization. A name may
appear in both sets; a screen-only name is never promoted to an expected invitee.
Neither set establishes attendance. Legacy roster rendering remains unchanged.

Approved meeting screenshots feed the same pass. The Mac adjudicates frames
before it finalizes (admission accepts an in_progress/processing conversation
once its transcript fixes a trusted content window), and the judge stores
`visible_participant_names` and `screen_summary` on approved frame docs only.
Tile names join the roster as
`screen_activity` participants where no better source named them and each frame
adds a SCREEN MOMENTS line to BACKGROUND CONTEXT; up to four frames (≤1024 px JPEG,
6 s total GCS read budget) ride the notes call as image parts. Frame docs record
`storage_bucket`; every host reads only docs whose bucket equals its own
`BUCKET_SCREEN_FRAMES` (legacy docs belong to `based-hardware-dev-screen-frames`),
so a notes host without that env reads no frame evidence at all. The bucket follows
the customer data plane: dev hosts serve production Firestore and use
`based-hardware-prod-screen-frames`. Skipped docs count
`screen_frames_foreign_bucket_dropped_total{reason}`; older dev-bucket docs move with
`scripts/migrate_screen_frames_to_data_plane_bucket.py`.

The Mac closes the listen socket before that evidence pass lands, and teardown
admits finalization at once. So the shared finalizer (pusher, Cloud Tasks, and
therefore `POST /finalize`) waits, bounded by `MEETING_NOTES_EVIDENCE_WAIT_SECONDS`
(code default 0; 25 on dev and prod finalizer hosts), before processing a desktop
`conversation_role == 'meeting'` capture on `capture_end`/`client_finalize`. It
proceeds as soon as this bucket's adjudication marker is set for the
conversation's current trusted content window. It skips the wait when the host
has no `BUCKET_SCREEN_FRAMES`, the account's screenshot setting is off, or the
conversation has no trusted content window at the first poll (`no_window`: no
pass can be stamped for it). The wait is async (a poll is one `db_executor` read), fails open, and
counts `meeting_notes_evidence_wait_total{outcome}`.

### 2.1 Durable finalization ownership

`conversation_finalization_jobs/{job_id}` is the finalization ledger. It is
created atomically with the `in_progress → processing` transition and is keyed
by `(uid, conversation_id, finalization_revision)`. A task is a named,
at-least-once wake-up only; duplicate delivery, reconnect replay, and manual
reconciliation must first acquire the Firestore lease.

If reconciliation supersedes a queued or expired lease, it increments
`dispatch_generation` and enqueues the newer generation. Once both sides
negotiate result protocol `2`, any already-delivered live callback or Cloud Task
carrying the old generation is acknowledged and dropped: the live session
removes its pending request, and the durable task for the newer generation owns
recovery. Returning an old-generation rejection as a retryable error would
replay the same fenced payload indefinitely without consuming an attempt. The
pusher callback includes the rejected generation only when the listener
advertises result protocol `2` in opcode 104.
Either deployment order is data-safe: a v2 pusher talking to a legacy listener
retains the pre-fix non-terminal response shape, while a v2 listener talking to
a legacy pusher leaves the no-generation response on its bounded timeout path.
Mixed versions therefore retain the pre-fix retry behavior; rollout is complete
only after both backend-listen and pusher use protocol v2. Once both sides use
v2, the listener compares the rejected generation with its current pending
entry before dropping it, preventing a delayed generation-1 response from
deleting a newer generation-2 request.

```mermaid
stateDiagram-v2
    [*] --> queued: persisted conversation + platform key
    [*] --> blocked_byok: BYOK key required
    queued --> leased: task or pusher claims generation
    leased --> completed: persisted conversation is completed
    leased --> queued: retryable error / lease expires
    leased --> dead_letter: final task attempt fails
    blocked_byok --> queued: live request presents validated BYOK key (inline only)
    completed --> [*]
    dead_letter --> [*]
```

The job and task payload never contain transcript text, raw BYOK keys, headers,
or raw exception text. `blocked_byok` is an explicit recovery state: durable
offline BYOK is not supported without a separately reviewed credential broker;
the worker must never silently use Omi keys.

#### Keyed managed notes

`LISTEN_FINALIZATION_NOTES_V2_ADMISSION` defaults off. Setting it to `on`
allows newly created managed listen-finalization jobs to persist
`notes_gateway_protocol: 2` while `CONVERSATION_NOTES_AGENT_ENABLED` is off.
The job producer cannot yet see the evidence used by the agent planner.
Unpinned jobs retain their existing transport. Pinned jobs remain one-shot
through redelivery and redrive, including after admission is disabled or
agentic notes are re-enabled.

Pinned one-shot managed notes use `POST /v1/chat/completions/operations-v2`
with an `Idempotency-Key` bound to the original job and positive source
revision. The gateway checks the request fingerprint separately. Jobs without
a positive source revision use revision zero for one stable job identity.
They cannot participate in Go handback.
A successful response must acknowledge that key. A match on a committed
operation returns the saved result without another provider dispatch.

The dormant `LLM_GATEWAY_NOTES_RESULT_SWEEP_ENABLED` switch controls physical
removal of expired sealed payloads. The sweep retains the attempt claim and
its existing replay refusal. Activation requires recorded custody approval.

Interrupted Go handback keeps the submitted source revision and key, advances
the owner epoch, and creates a Python continuation in the same transaction.
The continuation GETs the committed result in the original caller scope.
A newer source revision has a separate key.

#### Replay without changing listen admission

`LISTEN_FINALIZATION_REPLAY_ENABLED` defaults on. The existing startup/periodic
FSR singleton pass can replay ordinary platform-key jobs from an inline listener
when its Cloud Tasks worker binding is syntactically valid: `SYNC_TASKS_PROJECT`,
`SYNC_TASKS_LOCATION`, `LISTEN_FINALIZATION_TASKS_QUEUE`,
`LISTEN_FINALIZATION_TASKS_HANDLER_URL`, and
`LISTEN_FINALIZATION_TASKS_INVOKER_SA` (or the existing sync invoker fallback).
The enqueueing runtime needs Cloud Tasks enqueue permission and permission to
act as that invoker. `LISTEN_FINALIZATION_TASKS_MAX_ATTEMPTS` mirrors the queue's
attempt policy. Production listen uses the existing conversation-finalization
queue and backend-sync handler; its live dispatch mode stays inline.
Every host, including a Cloud Tasks admission host, requires valid bindings
before replay selection. Syntax validation does not prove queue existence,
IAM permission, handler health, or the queue's retry policy; verify these when
rolling out a binding.
This replay-only check leaves live admission's existing mode-and-presence
configuration contract unchanged, including its handling of malformed bindings.

This binding does not enable stale `in_progress` admission, which still requires
`LISTEN_FINALIZATION_DISPATCH_MODE=cloud_tasks`. Inline replay skips quiet-check
and conversation-merge candidates without claiming, dispatching, or advancing
their backoff; their separate admission and recovery ownership remain unchanged.
Cloud Tasks hosts retain their existing replay paths. The due-page bound is 100,
or 500 when the oldest due entry is at least 300 seconds overdue; an explicit
`LISTEN_FINALIZATION_RECONCILE_LIMIT` clamps to 1–2000. Future quiet windows and
missing due markers are excluded by selection, and live leases/fresh dispatches
are fenced again transactionally before any new generation.

With the existing durable-attempt cap enabled, exhausted replay uses the shared
dead-letter transition and retains transcript, audio references, photos and
committed effects. Completed fanout finishes through the worker's completion
fence rather than executing those effects again.

Transport failure has a separate bound: five replay generations without an
intervening accepted lease. This counts minted generations even if enqueue
fails or the task fails before claim. The next due pass removes only the due
marker and stamps `replay_dispatch_suspended_at`, counting `dispatch_exhausted`
once. It keeps the job nonterminal, its current generation and any accepted
task valid, and leaves the conversation and worker-claim budget untouched.
This is an operational hold requiring investigation if no task can reach a
worker, not a dead-letter or successful completion. A later accepted task
restores its lease marker; its advanced lease epoch resets the transport budget
on subsequent replay. No new query or selection widening is involved.

Set `LISTEN_FINALIZATION_REPLAY_ENABLED=false` in the listener's Helm values and
matching runtime-env source, regenerate the manifest/flag catalog, and roll
listen to stop replay only. Live admission, BYOK reclaim and backlog publishing
remain unchanged; already dispatched tasks still belong to their workers.
This change requires the listener rollout with its worker binding, while the
existing backend-sync worker remains the target. It changes no Firestore read
lever. After rollout, verify the serving release and singleton admissions;
`requeued`/`retired` replay outcomes prove ordinary-job work; `dispatch_exhausted`
reports a transport hold requiring follow-up, while `skipped`
alone may count only excluded quiet/merge candidates.

The default-off `finjob_candidate_queries` read lever narrows reconciliation
candidate reads without changing loop leases or transactional admission. BYOK
abandonment excludes terminal jobs in Firestore; BYOK reclaim queries only BYOK
jobs; the content sweep queries `finished_at <=` its existing two-hour cutoff.
The orphan-processing sweep retains its status-only scan so legacy rows lacking
`processing_admitted_at` are still discovered and stamped. BYOK activity age
continues to use its existing precedence, including legacy timestamp fallbacks.

### One-time capped stale-orphan pilot

The optional `conversation-selfheal` job has a separate `SELFHEAL_MODE=pilot`
path. Within this mode `SELFHEAL_PILOT_ENABLED` defaults on. Set it to false
to stop the pilot. Invalid explicit values also disable it. The transaction
allows one outstanding admission initially, five after one verified heal and
ten after five. A verified failure stops new reservations. `SELFHEAL_DRY_RUN=true` exits before the candidate scan. The pilot
scans the status-only population (at most 1.5 million rows) and persists one
oldest-first cohort of at most 5,000 eligible rows before admitting any work.
An incomplete scan fails closed. Its immutable boundary and row manifest live
in `selfheal_pilot_runs`, so restart and redeploy continue the same cohort.

The hard all-in spend limit is $100. Each admission reserves configured
per-row maximum liabilities from `SELFHEAL_PILOT_MAX_NOTES_USD_PER_ROW`,
`SELFHEAL_PILOT_MAX_DIARIZATION_USD_PER_ROW`,
`SELFHEAL_PILOT_MAX_EMBEDDING_USD_PER_ROW`, and
`SELFHEAL_PILOT_MAX_DOWNSTREAM_USD_PER_ROW`. The rates
`SELFHEAL_PILOT_DIARIZATION_USD_PER_AUDIO_MINUTE` and
`SELFHEAL_PILOT_EMBEDDING_USD_PER_CALL`, enabled gateway accounting, and
`OMI_LLM_GATEWAY_FEATURE_MODE=gateway` are also required. Missing, unreadable,
or unpriced cost data stops admissions. Hosted diarization and speaker
embeddings prepay each attempt. The gateway reserves a rate-card bound
before every text or embedding attempt, including retries and fallbacks.
Unbounded outputs, tool use and unsupported modalities are refused.
Outstanding gateway holds survive verification until their priced events
arrive. The last event releases unused liability for a terminal row.
Expired leases remain pending. A retry first recovers any matching pilot
job committed before the manifest was confirmed.
The $0.02 notes figure is a budget target, not the per-row liability or a
per-admission stop threshold.

The manifest records each admitted row's uid, conversation id, admission time,
per-call-type costs, and Home visibility before and after recovery. The run
record holds admitted, healed, failed and refused counts plus the refusal
histogram. Account erasure fences staging and removes cost events before
their parent row. The run keeps no boundary path. A spend halt still permits Home verification of already-admitted
rows but starts no more work. Disabling the flag stops future admissions;
already-dispatched finalization jobs complete under their durable worker.
This change adds no runtime configuration or arming, and performed no
production read. See the [pilot change note](changes/2026-12-17-one-time-orphan-pilot.md).

A stale `in_progress` row with content can also be finalized by the always-on
backend reconciliation sweep (or the opt-in self-heal sweep) as a
`SERVER_RECOVERY` admission on the same conversation id —
never a new conversation — through this same durable job ledger. The recovery
run reuses normal persistence but is fenced by a pre-persist structured guard:
kept output carrying only the deterministic minimum raises before the
completed-status transaction. A kept, plain, decoded conversation whose enrichment
returned no structure at all completes on the deterministic minimum unless
`LISTEN_FINALIZATION_EMPTY_STRUCTURE_MINIMUM_ENABLED` is off (default on; see
`changes/2026-11-12-capfix-finalization.md`). With quiet recovery enabled, an
eligible kept short capture can also settle on the minimum before paid notes
and records `kept_minimum/content_below_floor`.
An explicit relevance discard is a valid
terminal outcome without rich structure only when the sweep verifies its
persisted server-recovery verdict and preserved transcript and audio IDs. With
`LISTEN_FINALIZATION_RECOVERY_MINIMUM_TERMINAL_ENABLED`, a clear rule-level
ordinary discard (empty transcript, filler, mic check) skips the paid notes
model and is recorded as an explicit server-recovery discard, the same verdict
capture-end processing reaches; it stays restorable through Show discarded.
That discard requires strict decoding of the stored transcript and never
writes its blob or compression marker. The persistence transaction rechecks
protected structure, user title and `sync_relevance_user_kept`. A post-admission
edit or restore refuses the discard before any content or decision write and
takes the existing typed-minimum terminal path: the row remains visible,
the job is dead-lettered, and self-heal reports `dead_letter` rather than
verifying a contradictory discard. The finalizer also carries the stored
restore marker into relevance assessment, so a restored row never receives
a discard decision.
The sweep verification queue has a one-hour admission deadline. It releases
expired queued jobs, expired leases, and completed jobs whose conversation
never completed before scanning for new admissions in the same tick. A live
lease remains protected. Legacy entries use job creation time; entries without
a timestamp receive a fixed first-observation deadline. BYOK-blocked jobs
never occupy verification slots. Expiry does not verify content, clear job
ownership, or mint another recovery generation: the durable reconciler owns
platform-key replay and the BYOK policy owns blocked jobs. Completed-job
timeouts page once per tick with an aggregate critical alert; content shrinkage,
job-binding and other completion refusals still page individually.

Any other minimal result ends the job on its first occurrence instead of
retrying the same content. That lease-fenced terminal write sets a still-bound
conversation to completed and visible with its transcript retained; explicit
reprocess remains available. Provider and parser failures
stay on the ordinary retry budget. Turning the flag off restores the previous
retry behavior.

Failure terminals publish completed rows with an explicit relevance verdict in
the same transaction. Valid prior decisions survive. Missing decisions use
strict transcript decoding and audio-source deterministic rules; ambiguous
content gets a bounded path-specific policy keep. Calendar, photos (including
legacy children), restores, rule keeps and wake words protect new discards.
Unavailable calendar evidence keeps conservatively. No paid scorer runs;
server recovery's existing keep policy and feature-gated rule skip are unchanged.
See [the complete writer audit](../audits/discard-decision-paths.md).

Kept rows receive `deterministic_minimum_title` when untitled; real/user titles
survive, and home read neutralization preserves them including when a blank
`user_title` is present. `HOME_NEUTRAL_MINIMUM_TITLES` defaults on and affects
only floor/short server minimums and loaded eight-word lazy placeholders; off
preserves stored titles. It performs no transcript refetch.
`HOME_HIDE_BELOW_FLOOR_ROWS` (default on) controls floor/minimum
visibility. `EPISODE_OUTPUT_LANGUAGE_PIN=off` restores preference-then-capture
resolution for conversation notes; valid capture tags also survive
when no transcript segments were supplied.

### Home processing ownership (default on)

The live-owner cache and `HOME_LIVE_OWNER_CACHE_ENABLED` were retired with Episodes (SCA-5535).

`HOME_PROCESSING_OWNERSHIP_ENABLED` defaults true; set it to false as a kill switch.
`HOME_LIVE_MEMBER_NOTES_DEFERRED_ENABLED` was retired with Episodes (SCA-5535).
`HOME_PROCESSING_OWNERSHIP_UIDS` optionally restricts the switch to named accounts; empty admits all eligible accounts.
With the switch on, `/v1/pending-work` drops sync jobs whose conversations are already listed
and adds `recording_count` (default one) for distinct recordings across the listed jobs,
including chunk jobs sharing a recording ID. Partially overlapping jobs count only newly
represented recordings; identity-free jobs remain separate. Nothing is hidden from Home.
Released apps still send `X-Omi-Home-Ownership` and `X-Omi-Home-Episode-Ids`; with
Episodes retired (SCA-5535) the server ignores both and sends no `X-Omi-Home-Suppressed-Ids`.

Redis `create_sync_job` stores supplied `recording_ids` and nullable
`target_conversation_id` before results, with its existing TTL. A session-only
upload may still have no target at admission; no target is inferred.

Live-member notes, which waited on the live episode owner, were deleted with Episodes (SCA-5535).

The early finalizer notes gate bypasses empty transcripts, including photo-only rows.

### Home transcription presentation

`HOME_TRANSCRIPTION_PRESENTATION_GATE` defaults on; `off` / `false` / `0` / `no`
restores stored status/title at conversation API exits. Desktop batch completion
atomically stamps `home_transcription_pending_at` and
`home_transcription_deadline_at`. `HOME_TRANSCRIPTION_DEADLINE_SECONDS` defaults
to 7200 (invalid, blank or nonpositive values use 7200), matching the batch SLA.
`HOME_TRANSCRIPTION_QUEUE_HOLD_ENABLED` defaults on. Reads compute the effective
bound from the server's stamped pending clock plus `HOME_TRANSCRIPTION_MAX_AGE_SECONDS` (default 86400,
invalid/nonpositive values use 86400), healing existing two-hour stamps without
writes or additional Firestore reads. If pending_at is absent, the stamped
deadline minus `HOME_TRANSCRIPTION_DEADLINE_SECONDS` recovers the wait start;
creation is the fallback when both stamps are absent. Capture end never starts
the wait: offline uploads and backfill can arrive days after capture. Readers
and same-generation replays never renew it. A writer re-stamping pending for a
new upload revision starts a new window bounded by 24 hours for that revision;
there is no lifetime bound across genuinely new revisions. Set the queue
hold switch to `off` / `false` / `0` / `no` to restore the stamped deadlines and
two-hour unstamped fallback. Explicit failed status, dead letter and upload
failure still fail immediately. A conversation shows
`processing` / `Transcribing…` until the effective bound. After the bound it
shows `completed` / `Couldn't transcribe` with `home_step=failed`. Confirmed Home placement hides failures; Activity retains
them (R-20261110-06). Queued captures suppress `summary_retryable` on the wire.
Firestore status and custody remain unchanged; populated or unstamped rows keep
their existing presentation. Main conversation list conditional 304 responses
are disabled while the gate is on because expiry does not bump writer versions.

The conversation list and detail can also project `transcription_admission`
from current batch jobs for completed batch-owned captures with no transcript,
transcript projection, notes, or failure receipt. A wait clock or existing
audio closure, admission, or queue-observation receipt gates the lookup. An
owner-written title is kept. The owner-scoped lookup batches conversation IDs
and reads only state and timing metadata under the list's read budget and a
256-read, 1.5-second ceiling. The current exhausted-allowance decision on a parked or retry job supports
`allowance_held`. A recently queued or completed job awaiting projection, or a
worker with a current lease, supports `processing`. A terminal sibling or
conversation failure keeps its existing presentation. Missing evidence leaves
the previous presentation in place. The API reads authoritative Firestore jobs
because the sampled job-store mirror cannot confirm current admission. The
lookup makes no writes and grants no admission.

The conversation list and detail use `transcription_wait: overdue` for an
expired wait without a failure receipt. When
`CONVERSATION_PENDING_TRANSCRIPTION_RETRY_ENABLED` is on, batch captures covered
by the pending-transcription retry guard carry `transcription_wait: failed` if
they have an upload failure, a dead-letter receipt, or a stored failed status.
This includes captures with a user title, which keep their title. The app can
suppress the summary retry before a tap. A retry still returns HTTP 409
`transcription_pending` for those captures.

`HOME_TRANSCRIPTION_SEAL_WAIT_ENABLED` defaults on. With the queue hold on,
the effective anchor is the later of that original pending clock and
`record_admitted_at`, the immutable first seal/admission Unix timestamp. Native
seal, full-proof seal repair (including the continuous worker), and no-job seal
registration bank it only when absent. Reconnects, reseals, retries and requeues
never renew it. `record_sealed_at` is deliberately ignored because it changes
on reseal. A capture sealed 30 hours after its initial pending stamp shows
Transcribing for the next 24 hours, and a transcript arriving two hours after
seal replaces the placeholder normally. Existing first-admission stamps work
on the next read with no backfill or job lookup.

For legacy ready/retry audio lacking any first-seal clock,
`scripts/repair_legacy_transcription_wait.py` is a bounded owner-only dry-run by
default. An explicit operator apply CAS writes
`home_transcription_queue_observed_at` once, after rechecking retained audio jobs
and the source row. This is an observation, never a fabricated seal timestamp;
it does not change the original pending generation, custody, lifecycle, jobs,
or admission metrics. The same 24-hour bound applies. Each row can advance the
display wait at most once for first seal and once for this legacy observation;
repeat observations and reads cannot move either clock. Setting the seal-wait
switch false ignores both clocks and restores the original pending bound.

`CONVERSATION_PENDING_TRANSCRIPTION_RETRY_ENABLED` defaults on.
`POST /v1/conversations/{id}/reprocess` checks hydrated stamped batch captures
without a transcript or projection receipt before claiming summary work.
Stored titles are not transcript evidence. A capture inside its bounded wait
returns HTTP 200 with `status=processing`, `home_step=transcribing` and
`summary_retryable=false`; expired or explicitly failed captures return 409
with `detail.code=transcription_pending`. Released build 1563 and main decode
the former as success and replace their old failed state; the latter produces
their existing error toast. No summary model or batch job mutation occurs.
There is no owner-click priority mechanism: existing fresh-first ordering is
based on capture/admission classification and is preserved. False restores the
old reprocess path.

`HOME_STALE_EMPTY_CAPTURE_NOISE_ENABLED` defaults on. An in-progress batch-live
placeholder with an explicit `has_content=false`, no committed audio bounds,
no transcript, projection/admission receipt, active producer, partial/upload
failure, summary receipt/debt, content revision or curation becomes read-only
noise after its newest pending clock plus the existing two-hour transcription
deadline. A buffered `server_batch_audio_received=true` alone is not a committed
span. These rows leave Home lists; detail and Activity wires receive completed,
No summary, and (when Home-step projection is enabled) `home_step=noise`.
Their expired episode stamp cannot overwrite noise with Couldn't transcribe.
This is presentation only, not an STT-empty result or lifecycle settlement;
rows and all audio remain intact, and late content or a new pending generation
immediately releases the rule. False restores the old wire.
The [phase-1 change note](changes/2026-11-05-home-transcribing-hold.md)
records rollback, surface coverage, telemetry gaps and unmeasured acceptance.

### Home processing presentation age

`HOME_PROCESSING_MAX_AGE_SECONDS` defaults to 21600 seconds (6h): normal
finalization takes minutes, and the 2h batch STT SLA gets additional headroom.
Invalid, blank or nonpositive values fall back to 21600 and are counted.
With `HOME_STEP_PROJECTION` on (the default), `GET /v1/conversations` projects
`home_step=failed` for processing/merging rows at or beyond this age. Nothing is
stored; status, search and detail reads retain their existing behavior.
`finished_at`, then `created_at`, supplies the stable fallback age anchor:
`processing_admitted_at` is renewed by the processing heartbeat and there is
no stored `processing_started`. `started_at` measures recorded time and
`updated_at` changes during progress, so neither is used. Missing usable
datetimes preserve the current step and increment the missing-timestamp counter.
Naive datetimes are interpreted as UTC.
Curation preserves completed rows but does not extend a processing wait.
`HOME_STEP_PROJECTION=off` omits the field and stops the bound; a larger positive
setting extends the wait. Conditional 304 responses are bypassed while either
Home projection or transcription presentation is on, so expiry needs no write.
`omi_home_processing_age_total{reason}` counts classifications (not unique rows):
`expired`, `missing_timestamp`, and `invalid_config` use a closed reason enum.
The [change note](changes/2026-11-07-home-processing-age.md)
records the reader audit and unmeasured acceptance.

### Home failure age cutoff

Capture age never settles a failure. Home can omit failed rows from its default
feed, but the list wire preserves the failure, tile state and retry affordance.
Activity and Retry All include active unresolved items regardless of capture or
retry date. The pending-work badge still bounds the number of candidates scanned.
`HOME_FAILURE_AGE_CUTOFF_ENABLED` now controls only the `aged_unresolved` counter
on attention reads. It measures time since the last failed attempt or item creation,
independent of the capture date.

### Failure terminal summary recovery

Processing-attention class 11 `recovery_structure_unavailable` items expire on
read after seven days only while permanently non-retryable. The default-on
`PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED` runtime/chart switch disables
new expiry writes when `false`; retained inactive records never reactivate.
Expiry transactionally checks the observed item version and retry claim before
setting `expired_at` and `expiry_reason=non_retryable_ttl`. Timestamp handling,
post-filter limits and endpoint contracts live in [pending work](../pending-work.md).

Only transient dead-letter failures with usable input and no prior
summary get `summary_retryable=true`; enrichment and free-tier persistence clear
it explicitly after funded work completes. Budget deferral retains the retry
marker and any display projection until chosen funded work completes. Title/retry
metadata is optional under the size guard; the
relevance decision is mandatory. If that cannot fit at the actual 1 MiB ceiling,
the shrinking write sets `status=failed`, outside the default list, retaining all
content without a discard/deletion flag. The undecided status-only completion
is removed. Terminal visibility changes invalidate people-stats generations and
refresh search after commit; aborted transactions publish no observer effects.

Live listen sessions also hold a five-minute lease on their user-scoped
`recording_sessions` document. Accepted decoded audio renews it at most once a
minute. Session opening writes the binding and the conversation's bound
recording-session ID in one Firestore transaction, so recovery cannot observe
a committed session without its conversation-side fence marker. A
`SERVER_RECOVERY` admission reads that session document in the same Firestore
transaction as the conversation and refuses an `in_progress`, unexpired,
identity-matching lease. Lease renewal and recovery admission therefore
conflict atomically; a sweep cannot finalize an audio-bearing conversation
that a live socket still owns.

Eligible meeting receipts also carry the stable Chat intent ID and, after the
desktop kernel acknowledges its journal write, the materialization time. The
durable receipt projection remains on the finalization write path. The disabled
historical receipt seeding reconciler has been removed from startup and the
five-minute sweep.

See [Listen finalization jobs](../listen_finalization_jobs.mdx) for configuration,
replay, metrics, and the operational runbook.

### Jev relevance control

The ambiguous relevance tier uses Jev when the stable conversation bucket is
below `CONVERSATION_RELEVANCE_JEV_PERCENT`. That percentage is the sole Jev
relevance control; unset means 0, production remains at 100, and dev remains at
0. Restores, deterministic rules, calendar retention, and plan gates keep their
precedence. Owner flips, relevance shadows, keep-all, and keep-rescue were
retired under David's 2026-10-18 rulings. Existing shadow records are not
migrated or deleted and expire under their existing TTL. See [EXP-004 closure](../experiments/EXP-004-jev-relevance-owner-ramp.md).

### Empty-title presentation and diagnosis

Flutter's presentation-only fallback uses the shared transcript parity fixtures and,
without text, the localized Recording label plus `OmiDateFormat` in local time.
It never changes `structured.title` or the title editor's value. The existing
`Conversation Untitled Rendered` event measures use of this clock fallback;
compare within a build. It fires at most once per conversation and surface per
app session (subject to the session budget), **not once per newly created
empty-title conversation**. Old recording dates and repeated sessions prevent
using it as a daily creation count.

`recovery_structure_unavailable` means no rich structure survived, not a provider
timeout. Provider exceptions leave `_get_structured` through the existing typed
processing-failure retry path. The `selfheal_guard` refusal log now includes a
bounded `structure_reason`: `transcript_decode_failed` or `no_enriched_structure`.
Neither field contains transcript content. Do not retry unreadable blobs as
provider outages. The existing `omi-journey-capture-fail` alert
uses the durable terminal projection; inspect the current alert manifest for
its 30-minute denominator and dwell rather than adding a raw-count page.

### Shared Gateway caller routes

NLLB, VAD and every speaker-embedding host (including Parakeet fallback) use
the environment-specific shared Gateway paths in prod (`172.16.160.20`). The
dev Gateway VIP `172.16.48.49` was deleted on 2026-11-02, so dev callers use
the legacy Ingress endpoints: embeddings `http://diarizer.omiapi.com:80`,
VAD `http://vad.omiapi.com:80/v1/vad`, NLLB `http://nllb.omiapi.com`. The
parakeet chart is frozen against main by the audio-fleet contract, so its dev
fallback still binds the dead VIP until the audio-fleet owner lands the
separately qualified switch. Parakeet STT retains
its legacy hostname. Qualify Gateway programming and caller reachability
before deploying.

Caller deploy order, route requirements and independent rollback are documented
in [the Gateway caller runbook](../internal-gateway-callers.md).

### Memory call reuse

`MEMORY_MODEL_CALL_REUSE_ENABLED` defaults on. Set it to false to restore the
[three omitted calls](changes/2026-12-18-memory-call-reuse.md). The
[first-day speech floor](changes/2026-12-14-first-day-memory-floor.md) and
[owner grounding and memory hygiene](changes/2026-12-08-conversations-v3-owner-grounding-memory-hygiene.md)
still govern which observations qualify.

An L1 replay may match the same successful checkpoint from before display translations
arrived. The rendered prompt, segment identities, timing, owner evidence, rejection
examples and every other input must match. The profile writer can omit a merge with
an identical unedited predecessor. Observation intake can reuse a fully validated half
of a failed batch during its existing split retry. The switch changes no stored keys,
publication deadlines or service tiers. Track `omi_memory_model_calls_skipped_total{lane,reason}`
alongside gateway usage.

### Fresh enrichment queue capacity

When `ENRICHMENT_FRESH_TASKS_QUEUE` is configured, new/reopened bindings,
unbound-row repair and idle-row promotion require `first_summary_pending(row)`
and qualify by conversation `finished_at`, falling
back to `created_at` only when absent. `ENRICHMENT_FRESH_PROMOTE_MAX_AGE_MIN`
defaults to30 minutes;0 disables new priority admission. Unknown/future clocks
or a failed two-second metadata lookup keep work on the established queue.
Older backlog retains its drain capacity. Active leases, custom identities,
background backfill and lazy effects are preserved. Queue/token changes share
the existing CAS fence. Production ops reconciles fresh capacity at30 concurrent
deliveries/10 per second; staging intentionally stays at5/2 as `staging-enrichment-fresh`,
provisioned by its queue bootstrap helper before deployment.
Existing valid bindings survive rollback; leave both queues running to drain.
See [the rollout note](changes/2026-11-04-fresh-title-priority.md).
Recent refreshes with an already seen summary or a disabled first-summary policy
use the primary enrichment queue; background backfill and effects retain their
existing routing. In-flight rows keep their current binding until their next
re-bind. See [first-summary-only admission](changes/2026-11-10-first-summary-fresh-admission.md).

### First-summary deadline and independent repair

First-summary deadlines apply to every conversation (David 2026-11-09). The
existing outbox dispatch is capped at original pending time plus
`FIRST_SUMMARY_DEADLINE_SECONDS` (default 120, bounded 60–120).
First-summary work bypasses demand-tier waiting and uses a 120s lease, renewed
every 30s for the same owner/task token while the request is alive. Only a
replacement conversation owner fences persistence; the same owner's result can
commit after its original expiry. The claim uses the already-loaded snapshot;
each heartbeat adds a CAS read/write. Three empty kept results terminally block
the obligation with `empty_output_exhausted`, outside the indexed due scan,
without clearing any structured content. Intake discards never enter that index.
Appends and retries preserve the original time; later enriched revisions retain coalescing.

`FIRST_SUMMARY_PRESERVE_ADMITTED_ENABLED=false` is an independent dark drain
control on integration and both sync task handlers. With universal deadlines, an existing finite `summary_deadline_at` keeps its dispatch ceiling,
demand bypass, short lease/heartbeat, repair cadence and output requirement after
percent/allowlist rollback. A scoped owner context carries that policy through the
synchronous processing/persistence callback and resets on every exit. New outbox
marks ignore that context, so nested marks cannot widen cohort admission. A callback
returning no output retains the admitted obligation without consuming the existing
three-empty-model-result budget. A confirmed persisted rule discard settles normally. Completed/effects-only rows and new out-of-cohort conversations
retain their existing coalescing behavior. No read, new queue or paid-intent reset
is added. It cannot reconstruct already-deleted outboxes; existing debt repair
requires its own explicit enablement and eligible owner cohort. Turning the
preserve control off stops preservation-specific handling. Deadline admission
itself remains universal after the 2026-11-09 graduation.

`SUMMARY_DEBT_REPAIR_ENABLED` (default false) adds completed server-minimum debt
to the existing repair owner: one globally leased two-minute page, at most 100
rows and ten admission attempts. It reuses the same outbox/generation, checks
manual/discard/deletion/privacy/local-only/BYOK/lease fences, and emits terminal
summary receipts only after the fenced write. No new claim reads. A rendered
section body or nonempty overview is required; a title/actions/events alone do
not settle debt. The bounded debt gauges include their sample timestamp.

[Index readiness, read budget, historical-provenance limits and enable/rollback](../runbooks/summary-guarantee.md)
are part of the rollout contract. This PR ships dark and does not bulk-repair
unmarked historical rows or change record-projection completion semantics.

### Manual merge completion observation

Manual merge admission now returns the preallocated, optional
`merged_conversation_id` and uses the existing durable lifecycle merge job for
every manual admission, including when the wider lifecycle mode is off/shadow. A mobile client can observe
source 404s and the completed target without requiring a completion push;
legacy clients ignore the additive field. Source cleanup, notification dispatch,
audio custody and cleanup retries remain owned by the existing merge worker/job.
Capture/transcription canary behavior is unchanged; manual merge correctness no
longer depends on its serve cohort. Previously consumed source receipts are
refused rather than merged again. See `app/docs/conversation-merge-recovery.md` for restart, cache and
release verification.


### P4: grounded task descriptions and valid conversation sources

The existing notes extraction call asks for self-contained actions and outcomes,
using cited context and P2's shared speaker-role projection. No second model pass
or independent identity map is added; a name is not required for "Buy milk".
Extraction and wake-word capture consume P2's existing shared role-label
context. The narrow reference check that ran after extraction
(`ACTION_ITEM_VALIDITY_MODE`) was retired on 2026-12-01 without ever serving;
no heuristic rejects an extracted task for an unresolved reference.

Lead owns qualification by **Oct 29 12Z**: protected synthetic/authorized fixtures,
old/new kept-task comparison, and a full 24-hour shadow window where available.
Include context-resolved pronouns, valid counterpart offers, accepted requests,
multilingual visitors, code switching, music under real speech and unenrolled
owners. No reviewed good-task suppression, green consumer parity and understood
reason/error rates are required. Target **5% Oct 30 12Z**, **25% after six clean
hours**, and **100% Oct 31 12Z**. Insufficient evidence blocks expansion and requires
a renewed dated promise. A validated lost good task stops expansion and rolls the
semantic mode back to `off`.

Source-link correctness is independently on unless
`ACTION_ITEM_SOURCE_LINKS_ENABLED=false`. The shared create service used by both
tool implementations and app single/batch routes checks supplied conversation IDs
and conversation provenance inside the authenticated account, with request-local
read reuse. A missing, deleted or foreign link produces the same unavailable
error; routes/tools own its HTTP/text representation. All batch links pass before
the first write. No foreign-account row is read and no invalid link becomes null.
Standalone source-less tasks remain valid; idempotency/export metadata pass through.

Automatic extraction with no conversation ID raises before replacement or capture,
regardless of V2 mode, preserving prior tasks and retryability. Conversion keeps
existing valid cited IDs; staged provenance is not invented. No source-less history
or old descriptions are rewritten. The reported null-row writer and staged source
lineage remain evidence work under ANX step `fbreview-p4-task-integrity-1028`.

### Occasion step 2 merge-path audit

- Smart/Jev same-source pendant absorption now runs at the shared relevance-to-notes
  boundary above. Raw/minimum self-heal uses the same boundary; rich recovery
  results retain their identity. Jev sees bounded transcript excerpts and may see
  an empty donor summary; there is no preliminary full summary call.
- Sync intake/bridge assignment already chooses and appends to its canonical row
  before enrichment (step 1). A late bridge now prefers an already-processed
  canonical and excludes every other processed row from donor selection, then
  replans without those rows extending the interval. This closes the hole after
  the maximum hold: completed identities survive even when late audio connects
  them. Explicit live targets remain canonical and the incoming content is still
  appended; protected processed captures retain their own notes.
  Redirected `sync_merged_into` donors transfer outbox
  custody through the existing cycle/depth-bounded resolver, including deep chains.
- Desktop/pendant shared-speech capture groups and cross-device overlap hints are
  metadata associations, not destructive transcript merges. Both transcripts and
  independent relevance remain: overlap/partial shared speech cannot prove the
  secondary has no unique content. Their identity-evidence refresh remains
  fingerprint-deduplicated and capped at three attempts per group; no extra full
  processing is introduced here. Home row absorption is step 3b.
- Batch record owners already merge/project through their record authority; the
  legacy smart merger must not compete for `batch_live_v1`/`batch_sync_v1` rows.
- Manual `/v1/conversations/merge` is explicit user intent over completed sources,
  with a durable merge job; it is not an automatic donor-processing decision.

`omi_conversation_merge_processing_stage_total{stage,donor_notes}` now separates
`before_notes`/`after_notes` absorbs and actual donor note presence. Existing
`omi_conversation_smart_merge_decision_total` counts decisions/attempts, not unique
conversations or confirmed full-note runs. Sum increases across serving jobs;
Cloud Run coverage can differ from GKE scrapes. `omi_sync_intake_total{outcome="merged"}`
counts appends/absorbs, not already-processed donors. Missing series are unknown,
never zero. No account ids or transcript data are exported by these counters.

Episode group completion recovers the canonical capture once and links the other
capture surfaces as hidden duplicate members without repeating episode notes.
An explicit episode close derives its recorded end from retained member spans,
bounded by the next episode, rather than using delayed finalize arrival. A late
discard removes its derived moments/items and invalidates the mixed summary.


### Lifecycle phase shadow

`PHASE_SHADOW_ENABLED` defaults to `true`; `false`, `0`, `off` or `no` disables
all read-side phase derivation and observation. This telemetry switch never selects
reader behavior or performs storage IO. Existing verdicts remain authoritative,
including when shadow computation fails. [Projection rules and measurement limits](changes/2026-11-03-phase-shadow.md).

### Explicit calendar request preservation

`EXPLICIT_CALENDAR_REQUEST_KEEP` defaults on. A bounded, complete segment-level
`put … on my/the calendar` or `add … to my/the calendar` instruction bypasses
the short-clip compute minimum and shares the explicit-instruction keep contract
with deterministic relevance, content classification and minimum salience.
This only preserves input for normal adjudication; it does not create an event
or action, join speakers, or override privacy/manual-selection contracts.
Explicit `false` (also off/0/no) restores the previous reminder-only exemption.
Affected fleet users and extra model dollars/day are unknown; this reverses
compute savings for protected cases. Existing general floor behavior remains.

### Conversation deletion owner-scan switch

`CONVERSATION_BATCH_PURGE_COALESCING_ENABLED` defaults on. The backend-sync
conversation deletion batch-purge consumer shares one resumable owner scan for a
sealed group of fresh obligations. `false`, `off`, `0` or `no` returns members to
legacy execution, preserving their per-conversation journals and legacy progress.
Task payloads and the reconciler protocol are unchanged. The workspace release
floor excludes older workers whose completion cannot fence a re-arm. For
emergency handback, roll out the switch off to all purge consumers. See the
[rollback and canary contract](../runbooks/conversation-purge-coalescing.md).

### Live conversation transcript and recap

The authenticated live conversation row may include `v3_recording_ids`. The phone matches those source IDs against its active capture before showing on-device transcript lines in the detail. When the server transcript covers a line's time interval, it replaces that local line.

Opening Summary requests the first eligible recap. Each subsequent five-minute interval of uninterrupted viewing can update the recap when there is new speech. Switching tabs, covering the detail or backgrounding the app resets the interval. An unchanged transcript reuses the displayed result.

A `GET /v1/conversations/{conversation_id}/summary/live-catchup/stream` requests a recap of the current projected speech. The server checks the exact live conversation, the caller's compute policy and the summary lease. The detail response may include `live_summary.structured` and `live_summary.summary_covers_through`. The timestamp identifies the last speech included in that recap. A strictly later append preserves the earlier preview. Correcting covered speech invalidates it. Final processing uses its own summary and coverage fields.

Live flushes on a v3 recording row skip the search-index sync: [change note](changes/2026-12-17-recording-flush-skips-search-sync.md).

## Oversized conversations

`CONVERSATION_HEADROOM_WRITES` defaults off. Roll out the readers first. With the switch on, the integration create-if-absent and summary claim transactions, v3 builder source patches and v3 on-open Notes patches target 32 KiB of parent headroom. Preexisting rows migrate only on a qualifying write. Indexed fields, exact claims, lease and delivery state remain inline. Conditional claims reread the stored revision to avoid publishing a hydrated client projection.

* Transcript promotion also requires the owner's existing v3 multipart admission. The transaction writes the original protected turns in authenticated, digest-addressed Firestore parts, the tracking fingerprint and the parent together. It skips lake pointers, recurring links, locked and backfill-bound rows. It creates no lake copy. An indivisible turn may occupy one encrypted child up to 896 KiB. The inline tail may encode an empty list. Other parts retain their 384 KiB target, with 2 MiB decoded per part and 16 MiB overall. Promotion of an inline transcript is capped at 2 MiB of child writes. Unsupported sizes fail atomically.
* `CONVERSATION_BINARY_EXTENSIONS` is an empty-by-default comma-separated list. Only admit opaque, unindexed top-level byte extensions with no raw consumers. Never list a domain field or a field with its own codec. A large compressible extension stays under its own key as a single-entry `_omi_binary_zlib_v1` map. Python restores it within a shared 1 MiB expansion limit. No production fields are admitted here.
* Verify the Python conversation detail, list, export, search, agent and v3 builder, Notes, delivery, edit, migration, retirement and erasure paths on every serving and rollback image. Verify Go standard owner detail and list, plus any raw readers or maintenance jobs for admitted fields. Enhanced Go projection remains outside the standard adapter's support. Block activation where a reader cannot resolve a manifest, including pre-multipart Python and old Go detail. Do not use the historical binary for rollback.
* Roll back by turning off headroom writes and keeping compatible readers. Do not rewrite parents, delete children or change retention. Existing conversation recursive erasure, v3 removal and account wipe cover the same child collection. Confirm full readback and erasure on an above-limit seed and both error-count windows after serving.
