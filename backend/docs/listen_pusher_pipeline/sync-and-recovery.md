# Sync and recovery

Disable the [1% refusal sample](changes/2026-12-24-refused-speech.md) with `RECORD_REFUSED_SPEECH_MEASURE_ENABLED=false`.

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

## Cohort-scoped legacy sync retirement

Upload admission, record-owner selection, final-pass claims, cap-hold handoff
and sequencer dispatch resolve legacy mode for the audio owner. The runtime
`legacy-sync` percent uses the deployed batch-percent hash and is clamped to batch admission; owners outside
the percent keep legacy `on`. In draining/dark, admission language exclusion
cannot refuse the owner's batch path, even during env-update skew. Named
unsupported languages use C8 provider STT; unknown multilingual inputs retain
the GPU language barrier and fenced recovery path. Ledger custody and duplicate
fences are unchanged. Live vendor retirement still requires its separate
language-quality and durable capture eligibility checks.

Serve the cohort-aware implementation everywhere before setting a partial
mode/percent; rollback remains a single `legacy_sync=on` write. Operational
preconditions and the C9 holds are in [the legacy-dark runbook](../runbooks/legacy-dark.md).

## Go Batch final vendor send

After two vendor errors an uploaded piece stays failed until a single [delayed recovery](changes/2026-12-26-second-error.md)
can add words to an existing conversation. Set `GO_BATCH_CHUNK_RECOVERY` to `off` on workerd
to stop scheduling, reopening and granting final sends. Existing due pieces remain subject to staging expiry.

## Operator recovery of empty terminal captures

The windowed `scripts/capture_empty_recovery.py` tool can re-transcribe retained
audio into an unchanged empty terminal row or reversibly hide a short row only
after local VAD measures zero speech. Dry-run is the default. Whole-row revision
preconditions protect concurrent edits; a private write-ahead ledger supports
undo of `discarded=True`. It never changes the batch ramp or deletes audio. See
[empty capture recovery](../runbooks/empty-capture-recovery.md) for selection,
enhanced protection, budgets and the separately authorized apply procedure.

## Fleet recovery scan coordination

Production maintenance keeps the existing Redis admission lease even when
`FIRESTORE_READ_LEVERS.singleton_loops` is absent, zero or malformed. This
prevents a cache rollback from multiplying queue-age and finalization sweeps
by every replica. `FSR_MAINTENANCE_COORDINATION_ENABLED=false` restores the
per-replica path. Queue age still needs a designated
`FSR_QUEUE_AGE_PUBLISHER=1` instance; existing lease takeover, outage fail-open,
transactional job claims and recovery cadence are unchanged. See
[Firestore spend guard](../runbooks/firestore-spend-guard.md).

Upload-coalescing discovery uses a separate strict namespace lease: one scanner
per fleet, including when producers are OFF so existing holds drain. The advisory
`BATCH_PIPELINE_LEADER_LEASE_ENABLED` bypass does not disable this role. Ownership
errors skip discovery; cursor, heartbeat and new claims check the acquisition
token transactionally. Existing 120s group custody leases and privacy/erasure
checks remain authoritative for already claimed audio. See
[coalescing scan coordination](changes/2026-11-14-coalescing-scan-leader.md).

## Sync storage round trips

The Python `FIRESTORE_READ_LEVERS` keys `sync_upload_transaction_reads` and `sync_status_transaction_reads` default to 100. Set either key to 0 to restore fresh reads for that route.
At 100 with privacy shadow checks off, each batch transaction attempt shares full snapshots under `users/`.
Retries, authority tokens and account deletion markers always use fresh reads.

Retained server-only `open_loop_extractions` never reach the conversation write codec as encoded blobs. When the row's protection
level is unchanged, sync assignment carries the stored blob and its compression marker verbatim — no decrypt/decompress on any
transaction replay. A protection-level change (strictly: migration, mixed-protection assignment and smart absorbs, or a processor
racing a migration) decodes the retained extraction and re-protects it at the destination level; an unreadable blob then aborts
the write before any transaction write rather than becoming empty content. Assignment and donor redirects still commit in one
transaction. Client conversation models omit both the extraction and its compression marker. Persistence/finalize diagnostics emit
only closed `value_error_reason` tokens: `open_loop_extractions_not_object`, `other_value_error`, or `none` for other exception
types.

## Desktop local segment upload

Desktop local finalization preserves stored utterance boundaries, timestamps and
speaker metadata when sending `/v1/conversations/from-segments`. Consecutive
utterances from one speaker must not become one recording-length segment:
silence gaps are not speech evidence. The legacy transport compacts only when
the upload exceeds its 500-segment limit; continuation transport sends the
original utterances in chunks of at most 500. This path carries local speaker
evidence and does not run the batch GPU diarizer when cloud audio sync is off.

## Import job cancellation acknowledgement

`POST /v1/import/jobs/{job_id}/cancel` returns the current `ImportJobResponse` after its
cancellation transaction. The additive `cancellation_pending` boolean defaults to false for legacy
records. True means cancellation was accepted but the worker has not acknowledged its final
counters. Both GET job surfaces expose the same field. Pending jobs cancel without starting a
worker; processing jobs remain cancelled while the owning worker atomically records final counters
and clears the boolean.
A crashed worker or failed acknowledgement can leave the boolean true; clients must not infer
settlement from elapsed time. See the [rollout and verification note](changes/2026-12-10-import-cancellation-settlement.md).

## Archive result metadata

`SYNC_ARCHIVE_FOLLOWUP_ENABLED` defaults on. Registration precedes the private upload. The phone's
`conversation_id` is a hint. Only the matching completed server job can confirm a recording alias.
Projection records pending deliveries in `sync_archive_links` with its result. Joined member receipts
retain `archive_total_segments` for job-wide silence counters when speech could not be recovered.
The worker follows redirects and writes `final_conversation_ids` as a JSON array. An empty array means
confirmed empty output. Missing evidence stays pending. `final_conversation_ids_uncertain` distinguishes
shared or uncertain attribution, legacy results and incomplete output. Retries recheck owner authority,
generation and metageneration. Turning the switch off pauses registration, result bookkeeping and delivery
while preserving existing rows for replay.
See the [rollout and verification note](changes/2026-12-25-sync-archive-results.md).

## Signed phone original retention

[Signed](changes/2026-12-22-signed-phone-original.md) and [prior Python](changes/2026-12-23-python-record-owner.md) retention default off.

## Legacy sync staging and batch cleanup custody

Legacy sync does not schedule staging deletion when it creates a signed URL. Routine deletion requires an owner-fenced completed ledger, all
segments successful and a `staging_custody` receipt binding original bytes to content-addressed raw archives and staging checksums. Cleanup
verifies that every original archive still exists with matching SHA-256 metadata, checks the staged object's MD5 and deletes only its
observed generation. Failures, retries, missing archives or proof, and uncertain legacy admissions retain staging. Elapsed time alone never
authorizes deletion.

Legacy and batch cleanup share the default-on `AUDIO_CLEANUP_HOLD_ENABLED` policy.
`AUDIO_CLEANUP_HOLD_WINDOWS` defaults to the inclusive capture window
`2026-10-22T13:36:30Z..2026-10-24T07:16:00Z`; comma-separated windows are supported.
Overlapping captures, unknown capture bounds and invalid configuration are held.
An explicit false kill switch releases the window hold while the legacy success
receipt requirement remains enforced. Batch cleanup flags and parks URI-less or
inconsistent-owner receipts without blocking unrelated cleanup; held rows retain
their artifact URI, lose TTL eligibility and retry after one hour.

Privacy erasure takes precedence: explicit boolean `erasure_requested: true` and
direct account/conversation purges bypass routine holds. Purges also discover
artifacts by `owner_id`, so parked malformed owner keys cannot hide them; storage
ownership and conversation/segment scope checks still apply. Pending-upload rows
retain an erasure outbox without TTL so later uploads remain erasable. Stale
cleanup snapshots cannot overwrite a newer privacy request.

Application custody cannot override GCS bucket lifecycle deletion. Deploy order,
release checks and legacy reconciliation live in the [custody runbook](../runbooks/audio-cleanup-custody.md).

At a new recording reservation during a partial batch ramp, the owner-load predicate in `config/policy/ramp.py` keeps heavy owners on the
legacy route. `BATCH_PIPELINE_RAMP_EXCLUDE_HEAVY_OWNERS=off` disables this narrowing. It never runs on audio frames or pusher flushes. An
existing `batch_live_v1` owner keeps draining through finalization and WAL retries even if its current load is heavy. Thresholds, telemetry
and the heavy-owner qualification gate are documented in `batch-pipeline-serving.md`.

Soniox transport exceptions log once at the first socket death, with bounded `operation`, `exception_class`, `received_close_code`,
`sent_close_code`, `close_cause`, and `session_age_bucket` fields. `-1` means no close frame was observed in that direction; an empty
received close frame is `1005`. The WebSocket library's keepalive timeout is a sent `1011` with `close_cause=keepalive_ping_timeout`. These
diagnostics omit exception text and provider close reasons.

### Segment-upload processing shape

Both `POST /v1/conversations/from-segments` and
`POST /v1/dev/user/conversations/from-segments` accept conversation source
provenance, including `workflow` and `external_integration`. Omitted or null
source defaults to `phone`. A session-id upload builds a stored `Conversation`;
an upload without a session id builds `CreateConversation`. Both summarize their
transcript segments regardless of the source label. Only an
`ExternalIntegrationCreateConversation` with integration provenance uses its
`text`, `text_source`, and `text_source_spec` fields for text-based processing.
Segment validation continues to return 422, and processing failures keep the
existing privacy-safe 5xx / BYOK 429 contract.

The STT provider is selected at session start via `STT_SERVICE_MODELS` env var
(e.g., `modulate-velma-2,parakeet`). The first provider whose deployed model
supports the requested mode and passes the live registry permissions wins.
The default registry retains `modulate-velma-2` with `ramp_percent=0`, so it
cannot enter static, cost-routed, escape, or router-error live chains. This
withdraws the live cost trial; prerecorded transcription and batch language
identification retain their independent Modulate configuration and endpoints.
Modulate Velma-2 batch requests (`POST /api/velma-2-stt-batch`, both `utils/stt/modulate_batch.py` and `utils/stt/pre_recorded.py`) accept
an explicit opt-in `language_hint` and never derive a hint from the routing `language` alone, so ungated callers such as chat voice messages
and desktop PTT stay unhinted. Only the gated callers (batch `provider_stt`, quarantine recovery and speech-redrive in
`recovery_recognizers`, and v3 `fast_finish`, decided once per pass) pass it, resolved via
`utils/stt/modulate_batch.py:single_language_hint_for_user[_async]` only when (1) the declared language is a verified Modulate code that
batch Parakeet cannot serve (`config/stt_provider_policy.py:modulate_language_hint`, 36 languages plus legacy aliases `iw->he`, `in->id`,
`fil->tl`, `nb/nn->no`), and (2) the owner's cached transcription preference has `single_language_mode=True` (failing open to auto-detect
with `record_fallback` on `stt_prerecorded` or `conversations_v3`). Parakeet-served codes (`en`, `pt`, `es`, etc.), multilingual users
(`single_language_mode=False`), `'multi'`/`'und'`, and unmapped values omit the field so Velma-2 auto-detects. The Go session vendor path
(`backend-go/cmd/workerd`, owners pinned `to_go`) applies the same two gates (`backend-go/internal/adapters/speech/language_hint.go`),
reading `single_language_mode` under the deletion fence with a 750 ms bound and failing open on
`omi_fallback_total{component="stt_prerecorded"}`.

