# Speakers

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

## Explicit tags teach retained speaker voices

Manual speaker receipts and their durable jobs can enroll a vector-only voice
before the verified-audio teaching fallback. `SPEAKER_AUTO_ENROLL_ENABLED`
defaults on; false disables publication and reuse of this pool. Private-cloud
sync retention and `save_other_voice_profiles` are required at execution and
transactional publication. Sync-off tags do not create a durable roster.
Corrections, deletion and privacy opt-out still retract with the switch off.
Batch sync assignment also excludes user-deletion tombstones on still-live
rows. An input source proven user-deleted settles without text; otherwise a
refused donor re-plan preserves speech in a new conversation. Both advance
the owner's projection chain; account and generation fences remain
authoritative. Cascade DELETE takes its account gate before writing intent, so
a busy-gate 409 leaves no partial deletion. See
[batch projection ordering](../batch-pipeline-serving.md#bounded-merge-head-wait)
for the transactional settlement contract.
See [quality, privacy and release contract](../runbooks/speaker-auto-enroll.md).

## Recurring voice privacy scrub

A privacy opt-out commits consent, revokes indexed recurring profiles and records
pending transcript cleanup in the same transaction. The toggle skips empty indexes. Removing the last profile outside opt-out sets `speaker_recurring_revoked_links`
so the next opt-out can consume that marker and scrub remaining links once. Read and processing-write filters enforce revocation immediately.

Earlier writers stored an empty map both after successful cleanup and after
revocations that left transcript links. New writers store null when clearing
the last profile. Each scheduled tick spends up to five seconds of its 45-second
budget retiring up to 20 legacy maps under the account write fence. For owners
who still allow retention it sets the revoked-links marker for a future opt-out.
For withdrawn consent it queues one resumable scrub unless work is already
pending. A previously cleaned legacy account can therefore get one redundant
scan. A retry preserves the current cursor. The zero-budget switch also stops
legacy discovery.
Synchronous voice profile settings still attempt cleanup inline. If that cleanup
fails after the commit, a retry or scheduled sweep can pick up the persisted job.

`POST /v1/users/private-cloud-sync` gives the consent transaction up to 20 seconds
from request start. An unavailable or expired write returns
`503 privacy_write_unavailable` with `Retry-After: 1`. With cleanup deferral
enabled the success response follows the consent commit without waiting for a
transcript scan. Content-free phase logs carry a request trace ID, elapsed time
and page and document counts.

The production `recurring-voice-privacy-scrub` Scheduler job invokes the
OIDC-protected sweep on `backend-sync-backfill` once a minute. A tick has a 45-second
budget. It pages past fenced owners, advances only through confirmed conversation
writes and saves the cursor only for the job it read. The Firestore deletion
fence still governs every transcript write and cursor update.

`PRIVACY_SCRUB_BUDGET_SECONDS` defaults to 15 seconds per owner's scheduled
transcript scan, excluding checkpoint time, and is capped at 41 seconds.
Only after legacy migration, set `0` on both services to restore inline cleanup
and pause scheduled scans. Pending jobs remain retryable.
See [rollout and rollback](changes/2026-12-15-recurring-voice-privacy-scrub.md).

## Same-provider speaker scope preservation and successor replay deduplication

During live `/v4/listen` sessions on flaky connections, mid-session reconnects to the same STT provider retain the session's active `SpeakerProviderEpoch` and connection scope across successor sockets (`same_provider=True`). This guarantees that `ConversationSpeakerIdAllocator` preserves mapped speaker numbers (e.g. SPEAKER_0, SPEAKER_1) across reconnects without renumbering speakers. Successor replay duplicates and straddling segments are deduplicated against the session timeline's `last_end` in the session callback, while successor windowed sockets count stream seconds from their own 0.0 boundary without premature `last_emitted_end` truncation.

Persisted scoped IDs outrank later identity hints. Known-person ID reuse applies
only to new legacy `sync:` scopes; `final:batch:` units retain the acoustic
registry's link or abstention, and carried labels never authorize reuse.
Anonymous live windows join only within one persisted voice; anonymous replay
removal also requires compatible duration and an unambiguous occurrence. These
lexical checks never rewrite capture clocks or prove audio recovery.

## 4. Speaker ID Lifecycle (2-Session Flow)

A manually taught voice is available after a usable embedding is stored and
profiles are refreshed at a new conversation boundary. The user's own voice is also identified via their speech
profile embedding (loaded at session start alongside person embeddings).

```mermaid
sequenceDiagram
    participant Client
    participant Backend as Backend
    participant Pusher
    participant EmbeddingAPI as Embedding API (wespeaker)
    participant GCS as Google Cloud Storage
    participant Firestore

    Note over Client: SESSION 1: Assign Speaker

    Client->>Backend: Stream audio (speech segments)
    Backend-->>Client: Transcript segments with speaker labels
    Client->>Backend: PATCH /v1/conversations/{id}/segments/assign-bulk {segment_ids, assign_type, value}
    Backend->>Firestore: Persist MANUAL decisions and generation atomically
    Backend-->>Client: Acknowledge saved assignment
    Client->>Backend: speaker_assigned notification with acknowledged segment_ids
    Note over Client: assign_type: "not_a_person" (media exclusion) sends no person_id<br/>and must never queue a voice sample
    Backend->>Backend: Validate receipt and queue best-effort sample (opcode 105)
    Backend->>Pusher: Forward speaker sample request

    Note over Pusher: SPEAKER_SAMPLE_MIN_AGE = 120s<br/>SPEAKER_SAMPLE_PROCESS_INTERVAL = 15s

    loop Speaker sample queue (every 15s)
        Pusher->>Pusher: Check if sample age >= 120s
    end

    Pusher->>EmbeddingAPI: POST /v1/speakers/extract (audio bytes)
    EmbeddingAPI-->>Pusher: 256-d embedding vector
    Pusher->>Firestore: Store vector in person.speaker_embedding; sample paths in speech_samples[]

    Note over Client: SESSION 2: Auto-Label

    Client->>Backend: WS connect
    Backend->>Firestore: Load profiles (session start and next conversation boundary)
    Backend->>GCS: Load user speech profile WAV (if exists)
    Backend->>EmbeddingAPI: Extract user embedding from profile audio
    Note over Backend: Cache user embedding as 'user' sentinel
    Client->>Backend: Stream audio
    Backend->>EmbeddingAPI: Extract embedding from current speech
    EmbeddingAPI-->>Backend: 256-d embedding
    Backend->>Backend: Cosine distance vs cached embeddings (persons + user)
    Note over Backend: Match if distance <= 0.65 and runner-up margin >= 0.10; live evidence >= 5s, up to 3 clips
    alt Match is user's own voice
        Backend->>Backend: Set is_user=True on segments via speaker_to_person_map
    else Match is known person
        Backend-->>Client: {type: "speaker_label_suggestion", speaker_id, person_id, person_name, segment_id}
    else No enrolled voiceprint matches
        Backend->>Firestore: Persist speaker_identity_status=no_match
    end
```

All three REST assignment forms use `database.conversations.assign_conversation_speaker`.
It persists manual overrides/defaults, invalidates contributing profiles, and clears
client projections atomically; live/sync writers overlay decisions, keep unseen
appends, and identify merged-away segments. When a sync bridge retires an ID already
open on a client, its tombstone is followed on detail reads. Manually curated
conversations are never sync bridge donors, and a same-stream rollover carries the
active scope's winning manual decisions as `source:'carried'` generation-1 entries.
Assignment follows the same owner-scoped redirect inside its transaction. A donor speaker number is translated through its
stable segment IDs before updating the survivor, because bridge allocation
can give that number to another voice. A missing or user-deleted survivor
remains a 404; missing selected segments fail instead of labeling another
speaker. The returned conversation carries the survivor ID for client refresh.

Manual assignments normally commit bounded person/owner teaching jobs beside the receipt. The ledger (`database/speaker_learning_jobs.py`) caps 32 jobs,
200 segment ids, 256 KiB of serialized document, five attempts, two-minute leases and seven-day eligibility. Preparation/staging failures omit bookkeeping;
confirmed aborts involving bookkeeping get one fresh label-only transaction that recomputes current authority, evidence and owner retraction. Ambiguous commit
failures propagate. Immediate teaching remains fail-open. Person reads reconcile each ledger once per request; live sample rates persist; missing ledgers lazily
admit receipted legacy work once. Manual attempts claim their newest matching job; audio publish/finalization/sync/reprocess run ≤5 jobs per 45 s pass with
30/120/600/3600 s backoff, no timers/scheduler. Authority/quality fences stay unchanged; `omi_speaker_learning_jobs_total` reports queued/retried/stored/terminal.
Only runnable authorized work is `pending`; other failures stay `unknown`. Expiry needs later access; clients still collapse unknown/timeout into more-speech.

Legacy person teaching, owner confirmations and speaker-tag preview clips use `utils/speaker_audio.py` through one shared pure gate in `utils/conversations/audio_placement.py`:
strict `locate` requires a real `started_at` and trusts only a fully validating v2 manifest or a `sync:`-scoped contributor union covering the window; other clocks answer
`untrusted_clock` and may cut provisional candidates (a legacy preview can still seed from `created_at`) only behind the mandatory transcript verification, while `unplaced`,
`invalid_window` and `missing_origin` refuse. Because legacy provider and stored-audio clocks may differ, flagged-off `SPEAKER_TEACHING_TEXT_PLACEMENT` adds a text-anchored
re-cut on `text_mismatch` alone — person teaching only when exactly one fully decoded ≥10 s interval failed, owner on the existing ≥5 s clip — searching ±10 s (≤32 s of audio),
one STT pass plus one final verification (≤44 audio-seconds under a shared 30 s STT deadline that suppresses internal provider retries), and refusing ambiguous or
segment-granular word times. Main's manifest timestamp selection is retained. Authoritative spans use strict sample placement: newest selected blobs fill positions first, earlier
overlaps fill holes, and gaps/truncation always reject. No padding or rounding tolerance is permitted in this policy. Filename-only chunks and unverified legacy/live batches use
main's exact merger and trim for the selected window, preserving its samples and format priority. These clips are labelled `compatibility/uncertain_timing`, never proven `covered`.
Pooled teaching skips unavailable windows and includes only their contributors. The 10 s floor, text-containment (0.9), dominant-speaker (0.7), embedding and voiceprint
publication gates are unchanged. Existing voiceprints survive rejected attempts. No entitlement or deployed flag setting changes; future manual merges rebase segments from source wall-clock origins.

One session shares listing and decoded cache across all legacy pooled windows.
Both policies have identical limits: 32 actual download attempts including SDK
transient retries, 64 MiB reserved transfer bytes including failed attempts,
and a 30 s admission deadline. There is no budget escape. Exhaustion returns
no clip with `download_limit`. The SDK default transient predicate/backoff
retries each leaf with the remaining timeout; transient errors are never
negative-cached. Only missing objects and decode failures are negative-cached.
Downloads use the existing 32-slot semaphore and bounded byte ranges; unknown
sizes that reach the byte allowance reject rather than decode a partial object.
Listing is capped at 10,000 objects, 1,000 per page; each page has a 1 s request
and retry timeout. The deadline is checked while iterating and after decoding.
The 30 s value bounds admission, not preemption of a running SDK request or
native decode. A final listing request/retry can overrun it by up to 2 s;
CPU decode and transport scheduling cannot be assigned a strict wall-time
upper bound by this synchronous API. No elapsed-time latency was measured.
Person teaching retains 30 s / 12 windows and one embedding; the default-off text-placement path alone can add its bounded search and re-verification.

`omi_speaker_clip_coverage_total` uses bounded `outcome`, `reason` and `caller`
labels: `complete`, `gap`, `uncertain_timing`, `download_limit`, `decode_failed`,
`download_failed`, `missing_blob`, `invalid_window`; callers are `teaching`,
`owner_confirmation`, `preview`, `unknown`. No user content enters labels.

Owner display names share `database.auth.get_user_name`: Firebase display name,
Firestore `name`, then an explicit identity bullet on the first line of
`ai_user_profile.profile_text`. Only the first name is displayed; unknown-name
labels retain their caller defaults. Transcript prompts, chat prompts, API speaker
labels, and live/sync owner embedding caches use this resolution. Live matching
loads a stored owner embedding even when `speech_profile.wav` is absent; audio
recovery still requires that file. Matching evidence and distance margins are
unchanged. Text introductions matching the owner's first name (casefolded), or
English stopwords including "because" and "googling", cannot mint a person.
A detected name keeps its transcribed casing after the first letter ("McDonald",
not "Mcdonald"), because live and sync find people by exact name.
Existing people and stored conversation labels are not backfilled.
A detected or typed name resolves an existing active person by exact name first,
then ignoring case and repeated spaces, so "Alice" finds a person saved as "alice"
instead of minting a second one.

Introduced names keep their diacritics: Latin-script patterns accept accented
letters ("José", "Łukasz", "Đức") and Russian accepts Ё/ё, but the name must
still start with a capital letter.

People's `voice_readiness` is derived from stored evidence: `ready` requires
verified v3 samples and a finite nonzero vector; `saved_sample_awaiting_embedding`
means audio exists but processing is still needed, not that a job is running;
`not_learned` means no samples; missing/legacy/malformed evidence is `unknown`.
Live v3 embedding recovery remains available. Offline matching pools distinct speaker intervals, longest first, into at most
three balanced WAVs of at most 10 seconds each. Short turns concatenate without
intervening silence; overlapping frames count once. Multiple queries use live's
normalized mean embedding and unchanged 0.65 threshold / 0.10 margin. The batch
floor stays at one second **total**, not live's five-second waiting policy.
Longest-segment speaker ordering and post-comparison person dedup stay intact.
The sync pipeline and pusher shadow pass share these speaker identity helpers in
`utils/sync/speaker_identity.py`; the pusher must not import the sync pipeline's local VAD stack.
`speaker_id_decision` keeps the legacy fields (`clip_seconds` is the longest
segment, historically capped at 10 seconds during extraction) and adds `segments`,
`clips`, actual `evidence_seconds`, distinct `available_seconds`, `failed_clips`,
`outcome`, and `evidence_policy=pooled_v1`. `omi_sync_speaker_decisions_total` has
only a bounded outcome label, including `insufficient_evidence`, `audio_error`,
and `embedding_error`; no evidence is silently skipped once matching is configured.

Accepted sync voice labels carry `speaker_match_source=sync_embedding` inside the
existing protected transcript payload. This is observational provenance, never
teaching or access authority. The manual assignment transaction clears it even on
confirmation; only after commit does `speaker_id_review` log the first manual
review and `omi_sync_speaker_reviewed_segments_total{outcome="confirmed|corrected"}`
count it. Retries see cleared provenance, and locked/deleted or failed writes emit
nothing. Manual receipt overlays also clear stale automatic provenance. Legacy and
text-only labels have unknown origin and are excluded. Metrics contain no IDs;
review logs contain the user UID and bounded conversation/segment digests.
This is a **segment-weighted, self-selected correction proxy**, not a
false-accept rate: unreviewed labels have unknown correctness, crash-after-commit
can lose events, and clients that replace metadata can reduce coverage. See
[sync speaker evidence](../sync_speaker_evidence.md) for the measured baseline and
qualification experiment.
Offline sync on Cloud Run calls the same Embedding API through
`HOSTED_SPEAKER_EMBEDDING_API_URL`. That binding must be the diarizer
reachable internal HTTP endpoint used by GKE backend-listen and pusher — not the
in-cluster `*.svc.cluster.local` URL that only in-cluster Parakeet can reach.
The optional [shared model Gateway](../../charts/internal-gateway/README.md) adds
`/diarizer`, `/diarizer-batch`, `/parakeet`, `/vad` and `/nllb` routes through
separate Services while preserving existing Ingresses. This chart change leaves
caller URLs unchanged; the lead switches one service at a time, including every
speaker-ID host together. VAD requires the full `/vad/v1/vad` URL. Batch uses its
own isolated release and `/diarizer-batch/v2/diarization`; Parakeet WebSocket and
window paths retain their base prefix through the rewrite.

`is_user` remains the compatibility projection, while
`speaker_identity_status` preserves its evidence state: `user`, `not_user`,
`no_match`, or `unknown`. A failed enrollment match is `no_match`, not a
confident `not_user`; downstream identity-sensitive consumers must keep those
states distinct.

Parakeet embedding diarization does not use the enrollment threshold. Short
in-session clips use a clustering cosine-distance threshold of `0.60`, while
voiceprint acceptance uses `0.65` with a `0.10` runner-up margin. Clustering creates at most eight
centroids per stream. After the cap, a miss is merged into its nearest
centroid; the merge is reported as a degraded fallback (`omi_fallback_total`,
`reason=capacity_full`, or a log line in the standalone Parakeet image) and
the miss does not update that centroid's running mean, so a capped speaker
cannot drag another speaker's centroid away. The segment is never dropped and
no overflow speaker ID is invented. Backend-side defaults use
`SPEAKER_CLUSTERING_THRESHOLD` / `SPEAKER_CLUSTERING_MAX_SPEAKERS`; the
Parakeet service uses the `PARAKEET_`-prefixed equivalents.

### 4.1 Speaker tag prompts ("Was this you?" / "Who is this?")

`routers/speaker_tag_prompts.py` serves a small daily set from completed,
unlocked conversations started in the last **48 hours** with stored audio.
`owner_check` is free on every plan and asks only **Was this you? — Yes / No /
Skip**. `confirm_person` and `identify` remain paid automatic non-owner naming
cards; manually naming a voice through the tag sheet remains free.

Owner cards require `GET /v1/speaker-tag-prompts?owner_excerpt=true`. The updated
Flutter client declares that capability; default false withholds owner cards from
older clients. Existing voice-profile settings still gate prompts. There is no
server rollout environment flag: client capability is the enablement boundary.
Legacy owner answers without excerpt evidence reject with 409 rather than assign
a whole speaker. Paid cards keep their existing protocol.

Owner selection loads only the enrolled owner's print. It embeds complete,
placed, source-consistent 5–10 second constituent windows (at most 16 per
conversation, inside the existing 8 second list budget), pools each scoped voice,
and chooses the group whose cosine owner distance is closest to .50. It plays
the constituent closest to that centroid. Current diagnostic score rows use
`min_constituent_v1`, so they do not substitute for pooled evidence. Labels never
rank a question. No enrollment, incomplete evidence, long segments requiring a
crop, mixed capture/source windows or overlapping unselected audio mean no owner
card. No threshold or voice model changes.

Prompt constituent vectors use a separate owner-encrypted private evidence object
`audio/{uid}/{conversation_id}/owner-prompt-embeddings.v1.enc`, not generic Redis
JSON. It holds at most 16 PCM-digest entries (4096 dimensions each), usable for
12 hours, with a 2 MiB serialized cap. Uploads use the existing owner storage
write fence; conversation audio and account storage purges remove the object.
It does not overwrite the post-resolution owner-evidence cache.
Ordinary conversation deletion also purges this derived object immediately after
the durable deletion intent, independent of the primary-audio cascade policy.
Fill checks that intent and source existence before and after upload; a late fill
or unconfirmed post-write check removes the object rather than leaving an orphan.

At most four cards, two per conversation and two owner cards per daily set remain;
**at most one owner card can ever be issued per conversation**. Issuance claims
`owner_confirmation_prompt` atomically on that conversation. This durable quota
survives Skip, refresh, concurrent list requests and the seven-day answered-ID
retention; a lost list response can consume the opportunity. Deleted or merged
cards are not retargeted. Existing shown/dismissed cooldowns remain.

The server stores the selected segment IDs, exact complete bounds, speaker scope,
capture run, receipt generation, roster/audio fingerprint, PCM digest and every
selected segment's baseline owner/person/status label. The
clip request carries `prompt_id` and `evidence_id`, must use those exact bounds,
and stamps delivery only when the bytes match selection. Flutter enables Yes/No
after complete playback; Skip needs no playback. The server can prove delivery,
not human listening. It validates the current binding inside the assignment
transaction, so regrouping, deletion, locking, audio replacement, receipt changes
or a consumed card reject atomically with 409. Yes/No pass `segment_ids` and
`segment_only=True` through the shared manual receipt/effects path. No creates
only an excerpt-local `not_me` rejection, without a name or print; existing
non-owner labels in that excerpt are preserved. Answers return
only changed IDs for client reconciliation, never all equal speaker numbers.

Explicit segment-only owner decisions do not reserve the owner conversation-wide
or become a whole-voice anchor/rejection in listen, sync or post resolution.
Legacy whole-voice Me receipts retain their reservation. Owner-card decisions
set `use_for_speech_training=False`; even a matching legacy `card_generation`
cannot override that opt-out on segment-only receipts. Enrollment remains a
separate explicit-consent tag/enrollment action with its existing purity gates.

Desktop coverage is retained for the two-channel path: `channels>=2` uses mic
channel 0x01 as owner and system/remote channel 0x02 as non-owner through receiver
callbacks and transcript persistence. Mono desktop source alone grants no owner
identity. Shared microphones, echo and someone else at the mic remain risks;
no incremental desktop lift or fleet coverage is claimed.

Before offering a prompt, selection checks the exact clip window against v2
validated chunk spans or conservative legacy `audio_files` bounds. Legacy file
durations are estimates; the padded `conversation_audio.spans` playback length
is never treated as proof of recorded speech. The top four eligible candidates
are cut and transcribed; the resulting words must match the overlapping
single-speaker transcript through `verify_and_transcribe_sample`. A failed or
unavailable verification removes that candidate. Verdicts are cached for 12 h
under a hash of the owner, conversation, window, expected text, language and
audio manifest; a positive verdict also records the decoded clip digest, so a
same-timestamp blob replacement must verify again. Transient failures cache
for 5 min. The clip endpoint repeats
the coverage check and requires the same content verdict before returning WAV.
This applies to legacy live and merged sync rows as well as v2 rows.

Pacing is server-owned: `POST /shown` starts a 20 h cooldown, three unanswered
sets in a row (`POST /dismiss`) back off to 7 days, and an empty scan is cached
for 2 h so repeated app opens do not rescan 30 conversations.

Answers and the transcript tag sheet share `assign_conversation_speaker`; `POST /v1/conversations/{id}/speakers/{speaker_id}/reject`
writes that same ledger (optionally per `segment_ids`). These routes preserve plain
string/integer IDs; only invalid Firestore document shapes fail before storage.
`someone_else` with a `person_id`/`name` labels that person on paid naming
cards. Their negative answers write `rejection: {kind, person_id}` on the receipt decision —
`not_person` earns `AUTO_CORRECTED` once per conversation, `not_a_person`
stores an ignored-voice marker (`ignored_voices`, newest 200) — and the voice is
filtered from live matching, resolution, and prompt selection until a newer
positive decision wins. The live capture sheet's media exclusion
(`PATCH /v1/conversations/{id}/segments/assign-bulk` with
`assign_type: "not_a_person"`) writes the same receipt decision and the same
ignored-voice marker (fenced by the assignment generation), never queues a
voice sample, and stays reversible: a later person/user assignment replaces it.
Marker reconciliation is shared by every writer (`utils/ignored_voice_markers.py`):
the live sheet, the reject route, and card answers all record and retire through
the same helpers, retirement is fenced by the assignment generation (a delayed
older clear cannot remove a newer decision's marker), and a post-commit marker
persistence failure fails open with shared fallback telemetry
(`omi_fallback_total{component="speaker_assignments"}`).
A segment's `speaker_label_source` projects provenance:
`manual`/`carried` under a winning decision, `auto` for match-only evidence.
The `Conversation` payload carries `excluded_speakers`: the receipt's
still-winning whole-voice `not_a_person` voices (`models/speaker_exclusion.py`,
the same walker the marker helpers use). Clients reconcile live exclusions
against it rather than against label projections: a range-only positive is
`segment_only` and leaves the exclusion standing, while a selected-segment
bulk assign retires it even though only its segments project a manual label —
identical projections the receipt alone distinguishes. Absent (`null`) on
conversations with no manual speaker decision — never otherwise: a receipt
whose exclusions were all superseded projects an authoritative empty list so
clients distinguish "no exclusions" from "server without the projection", and
it is never part of the integration contract.

The same transaction keeps each person's `label_evidence` tally
(`models/person_confidence.py`, `utils/person_evidence.py`): hand labels, card confirms and picks,
hand-confirmed automatic matches, and corrections of an automatic match to that
person, each counted once per conversation. `GET /v1/users/people` derives the
person's `confidence` band (confirmed / likely / unverified) and reasons from it;
automatic matches alone never raise the band. `scripts/backfill_person_label_evidence.py`
seeds the tally from existing receipts (dry run by default, resumable, idempotent).

**Pinned-speaker prior** (`PINNED_SPEAKER_PRIOR_ENABLED`, default on; only false/off/0 stops it). People
can be pinned (`PATCH /v1/users/people/{person_id}/pinned`). With the flag on,
live (`routers/listen/speakers.py`) and sync (`utils/sync/speaker_identity.py`)
matching record up to three `voice_candidates` (close / possible / weak) on
unlabeled segments, and a rejected decision whose best candidate is pinned and
within 0.05 above the threshold (margin met) or 0.04 short of the margin (under
the threshold) is flagged `suggest`. Live emits it as a suggestion event; selection
turns it into an "Is this <name>?" prompt and ranks "Who is this?" candidates by
voice match, pinned first within a level. Auto-label threshold and margin never change. Voice learning stays behind existing gates:

- **Other people**: `extract_speaker_samples` (unchanged quality gates) — and
  that function now returns early when the user turned off
  `users/{uid}.save_other_voice_profiles` (default on). Every teaching path (tag
  sheet, tag prompts, live socket) reaches it, so the switch is enforced once.
- **Owner** (explicit-consent `is_user` tag-sheet assignment or enrollment;
  excerpt owner checks do not teach): the
  confirmed clip is the longest clean same-voice run, 5-10 s of distinct owner
  speech, passing `verify_and_transcribe_sample`; its embedding pools into
  `users/{uid}.speaker_embedding` as the normalized mean of the enrollment
  voiceprint (`speaker_embedding_base`, refreshed when another writer replaced
  `speaker_embedding` after the last pooling) plus the last 5 confirmations.

`GET /v1/speaker-tag-prompts/clip` streams at most 12 s of the user's own stored
audio as WAV (`speaker_tag_prompts:clip` rate limit). Instrumentation is
privacy-safe: Prometheus `omi_speaker_tag_prompt_{requests,served,skipped,sets,answers,
quality,voice_samples}_total` and `omi_voice_profile_setting_changes_total`
carry only closed-enum labels. `omi_owner_confirmation_events_total` counts
`shown|yes|no|skip|stale_rejected`, without identifiers or content. `quality` turns answers into precision
(`owner_auto_confirmed|rejected`, `person_auto_confirmed|corrected`) and recall
(`owner_missed`, `person_missed_known`) observations — biased toward what was
asked, so compare trends per kind rather than reading absolute accuracy.

Mixed-baseline excerpts are classified independently of segment order and emit
`owner_mixed_yes|owner_mixed_no`; their denominator is one answered mixed excerpt,
not segments or speech seconds. They do not increment uniform precision/recall
outcomes. The released response enum stays `unknown_voice` for these answers;
Skip stays `skipped`. Binary owner answers to uniformly named non-owner excerpts
observe owner misses/non-owner abstentions, not that person's naming precision.

The updated client reports the current visible question, once per card; subsequent owner cards
use `set_shown=false` to retain the original set cooldown and set-count semantics. Unbound
owner cards from an older backend are withheld by the client. Visibility stamps
the exact issued prompt/evidence/segment identity once, even if Yes/No/Skip
committed first and changed the transcript fingerprint. This bookkeeping never
clears the consumed marker or restores playback/answer/issuance authority.

### Paid access during speaker browsing

Empty-query speaker search (`speaker_id=user` for Me, or an owned person ID)
uses the bounded snapshot-cursor conversation scan. Speaker/discard predicates
run before a request-scoped `PaidLockRecovery` admits historical locked matches;
otherwise the search helper would discard them before recovery could run.
The same fresh active-paid/ordinary-allowance policy owns both selection and
durable access-only writes. BYOK/reviewer overrides cannot authorize recovery,
and `processing_deferred` backlogs retain their explicit processing choice.

Only the selected response page is unlocked through `update_conversation` under
the account write fence, before redaction/serialization. Skipped pages, unrelated
speakers and pagination lookahead are never rewritten. Existing scan/document
caps, date filters and truncation headers remain unchanged. Free/inactive/
exhausted matches stay hidden, including in pagination. Authority/persistence
failures return retryable 503; no transcription, summaries or billing is started.
Unlocked or unrelated rows add no entitlement dependency. This boundary is shared
with the list/detail/keyword recovery work in #22031, not a second plan policy.

Verification and rollout checklist:

- [x] First-action HTTP browse for Me and a named person; subsequent detail and
  a new client lifetime read the durable access patch and original content.
- [x] Denial, unknown authority, failed-write retry, deferred backlog, bounded
  page-only writes and truncation regressions exercise production behavior.
- [ ] Merge/release and privately verify the affected account before closing
  #20590. Local fixtures do not establish production entitlement or recovery.

### Attempt-scoped People spelling hints

`people_scan_dedupe` (default 0) permits only opted-in spelling-hint readers to reuse raw
People within one locked sync task attempt. `routers/sync.py` opens `people_scan_attempt()`
beside the historical-memory scope; retry, cancellation and scope exit discard the memo.
`known_spellings._people_spellings` opts in with its existing 200-document cap.
`vocabulary._sources` remains live: it belongs to listen, outside the sync attempt.
`get_people` and `find_person_by_name` remain live authority reads.

Every People mutation atomically increments `users/{uid}/people_meta/generation.generation`
with `Increment(1)` and `merge=True`, even with the reader lever off. This includes creation,
rename/dismiss/delete, speech samples and profiles, pinning, speaker learning and its job
ledger, auto-enrollment publication/retraction/privacy/revocation, manual-assignment evidence,
chat edits/undo, Review edits/undo/redo, evidence backfill and recursive account-wipe batches.
Account wipe removes the content-free generation head after all source deletions.

A fill captures the generation before scanning. Each memo hit performs exactly one generation
lookup; only an unchanged `(counter, document update_time)` permits reuse. A changed or
unavailable generation reads People live. Missing/malformed metadata never admits a memo,
so existing users first become eligible after a People write; deletion/recreation of metadata
cannot revive an old snapshot. Generation-read errors emit the shared fallback telemetry.
Existing in-process write, live-authority-read, client-identity, memory-size and scope fences
remain in place. The single generation read has the ordinary write-then-read race bound;
there is no TTL-based cross-request staleness window.

The counter costs one extra atomic write per People mutation (one per recursive delete batch).
For N repeated scans of P documents, unchanged-generation reads are P + N instead of N × P;
this does not claim the 11–16M/day authority-scan pool, which remains live. Enablement requires
all writer processes/operator tools to serve this protocol first; mixed old-writer releases
are unsafe for memo reuse. This change leaves the lever at 0 for a separate serve/soak/ramp review.

### People-stats aggregate cache

`GET /v1/users/people?include_stats=true` aggregates the newest conversations (locked/discarded excluded, `started_at` else `created_at`, per-segment `person_id`/`start`/`end`/`speaker_match_source`) into one `person_id -> {conversation_count, last_heard_at, talk_seconds, auto_conversation_count}` map per call. `database.people_stats_cache` caches only that map — Person rows and signed speech-sample URLs stay fresh reads. Entries live at `users/{uid}/people_stats/v1/{generation}/{scan_cap}` in the generic Redis cache (60 s TTL, 262144-byte serialized cap on read and write; oversize/corrupt/nonfinite payloads are misses). A per-uid generation token at `people_stats:v1:{uid}:generation` (86400 s TTL, fetch-or-create via `SET NX`) namespaces every entry: a writer-side bump retires all outstanding entries at once, so the 60 s entry TTL is only a safety cap for a failed invalidation — normal writes invalidate immediately. `collect_people_stats` resolves generation and entry before consuming the scan iterator, so a hit performs zero Firestore reads; it re-checks the generation before writing. If invalidation happens after that check, a fill may still be written under the retired key, which is unreachable. A `ListReadBudget`-truncated scan is never stored — only a full capped pass is cached. For N repeat loads within one unchanged 60 s generation, one capped scan serves all N: a fully populated first scan means a hit avoids all 1000 conversation reads (raw reads can reach 2000 because tombstones and invisible rows consume the document budget without yielding). Every operation fails open to the uncached scan; generation and invalidation failures log uid + error type and count `other`/`cached`->`uncached`/`connection_lost`/`recovered`.

Durable mutation boundaries bump the generation outside the Firestore transaction, before best-effort search-index observers: conversation lifecycle upsert/persist/create, `update_conversation`, delete, status transition/claim, discard/restore, `finished_at`, manual speaker assignment, segment rewrites (manual, inferred, streaming), sync assignment, per-batch unlocks, smart-merge absorption, empty-generation cleanup, and finalization intent creation (which accepts snapshot-bound extra updates). Failure terminals that newly discard a row now invalidate after commit as well. Intentionally not hooked: kept deadletter/orphan/BYOK completions that only touch status/title on an already-counted row, first-open obligation patches (folder/apps), sync-bridge/listen-continuation/recording-session marker writes, text/summary/events/photos/translation-only helpers, person CRUD/renaming/pinning/evidence (presentation reads stay fresh), and speech-sample signed URLs. A writer that changes visibility, timestamps, segments, attribution, or delete/merge state must hook in; without one the stale map is evicted only by the 60 s entry TTL.

Hard deletion invalidates the People cache immediately after the parent document is deleted, before proactivity source cleanup. A cleanup failure must not leave the committed deletion hidden behind a stale aggregate.

### Transactional manual-speaker boundaries

Live capture passes fresh, unmerged STT segments to `update_conversation_segments(live_segments=...)`.
The transaction reads the current transcript and manual receipt, then merges only
its tail and the fresh batch, after applying the receipt to both so compared
provenance is post-decision. Every attempt also rebuilds the
`live_transcript_replay_receipt` commit buckets from the document — never from
caller state — so a retry after a lost acknowledgement cannot merge the same
words twice; a present-but-malformed receipt fails the transaction closed
without writing. Each absorbing commit appends its absorbed IDs as one bucket
of at most 128, retaining only the newest two buckets, and the receipt is
rewritten only when a merge absorbs new
IDs. A segment covered by a selected-ID decision blocks all
concatenation and partial sentence transfer. A speaker-wide default is a boundary:
that speaker's segments only append to each other in chronological order (no sentence
repair, no late arrivals), and never exchange words with another speaker. Clears,
training opt-outs, and legacy receipts receive identical protection.
Inference updates may change identity fields, but the current manual receipt wins.
The accepted transcript and `LiveTranscriptMerge` deletion delta return together;
only committed IDs drive live updates and `SegmentsDeletedEvent`.

Recording renames join only the exact `(speaker_id_scope, canonical stream_speaker)`
voice accepted by the existing carry collector. `PATCH /v1/episodes/{episode_id}/assign-speaker`
fans out to episode members in either direction; `PATCH /v1/conversations/{id}/recording-speakers`
is available outside episode admission and discovers same-scope conversations within the UID
when there is no episode, using a bounded `recording_speaker_scopes` array query rather
than a UID-wide transcript scan; bounded origin/session queries supplement legacy discovery.
Transcript writes stamp the index before encryption. Complete coverage also requires every
member's `recording_speaker_scopes_at_creation: true` proof; only absent-document creation
sets it. Later repairs cannot certify unseen generations. Excluded members or failed saves
make coverage partial; mobile then names only the available conversations. Budgets of 64
members, 10,000 lines and 30 scopes bound each request: a recording over them offers only the
open conversation (partial); an over-budget selection or open conversation fails with 413 before
writes. Transactions recheck visibility.
Each member commits its own receipt after whole-request prevalidation and a transactional
voice fence. The response reports successes and failures per member, so mobile rolls back
only failed members after a late conflict. Identical recording retries are read-only and
create no receipt generation or learning job. The default-on
`RECORDING_SPEAKER_RENAME_ENABLED` switch reports disabled when off; new mobile falls back
to the old explicit-ID single-conversation assignment routes on disabled or 404. Off also restores
previous-member rollover carry. `manual_speaker_assignments.voices` stores
scoped voice defaults with `decided_at`; selected-line decisions remain segment receipts.
Whole-voice expansion skips lines named to another person or the wearer unless the request selected
them or a line with that label; it then writes no voice default. An optional `tapped_line`
(`conversation_id`, `segment_id`, one of the selected lines) narrows "selected" to that line alone.
Unscoped rows retain conversation-local behavior, including deterministic legacy segment IDs.
An encrypted UID-owned scope decision map supplies the latest voice decision at rollover,
including when that voice is absent from the preceding member. An unavailable or malformed
map emits fallback telemetry and uses the preceding member's incumbent carry receipt.

Translation and inference flushes use `segment_update_fields`: they can update
existing IDs but cannot restore retired IDs or replace speech text/timestamps.
Both lifecycle processor writers reapply the current receipt before committing.
The processor also reads and applies that receipt to its in-memory transcript
before building the summary prompt, including when audio-based speaker resolution
is unavailable. During a mobile labeling pass, Done or detail-page exit schedules
one summary regeneration after pending saves. The four-second debounce remains
for callers outside an explicit pass. A new edit supersedes an in-flight summary
response and leaves one trailing regeneration. The transcript remains visible and
editable behind a quiet progress indicator. Saves still in flight keep their conversation ID and regenerate once
after the final successful acknowledgement, even if the detail page was disposed.
The reprocess response carries `X-Omi-Speaker-Receipt-Summary: 1` only after
the processor successfully reads and applies the manual receipt (including a
confirmed empty receipt); a failed receipt read or application sends no header.
Without it, the detail page keeps the explicit retry action. Processor content
freshness for non-sync rows remains a separate limitation.
Protection migration re-encodes the receipt and transcript in one per-document
transaction; the stored level outranks a live caller's cached hint.

REST-to-listen cache invalidation remains deferred. A label changed elsewhere may
remain visually stale until the client reloads, a socket wake occurs, or an
accepted update covers that segment. The 30-second cache refresh alone does not
force a historical segment to be delivered again. The transactional merge remains protected
through that interval; the stale cache never authorizes changing labeled spans.

### S1 capture evidence

Capture evidence is always produced and accepted on backend and mobile
(graduated 2026-10-20). macOS sends no stable-artifact evidence; its unused
env-gated producer was removed. The phone WAL allocates a frame ordinal once before either delivery. The
client sends a `capture_evidence_frame` JSON control record immediately before
the corresponding `/v4/listen` binary frame. Version 1 carries
`capture_root` (UUID), `clock_epoch` (nonnegative integer), `source_frame`
(nonnegative integer) and `byte_length`. The authenticated listen socket checks
the next binary frame length and records a bounded frame-to-decoded-sample map
in its existing transcript write. Unpaired, malformed and multi-channel frames
remain unknown; wall time never becomes a source key.

Safety WAL uploads may send the internal `X-Omi-Capture-Evidence` JSON header:
`{"version":1,"files":[{"name":"...bin","capture_root":"<uuid>","clock_epoch":0,"source_frame_start":0,"frame_count":100,"rate_hz":16000,"codec":"pcm16","channel":"mono"}]}`.
The header is optional and limited to 4 KiB/20 files. The signed-in account
scopes the claim; the server validates file names, frame counts, decoded sample
rate and mono channel against the uploaded bytes. Its existing pre-VAD job
update records verified ranges. A VAD derivative retains its original WAV
sample offset, and each STT span maps to original WAL frame plus within-frame
offset. Assignment combines bounded receipts from every contributing track;
overflow or an unsupported transform marks coverage incomplete or unknown.
From-segments accepts a bounded list of original desktop local segment IDs and
millisecond-relative positions before the client merges/compacts them. This is
stable local-artifact lineage, not proof of source-audio or cross-device clock
alignment. Fixed-label
counters report receipt attempts.
No new Firestore operations, authoritative replay suppression, scene grouping
or effects are introduced by this stage. Exact mixed-channel audio and legacy
uploads remain unsupported.

Committed capture coverage is always enabled (graduated 2026-10-20). Live transcript
writes now piggyback only whole source frames covered by the fresh transcript's
recognized provider word/token intervals (each <=2s, mapped independently, gaps
never filled), cumulatively acknowledged per generation (512 stored notes,
512 callback entries inspected), and anchored by receipt wall times plus
bounded root/epoch high-water history. Proof and speech land in
one transaction; a span-only segment or invalid/missing word metadata adds no
new coverage, and when no usable proof remains — receipt or history conflicts,
bounds overflow, failed commits — the committed-coverage unknown envelope
persists instead of authorizing suppression. Receipt-only evidence never
authorizes audio or lexical suppression. The producer alone never widens
lineage cohort admission; the dedupe and WAL-coverage switches remain. Pusher
does not execute the committed-coverage producer.

### Internal voice-match score snapshots

Voice-match score snapshots are permanent on every host (David 2026-11-09).
Capture,
sync and conversation resolution snapshot existing cosine comparisons without
new model calls, audio reads or Firestore operations. Jev does not consume them.

Python-mode segment dumps carry transient `speaker_match_scores`; existing
conversation writes fold them into a conversation-level blob and remove them
from stored segments. The blob retains at most 16 speaker/scope keys per stage
(48 rows total), rounded to three decimals. The encoded field, including
compression and encryption, is capped at 8 KiB; stage-order tail rows
are omitted when needed. Its maximum Firestore field growth is 8,214 bytes
(8,192-byte value plus field name and string terminator), and protobuf field
growth is at most 8,224 bytes. Encoding failures
omit scores while committing content, with shared fallback telemetry. Partial
trims report `scores_trimmed`; only complete omission reports `scores_omitted`.
Score exceptions also cannot interrupt model construction or speaker assignment.
Diagnostics import shared telemetry only at call time, preserving package-stub
import isolation. Invalid decoded shapes are discarded before model validation.
Every Conversation entry point also drops raw or invalid optional score values
before typed validation. Manual assignment returns scores through the validated
UID-aware decode path, so committed assignment/rejection edits cannot fail their
response because of a stored score blob.
Capacity guards on existing documents delete an old score blob to reclaim space.
Partial text edits, assignments and translation materialization use the same
already-read document for that guard.
Processing transactions merge the current stored capture/sync rows ahead of stale
snapshot rows, while replacing resolution rows with a fresh result. A successful
resolution with no comparisons clears the old stage; an explicit empty snapshot
survives encoding so the processing transaction cannot restore stale rows. Sync bridges
aggregate decoded donor score lists before the existing encoding/write; manual
and smart merges do the same. Unscoped donor keys receive their source conversation
scope so equal speaker IDs do not collapse. Identity-merged resolution rows sum
constituent evidence, use minimum constituent distances, and record merged/scored
cluster counts and aggregation tags; the margin remains the representative decision. Manual
capture decisions retain the already computed comparison with the manual outcome,
including `manual_rejected` with no accepted identity. Existing
write snapshots also omit scores above the 900 KiB document budget, avoiding
new reads or score-triggered size-limit failures. Protection migration deletes
old optional scores if re-encryption fails rather than retaining plaintext.
Keys are stage-local; resolution
IDs must not be joined to capture/sync IDs without segment provenance. Margin
is nearest vs runner-up, and null denotes missing/non-finite evidence. Resolution
seconds count actual embedded PCM durations saved alongside the existing encrypted
embedding cache; older caches lack that duration and report null, without replay.

Unlike the coarse plaintext `speaker_resolution` status, these distances and
person references are biometric-adjacent evidence. They use the existing compressed
JSON codec and per-user encryption for enhanced protection, including protection
level migrations. Standard protection stores compressed JSON. Both segment and
conversation fields are excluded from OpenAPI, JSON responses, list/detail dict
views and integration/webhook payloads; backend Python
models retain the evidence before relevance and for offline reads. No backfill runs.

### Automatic owner continuity

A same-provider-stream rollover retains an accepted automatic owner match only
when its provider scope and loaded owner voiceprint remain unchanged. Donor
locks, deletion, manual decisions and owner rejection prevent adoption. This
state stays in the listen matcher; it never creates a manual receipt or
training authorization. After the donor/profile awaits, restore evidence and
recompare every current centroid against the completed profile roster and jointly
arbitrate all voices, withdrawing any automatic owner published during those awaits
when it is now contended or the completed roster rejects identity (including an
ordinary margin rejection). Transcript projection clears previously emitted
automatic live labels on both `ambiguous` and `no_match`, in the delivered
correction and persisted transcript; manual, carried and channel labels retain
their authority. A current receipt read
and generation/scope fences precede synchronous publication. Reconnects and provider stream reconstructions start a
new scope and must establish acoustic evidence again.

Live identity consumes positioned provider fragments, accumulating distinct
intervals in the existing ring before embedding. Overlaps and repeats count
once; successful extraction reserves its intervals. Account for the clip that
the three-entry evidence deque will evict before gating the next extraction.
A rejected voice, including a far/noisy rejection, can then reach another
five-second decision on later clean audio. Pooling skips unavailable PCM intervals and embeds
the usable remainder only if its actual PCM duration still meets the extraction
floor. Exact stored span ends use the span's integer byte count: subtracting
large epoch timestamps and truncating the result can discard one real sample per
frame, making an exactly sufficient physical window appear too short. Interior
endpoints retain the existing PCM16 floor, gaps stay absent, and byte proof uses
the same boundary rule as extraction. No tolerance, silence padding, thresholds,
budget, scheduling or identity authority changes are introduced.
`omi_speaker_id_pcm_windows_restored_total{reason="full_span_rounding"}` counts
selected candidate windows whose actual PCM meets the current extraction floor
while the old floored byte count on those selected windows would not. It records
candidate qualification before quota admission; it does not count unique voices,
GPU reservations, owner comparisons or owner recognition gains. Recovery's
newer-audio pool passes the same floor to avoid counting an insufficient pool
before an older-audio fallback. The one preinitialized closed label adds one total
series, with no IDs (the shared metrics endpoint suppresses `_created`). Compare
its rate with short-window exits, actual reservations/comparisons per conversation,
and live owner outcomes after deployment. `no_pcm` means none of the pooled intervals yielded PCM; a usable but short
remainder reports `window_shorter_than_minimum`.

Live owner decisions with nearest distance in `[0.65, 0.70)` and an enrolled
runner-up gap of at least `0.10` stay `unknown` / `pending` while additional
fresh audio or the finished-conversation pass can resolve them. This is an
evidence-state distinction: rejected voices already retry, and the band adds
no model calls, acceptance, or identity authority. Owner contention remains
`ambiguous`; insufficient runner-up margin and distances at or above `0.70`
remain `no_match`. A pending revalidation withdraws earlier automatic labels
on every segment, preserving manual, carried and channel authority. Optional
capture score snapshots also record `unknown` / `pending`; live decision logs
include the explicit `decision` kind. Acceptance stays
strictly below `0.65`, conversation matching stays at `0.50`, and owner
recognition remains free on every plan. Held-out calibration found no safe
acceptance lift from wider thresholds; the pending band must not be interpreted
as a measured recall improvement.

Each conversation admits at most 128 voice ids, with at most 128 pending intervals
per voice, 16 in-flight tasks and an initial 12 embedding attempts per voice.
Rollover resets uncarried voices' attempts and recovery state; validated automatic
owner carry and copied manual mappings retain both. Same-conversation profile
refresh and provider scope changes do not reset them. Accepted voices stop spending.
Within the initial allowance, rejected voices can retry with later provider audio.
Beyond it, recovery is restricted to a current calibrated owner near-miss or a
voice with no completed owner/person comparison in its retained session ledger. Completed
clear-far voices are excluded after even one round, before they can qualify as
proven rejectors. Other completed results outside the calibrated owner near-miss
predicate (including margin abstention and contention) receive no extra quota. A recovered owner re-arbitrates
all evidenced voices and withdraws competing automatic owner mappings.
Near-threshold misses, print-margin ambiguity, owner contention and missing prints
stay retryable. No new exit reason is added.
Retained evidence can still be re-arbitrated or rechecked against a recovered owner
without another embedding request.

An exhausted voice may receive at most two recovery tranches of three attempts,
for a hard maximum of 18 attempts per voice-generation. The first checkpoint is
made when the twelfth reservation spends quota. A grant requires at least ten
seconds of distinct, proven PCM after that checkpoint (or the prior grant), and
30 monotonic seconds after exhaustion/prior grant. Each tranche is granted only
when the current allowance is exhausted and a socket token can be reserved;
eligibility is rechecked before every extra reservation, including unused attempts
in an already granted tranche. The existing near-miss predicate requires the owner
to be nearest with distance in [0.65, 0.70), the existing 0.10 runner-up gap and no
contention. The completed-comparison ledger and any already-decided carried/manual row,
not attempts, failures or pending evidence, distinguish undecided voices.
Before rollover clears decision rows, retained quota snapshots a bounded decided
marker. An absent row remains ineligible until a current rebuilt near-miss permits
recovery; profile/donor awaits cannot turn an accepted carried owner into an
undecided voice or replace its multi-clip centroid with a recovery clip. The marker
supplies no identity authority or rejector proof, and resets with uncarried quota.
Roster re-evaluation alone never counts as a completed round. Current profile
distances are rechecked, so a later close/far result can change eligibility without
resetting attempts, tranches, freshness checkpoints or cooldowns;
there is no timer, automatic failed-request retry, refund, or socket exemption.
Freshness uses the ring's absolute append byte positions AND a capture-axis
high-watermark, with sample-aligned, non-overlapping span proof. Segment duration,
client/provider timestamps, arrival gaps, repeated pending windows, and overlapping
PCM spans cannot mint fresh seconds. Old prebuffered audio is excluded; a replaced
ring starts a new byte checkpoint while retaining the capture watermark and granted attempts. Reordered
windows can conservatively lose credit. State is bounded by the existing 128-voice
inventory, contains scalar metadata, and holds only a weak reference to the ring.
Unproven buffers fail closed. Grant consumption discards excess pre-grant credit;
a second grant needs another ten new seconds and another cooldown.

Recovery snapshots its selection boundary before observing new proof, pools
post-checkpoint ranges first up to ten seconds (including gapped phrases), and
uses older pending audio only when new physical PCM is below the evidence minimum.
The boundary remains available throughout the active tranche; advancing the proof
cursor cannot demote unreserved phrases. Grant checkpoints advance over all current
PCM only when post-checkpoint audio is selected for reservation and the increased
allowance covers the next attempt. Longer/newer intervals win within each pool,
using the newest end of long turns. The physical PCM
sample count is also capped at ten seconds even if malformed timestamp spans
overlap. Existing centroid eviction, thresholds/margins, manual authority,
owner contention and stale-generation fences still decide acceptance.

`omi_speaker_id_recovery_tranches_total{tranche="first|second"}` counts each
allowance grant exactly once, synchronously with its first admitted reservation.
`omi_speaker_id_recovery_acceptances_total{target="owner|person"}` counts the first
automatic acceptance per voice-generation after a successful recovery extraction;
it excludes manual labels, failed/stale extraction and contended/rejected results.
Later re-arbitration may accept that evidenced voice; repeated/reinstated acceptance
does not count twice. Carried state is not counted as a new recovery cohort.
`omi_speaker_id_recovery_denials_total{reason="proven_rejector|clearly_far|completed_not_near_owner"}`
counts each otherwise attempted extra reservation refused by eligibility, including
a grant request or an unused attempt in an existing tranche. `proven_rejector`
requires the unchanged three-round proof; `clearly_far` covers completed clear
rejection before that proof; `completed_not_near_owner` covers other completed
results outside the current calibrated near-miss predicate, including a retained
decided voice whose current row is absent during refresh. These refusals spend
no attempt/token and never advance the tranche checkpoint. Freshness, cooldown,
tranche/attempt ceilings and socket refusals are not counted in this eligibility
family; they retain the existing cap/legacy telemetry. Rates measure refusals,
not unique voices or causal GPU savings. These three recovery families add seven
counter series per target plus seven `_created` series; all label values are
preinitialized and closed, and no IDs are labels or new log payloads. Existing
#21181/#21235 budget/diagnostic and #21298 rejector counters keep their meanings.
Compare summed grants, first/second usage, eligibility denials and owner
recovery acceptance rates with voice-cap incidence and finalized outcomes on the
same instrumented pods. Acceptance/grants is descriptive, not a causal success
rate: a voice can use two grants, and acceptance can lag a grant. Lower exit counts
alone do not prove better recognition. Use a matched control and monitor false
acceptance/contention, latency and extraction request rates.

Worst-case additional GPU requests are six per qualifying voice-generation
(+50% versus its initial allowance), each at most ten seconds of PCM. Failed or
cancelled reservations spend this allowance too. All voices still share the
unchanged socket envelope below, so the socket's maximum request rate cannot rise;
actual utilization can rise within it.

The socket token bucket starts with 16 attempts, has capacity 16, and refills
at 240/3600 attempts per monotonic wall second (one every 15 seconds). Over `t`
hours since socket creation, attempts are bounded by `16 + 240*t`: at most 256
in the first hour and 240/hour in steady state, at no more than 10 seconds of
query PCM per attempt. Idle credit is capped at 16. Failures spend tokens and
reservation is synchronous before awaiting extraction; parallel voices share
the same bucket. Client audio timestamps cannot accelerate refill, and neither
conversation churn nor profile refresh resets the socket's tokens/refill clock. All
associated automatic voice state shares admission. Rollover prunes idle locks;
held/waited locks retire only after their last user finishes. Generation checks
prevent old work from publishing. Live unknown/ambiguous remains an abstention
when capacity is exhausted. The five-second decision floor, physical 0.5-second
floor and verification thresholds remain unchanged, as does WAL eligibility.

### Finished capture identity

Span resolution can use a verified subset of segments while other segments
lack placement. Unplaced segments abstain; inconsistent inventories, overlaps,
known coverage holes and raced blobs still refuse globally. Identity eligibility
uses actual distinct embedded duration independently of optional score logging.
Version-1 caches remain readable for grouping; entries without duration metadata
claim no owner evidence until verified audio supplies it.
When a segment has a proven audio window, an otherwise valid cache hit with
missing, zero or invalid measured evidence is refreshed from verified PCM under
the existing attempt/time limits. Nominal transcript duration is never promoted
to owner evidence. Unplaceable historical grouping remains cache-readable; a
failed refresh cannot claim new owner evidence. Valid measured cache entries
remain reusable without another embedding.

New evidence-policy cache writes use `speaker-embeddings.owner-evidence.v1.enc`
under the same encrypted, deletion-owned audio prefix. New readers prefer it,
then fall back to `speaker-embeddings.v1.enc`. Legacy objects stay untouched and
readable. Old pusher reads only the legacy filename: it cannot consume a new
short-evidence vector, or overwrite the new cache during reprocessing. This
is cache-policy isolation, not a retrofit of the old image's independent matching
behavior; old pusher still lacks the partial/late repair improvements.

After pusher finishes its private-cloud uploads, process-wide admission allows
at most two submitted/running late batches. Saturated admission can retain at
most two additional ID-only batches, each with at most 128 distinct candidates.
These wait asynchronously for 5, 15, 30, 60 and 120 seconds (230 seconds total),
then expire if admission is still unavailable. Waiting performs no Firestore,
audio, or model calls and borrows no executor thread. Submissions coalesce across
active and waiting keys; the handoff is atomic. Fresh eligibility, consent,
manual authority and the document revision are read only after admission.
The waiting path retains no PCM and changes no audio retention policy. Each admitted batch scans
at most 128 distinct conversations and selects at most eight eligible rows,
including all deferred completion rechecks; admission waits spend none of those passes. Rows still `in_progress` or
`processing` retain their attempt: async waits of 5, 15, 30, 60 and 120 seconds
re-read only those rows (at most six metadata snapshots per candidate, 768 per
batch). Waits borrow no executor thread but retain the batch's admission slot.
The eight-pass ceiling is shared across every round; a row that enters repair
is removed from subsequent rounds even if matching or CAS fails. Rechecks use
the freshly completed row's revision, never the earlier processing snapshot.
Overlapping drain submissions coalesce per process while a candidate is active;
the active set is bounded by two batches of 128 and cleared on task completion.
This is an in-process handoff, not a durable job: completion after the 230 seconds
of waits, process shutdown, or slot refusal can still lose this retry.
Selection follows eligibility, so ineligible early rows do not consume the eight
passes. The snapshot is reused for the revision CAS. Each pass has a five-second
advisory elapsed budget and at most 24 model attempts, including failures; no
late pass repairs enrollment audio. Cancellation of an async waiter cannot free
admission while its storage thread is still running. SDK/network timeouts are
not a hard five-second deadline.
It changes only transcript identity and speaker resolution on completed,
unlocked pendant/WAL rows. The commit compares the read document revision and
reapplies manual authority; intervening edits defeat it. It performs no notes,
task or lifecycle replay, and desktop/phone channel paths remain excluded.

`capture_evidence.reason=missing_source_position` refers to absent/unusable
client source-frame receipts, not absence of backend capture windows. Flutter
always sends source-frame receipts for supported WAL frames. Listen
and pusher must not synthesize client capture roots or frame ordinals. The
span-storage producer and unconditional span-resolution consumer
permit identity placement independently of client receipts.

Owner acquisition is plan-independent and shared by listen, sync/backfill and
finished-conversation resolution. Validate vectors before comparison; failures
reading names, entitlements or paid people cannot erase a loaded owner. Legacy
enrollment-audio recovery publishes only while the existing owner timestamp
and missing vector remain unchanged, with account deletion fenced in the same
transaction. It never learns from an automatic recognition decision. Live
requests that explicitly exclude a profile, onboarding and channel-authored
capture remain excluded. Eligible sockets retain the bounded matcher loop so
a later confirmed profile can be observed on rotation or a bounded load retry.
Failed acquisition checks its monotonic deadline on both dequeue and idle paths.
Per socket, at most eight failed loads and seven owner-only retries are allowed,
with 30/60/120/240/480-second capped backoff; enrollment-audio repair has a separate
three-attempt ceiling and 30/120/480-second backoff. Owner retries never reload
paid people or entitlement. These counters survive rollover. A newly acquired
owner rechecks retained verified evidence against current prints and receipts,
without requesting more embeddings when the voice quota is already spent.

Short-fragment inheritance is bound to `(speaker_id_scope, speaker_id)`.
Acoustically contradicted provider voices cannot assign an unembedded short
reply by majority; automatic identity on such a reply is withdrawn. Manual
receipt authority still wins. A short distinct provider voice without its own
compatible scoped votes stays unknown, even beside a known owner in the same
scope; temporal proximity never supplies identity evidence. An existing owner
accept on that short voice survives absent votes: only incompatible acoustic
votes establish contradiction. Manual merge reallocates automatic-only sources through the
existing allocator, retaining absolute capture positions. Sources containing
manual authority retain their numeric ids; full cross-source receipt migration
remains outside this patch and is a merge residual.

Free-desktop deterministic minimum paths still emit no managed calls. This
patch does not add a diarizer pass before those admission exits; unmatched free
desktop captures and budget-skipped custom-STT captures remain a residual.

[Owner continuity across rollover and reconnect](../owner-continuity.md) documents
the complete carry/drop reasons, encrypted handoff lifetime, acoustic guards,
and metric denominators.

Rollover rechecks the donor after profile loading and reevaluates the retained centroid
against the current eligible prints. Late manual rejection, deletion, lock, or a new
competing print defeats automatic carry; distinct covered audio remains reserved.

The late-audio identity transaction also reads the account deletion marker before
writing. Its placement coverage index is initialized even when no segment is long
enough to embed, so short-only conversations abstain without an unbound index.

Late identity persistence lives in `database/speaker_resolution_updates.py` so
unrelated conversation database reads do not import its deletion-marker graph.
New v1 cache writes record the already-supported optional evidence duration even
when score instrumentation is off. Historical entries keep their grouping and
PCM semantics; a missing duration cannot support a new positive or negative.
Unknown identity results preserve existing identity fields regardless of whether
the accept came from capture or an earlier partial conversation pass. Grouping
can still rewrite speaker IDs and scopes. The shared projection also retains an
existing owner when a person-only roster accepts someone else or returns no match:
without a validated owner print, neither an owner comparison nor the enrolled
runner-up margin was established. An absent, invalid, or failed owner read supplies
no revocation authority. The reduced-roster decision is suppressed for the whole
resolved voice: existing labels survive and unlabeled members remain unlabeled.
Explicit manual decisions remain authoritative.
This does not change scored rejection with an owner-inclusive roster, owner
contention, multi-vote acoustic contradiction, or the conservative withdrawal of
multiple independent sync owner claims on the no-resolution path.

Missing owner-vector publication is isolated in `database/owner_profile_updates.py`.
Both new identity persistence helpers pin the customer data plane and read its
account-deletion marker in the same transaction; no compute-plane fallback is used.

The late-audio retry excludes both `phone` and `phone_call`, as well as desktop,
to preserve channel-authored identity and the free-desktop processing boundary.

Participant grouping marked `resolved` does not by itself suppress the late
identity retry: only a resolved row already containing an owner label is skipped.
A completed owner miss can therefore use newly available audio/profile evidence.

`omi_owner_identity_repair_total{outcome}` counts identity changes in successful
late CAS commits (`owner_added`, `owner_removed`, `identity_updated`). It compares
decoded transaction-current segments to the actual encoded write after manual
authority has been reapplied. Missing legacy segment ids use the same stable ids
as conversation reads. Unchanged identities emit nothing, even when resolution
metadata is updated. The observer runs once after transaction success. It does not
observe ordinary finalization again. The existing conversation counter/share
remain first-finalization snapshots. Metric failure cannot change a committed
repair into a reported storage failure.

Owner work has lifetime socket bounds: seven retry owner reads, at most three
recovery-state reads, three two-document repair transactions, three lost-CAS
owner rereads, and seven retained-evidence receipt reads. This is at most 26
additional logical document reads per socket, or 50 when every repair transaction
uses all five Firestore transaction attempts. Normal per-conversation profile,
people/projection, entitlement and name reads are separate. The bounded owner
work does not replenish after a session-hour. Live audio adds at most 256 model
attempts plus three owner-enrollment repairs per socket (existing paid-person
repair is separate). Late audio adds at most 192 model attempts per admitted
batch and zero enrollment repairs, with at most two active batches and two
ID-only admission waiters per process. At most 512 distinct `(uid, conversation)` keys
are tracked; only the 256 active candidate keys can own executor work. Waiting
can improve utilization of the existing two slots, without adding GPU concurrency.

## Owner identity attempt funnel

`omi_owner_identity_retry_total{pass,stage,reason}` observes the existing speaker
resolver without changing placement, identity, cache or persistence policy.
`pass="first"` is a first-finalization call that reaches the shared resolver
(using the existing owner-outcome `already_observed` test). A reprocess already
observed by that test emits no first-pass funnel. Earlier processing admission
returns do not reach this counter. `pass="late"` is a pusher drain retry candidate,
including its bounded completion rechecks. A processing row is unfinished, not
an immediate terminal `skipped/not_completed`; that terminal is emitted once
only when the recheck ceiling is exhausted or the row cannot reach completion.
Rechecks do not increment `entry`, and legacy coalesced active submissions emit nothing. The optional UID queue counts
in-flight duplicates as `deferred/in_flight` without another entry or skip.
Suppressed terminal resubmissions emit a matching `entry/candidate` and
`skipped/cohort_seen`, preserving skipped/entry accounting.
Another batch after completion may count the same conversation again. These
are attempts, not unique conversations or evidence of owner speech.
The counter cannot reconstruct historical failures or identify an account.

Personal extraction treats a card as owner-absent only when every segment is positively
not the owner. `no_match` counts only under a resolved pass whose receipt records an owner
voiceprint comparison; missing, `unknown` and `ambiguous` abstain, and user authority wins.

When the embedding budget cannot cover every pending segment, playback resolution embeds
the longest proven speech first; the original-batch path does the same per label under its attempt cap.
Batch evidence reserves up to 40% of its budget to revalidate decoded units, and keeps a
partial result (`read_budget`) rather than failing. A word split across segments is no evidence.

The funnel `(stage,reason)` pairs are closed:

| Stage | Reasons | Meaning |
| --- | --- | --- |
| entry | candidate | Known deduplicated candidates, before slot/scan admission; first passes at resolver entry. |
| eligible | candidate | Late snapshot passed existing retry eligibility and ID check; first pass has a nonempty conversation model. |
| deferred | slot_limit, coalesced, in_flight | Candidates retained in legacy admission waiters or merged into a UID cohort; retained pending IDs read no snapshot or audio. |
| skipped | slot_limit, queue_limit, queue_expired, cancelled, cohort_seen, scan_limit, pass_limit, missing, not_completed, deleted, discarded, locked, channel_source, private_cloud_disabled, missing_revision, already_resolved_owner, split_by_final_pass, id_mismatch, empty_transcript, manual_receipt_unavailable, read_error, processing_error, submission_error | One terminal skip; capacity reasons mean the candidate was not scanned, not that its audio was ineligible. |
| cas_refused | missing, account_deleting, deleted, discarded, locked, not_completed, revision_changed | Late-only terminal verdict from the actual transaction snapshot, emitted after the outer transaction returns. |
| cas_committed | done | Late-only terminal commit, including canonical identity no-op; transaction callback retries do not increment. |

Admission deferral uses the same closed retry funnel: `pass=late,stage=deferred,reason=slot_limit`
counts retained candidates. Full waiting capacity, expiry and cancellation
before admission emit
`stage=skipped,reason=slot_limit`; coalesced duplicates add no entry. This adds
one bounded stage/reason pair; with optional coalescing there are 67 pairs, at most 134 series across both passes;
UID and conversation IDs remain outside Prometheus labels. Deferred admission
counts are not commits or owner additions. Terminal waiters remove their keys
under the admission lock before recording the skip; later callbacks release only
their waiting permit and cannot erase a same-turn resubmission. Cancellation,
including before the waiter starts, records one skip and releases only its
metadata reservation; handed-off batches add no admission skip. A cancelled active coordinator still
retains its slot until the storage future finishes.

`OWNER_IDENTITY_RETRY_COALESCE_ENABLED=true` opts into a process-local UID
queue; unset/false retains the two batches plus two waiters above. At most 16
UID cohorts retain IDs, each with one active batch, at most 128 distinct IDs
(including already scanned IDs for dedupe) and eight eligible attempts across
all merged submissions. Workers still share the existing two process slots.
New IDs for a retained UID merge into its pending set (`deferred/coalesced`);
duplicates still pending or owned by a worker emit `deferred/in_flight`, with no
entry or skip. Duplicates that have exited the worker (including read_error,
processing_error or not_completed) emit one matching entry and `skipped/cohort_seen`.
Dedupe retains the candidate/read ceilings; it does not silently imply recovery. New UIDs beyond the cap emit
`skipped/queue_limit`. Admission expires after 230 seconds; completion rechecks
share a separate 230-second deadline across merged batches. New submissions
extend neither deadline nor the candidate/pass budgets. New pending IDs wake
completion waits and run fresh-ID-only rounds while older processing IDs retain
their scheduled recheck. Arrival wakes consume no completion recheck slot and
borrow no additional pass budget; each older row still has at most five timed
rechecks within the original deadline. Slot release (including worker-thread cleanup) wakes the oldest
waiting cohort; every admission checks FIFO arrival order. The original poll
intervals remain a fallback if a release signal is missed. Expired queued IDs emit
`skipped/queue_expired`; cancellation emits `skipped/cancelled` for pending IDs
and unfinished worker results, once, retaining UID/slot ownership until the
shielded storage worker finishes. No transcript/audio is retained by the queue,
and waiting borrows no executor thread. Overflow, expiry and pod termination
can still lose work: this queue is bounded, not durable. Roll back by setting the
flag false and restarting the process; no stored schema changes are involved.

Canary readout: compare `skipped/queue_limit`, `skipped/queue_expired`,
`skipped/cancelled`, `deferred/coalesced`, `eligible/candidate` and
`cas_committed/done`, plus `skipped/cohort_seen`, pass/read costs and owner_added.
`skipped/slot_limit` is a legacy terminal counter and goes quiet with this flag
on; it cannot measure recovery in the new queue.

The only scheduler caller is pusher's session-end audio drain after an uploaded
manifest update. Its False return is not retried. A later upload session can
submit the same conversation again, but no timer/sweep guarantees that trigger.
`slot_limit` also includes old admission waiter expiry/cancellation. These
aggregate attempt counters cannot count distinct missed conversations or prove
that a skipped conversation was never retried.

`resolver_exit` has exactly 30 primary reasons: `resolved`, `partial`, `disabled`,
`no_audio`, `all_short`, `no_eligible`, `no_vectors`, `global_manifest_ambiguity`,
`zero_text_window`, `invalid_text_window`, `uncovered_window`,
`manifest_unvalidated`, `capture_coverage_hole`, `placement_deadline`,
`no_proven_window`, `listing_limit`, `inventory_metadata_invalid`,
`manifest_inventory_invalid`, `inventory_count_mismatch`,
`inventory_pair_mismatch`, `blob_missing`, `blob_read_failed`, `blob_decode_failed`,
`read_budget`, `decoded_duration_mismatch`, `decoded_overlap`,
`decoded_coverage_hole`, `embedding_budget`, `embedding_failed`, `other`.

Exactly one exit is emitted for each nonempty resolver call in a traced pass.
It describes the first executed terminal gate. Placement deadline returns before
later inventory checks. At the existing global inventory veto, attribution is
ambiguity → zero/other invalid text window → uncovered text window (only with a
validated manifest) → unvalidated manifest → capture coverage hole. Only after
those gates pass does the actual inventory/read proof run; its checks retain
execution order: read budget/listing, object metadata, manifest inventory,
count/pair equality, blob fetch/decode, decoded duration, overlap, coverage.
After global inventory validation, decoded checks run per requested window;
the first refusal is terminal only when no window is proven. A partial result
retains the existing `partial` primary outcome.
No clock, storage, embedding, eligibility or proof read is added to classify it.
`read_budget` includes the existing download/byte/deadline/transient-listing
budget refusal, not proof that audio is absent. `no_proven_window` includes
missing origin/provider position, explicit unplaced alignment and legacy-clock
refusal. An unvalidated manifest never counts as a demonstrated coverage hole.
Embedding failure/budget are primary only if no resolution is produced; a
usable partial resolution emits `partial`. Disabling resolution emits `disabled`.

There are 58 allowed pairs per pass, at most 116 counter children per process;
children are created only on observation and collector registration is reload
safe. No user, conversation, segment, speaker, exception or scope enters labels.
Late `resolver_exit` is intermediate: unavailable/no-op resolution may still
commit. Do not add it to late terminal counts. Late terminals are `skipped` +
`cas_refused` + `cas_committed`; entry minus terminals measures unfinished
attempts across interval boundaries. First resolver exits end acoustic attempts,
not the eventual summary/persistence attempt. Compare first and late separately.
`omi_owner_identity_repair_total` still counts only committed canonical identity
changes, and `omi_owner_recognition_conversations_total` still counts first
finalization outcomes. Neither existing counter changes its unit or emission.

Deploy pusher for late and pusher-hosted first passes; deploy backend/listen and
Cloud Run backend, backend-sync and backend-sync-backfill for their first-pass
coverage. No new flags, indexes, stored fields, routes or app release are needed.
This telemetry adds no retries, audio downloads, embedding calls or profile
reads. Mixed image versions are safe; older images simply emit no new samples.

## Sync-off batch speaker evidence

[ADR-0004](../adr/0004-sync-off-speaker-centroids.md) approves bounded temporary
Omi-v2 centroids for existing authoritative batch users with sync off.
`Projector.finish_part` extracts exclusive per-unit label evidence from staged
audio before enrichment and cleanup, registers and encrypts a separate
`voice_evidence` artifact, then enrichment reuses #23581's constrained acoustic
linking and calibrated naming without `audio_files`. Parent
`BATCH_CONVERSATION_SPEAKERS_ENABLED` plus default-on
`BATCH_SYNC_OFF_CENTROIDS_ENABLED` gate creation and reads. Neither extends audio
retention, admission, profile enrollment or cross-conversation evidence lifetime.
The [retention contract](../batch-voice-evidence-retention.md) defines the 24h
capture deadline, completion +1h shortening, privacy fences and physical erasure.
Expired evidence stays anonymous; manual speaker receipts keep their authority.

The default-on `BATCH_FINAL_PASS_V3_SOURCES_ENABLED` also allows sync-off v3 rows
to use source recording receipts when the recording's current claim covers the
whole unit and the privacy and retention fences pass. Setting it to false
restores direct-receipt eligibility for sync-off centroids.

Vendor-route units (provider STT, `recovery_version: 1`) carry the vendor's own
unit-local speaker turns in `diarization.turns`; the vendor's labelled utterances
already name the words. With turns present, projection gives the unit the same
`final:batch:<unit>` scope as a GPU unit (`speaker_match_source: batch_vendor`),
so sync-off centroids and conversation-wide linking cover overflow traffic too.
Default-on `BATCH_VENDOR_SPEAKER_TURNS_ENABLED` off makes new and replayed
projections words-only (unit-local `sync:` labels), and no resolver reads vendor
centroids or must-links. Like centroid expiry, it does not regroup or rename
conversations already resolved; manual speaker receipts keep their authority.
Quarantine-recovered units still have no turns and keep their `sync:` labels.

## Live speaker epochs: bounded safe repair

Soniox idle reopen continues to stamp a new socket epoch. Listen reconnect
continues to hydrate conversation-local reservations without equating provider
labels across scopes. Raw and manual correction keys are unchanged.

Live moments and Flutter live transcript naming defer a new unnamed ordinal
until the voice has at least the shared policy's five seconds of non-overlapping,
placed speech. Unknown short epochs keep separate identity keys and a plain
unnamed label; they consume no live moment voice-order ledger slots. Names and
owner attribution still require their existing authorities. Display duration is
not acoustic evidence and never links identities. Saved transcript numbering
retains its existing behavior.

The persisted moment voice-order ledger also carries display qualification:
later short or unplaced replies with the same conversation and scoped voice
keep their established ordinal. A new scope or conversation cannot borrow that
qualification and must satisfy the floor independently.

The live owner's existing cross-epoch acoustic competition grouping now requires
five seconds of extracted evidence on **both** voices, the shared `CROSS_EPOCH`
strict cosine-distance boundary and `MATCH_MARGIN`, and complete-link agreement
with every peer. Same-scope provider voices cannot join. Shortened owner
continuity proofs keep their separate receipt-fenced policy and cannot supply
voice-grouping evidence. Until the five-second floor, those provisional voices
sit out cross-scope owner competition without being grouped; each still needs
its own valid owner-continuity proof. Same-scope voices, manual reservations and
retained competition-only evidence continue to constrain owner claims. Once both
voices qualify, ordinary strict grouping and joint arbitration apply again.
Ambiguous, invalid or weak vectors abstain.

Acceptance: `tests/unit/test_live_speaker_epochs.py` drives the real Soniox idle
close/reopen adapter, epoch stamping/allocation, short-turn embedding pooling,
owner arbitration and a fresh listen matcher. Deterministic embeddings prove
control-flow policy, not production acoustic accuracy. Flutter naming tests
verify short Speaker 4–8 epochs spend no ordinals and qualified distinct IDs
retain distinct labels.

### Remaining live anonymous linking (lead follow-up)

This safe repair does **not** reuse anonymous conversation IDs across epochs or
replicas. A voice with five seconds in each of several epochs can still acquire
several anonymous ordinals. Owner matching re-acquires against enrollment after
reconnect; no owner is inferred from a provider label or from being the only voice.

Full anonymous linking needs a bounded encrypted conversation-voice evidence
handoff, tied to conversation and manual-receipt generations, model/policy
version, and audio provenance. Persist a separate reversible presentation alias
rather than changing manual correction keys. Require five seconds on each side,
a strict cross-epoch threshold and runner-up margin, complete-link agreement,
and same-scope/overlap cannot-link constraints. Recheck manual authority before
publication, retract aliases on contradictory evidence/correction, and fence
concurrent replicas and finalization. Qualify with real audio across socket and
replica reconnects before rollout. Do not copy the owner-only continuity capsule
into a generic voice cache without those fences.

Unplaced segments still bypass matching. Their capture-placement repair belongs
to the live timeline lane; this change never invents offsets to obtain evidence.
No production configuration flip is required or performed. Backend/listen images
and a Flutter build are required to deliver the corresponding safe changes.

Per-session ordinal churn is exported where the deferral is enforced:
`omi_live_speaker_ordinals_per_session` (histogram, observed once per listen
session at teardown by `utils/observability/live_speaker_ordinals.py`) counts the
distinct unnamed scoped voices that cleared the five-second placed-speech floor,
with voices the session named excluded; `omi_live_speaker_scope_rotations_total`
counts scope/epoch rotations over the same sessions. **Watch after listen rolls**:
`histogram_quantile(0.95, rate(omi_live_speaker_ordinals_per_session_bucket[1h]))`
and its mean (`_sum/_count`) should fall while rotations per session
(`rate(omi_live_speaker_scope_rotations_total[1h]) / rate(omi_listen_ws_close_total[1h])`)
holds — ordinals falling with rotations flat means the deferral is working, not
that conversations gained fewer speakers.
### Provisional identities from meeting notes

The rich notes call receives approved screenshots (at most four), screen moments,
the OCR digest, and matched calendar context. Frame tile names do not become
roster entries. The notes model can retain a non-owner name and the email shown
on the same card without requiring transcript or email-local-part overlap.
Recent people context includes names, exact aliases and emails within its existing
character cap, including meetings with no counterpart on the roster.

The completed-note transaction upserts the model's human participants as
unverified people and stores its numeric speaker bindings with public source
`auto` and internal match source `notes_inferred`. Only exact email, display name
or stored alias resolves an existing person; this path never merges first names.
It creates no speech samples, voice embeddings, or learning obligations. A later
notes call may rewrite these bindings. Current manual receipts (including
unassignments and rejections) win in the commit transaction. Rejecting a notes
label retracts the identifiers that note added; dismissal also removes those
identifiers and hides the provisional person.

The existing 20-second client evidence pass and 25-second configured server wait
are unchanged. When an adjudication marker arrives after a note saved without
frames, one automatic notes-only refresh is claimed. A user title prevents both
the claim and a concurrent refresh commit. An all-rejected pass may still refresh
late OCR/calendar context, but rejected frame bytes never reach notes. This
refresh does not run derived memory, app, embedding, or speech-learning jobs.

### Pushd speaker learning

Opcode `105` keeps its existing WebSocket shape. With `PUSHD_SPEAKER_LEARNING=live`, pushd hands each accepted request
to the dedicated `speaker-learning` queue as an unnamed task scheduled 120 seconds out. The default `shadow` counts
accepted requests without egress. Firestore's existing assignment generations and job leases control teaching
identity and execution.

Backend-sync accepts `POST /v1/speaker-learning-jobs/run` only with `SPEAKER_LEARNING_TASKS_ENABLED=true`, a
verified OIDC identity equal to `SPEAKER_LEARNING_TASKS_INVOKER_SA`, the exact
`SPEAKER_LEARNING_TASKS_HANDLER_URL` audience, and the `speaker-learning` queue header. The proactive app route
uses `PUSHD_APP_INTEGRATIONS_INVOKER_SA`. Both new identities must be dedicated, and legacy routes may share theirs.
Cloud Run must also accept the handler URL as an audience before activation.

A version 1 `learn` body has `v`, `kind`, `uid`, `conversation_id`, `person_id`, `segment_ids` and `sample_rate`.
A `retry` body has `v`, `kind`, `uid` and `conversation_id`. The receiver caps the body at 32 KiB, accepts
1–200 segment IDs of 1–128 UTF-8 bytes each, and accepts integer sample rates of 8000–48000 Hz.
Authenticated malformed tasks receive HTTP 200 with `invalid_payload` so Cloud Tasks discards them. See the
[Cloud Tasks HTTP acknowledgement contract](https://docs.cloud.google.com/tasks/docs/reference/rest/v2/projects.locations.queues.tasks).

An active deletion marker ends delivery before learning and all deliveries require a fresh marker read. Existing
transaction fences protect publication during a concurrent wipe. Lease contention and interrupted work return
503. Ordinary learning failures acknowledge the delivery and leave retries to the ledger's lifecycle triggers.
After C4 commits a projection, `ProjectionApplied` schedules a wake five seconds out, coalescing only while a
confirmed task is scheduled strictly after the refresh. The wake runs the learning ledger and requests
completed-identity repair.

The queue, scoped IAM, and identifier payload require approval before provisioning. The proposed queue settings are five
dispatches per second, 20 concurrent dispatches, 150–600 seconds of retry backoff, eight attempts and a
one-hour retry duration. The per-task dispatch deadline is 120 seconds. Before the canary, collect 24 hours of
backend-sync learning outcomes with a positive stored count and a combined `embedding_failed` and `no_chunks`
share within two percentage points of the same-day Python pusher share. Record that approval before setting
`PUSHD_SPEAKER_LEARNING_READBACK=approved`. Measure the legacy opcode 105 volume and stored-outcome baseline
before routing live traffic. The rollback routes sessions to Python and keeps the task handler available until
the queue drains.