An explicit `STT_ROUTING_TARGETS_JSON` registry overrides the default registry. Parakeet's live RNNT model is English-only; the separately
deployed Parakeet batch model retains its multilingual capability. Listen startup loads transcription preferences once and uses its
multi-language setting to request Modulate auto-detection. A client Parakeet preference can prioritize Parakeet only when that live-model
capability matches; it never overrides the selected service/language/model tuple. All providers implement the `STTSocket` ABC and are
wrapped by the universal `GatedSTTSocket` VAD gate.

When `STT_ROUTING_MODE=shadow`, listen computes the cost-ordered, capability-filtered primary against static selection and counts agreement
without changing connections. `on` applies that policy only to the stable UID cohort selected by `STT_ROUTING_ON_PERCENT` (default zero).
The [STT design](../../utils/stt/ARCHITECTURE.md#cost-ordered-health-gated-live-routing) owns the algorithm and the [live STT routing
runbook](../runbooks/live-stt-routing.md) owns PromQL, stages and rollback. The contract:

- **Permissions first.** Ramp-withdrawn or account-quarantined targets are denied on every dial path, in every mode. An entirely empty
  permitted set raises a bounded chain-unavailable rather than dialing. Router errors and cache faults restore the filtered configured
  order: permitted registry targets for canary sessions, the filtered family chain for everyone else. Redis refresh/write work stays off
  connect with a 75 ms default deadline.
- **Binary fleet health.** The gate reads classified provider errors and completed text, with shared 5%/25%/100% recovery trials. Promotion
  additionally needs 30/60 admitted outcomes from 10/20 distinct users after a 300/600-second trial dwell on the Redis clock. Failed trials
  require the same failure-user breadth as fleet benches. There are no worst-provider probes or score ranking.
- **One settlement per leg (cost-v8).** `LiveLegOutcome.settle` settles both source-leg fallback and router observation exactly once. A
  first claim after client disconnect/inactive/shutdown excludes the death; no-text, deadline-only, teardown, idle/request timeout,
  rotation, local capacity and audio/client causes are censored and neither bench nor promote. Pending hops settle within a 30-second
  telemetry-only degraded bound. Healthy evidence admits three outcomes per UID fingerprint per target per five-minute window.
  Never-refreshed snapshots are NaN.
- **Never empty by health.** All-degraded selection uses stage, observed provider error rate, then cost. The terminal target keeps its full
  eligible share when no cheaper stage-100 target can absorb the session. If every candidate is capacity-blocked, one least-recently-refused
  candidate may dial through its normal circuit/admission gate; `capacity_full` cools a leg for five seconds process-locally and is not
  provider disruption.
- **Scoped state.** Shared state is namespaced by deployment stage and a hashed endpoint/credential identity (`cost-v8` cost and lease keys;
  `fleet-v2` endpoint-scoped selection/probe/score keys plus a credential-only account bench that survives endpoint rotation). Evidence from
  one endpoint never moves its siblings, while account quarantine is credential-wide. Endpoint breakers are bounded at 64 identities per
  process, evicting only the oldest closed breaker; while all are open or half-open a new identity is refused. Rotating a key clears only
  account/quota state. While routing is off, only family account benches apply. An unread language is unknown, not healthy.
- **Connect-refusal backoff** is separate from account and health benches: three target-local 429/connect refusals within 10s cool the
  target for 2/4/8/10s. If backoff suppresses every otherwise-admissible route before any real dial, one earliest-cooldown-expiry target
  still receives a bounded attempt, without claiming the probe slot or extending cooldown on refusal; it emits the bounded connect-backoff
  `escape` event and shared fallback telemetry. Account, failed-target, capability, window admission, and recovery time/attempt exclusions
  remain hard.

The recovery terminal-after-text alert aggregates
all `backend-listen-metrics` traffic, including stable and former-canary series;
the pinned recovery flag is enabled across production listen. See the
[routing runbook](../runbooks/live-stt-routing.md#router-on-readiness-controls-default-off).

Live-socket, batch, and auxiliary STT error paths route exception strings and provider frames through `sanitize_provider_error()`, which
emits only a validated numeric status (`code=`), a canonical diagnostic phrase or `[redacted]` (`diagnostic=`), and a closed-set exception
category (`exception_type=`), capped at 160 characters, because provider bodies can carry account details, signed URLs, paths, or transcript
text. Severity and the typed death/close classification are unchanged. Raw provider text stays latched on `death_reason` for classification
and failover; router-boundary logging, rethrows and the Deepgram SDK's own private logging can still surface it.

Soniox streams final token deltas whose network-frame boundaries can split a word. Its adapter retains the pending word across frames until
whitespace, a speaker change, a gap of at least three seconds, or the provider's `<end>`/`<fin>` marker establishes a boundary. The same
response can also establish it: a non-final spoken token that starts with whitespace right after the finals, or, with no spoken text left
non-final, `total_audio_proc_ms` at least one second past the retained word. A 4,096-character limit bounds accumulation; non-final and
translated tokens do not enter the spoken transcript. Segment times use the provider's `start_ms` and `end_ms`, minus speech-profile
preroll. Listen retains a normalized primary-language profile across failover. For a non-English multilingual session, Soniox gets filtered
primary-plus-English `language_hints` while language identification remains enabled. A separately allocated routing arm may try Soniox
first; it falls through to the normal provider chain on a failed connect. The adapter carries the agreed language of final tokens as private
metadata; the listen receiver removes it before persistence.

Audio-timeline v2 retains at most the configured segment-buffer limit in each of its pending and unplaced fallback queues. If pending text
fills the first queue, new text enters the legacy transaction as unplaced, retaining its ID and SEND conversation owner. If both queues fill
during a store outage, admission raises an explicit capacity error and emits a metric; the callback cannot buffer transcript indefinitely.

A retry after an ambiguous commit filters IDs already stored inside that transaction, plus the durable `live_transcript_replay_receipt`:
segment IDs absorbed by an earlier committed merge no longer exist in the stored transcript, so the receipt's commit buckets also count as
seen.

- The receipt is written in the same `transaction.update` as the merged transcript, holds the newest two absorbing commits of at most 128
  absorbed IDs each, and is stored encrypted and zlib-compressed regardless of the document's data-protection level.
  `prepare_conversation_for_read` drops it before any read response.
- A pure replay or a write that absorbs nothing leaves the receipt byte-identical; a replay that also carries fresh text keeps that text as
  its own segments without rotating the buckets. A batch larger than 128 unique incoming segments absorbs nothing, so every supplied ID
  survives in the transcript instead of overflowing a bucket.
- While a same-owner retry sits in the unplaced fallback lane, whose lag is unbounded, normal absorbing writes for that owner defer back to
  the pending queue so they cannot age a pending ambiguous ID out of the two-commit window; photos and other owners still drain. The normal
  retry budget is bounded (.5/1/2/4/8 s scheduled).
- A document without the field has no historical absorbed-ID coverage; its first absorbing commit starts the receipt.

When VAD requests finalization, Soniox queues a `{"type":"finalize"}` text control after accepted audio. Receive completion and synchronous
`finish()` flush the last committed word exactly once; asynchronous draining awaits that callback even when the provider completion deadline
expires. Off-loop finish and finalize calls schedule their work on the provider loop (`tests/unit/test_soniox_token_boundaries.py`). The
live transaction merges incoming words after applying current speaker identity and reads manual speaker receipts inside the transaction
before joining segments; receipt-covered words remain separate.

The managed Soniox leg keeps active VAD gating: after speech it forwards the four-second hangover, then withholds silence and sends a
keepalive control every 10 seconds. A VAD boundary also queues `finalize`; the provider emits `<fin>` after finalizing already received
audio. Neither control carries PCM or adds a send span. See Soniox's [keepalive](https://soniox.com/docs/stt/rt/connection-keepalive) and
[manual finalization](https://soniox.com/docs/stt/rt/manual-finalization). Provider timestamps are placed against the compact accepted-send
ledger: pre-roll and hangover use receiver PCM, while withheld silence contributes no send span.

Segments buffered in `realtime_segment_buffers` are sorted by `start` time
before processing — this corrects non-deterministic WebSocket arrival order
from providers like Modulate whose internal parallelism can deliver shorter
utterances before longer ones.

The realtime mentor producer (v2 `conversation_mentor_v2`) is deleted; no
realtime batch dispatches mentor evaluation. The remaining feed/outcome HTTP surface and its compatibility state are defined in
the [proactivity v2 contract](../proactivity_v2/CONTRACT.md).

Live episodes, which consumed these realtime batches for running occasion notes, are retired (SCA-5535).

Provider speaker labels are connection-local. Before a live segment enters a
conversation, listen stamps the actual `stt_provider` and an opaque
`speaker_id_scope`. The scope advances whenever the provider changes and is
new for every client reconnect. A conversation-local allocator hydrates the
persisted IDs, then maps `(speaker_id_scope, speaker label)` to the next small
integer `speaker_id`. Therefore Deepgram `SPEAKER_0`, Modulate `SPEAKER_00`, and
a reconnect that restarts either provider's numbering cannot share an identity.

The same boundaries also split one person into many ids: every reconnect, failover, and uploaded sync chunk (`sync:{segment_id}`) restarts
numbering. Processing therefore resolves speakers for the whole conversation before it summarizes
(`utils/conversations/speaker_resolution.py`, called from `process_conversation` on every trigger).

- **Evidence.** When every capture scope is a sync chunk, it embeds each segment of at least 1s from the stored private cloud sync audio
  (each chunk blob decoded on its own). Live scopes always require each segment to prove placement through sync chunks, the v2 marker, or a
  validated capture span (see "[Trusted capture-span placement and live speaker
  resolution](audio-timeline-v2.md#trusted-capture-span-placement-and-live-speaker-resolution)"), because misplaced audio would merge the
  wrong voices. Embeddings are cached, encrypted, at `audio/{uid}/{conversation_id}/speaker-embeddings.v1.enc`; conversation/account
  deletion purges the cache with the audio.
- **Clustering.** `utils/stt/conversation_speakers.py` clusters the embeddings (average-linkage AHC at cosine 0.70, then fragments within
  0.60 of a voice with at least 30s of speech are absorbed into it), matches each voice's pooled centroid against enrolled voiceprints at
  0.50 + 0.10 margin (the per-clip 0.65 would name a companion the owner), and merges voices that match the same identity. Manual receipts
  constrain it: a labeled `speaker_id` keeps its id and is one voice with every other id labeled as the same person; two different labeled
  identities never merge.
- **Output.** Every covered segment gets `speaker_id_scope = conversation:{id}`, `speaker = SPEAKER_{id}`, and, for a voiceprint match,
  `speaker_match_source = conversation_voice`. The result rides the normal processing write (fenced by `sync_content_revision`).
  `speaker_resolution` tells clients whether ids are people: `resolved`, `capture` (one scope, no audio: capture's ids stand), or
  `unavailable` (restarted numbering and no audio: count no ids; Flutter presents them as provisional). `participant_speaker_ids` are voices
  with at least 10s of speech.
- **Bounds.** The stage fails open onto capture's ids; `CONVERSATION_SPEAKER_RESOLUTION_ENABLED=false` disables it.
  `CONVERSATION_SPEAKER_RESOLUTION_BUDGET_SECONDS` (45; a ceiling of 120 on backend-sync, see `utils/conversations/speaker_budget.py` and
  [the change note](changes/2026-12-13-speaker-resolution-budget-cap.md); a run that ran out of time can get one background labels-only run,
  see [its change note](changes/2026-12-13-speaker-label-rerun.md)) and `..._MAX_EMBEDDINGS` (1500) bound one run, which resumes from the
  cache next time. Every early exit retains its aggregate reason (`no_audio`, `unaligned_audio`, or `no_embeddings`).

Owner-recognition diagnostics are observation only. Live refusals emit at most one `event=owner_recognition_diagnostics kind=live_refusal`
summary per reason per generation; `kind=live_progress` (enqueue, profile load, score, publication), `kind=live_checkpoint` (early
finalization sample) and `kind=live_stop` (drain/rollover) share that bound. Logs carry UID, conversation, recording, socket, and speaker
scope; UID never enters a Prometheus label. Budget refusals reuse the existing `cap=voice|socket|both` counters. Resolver exits carry the
same attribution and pass name, including separate `private_cloud_disabled` and `endpoint_unconfigured` reasons.

The conversation's internal `owner_recognition_diagnostics` field contains only whitelisted counts, enums, durations, and IDs: no
transcript, audio, embeddings, distances, or secrets. It is omitted from client JSON and schema. At most four live generations, eight scopes
per summary, and 8 KiB of encoded metadata survive. The first-resolver summary is immutable across later repair and reprocessing. Live
metadata piggybacks on identity flushes; each closed socket/conversation/generation claims at most one standalone transactional write
attempt at drain or rollover, never on the segment loop, and it can advance the document revision once and invalidate an overlapping
late-repair CAS. A stopped generation freezes its summary so an in-flight old task cannot claim success in the successor. Optional metadata
is omitted if the document would exceed the 900 KiB size guard; failures preserve existing metadata and allow content writes to continue.

Pre-recorded STT results from providers such as Modulate and Parakeet are normalized before they are written as transcript segments.
Consecutive entries from the same speaker may be merged when their gap is under 30 seconds, but no normalized segment may span more than 30
seconds. A longer provider entry is split into contiguous equal-duration slices with its text distributed evenly; a slice is never emitted
without text. Normalization capitalizes only a segment's first character and keeps the provider's casing for the rest, so sync's text-based
speaker naming can match an introduction such as "my name is Sarah". Post-processing stores the normalized result under the `prerecorded`
transcript model; the former `fal_whisperx` collection is a legacy read path only.

The mobile `/v2/voice-messages` route uses the same pre-recorded decode and VAD boundary before it starts chat generation. If strict VAD
finds no speech, the SSE response ends with a typed `error:` frame whose error is `no_speech` and whose outcome is `expected_silence`; it
never completes as an empty HTTP 200, and it records no chat-quota question.

Every `/v4/listen` stream receives a durable, user-scoped `recording_session`
resource before it creates or resumes a conversation. A client-generated
`client_conversation_id` remains that resource's ID when present; legacy
clients receive a server-generated UUID. The optional
`conversation_role=meeting` marker is supplied by desktop after a
machine-observed call-start boundary; omitted or invalid values remain
`ambient`. That bounded marker is durable session provenance committed at
OPEN; finalization does not rewrite it based on how long the session lasted.

Meeting treatment is a separate finalization decision. A desktop meeting that
was neither discarded nor created by a maximum-duration rotation is eligible
only when its durable `started_at` and `finished_at` span at least five minutes
and its non-empty transcript covers at least 60 seconds of speech. Speech time
is the union of valid segment intervals, so overlapping microphone and system-
audio transcriptions of the same remote speech count once. The backend uses the
result to gate the meeting Chat receipt and records the verdict, reason,
duration, and deduplicated speech input on the durable finalization job. The
conversation document carries only a read projection. Desktop completion
notifications consume that projection. The synchronous desktop upload route
writes the same deterministic completed-job receipt and returns its projection.
Short or mostly silent calls still finalize as ordinary conversations, with
their original role and provenance unchanged.

The resource atomically binds the recording to exactly one conversation, so
reconnects return the original canonical mapping rather than falling back to a
user-global Redis pointer.

The backend emits a `conversation_session` event carrying that recording
identity:

```json
{
  "type": "conversation_session",
  "conversation_id": "<uuid>",
  "recording_session_id": "<client_conversation_id>",
  "status": "in_progress",
  "lifecycle_version": 1,
  "lifecycle_phase": "in_progress",
  "lifecycle_sequence": 0
}
```

`conversation_session`, `memory_processing_started`, and `memory_created`
carry the same versioned envelope. Clients must accept an envelope only when
the recording and conversation IDs match their local session and the sequence
is higher than the last accepted sequence. The phase is part of the contract:
`in_progress`, then `processing`, then a terminal `completed`/`failed`/
`discarded`. Older events without the envelope retain the legacy identity and
timestamp compatibility path only.

`RECORDING_SESSION_MODE=dual_write` is the safe default: it persists and compares the durable binding while preserving the legacy proposed
route on a mismatch. `shadow` has the same routing behavior for validation-only rollout; `enforce` promotes the canonical durable binding
and rejects durable-store failures. Mapping conflicts, stale-event discards, and legacy fallback paths use shared fallback telemetry for the
cutover gate. The resource contains only IDs, phase, sequence, schema version, and timestamps; it never stores transcript content,
credentials, or raw WebSocket payloads. When empty cleanup discards a matching active session, it writes `empty_row_removed_at` in the same
transaction that removes the conversation. Reconnecting to a missing conversation leaves the timestamp untouched. A `discarded` phase
alone does not establish why the row is missing.

The same recording ID is always a retry of its original generation: after a terminal result the backend returns that canonical binding and
its terminal envelope instead of rebinding it. A silence or status rollover on a live WebSocket receives a fresh server-generated recording
ID and can therefore bind a new conversation. If an empty-generation cleanup wins the Firestore transaction race against buffered STT
segments or photos, the late write is fenced rather than recreating the terminal parent; the listen handler opens one fresh generation and
replays that buffer once. The first-segment `started_at` value commits in that same content transaction.

Deleting an empty generation also sweeps its private-cloud audio, but only when that generation never registered any. Emptiness is decided
from transcript segments, photos and `has_content`; `audio_files` is deliberately not part of the test, so a recording whose STT produced
nothing while the provider was failing can reach this delete with real audio registered. Those bytes are the last surviving copy and are
kept under `chunks/{uid}/{conversation_id}/`, which has no lifecycle rule. The decision reads the snapshot the delete transaction actually
removed rather than re-fetching the document, because a separate fetch races the pusher's registration write.

When a mid-session delete removes a conversation between the private-cloud flush's existence read and its `audio_files` commit,
`update_conversation` returns `False` instead of raising, and the flush takes the same stop-syncing path as any other deleted owner.

## Demand-processing intent and sync settlement

Demand processing (default off) accepts only an explicit boolean `surface_open`
from opted-in clients. Legacy listen `foreground` / `transcript_visible` frames
remain telemetry when server flags turn on. Phone foreground and Mac main-window
visibility also report independently of listen sockets. In-flight reports retain
close/occlusion changes; failed closes retry on the next 30-second heartbeat.

Tier priority does not bypass sync append settlement: the existing
`SYNC_REPROCESS_SETTLE_SECONDS` (production 600 seconds) extends one durable
reprocess obligation, with a 59-minute demand ceiling for continuous appends.
Redis scheduling, open-time priority promotion, Redis-loss fallback and worker
claims all retain this content boundary. Invisible effects remain independently
coalesced and may run immediately on explicit demand. See the
[demand-processing runbook](../runbooks/demand-driven-processing.md).

### Offline upload status ownership

`GET /v2/sync-local-files/{job_id}` limits each UID to 40 polls per 20 seconds
(HTTP 429 with `Retry-After: 20`). It reads the job without mutation and checks
the authenticated owner before attempting stale Cloud Tasks recovery under the worker's run lease.
An old progress timestamp alone cannot fail an active worker, override standby, or replace a concurrent
completed result. Inline coordinators retain terminal-write authority. See the
[two-lane sync runbook](../runbooks/sync-two-lane.md) for recovery and retained-audio limits.

`DELETE /v2/sync-local-files/{job_id}` covers uploads in the Python queue and in cap holds. For a handle of
workerd (`bp_go_`) it answers 409 `sync_job_processing` with `Retry-After: 300`, and the phone repeats the request.
`omi_sync_owner_cancel_total{queue="go"}` counts these answers.

On the Python route, authentication and Python batch status reads share
`SYNC_STATUS_READ_DEADLINE_SECONDS` from request arrival (default 8 seconds, 0 disables both limits).
An auth timeout returns 503 with `auth_deadline_exceeded` and `Retry-After: 1`.
After authentication, an expired batch read returns 200 with `processing` and a 3-second poll hint.
A transient Firestore transport failure during the status transaction returns 503 with
`Retry-After: 10`. None of these responses acknowledges audio custody.

### Sync backfill handler-budget deferral (Cloud Run request timeout)

`backend-sync-backfill` runs each Cloud Tasks sync job inside one `POST /v2/sync-jobs/run` request. Stale sequencer epochs and no-op
deliveries skip cohort warming; real work warms membership after the run-lock and terminal/convergence checks. A valid sequencer claim
carries its prior Redis job snapshot back to the route. Locked retries and the final terminal re-read stay fenced. Cohort-only timeouts
retain the queue-owned 409 after a confirmed lock release; an uncertain release keeps the preserved-lock continuation. Paid-work timeouts
preserve their lock and staged audio.

Starlette's `TimeoutMiddleware` answers its route cap (`HTTP_SYNC_JOBS_RUN_TIMEOUT`, default 1500 s) with a 504 without cancelling the
downstream pipeline, so the handler ends the attempt itself: one budget (`SYNC_JOB_HANDLER_BUDGET_SECONDS`, derived at startup to sit
strictly below the route cap, the Cloud Tasks dispatch deadline, and the run lock's TTL minus `SYNC_JOB_RESPONSE_MARGIN_SECONDS`) wraps
payload parsing, lock admission, staged-file downloads, and the pipeline as a single deadline. Sequenced deliveries capture that deadline
before the wrapper's `begin_job` and prior-job reads.

On expiry the handler defers instead of failing, in this order, under one absolute post-budget deadline:

1. Persist the chain count on the sequencer owner FIRST (`budget_deferrals` in the task payload, `active_budget_deferrals` on the owner). A
   failed write returns the queue-owned 409 (`owner_write_failed`) with no replacement left orphaned.
2. Write a `deferred_until` marker on the Redis job (replacement time + `QUEUED_DISPATCH_STALE_SECONDS`).
3. Enqueue one delayed replacement task past the preserved run lock's TTL (`RUN_LOCK_TTL_SECONDS + 60 s`), and ack 200 with status
   `deferred_handler_budget`.

A mid-flight lock acquire that cannot be settled returns the queue-owned 409 (`acquire_unsettled`). When the enqueue definitively failed,
the compensating marker clear is best-effort: a clear that also fails records its own fallback (`marker_clear_failed`), because the
surviving marker keeps suppressing stale recovery.

Status polling honors the marker: a deferred job (`processing` or `queued`) is not stale until `deferred_until` passes. An overdue marker
resumes normal staleness, so a lost replacement self-heals through the poll's run-lease finalizer. When the chain spends the whole attempt
contract (`SYNC_TASKS_MAX_ATTEMPTS`), the handler returns the queue-owned 409, and the UID sequencer's sweep terminalizes the abandoned
Redis job (reason `sync_budget_chain_exhausted`) before releasing its owner; a still-future marker keeps the owner until its horizon. A
fence job whose content ledger durably completed before the terminal write converges that result instead of failing (`ledger_converged`).
The terminal handoff is required before the lane advances, is retried on transient Redis failures, and is fenced by an atomically acquired
run lock: an unacquirable lock retains the owner, so finalization never races a live attempt.

## Offline speech continuity

Sync uses the same default speech-gap boundary as realtime: silence of at least
120 seconds splits conversations. VAD-segment timestamps and last-word ends define
incoming intervals. Empty VAD or STT creates nothing and cannot bridge records.
A VAD-admitted segment whose provider response or normalized transcript is empty
gets exactly one identical bounded `prerecorded` retry; a second empty is valid
`expected_silence` — no conversation or partial-result writes, but the segment
still persists its processed markers so a Cloud Tasks redelivery skips it (a
completed job also persists its content ledger), while an exception on the
retry keeps normal failure classification.
Transactional intake joins connected sync-owned speech components independent of
arrival order, keeping existing IDs on append and redirects for genuine bridges.
Reconnect IDs do not partition membership. Missing explicit targets and empty live
stubs use ordinary temporal assignment; stubs remain untouched. Explicit targets
with real live transcript or photo content retain live attachment and identity.
Source, device and lock state isolate components; unknown device is its own partition.

`SYNC_LIVE_OVERLAP_ENABLED` defaults on. An unstamped upload can adopt a completed or in-progress live conversation when its speech interval
strictly overlaps that row, both rows identify the same known device/source/lock partition, and the live row has content and live
provenance. Discovery reads only interval metadata (up to 128 rows, 10-second RPC deadline); the assignment transaction rereads and
validates all candidates, preferring the greatest overlap. Empty reconnect stubs, touching intervals, other devices and deleted rows stay
excluded; explicit targets retain priority; live identities are never donated into each other. Adoption pins `started_at` even without
`audio_timeline`. Earlier sync speech keeps its exact negative offset and is marked `unplaced`. Fresh live writes advance
`sync_content_revision` for every adopted target, so an older processor cannot overwrite a delayed live final. Neither safeguard depends on
the lineage rollout allowlist.

MCP detail, batch-detail and search projections clamp pre-origin `start`/`end` and search `start_ms`/`end_ms` at zero without changing the
stored segments, pinned `started_at`, text, ordering or fetch budgets. A line wholly before the origin therefore has a zero-duration public
interval and supplies no valid playback window. In-app consumers of the shared transcript-search builder keep its original clocks.

This admission creates no hidden donor and no pending merge debt. Lookup failure uses ordinary retained sync publication immediately; live
document capacity exhaustion uses the size-rollover fallback. Storage/commit failures still propagate to durable job retries. Set
`SYNC_LIVE_OVERLAP_ENABLED=false` on the four sync writers to restore the old admission path. Bounded `event=sync_live_overlap` outcomes
distinguish merged, published and lookup-failed attempts without account or transcript labels.

Compatibility is equality of source, device and lock state: two locked captures are compatible, so locked chunks merge, append to a locked
explicit target and deduplicate on retry exactly as unlocked ones do. An incompatible explicit target always falls back to compatible
temporal assignment and stays untouched, which can retain speech already present in that row as a second conversation. A stored retry anchor
whose provenance changed is still rejected rather than replaced.

Classified persistence failures (`provenance_mismatch` and `redirect_cycle` conflicts, the recognized Firestore document-size marker, and
the data-shape exception classes) count as strikes in the repeat-failure cap: three matching failures of the same content within 24 hours
pause it for 24 hours, after which it is admitted again automatically. Nothing pauses on the first occurrence or permanently. A batch with
at least one classified failure earns the strike even when sibling segments succeeded; differing fingerprints in one batch share the
`persistence:mixed` token. Sibling checkpoints and partial results are kept, the failed-job response retains local WAL audio, and completion
is never reported. Unknown Firestore 400s, expired transactions, contention and transport failures are never strikes.
`sync_assignment_target` reports bounded `mismatch` tokens (`lock` only when lock state differs); `sync_persistence_exception` reports
`firestore_error` and `firestore_doc_kind` (`conversation`, `donor`, `sync_day_index`, `sync_recent`, `other` or `none`, never ids).
Persistence failures use provider/model `unknown` and `sync_persistence_failed`.

A temporal merge only grows the canonical conversation, so a long run of adjacent chunks can reach Firestore's 1 MiB document limit.
`assign_in_transaction` plans the whole write without writing, estimates the encoded canonical (`utils/firestore_document_size.py`), and
when a growing write would exceed `SYNC_CONVERSATION_BYTE_BUDGET` (900 KiB) it re-plans in the same transaction with that conversation
excluded as target, donor and bridge. Every retry, deletion, provenance, receipt and smart-merge fence re-runs, and only the speech the full
plan found new moves on, to the next eligible conversation or a new one
(`sync_assignment_target reason=size_rollover outcome=rolled_over trigger=estimate`, one event per committed plan, with an `excluded`
count).

- Each accepted rollover is re-checked until it fits. An identical retry plans the same rollover and deduplicates into it. A dedupe-only
  retry writes in place only when the projected document fits; otherwise it acknowledges already durable speech without a write.
- When no ordinary safe home exists, incoming speech goes to a deterministic fresh sync row with no inherited transcript, split across fresh
  rows at segment boundaries if needed, with every part sized before staging any write. A single indivisible segment that exceeds the budget
  rejects the entire transaction with keyed `reason=size_rollover_unavailable outcome=rejected`, preserving the input for retry.
- Batch live-record replacement uses the same encoded pre-write gate and honours commit-proven full targets. If a commit is still rejected
  for size, and the message names a conversation (or no document), `assign_sync_conversation` retries once with it marked full
  (`reason=size_limit_retry outcome=rejected`, then `trigger=commit_limit`); a second rejection, or one naming an index document, fails as
  before and earns a strike.

`models/conversation_continuity.py` owns the shared predicate. Realtime can configure its timeout per session, while WALs do not carry this
setting and sync uses the default. Bridge effects use existing merge/delete helpers; original donor audio remains available for late
uploads. Sync failure telemetry is fixed-shape: segment and job log events carry a closed pipeline-phase token and a bounded exception
class, correlated by hashed UUIDv4-only `job_ref`/`attempt_ref` fields, never metric labels and never exception text, audio, paths, or user
identifiers. See `utils/sync/ARCHITECTURE.md` for recovery and indexing limits.

### From-segments uploads finish in the finalization job

`POST /v1/conversations/from-segments` validates the upload, stores the transcript
and admits the durable finalization job (the one `/finalize` uses). No model runs
in the request. It answers 200 with the finished conversation, waiting up to 20
seconds for it; past that it answers the retryable 503
`from_segments_processing_in_flight`, and a retry of the same upload reads the
same row and never creates a second job. An upload with no session id gets one
derived from its content.

Uploads carrying BYOK keys, deployments without Cloud Tasks and the developer API
run the notes in the API process, because a job cannot hold request keys and the
developer API answers with the finished conversation.

A delete during processing wins: the job finds the row gone, or the recording's
session id tombstoned, and writes nothing. See the
[change note](changes/2026-12-22-from-segments-durable-handoff.md).

### Historical sync queue retirement

Redis sync jobs retain their 24-hour TTL by default. Two write-time settings accept integer seconds from 3600 through 86400; unset, invalid,
or out-of-range values preserve 86400. Neither rewrites existing Redis entries, and rollback restores the default for future writes only.

- `SYNC_JOB_COMPLETED_TTL_SECONDS` changes only the TTL atomically published with a winning `completed` mutation (both legacy and
  run-token-fenced CAS). Queued, processing, failed and partial failure records, pending indexes, retry checkpoints and run leases keep
  their lifetimes. With a shorter window a client returning later may see 404 and re-upload its retained WAL; content/segment deduplication
  still applies.
- `SYNC_JOB_METRIC_ONCE_TTL_SECONDS` changes only `terminal_outcome_metric` and `segment_outcome:*` guards. A retry after this window can
  count telemetry again; `speech_ms`, `dg_ms`, `usage` and unknown tags retain 24 hours. Do not shorten billing guards based only on nominal
  retry count.

Backfill ownership and expired-head retirement are defined in [the two-lane runbook](../runbooks/sync-two-lane.md#expired-head-retirement-train-1). Under `SYNC_BACKFILL_RETIRE_EXPIRED_AT_CLAIM`, Redis-absent unbound waiting work is retired transactionally before dispatch, with a bounded loop and a per-job run lock. Dispatching owners are reconciled under the same guard; running/bound work remains protected. Retirement emits `sync_backfill_expired_retired` and never counts as completed transcription or deletes client audio. Flutter/macOS retain queued WAL audio for completion or 404-triggered re-upload.

Backfill admission transactionally creates or repairs its sequencer owner. Completion and retirement transactionally park empty owners outside the hot reconcile query while retaining their fencing epochs; admission wakes them atomically. The bounded pending reconcile scan self-heals legacy missing owners over a configurable window (default 30 minutes), honors the staggered deadline before claiming or retiring waiting work, and meters `sync_backfill_owner_repaired`. The operator-only dry-run/apply procedure is in [backfill owner repair](../runbooks/sync-two-lane.md#backfill-owner-repair).

### Sync VAD segment cache

`vad_is_empty(..., cache=True)` stores sync VAD segments in Redis for 24 hours by
default. `VAD_CACHE_TTL_SECONDS` is read when each cache entry is written and
accepts integer seconds from 300 through 86400; unset, invalid, or out-of-range
values keep the 86400-second default. It is declared at 86400 for the backend,
sync, and sync-backfill Cloud Run services in both dev and prod. A cache miss
recomputes VAD, so a shorter setting reduces cache residency while increasing
repeat VAD work. Existing entries keep their original expiry.

The default-oldest `SYNC_BACKFILL_ORDER` policy can select descending pending
capture time for a UID cohort, including persisted work draining while sequencer
admission is off. Direct tasks receive a bounded newer-first eligibility
preference; Cloud Tasks does not guarantee order among eligible tasks. Segment
assignment remains chronological within a job, and atomic interval intake
merges late earlier chunks across jobs. The existing pending sweep retires
Redis-expired old tails without modifying a newer active owner, audio or user
data. Index prerequisites, cohort controls and limitations are in the
[newest-first rollout](../runbooks/sync-two-lane.md#newest-first-rollout).

### Recent LEGACY offline-sync admission

V2 resolves identity from `X-App-Platform` + `X-Device-Id-Hash`, but grants
DEVICE_BOUND capture-time trust only after verifying `X-Omi-Sync-Capture-Manifest`
and the server conversation window. A present device header alone is not proof.
Pure offline capture has no such server window; partial conversation drains
cannot claim the existing immutable manifest either.

When legacy mode is `on`, whole LEGACY batches whose oldest capture is within `SYNC_FRESH_MAX_AGE_SECONDS` can enter fresh capacity,
including the fail-safe `on` path when the ramp read fails. In `draining` or `dark`, this promotion is disabled. The optional promotion
flags, cohort gate and Redis upload/byte budget were retired in [#24754](https://github.com/BasedHardware/omi/pull/24754). Existing
historical jobs are never moved, and trust remains LEGACY. A fresh-only hard restriction or daily ceiling still demotes a promoted LEGACY
batch to backfill before persistence and final admission metrics. DEVICE_BOUND fresh keeps its existing 429 response, and trusted manifests
their existing route.

**Future skew.** Capture times ahead of the server clock within the shared `SYNC_CAPTURE_MAX_FUTURE_SKEW_SECONDS` window (default 600s) are
clock skew and stay admissible without untrusted-backfill demotion. The window is an admission check only: staging boundaries enforce it
once per upload, while internal WAL/VAD clock reads accept derived segment names that may sit past it.

- Every accepted request computes one server-clock offset from admitted data only: `max(0, admitted audio end − server now)`. The router's
  staging seam uses the staged filename starts alone; the pipeline recomputes from the furthest segment end after VAD. A claimed
  `audio_end_seconds` past the admitted span plus one live-capture chunk of slack is clipped to it, so an inflated client claim cannot move
  the session matching interval.
- The offset applies everywhere a capture time meets server-clock rows: recording-session audio bounds, the minimal-redrive attach lookup,
  the recording-lineage planner's spans and query bounds, and the ±120s closest-conversation lookup. Stored `started_at`/`finished_at` shift
  by it as a pair (duration preserved, finish ≤ server now), while identity, chunk and lineage keys keep raw filename times so retry anchors
  stay stable.
- Retained private-cloud chunks persist their skew-normalized playback start beside the raw capture-clock chunk key (`v2_playback_start`
  blob metadata → `audio_files[].playback_start`, present only when every chunk in the part carries one), and playback `wall_offset` values
  are computed from that basis.
- Beyond the future window, or malformed, timestamps are refused with 400 plus a typed `code: 'invalid_capture_time'` body on V2. Deprecated
  V1 keeps zero future tolerance (legacy 400), because its inline pipeline runs at capture-time offset 0.

Sync accepts the released `_<timestamp>_u<ASCII decimal digits>.bin` collision
suffix with `SYNC_COLLISION_SUFFIX_ENABLED` on by default. Only the numeric
timestamp is parsed; raw filenames, bytes, signed claims, storage objects and
content identities remain unchanged, so same-time siblings stay distinct.
Clock-run markers and decoded `.wav` names retain this suffix. Set the switch
to `false`, `0`, `off` or `no` to refuse new collision uploads; internal reads
and decoded WAVs still drain already admitted work. The existing early-clock,
future-skew and custody policies apply unchanged.

V2 admits pre-2024 reset-clock filenames when `SYNC_EARLY_CAPTURE_CLAMP_ENABLED` is unset or not `false` (default on). Such uploads retain
untrusted backfill pacing, without treating the invalid year as a lookback age; valid historical siblings still obey lookback. The server
records upload receipt time and packs early-clock audio in original timestamp/name order so the newest audio ends at receipt. Bogus
wall-clock gaps are discarded, audio duration is preserved, and early/normal clocks never share a packed unit. Early-clock client
session-time bounds are omitted from temporal lookup; raw filename timestamps, source order, content IDs and chunk identity stay unchanged.
Jobs freeze that clock or carry receipt time in their durable payload. `false` restores pre-2024 rejection; V1 keeps its original policy.

The future-clock V2 batch extension defaults off in code and bindings. Only stamps more than 24 hours ahead recover; the 600-second-to-24-hour band stays refused. Unmarked sources keep immutable owner/content receipt anchors; marked future runs preserve relative offsets. Retained provenance survives clock-window changes and missing-input repair. Untrusted parts use distinct stable identities and cannot join trusted conversations, episodes or temporal duplicate groups. Stale conversation targets are ignored for recovery, except a deleted one: the upload answers 400 `capture_source_deleted`, stores nothing and leaves the file on the phone. Only a stored job or an earlier completed receipt answers as received. Details and ramp metrics: [future capture recovery](changes/2026-11-15-future-capture-recovery.md).

`omi_sync_lane_admissions_total{lane,trust,reason}` and `sync_lane_admission`
record the final fresh-gate decision. Reasons include `recent_legacy_capture`,
`legacy_fresh_hard_restricted`, `legacy_fresh_daily_ceiling`. Per-file
capture-time admission dispositions (accepted, `accepted_future_skew`, `accepted_early_clamped`,
`rejected_future`, `rejected_early`, `rejected_malformed`) are counted in
`omi_sync_capture_time_total{outcome}` with an `event=sync_capture_time` log for
every non-plain-accepted outcome. No account
labels are added. Optional final-pass logs now include `lane` and
`duration_seconds`, covering decoding, embedding triage, diarization and naming
inside the adapter. These times exclude the preceding WAV download and are
not whole-job latency. See the [retired drain qualification record](../runbooks/sync-legacy-fresh-drain.md).

### Sync assignment contention retry

Fresh uploads can overlap for one account: clients serialize the HTTP POST, but continue uploading after the asynchronous 202 response, and
backfill sequencing does not exclude fresh/live writes. Atomic assignment reads/writes `users/{uid}/sync_assignment/recent`, relevant UTC
day index documents, and canonical/donor conversation documents.

`SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED=true` (default false everywhere) wraps sync assignment in the shared bounded contention helper.
Five outer attempts use fresh transactions and equal-jitter backoff (maximum 2.4s total sleep), retaining the SDK's five commit attempts and
the three-attempt expired-ID restart. The outer budget also handles read-time `Aborted`, which the SDK's commit-only retry misses. Only
explicit aborts/cause chains are replayed; ambiguous transport failures and unrelated invalid arguments still escape. The static
`firestore_transaction_contention operation=sync_assignment` log records retry/recovered/exhausted without identity/content fields. Disable
the flag to restore the previous boundary.

A later content revision may fence an older enrichment pass after its intake already committed; that job can ACK `outcome=superseded` with
zero successful segments. Prove convergence with processed-segment receipts and actual segment IDs in the surviving conversation; a
zero-success ACK alone is not proof of no loss. User-deletion/assignment supersession must not be treated as evidence that content landed.

Sync's trailing-edge `sync_reprocess_outbox` records the enrichment obligation before dispatch, including the batch projection's atomic
ready receipt. A host without a complete queue, sync worker handler, matching OIDC audience, and invoker identity persists `dispatch=null`.
The projection pump and backend-sync's two-minute sequencer sweep both repair due obligations. Repair can bind an incomplete legacy row
inside its CAS, rotating the task token while retaining version, quiet-window, and lease fences. Valid backfill bindings remain on their
original worker and queue. Unbound hosts skip invalid rows and increment `sync_reprocess_unbound_total{action="repair"}`.

### Mobile ring-download idle recovery

The phone's ring-storage reader retains its initial five-second response limit
and 30-minute overall limit, and ends an incomplete transfer after 15
seconds without further DATA following BEGIN/data. Radio arrival resets the
idle window before queued custody/disk work; control chatter does not. STOP
uses the original connection epoch, accepted notifications drain, and complete
records enter the existing durable phone WAL pipeline. The source remains
pending and no unproven frontier advance or processing success is invented.
This neither changes cloud job dispatch nor makes legacy firmware's early
reclaim durable. Scope and acceptance checklist:
`app/docs/offline-sync-stall-recovery.md`.

### Legacy sync double-empty recovery (dark)

`SYNC_EMPTY_MULTILINGUAL_RECOVERY_ENABLED` defaults to `false`. When enabled, legacy sync keeps its bounded empty-result confirmation, then
validates the local WAV and uses the same `recovery_disposition.inspect_audio` strict local VAD as batch recovery. Only an affirmative
zero-span result is silence. Positive spans use one independent Modulate multilingual dispatch (`attempts=2` disables client retries), with
funded sync admission rechecked before dispatch.

- **One paid call.** The owner-scoped `sync_empty_recovery` intent is keyed by the stable segment identity and has no application TTL. The
  call is claimed with atomic create and its encrypted response is persisted with a version precondition before parsing/assignment. A replay
  reuses the saved response; an unresolved intent fails closed without redispatch. Positive VAD after an already-multilingual double-empty
  stays retryable without a third call.
- **Results.** Nonempty recovered words enter the ordered assignment and durable segment checkpoint path. VAD/decode errors, malformed
  responses, empty alternate recognition, or empty postprocessing remain retryable failures and preserve retry material. This flag does not
  route jobs into batch or change intake.
- **Rollback.** Set the flag to `false`; no historical completion is rewritten.

While enabled, `sync_empty_strict_vad` logs the acoustic verdict **before** funded admission or multilingual dispatch: `speech`, `silence`,
or `inspection_error`, with lane, provider, a stable HMAC segment reference, full segment duration, strict span count and speech seconds;
never owner IDs or content.

### Sync finalize target recovery

`SYNC_FINALIZE_TARGET_RECOVERY_ENABLED` defaults on (unset/blank); explicit off or an unrecognized token restores strict donor-refresh
failures. After transcript assignment and audio persistence, donor refresh follows only the server-authored `sync_merged_into` returned by
the rejecting transaction, with at most 16 targets. Deleted/missing targets without a successor complete without refresh or donor
retraction. Other refresh errors defer cleanup, preserving donor tasks and the pending revision receipt; later appends retry it. Audio copy
remains strict, and the transaction still rejects writes into deleted conversations. Bounded `sync_bridge_refresh` reasons expose degraded
completion. Remaining internal finalize errors are retryable `sync_finalize_failed`, provider/model `unknown`, with a class/site-only
`sync_finalize_exception` diagnostic. Batch callers retain their privacy/receipt fences. Roll back with the kill switch on every sync-intake
service.

`STT_ROUTING_MODE=off` restores static selection on `backend-listen` while keeping recovery and quarantine enforced ([routing runbook](../runbooks/live-stt-routing.md#production-routing-off-rollout-2026-10-18)); transport-open minus settlement is diagnostic only.

## Operator minimal sync redrive

Operator redrive payloads may carry `redrive_mode: 'minimal'` to re-transcribe preserved legacy sync audio at minimum cost: Parakeet-only pre-recorded STT with no Modulate recovery, attach-first assignment to a compatible row within 10 minutes through the normal lifecycle owner, and one gpt-6-luna title per newly created row instead of conversation processing. Details and the kill switch live in `backend/utils/sync/ARCHITECTURE.md`.

Runtime STT-cap and ladder execution scope shares the 60-second, environment-fenced
Firestore token cache; session admission does not wait for it. Existing live sessions
retain admitted state until reconnect. See [runtime ramp and rollback](../stt-cap-dispatch.md#runtime-cohort-no-restart).

### Silent operator held-unit redrive

The paid epoch-2 operator can freeze an owner/time/ID-scoped held-only cohort and use `--silent`. The intent and assignment receipt retain
that choice; assignment stamps `sync_silent_redrive_revision` transactionally with the transcript. Enrichment for that exact revision
regenerates notes while deferring derived reminders/notifications and creation webhooks. Later ordinary revisions resume ordinary
processing. Serving and enrichment code must be deployed before paid silent apply; CLI-only rollout cannot guarantee silence. See [the
scoped redrive runbook](../runbooks/scoped-batch-redrive.md) for digest approval, canary/remainder prefix semantics and stop conditions.

An explicit `--ordinary-empty-independent` operator plan may buy one Soniox epoch-3 call for an exact ordinary worker-empty unit with
settled empty Modulate epochs 1 and 2 and valid input-bound worker speech. It preserves both spent intents and requires silent mode, fresh
census/plan approval, and all existing privacy, funding, policy and lease fences. Each owner-scoped plan is capped at two units and 47.6
recorded audio seconds; cross-owner execution still requires the lead's combined budget approval. Empty replies remain held. This grants no
runtime provider fallback.

New operator speech-redrive and prepared take-over markers distinguish
`paid_state: attempted` from `spent`. A validated words/empty response spends the
attempt; a caught provider failure permits one explicit retry with a rotated
token and retained failure receipt. Running/process loss and historical markers
never retry automatically. The CLI approval digest binds two maximum attempts,
and both count against spend and decoded-audio caps (including the ordinary
route's 47.6-second cap). Local refusals precede intent creation; measured speech
evidence survives without an intent. Historical no-call attestation is dry-run
only and cannot override validated paid evidence. See
[proof format and restrictions](../runbooks/paid-attempt-refusal.md).

### Stale reconnect recovery

Reconnect recovery claims at most ten `in_progress` rows older than one hour, newest eligible first. A per-user
`conversation_recovery_state/stale_in_progress` CAS cursor advances before attempts, including refusals/errors; value cursors survive row
deletion. Subsequent reconnects page toward older rows, wrap after the tail, and wait at least one minute between page claims. Each call
reads at most two ten-row pages plus cursor/deletion-marker state. Concurrent reconnects cannot claim the same cursor generation. The claim
transaction checks the durable account-deletion marker before writing, on the shared customer data plane. A process crash postpones its
claimed page until the next pass.

Discarded, deleted, locked and deferred rows remain protected. `omi_stale_recovery_outcome_total{outcome}` distinguishes accepted
handoff/empty deletion, not-admitted, error, oversized-close attempt, cancellation and current-session skip (unexpected inputs fold to
`unknown`). Acceptance is not worker completion. `STALE_IN_PROGRESS_RECOVERY_ENABLED=false` is the default-on feature's kill switch; it
disables this reconnect sweep only. The descending status/activity composite must be READY before shipment.

### Approved historical stuck-row backfill

Historical recovery uses the immutable `silent_backfill_v1` job policy and the
`SILENT_BACKFILL` trigger. It shares normal recovery admission and lease fences
but persists summary/title only, with no derived-work or delivery queues, and
stays silent on retries and replays. Noise closes are fenced, metadata-only, keep
transcript/audio and have a commit-revision-bound restore. Plan, kill switch,
pacing, receipts and approvals: [stuck backfill runbook](../runbooks/stuck-backfill.md).
Nothing scans or redrives by itself; applying a private plan needs separate
authorization.

### Sync admission: no-audio clips and bounded refusals

`POST /v2/sync-local-files` answers a framed clip with no audio payload (at most
the four-byte length prefix) with a 200 empty result before clock or age
admission. Nonempty members of a mixed request continue through normal intake.
A short encoded recording is never discarded for its byte size; decoded silence
still goes through VAD. Empty admission creates no job, transcript, conversation
or raw-audio archive.

A manifest-capable client opts in with `X-Omi-Wal-Retry: 1` on the multipart
POST. An eligible 503 can return a two-minute handle in that header. On an exact
retry the capture-manifest POST accepts the handle and can return
`X-Omi-Wal-Retry: check` with its manifest. Only then may the client PUT the same
claims and handle to `/v2/sync-local-files`. A typed 503 with recording-scoped
pacing keeps the WAL pending. A 204 or inconclusive probe continues to full
multipart admission. Only the multipart route acknowledges audio.

Other 400 refusals expose closed codes for malformed multipart, part count or size, invalid filenames and
invalid capture time. Filename/time refusals log UID-scoped metadata only; parser failures precede
authentication and show up in the client's `WAL Upload Refused` event. By default, an undecodable WAL returns
400 `audio_decode_failed`, so the client isolates it and keeps uploading. With
`SYNC_DECODE_FAILURE_TERMINAL_REFUSAL=false`, the retryable 503 can block later uploads. The server refuses
even a decodable prefix because a 202 would release the tail. The mobile ledger keeps refused audio. It never
resends `audio_decode_failed`, size or part-count refusals; others retry daily for seven days (capture-time
ones then weekly). It reports any refusal after seven days, asking nothing of the user.

### Deleted time

`users/{uid}/deletion_times/current` holds the periods, or everything so far, that an account's owner deleted. Only
`scripts/support/ops.py deleted-time` writes it, for a few accounts. Deleting single conversations never sets it.

Sound **recorded** in such a time is stopped on its way in and before it is transcribed. It is kept as it is and listed
in `users/{uid}/deletion_held` for a person: time, length, device and reason, no content. No reader of conversations
knows about it: what the servers already have must be erased
([runbook](../runbooks/support-operator-cli.md#deleted-time)). The rule is `config/deleted_time.py`, and
`backend-go/internal/platform/docstore/deleted_time.go` runs the same cases:

- **A time that is not proven is neither published nor erased.** The phone keeps the sound, or the servers do if they
  have it already, for as long as the account has a deleted time. A person can let it through.
- A time is proven if nothing cast doubt on the recorder's clock and it is at least 24 hours away from every deleted
  time, on both sides: a clock can be so far off without anybody noticing. A deleted time must end 24 hours before it is
  set, so what is recorded from then on never waits because of its date.
- For a file it takes an app that marks the clocks it guessed: iOS and Android since 1.0.571. The Mac app dates what it
  loads from a recorder with the time of the load, so none of its files is proven.
- Of a stored upload nobody knows the app's version. It is proven only if it is from a phone and came in an hour or more
  after the time was set, so through a door that knew it. An earlier one waits, whatever its date. What a server recorded
  live needs neither.
- Text is proven only from our Mac or Windows app, about what the computer heard itself, and not if it starts before 2024
  or ends more than ten minutes ahead. A phone does not say when it guessed, and a sender that does not name itself proves
  nothing.
- A piece waits whole. It is never cut, and never refused for good.
- What a person let through goes on at any age and whatever its date is worth. A time that was taken back stops nothing,
  and opens nothing that another one covers.
- Files, text and pieces without any time of their own are let through one by one, by the `item` that the list names. A
  date before 2024 is no time: it is a clock that was lost. Such a file is known by its device, name and bytes, and such a
  text by its device and session, or by its lines if it names no session.
- What waits counts as held only once it is listed. If that fails the sound comes again soon, with an alarm.

| Way in | Answer |
| --- | --- |
| `POST /v2/sync-local-files`, before anything is stored or counts as delivered | `409 record_capture_conflict`: every released app keeps the file, and current ones ask again each day. If the files of one request need different answers, `413 deleted_time_mixed` makes the phone (1.0.573 and later) send them one by one; other clients get the `409` for all. The exceptions of the age limit come first, and a file that was ever listed keeps its right to come in at any age. For an account that ever had a deleted time an old file without any of these gets the `409` too, listed as `too_old`, and never the final `422`: a phone gives up older files with it, also released ones that it did not send yet. Asking again gives such a file no right to come in |
| The same route served by Go | Handed to Python for an account on the list |
| Text of a recording (`from-segments`) | `422` for the whole recording, before a stored result is replayed. The client keeps it. Phones go on with their other recordings only since `c0163870` (iOS 1.0.622); older ones end the run at the first refusal, so no account gets a time before all its phones have it |
| A piece before a vendor call or the GPU, Python and Go | Waits like a partly deleted piece, with its attempts. The owner's newer sound passes it. A GPU result that comes back after the time was set is not taken and its sound waits. Go deletes it at once, Python with its ordinary cleanup of unused results. Under a legal hold, or if that cannot be read, it is kept |
| Sound that waits on the server for the monthly allowance, before it is sent | Goes on waiting there |
| Finish on the phone | No fast pass. The queue decides piece by piece. Asked again in the write itself, for a time set during the vendor call |
| Text of held sound from the phone (`held-audio/commit`) | `409 deleted_time` |
| A finished transcript before it joins a conversation, Python | Stays with its unit, which steps aside (`projection_privacy_refusal`, reason `deleted_time`). The owner's later units go on. The scan of held units brings it back once it may go on |
| The same in Go | The whole session waits, because a card is never written with a gap. What readers can see already stays. A session of which every part waits gets no card |

**Sound that waits is not deleted by its age.** Python's staged input has no such rule. The bucket of the Go servers
deletes a copy 7 days after it was written (14 or 21 for the moment), so workerd writes the copy of each waiting piece
anew once it is a day old (`renewDeletedTimeCopies`), also of pieces whose session waits for another one. `held` shows
`copy_kept_until`. A copy that cannot be renewed raises `kind=not_renewed`. An erasure finds the new copy as it found the
old one.

A live connection is not stopped: its sound carries no recording time. A device's first one since the border raises an
alarm and is listed, because after a lost connection it can carry older sound. Sockets that Go serves itself
(`LISTEND_DIRECT`) do not raise it. Imports and connected apps are not held either: they are not the account's own sound.

Each process refreshes the complete list every minute. Requests normally use it from memory. Failed refreshes log
`event=deleted_time_alarm kind=refresh_failed`. Without a complete list from the last 150 seconds, the process logs
`direct_lookup` and allows one second for a direct account read. If that also fails, even unlisted accounts must retry.
Uploads receive `429 backfill_capacity` with a 60-second pause, text receives `503`, and workers wait. A new process
waits up to three seconds for its first list.

**The fallback is disabled even with deletion checks on.** Only tests opt in. Enabling it requires explicit approval
and a code change in both services. It would permit the last complete list for at most 30 minutes from the start of
its successful read, with an immediate `kind=old_list` alarm per process and repeated alerts after failed refreshes.
A missing list or an unreadable account still blocks the request. A new cutoff could be absent from the list.
Require one full hour without this alarm anywhere in the fleet after setting a cutoff before relying on it or erasing.

`DELETED_TIME_ENABLED` is `off` (default) or `on`, in exactly these words; any other stops the process as it starts. Off
reads nothing. Turn on workerd and the batch workers first, then the routes. Once a real time is set it stays on.

Metrics: `omi_deleted_time_accounts` and `omi_go_deleted_time_accounts` (the length of the list, equal in all processes),
`omi_deleted_time_verdicts_total{site,verdict}`, `omi_go_deleted_time_verdicts_total{verdict}` and
`omi_deleted_time_alarms_total{kind}`. No workflow applies the log metric and alert, so an operator with write access to
both runs this once, from the repository root:

```bash
gcloud logging metrics create deleted_time_alarm --project "$PROJECT" \
  --config-from-file=backend/deploy/monitoring/deleted-time.metric.json
gcloud monitoring policies create --project "$PROJECT" --notification-channels="$CHANNELS" \
  --policy-from-file=backend/deploy/monitoring/deleted-time.alert.json
```

### Sync full-processing settle window (occasion architecture step 1)

`SYNC_PROCESSING_HOLD_ENABLED` is a default-on kill switch. WAL assignment stamps
`sync_processing_hold.pending_since` and `last_content_at` in the existing
content-revision transaction. Sync enrichment enrolls the durable enrichment
outbox, waits 600 seconds after the last content append or smart merge, and
rechecks the current row before any full notes/title/memory/task work.
`SYNC_PROCESSING_QUIET_SECONDS` tunes that window per call (default 600, clamped
to 120 to 600; malformed keeps the default), so clients that send no
end-of-recording proof can be moved without a release. The shared outbox stays
production/emulator-only; dev hosts keep local eager processing. The first
pending instant bounds the wait to 3600 seconds even with continuous uploads.
Rule-discard, live-in-progress, deletion, lease, account and revision fences
still apply. Cheap server-minimum titles and episode
attachment stay at intake.

A held donor's worker transfers custody to its canonical parent before acknowledging; it never processes the donor. Smart-merge survivor
refreshes for sync-touched rows hand off to this same outbox, then persist a `smart_merge.delegated_revision` receipt; only that committed
handoff permits another absorb while a refresh is owed. Live-only absorbs use the same handoff with a `before_notes` decision stamp:
`sync_processing_hold.merge_first` and outbox `merge_hold` select the independent merge-before-processing kill switch. The first survivor
notes supply the baseline and subsequent absorbs coalesce against it; unchanged, immaterial and capped work settles the merge revision
without a paid refresh. A raw survivor still passes the normal `SYNC_UPDATE` relevance policy on its first full processing. Rollback drains
live-only merge holds through their stored wakes and the repair sweep. Mixed sync/live obligations keep the independent sync window while
its switch remains on. New epochs reset their producer markers, so a historical live hold cannot disable a future one.

Successful automatic processing stores a content digest, word count and union speech duration in `sync_processing_hold.full_snapshot`, after
its effects return, through a revision-fenced completion transaction that rechecks the account-deletion marker. Failures retain the normal
retry debt. A paid-budget denial on an already summarized row reschedules the held obligation, preserving the only wake for late content
until funding allows processing. Unchanged content buys no further run. Late content must add at least 30 seconds of speech or 80 words; it
receives the same quiet window and at most one automatic re-finalization per canonical conversation. Small changes accumulate against the
last processed snapshot. Explicit Process Now, client finalize, first-open and user reprocess retain their immediate paths and satisfy a
pending hold when they succeed, without consuming the automatic late budget. Content is always retained even after the automatic cap.

Lazy memory/task effects reload the row and defer while its sync hold remains active: full processing must settle first, and neither the
quiet deadline nor demand priority bypasses this. A new settled effects mark clears the deferral and uses the updated notes/transcript
fingerprint.

**End-of-recording proof.** A phone that knows its recording ended says so with `POST /v2/sync-capture-end`: `recording_session_id`,
`end_type` (`user_initiated`, `silence_backstop`, `disconnect`), `last_speech_at`, `end_decided_at`, `sent_at` and `pending_wals`, all
device-clock epoch seconds and counts. A null `last_speech_at` types the end but never proves it (`no_speech_clock`). The marker is stored
as `capture_end` on the recording's own session document; it never creates a session, changes a binding, finalizes, deletes or alters
custody. A recording with no session document answers `accepted: false, retry: true`, and the phone resends after its last accepted file.

At hold admission, a row that would otherwise wait and carries `external_data.recording_session_id` reads that one document. The wait is
skipped, with outcome `end_proof`, only when all three hold: `pending_wals == 0`; `finished_at >= last_speech_at - 5 s`; and
`finished_at <= end_decided_at + 5 s` (nothing later, which would mean the recording resumed or the row holds another one). Both comparisons
are on the phone clock: the hold state keeps the server-clock shift of an ahead-running phone and the end it applies to
(`content_clock_offset`, `content_clock_end`), and the proof adds it back first. If the row's end has since moved for another reason, the
result is `clock_unknown`. Any other result, a read failure included, leaves the quiet rule as it is.
`omi_sync_capture_end_total{end_type,outcome}` counts markers and `omi_sync_capture_end_proof_total{result}` counts evaluations (`proven`,
`absent`, `pending`, `no_speech_clock`, `content_behind`, `resumed`, `sealed`, `sealed_held`).

**Server seal proof.** A batch-owned live record (`record_lane_owner == 'batch_live_v1'`) needs no phone marker: its seal is the proof.
Admission skips the wait (outcome `end_proof`, proof result `sealed`) when the completed row's record barrier is closed
(`record_audio_closed`, not partial, no open or failed upload), its record text is projected (`record_projection_revision`), and the
capture's `pipeline_ledger` document holds a `transcribed` transition (written only when the record's whole projection completes) at or
after `record_sealed_at`. A resealed record therefore keeps the quiet wait, and a missing or unreadable ledger is "not proven". The seal
proves only the first notes: once the row has notes (`summary_output_present`, `summary_completed_at` or a hold `full_snapshot`), a later
copy keeps the quiet wait and gets at most the one automatic late run. The first-summary claim's `updated_at` precondition fences any row
write between admission and the run. Complete-record notes scheduling in projection runs only after every unit is ready and applies the same
barrier for the job carrying the row's current upload revision, counting `sealed` after commit. It shares the
`SYNC_UPLOAD_WATERMARK_ENABLED` kill switch and adds no write. [Change note](changes/2026-11-16-sealed-live-record-end-proof.md).

**Sealed record first notes without deadline or held units.** With eager record notes off, the record's whole completion writes the ledger's
`transcribed` first, then moves the row's existing open notes obligation to due now and wakes it. When a unit is held for recovery
(quarantined) and every other unit is projected, `hold_for_quarantine` stamps the seal it saw as
`sync_processing_hold.units_settled_seal_at` (only on a row that already has a hold state) and wakes the obligation the same way;
`seal_proof` returns `units_held` (proof result `sealed_held`) while that stamp equals `record_sealed_at`. Both require the row barrier
(sealed, projected, no notes yet). The move never creates, reopens or re-leases an obligation. The recovered unit later counts as late
content. Same kill switch.
[Change note](changes/2026-11-17-sealed-record-first-notes-latency.md).

`SYNC_UPLOAD_WATERMARK_ENABLED` is the default-on kill switch: off, the route stores nothing, admission
reads nothing, and phones are told no silence timer. `SYNC_CAPTURE_END_SILENCE_SECONDS` (default 120,
clamped to 60..1800, `0` withdraws it) is sent to phones as `end_silence_seconds` on the
`mobile_batch_admission` status event; a phone that receives none sends no silence end.

`X-Omi-Upload-Trace: sealed=<epoch>;first=<epoch>;gate=<label>;attempts=<n>` on `/v2/sync-local-files` is measurement only:
`omi_sync_seal_to_accept_seconds{gate}` records how long the batch's oldest file waited on the phone and which gate held it. A malformed
header is ignored. The trace's `in_flight` label applies to a WAL that became ready during an active transfer pass.
`returned=<n>` follows: n of the files had been lost from the phone's list and were found again. An app that counts them sends 0 too.
`omi_sync_returned_recordings_total{outcome,platform,build_band}` adds n when the batch pipeline accepts the upload: `new` when it
admits it, also without speech, and `repeat` when it answers from what it has: the same upload again or, for an iOS account on the
Python engine, sound that other uploads had brought whole. The few answers that end before the pipeline are not counted.

These optional headers label latency and never control admission, processing priority, or custody:

| Header | Values |
| --- | --- |
| `X-Omi-Upload-Hold` | `none`, `bg300`, `fg_preview300`, `fg60`; anything else is `unknown`. |
| `X-Omi-Upload-Hold-Age-Ms` | Oldest included file's age at send, ASCII decimal in `0..86400000` ms, leading zeroes accepted. Absent or malformed gives no sample. The phone-age histogram uses the trace's bounded `gate`, else `other`. |
| `X-Omi-Upload-Hold-Duration-Ms`, `X-Omi-Upload-Post-Release-Wait-Ms` | Seal to release, and release to send, for the WAL selected for the hold label, same range. Sent only when released in this process; an auth replay resamples the wait. |
| `X-Omi-Upload-Recovered: 1` | Held file recovered from the phone journal. Both latency histograms expose `recovered="true"` for this exact value, else `recovered="false"`; `hold_state` is unchanged. |

[Change note](changes/2026-11-25-mobile-upload-hold-metric.md).

For Standard mobile files the optional `X-Omi-Batch-Silence-Arm` header carries
the original hold assignment (`control` or `treatment`) across upload attempts.
Python batch admission records `silence_arm` and `silence_admitted_at` (Unix
seconds) once per new non-shadow job. Missing, repeated, malformed and
conflicting merged assignments produce `unknown`. It is observational only.
[Trial reconciliation](changes/2026-12-16-silence-arm.md).

The older `sync_processing_hold.upload_watermark_at` slot is unchanged and still has no producer: if
supplied it must pass `finished_at` plus the quiet window, and a lagging value waits up to the maximum hold.

Rollback: set `SYNC_PROCESSING_HOLD_ENABLED=false`. New intake resumes legacy coalescing configuration. The sweeper's next pass shortens
queued holds to now and rotates their future task names, preserving active leases and unrelated schedules. Successful processing still
settles existing hold receipts with the switch off so lazy effects can resume. Smart-merge refresh returns to its immediate path.

`omi_sync_processing_hold_total{outcome}` reports bounded admission outcomes (`quiet_wait`, `watermark_wait`, `ready`, `max_hold`,
`unchanged`, `immaterial`, `late_cap`).

### Recorded-time late audio

`LATE_AUDIO_SYNC_INTAKE_ENABLED` defaults on. A placed listen batch whose
recorded end is at least 120 seconds behind processing uses the same temporal
sync assignment and durable enrichment hold as WAL speech. It keeps recorded
start/end, ignores the carrying live generation as a target, and cannot feed
arrival-timed realtime episodes. A WAL stamp whose generation began after the
recorded audio's entire span is rejected by the same switch; ordinary temporal
assignment then groups continuous speech using the shared 120-second boundary.
Audio custody is not acknowledged against the empty live stub: existing WAL /
pack receipt processing still owns release of original audio.

Listen reads the assigned conversation through the normal read decoder before
building its reply; transaction write plans contain encrypted fields and delete
transforms. A reply read/validation failure after the assignment commits skips
delivery and records degraded telemetry without requeueing committed words.
Assignment failures still retain the batch for retry with the same dedupe IDs.

The default-on `CONVERSATION_OCCASION_RELEVANCE_ENABLED` kill switch retains short fragments only when a kept conversation is adjacent. A
clip's self-created singleton never proves relevance.

### Sync overlap visibility and revision-fenced finalization

Sync/live overlap admission includes `in_progress`, `processing` and completed
live targets in the same source/device/clock partition. Safe recorded overlap
adopts the live identity in the assignment transaction; the live origin and
lifecycle remain pinned. Sync enrichment yields to an open or processing live
owner instead of prematurely completing it. None of this is gated by
`EPISODES_CLIENT_CHANNELS`, episodes, or beta membership.

When a coarse live hint lacks recorded proof (or the target cannot accept the
append), intake persists `sync_bridge_pending: {target_id, expires_at}` on the
standalone row before exposing it. This is separate from the enrichment quiet
hold, `sync_processing_hold`, and from public/private `visibility`. Default
list, by-id and count predicates exclude the pending row for at most 600 seconds;
`include_discarded` and explicit user curation retain access. Appends and retries
never extend that deadline. Expiry releases visibility even if workers are down.
The existing enrichment obligation retries `finish_sync_bridges` via
`SYNC_FINALIZE_TARGET_RECOVERY_ENABLED` (default on), which revalidates the live
target and uses ordinary assignment plus donor cleanup. An open target continues
to be retried after visibility expiry, so a longer capture still converges after
it ends. A deleted/incompatible target or size refusal never authorizes a forced
merge; the standalone recording remains recoverable.

A donor summarized before its live target closed is otherwise refused forever by
the `already_processed` fence. `SYNC_BRIDGE_CONTAINED_DONOR_MERGE_ENABLED` is a
three-value mode, **default `off`**:

- `off` is the pre-change refusal, byte for byte: the processed donor is refused
  by the blanket `already_processed` fence, no span is compared, and no
  assignment is attempted.
- `shadow` runs the containment predicate and the span comparison, emits a bounded counter and one log line, and returns the same refusal.
  It never assigns, tombstones, retracts notes or memories, or emits an identifier or content. A donor the transaction would refuse before
  planning (a user-managed anchor or a manual speaker receipt) counts `outcome=donor_ineligible`, and a donor carrying unplaced speech
  counts `outcome=unplaced_donor`.
- `on` lets the bridge absorb the donor only when both the donor's and the target's placed transcript-segment spans exist and the donor's is
  fully inside the target's. The configured tolerance is `0.0` (exact containment) and applies inward, so any other value only refuses more.

A row whose only span is the `finished_at` wall-clock envelope never authorizes the merge; that donor stays standalone. User curation, an
open target, `choose_live_overlap`, privacy and size fences are unchanged, and partial overlap keeps the standalone row. The assignment
transaction re-proves containment on the rows it merges and refuses the whole assignment with `contained_donor_not_contained` when the donor
grew past the target. A contained donor whose speech is an exact repeat of the live target is still absorbed, not acknowledged as a no-op.
Only the documented lowercase words select a mode (`on`, `true`, `yes`, `enabled`, `shadow`); an absent, blank, unknown, misspelled or
numeric value resolves `off`, so a typo never enables the merge.

For an owner listed in `SYNC_BRIDGE_CUSTODY_KEEPS_SOURCE_OWNERS` (tags `sha256(uid)[:12]`,
`pct:<N>` for `int(sha256(uid)[:8], 16) % 100 < N` (malformed admits no one), or `*`;
default empty), a pending live bridge refused with `v3_custody` (claims plus audio or
deletion custody on either row) keeps the source as its own conversation and logs
`event=sync_bridge outcome=kept_source reason=v3_custody`, as assignment already does
without an explicit target. Re-raising kept the projection follow-up and its enrichment
retrying forever (#28140). The marker is not cleared, so a later bridge still retries the
merge. Unlisted owners keep the raise.

Committed donor absorption and published-row counters are documented in [Sync bridge absorption](../sync-bridge-absorption.md).

A finalizer losing its processing-result CAS checks the current job lease and conversation together. If the bound, undiscarded processing
row has a newer `sync_content_revision`, it queues that job for the reconciler to mint a new dispatch generation. Duplicate losing attempts
cannot yield twice; the loser emits no canonical effects and does not spend a worker failure slot. Deletion, discard and replacement
ownership still terminally fence the attempt. Revision replay waits for a 30-second observed quiet window, restarted by another revision.
Each job allows three revision redispatches and at most 600 seconds of total waiting; exhaustion terminally fences the job so the
age-bounded orphan sweep can complete its processing row. Old task deliveries cannot claim a job while revision replay is waiting.

Stale finalization replay also enforces the worker's durable attempt cap before minting another dispatch generation:
`max(attempt_count, worker_claim_count - 1) >= max_attempts`. Reconciliation, duplicate deliveries, pusher handoffs, and explicit
revision/owner deferrals do not consume worker claims. An exhausted platform-key job uses the atomic dead-letter transition with
`last_failure_code=durable_attempts_exhausted`. Live leases, fresh dispatches, BYOK waits, and committed fanout retain their admission
rules. `LISTEN_FINALIZATION_DURABLE_ATTEMPT_CAP_ENABLED=false` disables both worker and replay enforcement. If a worker is lost or hangs
without recording a failure, lease expiry lets replay enforce the cap. An exhausted job with a missing or invalid account binding closes
only the job.

Dead-lettering keeps the conversation visible and preserves its transcript, audio references, photos, and any existing structured output. It
stops automatic summary/derived-output and integration fanout attempts for that job; an eligible row can still offer the user retry action.
A deterministic minimum title is not a generated summary.

MCP projected list/search hydration and single/batch detail reads carry and
honor the pending marker. Default counts add one limit-1 pending-deadline probe;
only users with active candidates open the exact-count stream (one document read
per candidate, plus the probe). Archive counts add no pending query. Offset list
refills read only missing slots, capped at 64 extra raw rows per request.

`event=finalization_persistence_fence` distinguishes `outcome=redispatch`
(`reason=sync_revision_advanced`) from `outcome=terminal`
(`reason=lifecycle_changed`), with no identifiers. The age-bounded processing
orphan sweep also covers rows whose durable job is terminal, rechecking the job
and admission timestamp transactionally. Legacy unstamped rows first receive a
server admission timestamp and wait the existing orphan age bound.

### Historical batch projection

`BATCH_BACKLOG_RELEASE_HISTORICAL_ONLY_ENABLED` defaults on. Metered results
(`backlog_release`) qualify at any age or clock trust. Trusted older captures also qualify.
[Duplicate retries](changes/2026-12-26-release-retry.md) stay silent without changing the target.
Surviving speech stamps the canonical row historical in the assignment transaction.
The v3 builder skips model outlines for historical stretches. Cards retain the tier and existing
notes stay readable. Owners can request missing notes through the capped historical summary endpoint.
Close release before disabling the switch. Stored tiers remain intact.

A builder can load an ordinary recording just before a historical append. Each paid v3 outline attempt checks the current tier inside its existing lease transaction, before debiting an attempt. This costs one masked read per distinct source in that group per attempted route. A missing or historical source invalidates the pass. A pass already authorized before the append can finish only on its earlier speech. The projection commit rejects a changed tier. A known historical group skips admission entirely. Rollout order: [released batch speech stays transcript-only](changes/2026-12-17-batch-historical-only.md).

### Release of held provider speech

The gate releases only accounts it names: `allowlist_only`, at most 10 accounts while open, an empty list releases
nothing. The account must be on a paid plan ([plan lookup](changes/2026-12-23-held-release.md)). The committer then takes the next piece, in capture order, that passes every check in
`utils/batch_pipeline/backlog_release_checks.py`. A refused piece is passed over and keeps its row and its stored
input; one refused for a reason that can pass is judged again later. A check that cannot be read refuses and passes nothing
over. Released pieces are marked transcript-only. An open gate is `schema_version` 3, which older committers read as
closed. Close the gate before rolling back.
The unmetered legacy path (meter off and the legacy switch on) has no list and stays off.
[Checks, limits and how to stop](changes/2026-12-25-named-account-release.md).

### Server-held backfill custody

See [Go backfill receipts](changes/2026-12-18-go-backfill-receipts.md).

### One-shot phone WAL sample

`BATCH_WAL_PAIR_SAMPLE_ENABLED` is a live policy switch, off by default. Only literal `true` permits [one sample](changes/2026-12-18-wal-pair-sample.md) on one Python production owner drain and database.
The drain checks it at each step and before comparison, including for previously admitted jobs. Creating `batch_pipeline_prod_maintenance/wal_pairs_sca9818` permanently spends the activation. Never delete or reset it.
To stop, set `stopped=1` there (create if absent), then remove the override. Each admission checks that document. A concurrent stop fences the final write. Read the same document for `segments=1000` and positive `cross_upload_pairs`. Missing counts mean incomplete. Report exact and approximate matches separately to SCA-5943.

## Held audio replay acknowledgement

Only the held WAV GET has a [90-second minimum](changes/2026-12-25-held-wav-preparation.md) to finish authorization and prepare the response. Flutter's 120-second attempt includes the transfer.

[Audio downloads](changes/2026-12-22-held-audio-download-timeout.md) preserve custody. Optional manifest [failure counts](changes/2026-12-19-held-replay.md) omit IDs. POST saves a new conversation before settling jobs. [Rejoins](changes/2026-12-24-held-rejoin.md) update an unchanged, completed, unmarked owner row and settle all jobs atomically. A deleted target returns 404. A competing edit or retention marker returns 409. A retry needs matching job and conversation receipts.

### V3 paid outline replay

`OMI_V3_OUTLINE_REPLAY` defaults on for live `key` and `key_np`. After ordinary misses, match owner,
source revisions, prompt, [language](changes/2026-12-09-v3-outline-output-language.md), policy and model contract.
Keep up to 16 displaced results (32 KiB) inside the encrypted 128-row lease cache, first to evict.
`off` skips replay and drops reserve rows on the next successful pass. Count hits separately from
[model dispatches](changes/2026-12-10-v3-outline-call-attribution.md). A miss can still stop at admission.

### Archive link cleanup

`AUDIO_LINK_CLEANUP_ENABLED` defaults on. Registration joins the account fence in its transaction.
Owner deletes revisit matching originals after pending archive delivery. Re-registration and result
publication refresh the activity clock. Explicitly deferred uploads use the phone retry window.
Other uploads use the longer custody window. Shared work stays outside dispatch and overdue scans.
Turning the switch off restores inline cleanup and registration while existing queue records continue.

Use daily increases of `omi_sync_original_cleanup_total` by outcome and the latest
`omi_sync_original_cleanup_records` by state and `omi_sync_original_cleanup_oldest_seconds` from the
dispatcher. The existing session audio alert includes a cleanup with no answer an hour after its due
time, or open for more than 15 days. `lookup_limit` counts accounts with too many pending links to check.
