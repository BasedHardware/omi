# Record admission

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

## Server batch-only capture by platform

Real-upload batch shadow can send its ephemeral result to the CPU recovery role's private OIDC `shadow-project` endpoint, which runs the
production partitioner and assignment transaction body through bounded read-only references and discarded write plans. It never publishes,
enriches, meters or changes a conversation, and results stay absent from transcript storage, usage and customer records; normal projection
rejects shadow jobs. Only a successful plan certifies recovered speech; planner refusal or failure settles a shadow error and never falls
back to publication. Guarded shadow recognizers receive the same input-bound worker VAD evidence as serving recovery: words alone and
unbound scalar estimates never prove speech. Shadow intake preserves serving's language inheritance, and every LID probe rechecks privacy
generation, consent and funded dispatch; denial drops the shadow candidate before staging. Normal GPU evidence requires positive worker VAD
and an explicit empty paid-provider list. See [shadow isolation and the proposed 25% window](../batch-pipeline-shadow.md) for runtime
bounds, cost assumptions, rollback and activation.

Idle offers yield to ready work, live leases, due retries (even with the attempt counter at its cap), and recording placeholders younger
than 120 seconds. Future retries and expired leases do not occupy shadow capacity. A proven `allowance_exhausted` scheduler HOLD stays
parked and does not occupy a GPU; a fresh allow, an unknown decision, another hold reason, or a live lease retains ordinary-work priority.
The probes scan at most 500 held ready/retry rows each plus one sentinel and fail busy on an unmeasured tail. This shadow-only read changes
no funding decision or job.

Dedicated batch GPU capacity follows fresh admissible queued-unit counts, not raw queue age; allowance-held work cannot request GPUs.
Capacity never bypasses funding/privacy or changes capture admission. The [worker capacity
contract](../batch-pipeline-worker.md#capacity-and-autoscaling) defines OD/Spot floors, rollout qualification, drain and rollback.

`SERVER_BATCH_ONLY_ENABLED` defaults true; set false to restore live STT on
new sessions. Setting it to false does not immediately stop recordings already
promoted from preview to batch, which continue until they finish.
`SERVER_BATCH_ONLY_PLATFORMS` defaults `macos,windows` and may
also name `linux`. An empty list disables desktop admission. Mobile uses
`SERVER_BATCH_ONLY_MOBILE_PERCENT` (default 0); its unsalted owner hash is
nested in the existing batch cohort, so selecting 50% while batch admits 25%
can suppress at most the batch-admitted 25%. This knob does not expand batch
admission itself. The rollout lead owns mobile cohort expansion and deployment.

`SYNC_RECORD_COVERAGE_WAIT_MEMO` defaults `true`; set `false` to bypass memo reads
and writes, including entries already cached, and restore full WAL coverage
checks on each admission. `SYNC_RECORD_COVERAGE_WAIT_TTL_SECONDS` defaults to
21,600 and is bounded to 30–21,600 seconds. It applies at insertion. Hits never
extend the expiry. `SYNC_RECORD_COVERAGE_WAIT_RETRY_AFTER_SECONDS` defaults to
1,800 and is bounded to 30–1,800 seconds. It sets the JSON body hint for coverage
memo hits only. Unset or malformed values use the defaults.

Web uses `SERVER_BATCH_ONLY_WEB_PERCENT` (default 0), a separate salted owner cohort keyed on authenticated `client_platform=web`; persisted
source may be `unknown`. It uses the server-side pusher custody path, with no client WAL or new endpoint. Auto/multi/undeclared web capture
additionally requires `SERVER_BATCH_ONLY_AUTO_LANGUAGE_PERCENT` (default 0) and a learned profile whose expected languages are all
supported. A declared unsupported language stays live. Expand web 5 → 25 → 100 only on clean web suppression reasons and batch timeliness.
Setting the web percentage to 0 restores live admission for new captures; already owned captures retain custody until done.

Admission requires cloud-storage consent, durable outbox and pusher availability,
a named Parakeet-supported language (or an admitted unsupported language below) matching the request, server STT, and
single-channel capture outside onboarding/phone calls. Storage-disabled,
unselected multi/auto/unsupported-language, BYOK/custom-STT, and excluded-platform
sessions retain their live behavior. Auto/multi/undeclared mobile and web sessions
require the separate AUTO-language cohort and learned supported-only profile. The
session's language profile must agree
with that named primary; missing profiles or a primary mismatch stay live. For
supported declarations, expected languages must all be Parakeet-supported.
`SERVER_BATCH_UNSUPPORTED_LANGUAGES` defaults empty (the previous admission policy).
It accepts comma-separated codes normalized by the STT language normalizer, limited
to Modulate-listed languages outside Parakeet support; unknown/supported codes and
Japanese (`ja`, including regional forms) are ignored. Dev/prod listen ships with
an empty allowlist; the lead enables it only after `backend-sync-backfill` serves
the native-record provider routing. For an admitted unsupported declaration, the profile primary
must still agree with that declaration under the existing spoken-language profile
equivalence (for example `bs` profiles as `sr`); expected codes must be supported
or allowlisted, including those profile equivalents. Supported declarations and auto/multi retain their existing
profile gates. Clearing the env restores live STT for new unsupported-language
sessions. Previously reserved audio still finishes through batch custody.

Complete and partial native-record units with a named unsupported language take
C8 Modulate batch via the transactional provider outbox, outside the GPU ring;
recorded payer policy, privacy fences, source references, speaker diarization,
and projection bindings remain unchanged. Auto/multi still require whole-unit
independent audio proof and retain the existing recovery route.
`omi_listen_server_batch_suppression_total{decision,reason,client_platform,language}`
counts decisions at STT initialization/reinitialization (not distinct sessions).
`language` is one of the 36 fixed Modulate-listed unsupported codes, including `ja`
for refusals, or `other` for supported/unknown/auto inputs; it never takes raw env
or request values. Compare `decision=suppressed` against `decision=live` by language.

A fresh admitted conversation reserves `record_lane_owner=batch_live_v1` and the server-owned `external_data.server_batch_only` marker
before STT initialization. Reconnects read that reservation and require its language to match the request; an incompatible language starts a
fresh generation without rebinding the original. Initial connect, deferred opens, reconnect and idle reopen cannot dial any provider for a
batch-only session. The live-STT buffer is cleared independently of original-byte archiving and PCM forwarding to pusher. The socket's mode
stays pinned across conversation generations: a batch-owned continuation survives mobile cohort rollback; a live control does not convert
mid-socket. If a new generation loses privacy/ownership eligibility, or a batch-only socket resumes an unowned row, the socket closes with
1013 so reconnect re-reads admission rather than accepting provider-free audio without a batch owner. A batch-owned capture keeps its
custody if the first-run live-words decision changes between connections.

Original audio commits through `LiveAudioArchive` -> `commit_capture` (immutable media plus manifest). Only after that commit does a
transaction record monotonic capture bounds and `has_content`; empty cleanup also fences the reservation so zero live segments cannot delete
it. Positive-sample frame intervals alone set batch bounds; zero-sample originals remain in custody without changing the decoded-audio
obligation. Pusher opcode 101 still commits PCM through `_commit_durable_audio_window` -> `commit_pcm_window`, including silent frames. The
lifecycle loop uses accepted local audio activity while capture continues, then flushes original custody before finalization. The raw-only
finalizer writes an idempotent `record_pending` job before completing the capture and its no-effects fanout receipt. Batch waits for
`record_audio_closed`, verifies source generations, and derives work-unit bounds from persisted sample spans. It inherits the named language
and retains ordinary privacy, compute/funding and language guardrails. Live transcription usage and live-transcript success metrics exclude
intentional batch-only capture; batch projection owns the actual transcription usage.

After capture stops and the archive-close barrier completes, a capture with no
committed nonempty audio span and explicit never-received proof uses atomic empty
cleanup instead of registering batch work. Active rollover publishes no close
marker and defers empty deletion to the existing expired-lease recovery path;
another first frame can still arrive while that generation is active. The
transaction refuses received or unknown audio, content, audio bounds, locks and
tombstones. Zero-sample original receipts and their display rows remain protected
but do not invent a batch input or time span.
Fresh reservations explicitly record no received audio. The first buffered frame
durably flips that marker once per conversation, after retaining its bytes in the
pack so a metadata failure still allows shutdown custody. Recovery may reclaim a
never-received reservation only under the existing expired lease, quiet cutoff,
identity and content fences. Missing/unknown markers and buffered audio stay
protected even after archive closure when no committed span exists.

`QUIET_EMPTY_EXIT_ENABLED` defaults off. When explicitly true, expired quiet
checks may return `empty_ready` outside V2 only for exact batch-live-owned,
proven-empty captures with no pointers/tokens/failure and an empty raw/archive
storage proof. Cleanup repeats that proof in the expired-lease transaction.
Other shapes follow base admission; unbounded refusals retire the check with a
named repair/operator-review exit while preserving the row.
Due times, dispatch and recording lease durations are unchanged.
`BATCH_LIVE_ORPHAN_REPAIR_ENABLED` also defaults off. The digest-approved operator
repair re-proves retained spans and atomically stamps content/window, completes
the sealed capture barrier and registers its canonical batch job. Empty deletion
requires a closed archive, received=false, empty storage proof and the expired-lease/consent/job
absence transaction fences; received or unknown custody is never deleted.
See [operator runbook](../../deploy/record-orphan-repair/README.md).

Server-only native records carry their marker into the immutable intake. The
batch projector uses its existing idempotent hourly/monthly usage and fair-use
charge chain for these captures; ordinary native live-preview records keep the
legacy skip that avoids double billing. The ProjectionBinding wire shape stays
unchanged. Compatible batch projection/driver code must be serving before listen
admission is enabled.

Existing reservations and jobs remain batch-owned after a kill-switch change; already-reserved reconnects stay provider-free. The switch
restores provider initialization for new captures and prevents new reservations. No archived media or batch obligation is removed. An
uncommitted tail on a desktop without a device WAL is not crash-safe. Deploy compatible listen/pusher and finalizer artifacts together
through the release train.

## Capture-device provenance

Every capture client with WebSocket-upgrade header support sends
`X-App-Platform` and `X-Device-Id-Hash` on `/v4/listen`. The backend records
that provenance on the conversation stub, allowing extracted canonical
memories to participate in the **This device** filter. Browsers cannot attach
custom upgrade headers, so `/v4/web/listen` carries the hash in its required
first auth message; the backend fixes its platform to `web` before creating
the conversation. Missing provenance remains unknown rather than being
assigned to a different device.

Workerd checks ordinary metered files from one named iPhone with trusted timestamps
against landed live audio from the same source and device. At usage publication a
proven repeat costs no extra minutes. Otherwise speech counts in its original month
after two hours, or after 24 hours if checks remain unavailable. Automatic checks
share one lookup per owner per minute. `GO_BATCH_REPEAT_CHECK_ENABLED=off` counts
new files immediately. [Rollout and fair use](changes/2026-12-25-repeat-charge.md).

### Mobile Standard batch admission

Flutter requests renewal every 60 seconds with `mobile_batch_capability_v1: true`
on `client_state`. Listen sends `mobile_standard_batch: true` only alongside
`local_preview: true` for an admitted socket. The client requires both fields
and its own effective preview grant. Permission expires after two minutes
without renewal and clears on revocation, socket replacement, close or account
change. A standalone grant from an older server leaves capture on the ordinary
socket and safety WAL path. Server batch policy still applies to socket audio.

Batch-owned pendant frames never enter the socket or streaming safety WAL. Every
original Opus frame, including silence and padding, is journaled using the
existing WAL framing and sealed files enter normal `/v2/sync-local-files` recovery.
The sync upload path archives originals under `raw-mobile-batch/{uid}/` in the private-cloud bucket before acceptance or decoding. Enhanced protection encrypts unchanged bytes. The account-deletion storage gate/purge owns this prefix. It has no application TTL. Sync playback and backend VAD's conversation assignment stay unchanged. Deploy and verify archive acceptance on backend-sync before Listen advertises permission. Keep accepting pending files from released clients during rollback, even when new grants stop. See [mobile journal recovery](../../../app/docs/mobile-standard-batch.md).

A sparse shared-receipt upload borrows frames the server already holds: only a matching capture root, epoch, frame position and immutable media generation qualify one, and the rebuilt file must match its declared SHA-256 before ordinary admission. A miss returns 409 with no job, and the phone sends the full file.

### Mobile local-preview lane (kill switch, default on)

A mobile client that renders its own on-device streaming preview opens
`/v4/listen` with `local_preview=enabled`. At session start
(`routers/listen/local_preview.py`) listen admits it when the kill switch
`LOCAL_PREVIEW_BATCH_ENABLED` is on, the uid is on the batch record lane
(`resolve_batch_policy(uid).batch_enabled`: batch allowlist or batch percent),
private cloud sync is on, and the session is not custom STT, multi-channel,
onboarding, an older build needing first-run live words or a phone call. The decision is pinned for the session and counted
in `omi_listen_local_preview_sessions_total{outcome,client_platform}`.

An admitted session sends `local_preview: true` with `mobile_standard_batch: true`
on `ready` and every `mobile_batch_admission` renewal. Realtime apps and webhooks
get no live segments for these sessions (David, 2026-10-25); they receive each
committed batch part on arrival instead (below). The client then
journals accepted pendant or phone mic frames regardless of visibility.
If the journal refuses a frame, the normal socket and safety WAL path handles it.

**Batch-arrival realtime webhooks (SCA-3363).** After projection commits a unit
part, `utils/batch_pipeline/realtime_webhooks.py` sends that assignment's
survivors to the owner's `realtime_transcript` developer webhook and enabled
realtime apps, the same sinks and payload as the live pusher path. Record-origin
parts are sent only with the `server_batch_only` marker (no live stream covered
them); locked rows, redrives and captures that ended more than
two hours ago (fixed `MAX_AGE_SECONDS`) are not.
Delivery is at most once per `(segment_id, part_index)` (Redis `SET NX`, TTL 1
day) and best effort: a full in-flight cap (64) drops the part. App shutdown
refuses new parts (`dropped_shutdown`) and gives in-flight ones 3 s before the
shared executors close, then cancels the rest. Kill switch
`BATCH_REALTIME_WEBHOOK_DISPATCH_ENABLED` (default on). Counted in
`omi_batch_realtime_webhook_dispatch_total{outcome}`.

Listen opens no cloud provider socket at session start. With
`LISTEN_PREVIEW_BATCH_CUSTODY_ENABLED` (default on), the first decoded audio that
leaks through this socket claims durable server-batch ownership before original
archive append. The transaction preserves metadata and sets
`external_data.server_batch_only=true`,
`external_data.listen_preview_batch_custody=true`, `record_lane_owner=batch_live_v1`
and capture language (`multi` for auto/undeclared). Consent, lifecycle and owner
checks must pass, and the archive must be durable. The STT buffer is cleared;
the first-frame claim/archive handoff is joined through cancellation before
decoded-buffer teardown; originals commit exact sample bounds and teardown registers the batch obligation
without live transcript segments. A failed claim falls back to the previous live
open once per recording, counted by
`omi_listen_preview_batch_custody_total{outcome="live_fallback",reason}`; successful claims
use outcome `promoted` with reason `none`. The reason is `policy` (a consent,
ownership, locale or watch-state exclusion), `archive` (no durable original
archive) or `claim` (the claim failed or was absent), and it is carried onto the
live transport so `omi_soniox_connected_seconds_total{fallback_reason}` prices
the seconds each cause actually opened. Durable claims survive rollback and reconnect, subject to
privacy and request compatibility checks.

Setting `LISTEN_PREVIEW_BATCH_CUSTODY_ENABLED=false` restores deferred live opens
for unclaimed recordings. `CLOUD_LIVE_STT_MODE=off` sessions without local-preview
admission retain their previous deferred-open behavior. Live fallback opens count
in `omi_listen_deferred_stream_opened_total{deferred_by}`; teardown records their
connection lifetime in
`omi_listen_deferred_stream_open_seconds{deferred_by,provider}`.

Plain `parakeet` is excluded from streaming defaults and explicit model selection;
`STT_STREAMING_PARAKEET_SLOT_ENABLED` defaults off and restores the default and
connection-fallback slots when true, including an already-pinned two-vendor model
list; no `STT_SERVICE_MODELS` literal change is needed. This does not change
`parakeet-window`, PTT or prerecorded routing, and cannot override `STT_GPU_FLEET_OFF`.
With the plain slot off, stale streaming lists containing `parakeet` also admit the canonical vendor defaults after their configured models.

Setting `LOCAL_PREVIEW_BATCH_ENABLED` off revokes at the next renewal; the
local-preview declaration is cleared and the session stays revoked. Owned captures
attach visible restore; unowned captures resume their ordinary non-preview path.
The custody promotion above applies only while the local-preview grant is active.

With `DISPLAY_ONLY_LIVE_WORDS_FALLBACK_ENABLED` (default on), eligible sessions also
advertise `live_words_fallback: true` on ready and renewal. A pendant client pins
the offer at ready. If its engine fails, it adds `fallback: "live_words"` to
the unavailable report below. Listen counts the report and keeps the batch lease.
The phone journals while VAD loads or is unavailable, sealing at the file cap or End.
Frames held before ready remain in the safety WAL under the same recording ID.

Outside the foreground experiment, `/v4/live-words` checks the switch, a limit of
20 opens per uid in 300 seconds, a per-account atomic pre-paid daily Soniox budget of
3600 seconds across all `/v4/live-words` sessions (`live_words:fallback_daily:{uid}:{YYYY-MM-DD}`,
pre-reserving 10 s on connect only while `used + reserve <= 3600`, closing with 1008
`daily_limit` or failing closed with 1013 on Redis errors, and refusing reconnects with
1008 `Daily limit reached`), batch eligibility, cloud sync,
managed STT credits and absence of custom STT or BYOK. The display stream opens for
a visible transcript, closes after 15 seconds hidden in front or immediately in
background, and stores nothing. Disabling `DISPLAY_ONLY_LIVE_WORDS_FALLBACK_ENABLED`
(`kubectl -n prod-omi-backend set env deploy/prod-omi-backend-listen -c backend-listen DISPLAY_ONLY_LIVE_WORDS_FALLBACK_ENABLED=false`
plus chart values for durability) closes fallback streams with 1008 while listen keeps
its pinned lease; see [2026-12-27-lift-display-fallback-pause.md](changes/2026-12-27-lift-display-fallback-pause.md).
Provider seconds carry `fallback_reason="display_only"`.

Without the offer, a granted Flutter client whose engine settles unavailable (or exhausts its one
runtime retry) sends `{"type":"local_preview_engine_unavailable","reason":"locale_asset_missing"}`
before flushing held binary audio through the ordinary socket-refusal path. The
reason is a closed engine-failure value; unknown/malformed reasons count as
`other`. The app sends it once per socket and latches per capture so later
sockets do not declare local preview. No engine-available message can un-rescind.

`LOCAL_PREVIEW_ENGINE_RESCIND_ENABLED` defaults on; false/0/off/no counts and ignores
the event. Otherwise listen clears the grant and replaces the immutable request
with its declaration cleared. Renewal never re-grants. The counter is
`omi_listen_local_preview_engine_unavailable_total{client_platform,reason}` (bounded
labels, once per granted socket). Renewal revocations use the same sticky state
transition and restore attachment, independently of the engine-event kill switch.
Rescinded or revoked audio with durable batch custody routes through
`VisibleRestore.flush`, never a full cloud deferred open. Paid restore requires durable
`owned(batch_record_capture)` and the existing mobile visible-restore cohort, with
15 seconds stable transcript visibility before opening Modulate and immediate
close when hidden. Without durable ownership, the session instead retains or opens
its normal non-preview cloud stream with its existing demand policy. Its audio is
not cleared by the batch-only flush path. Unknown control kinds remain no-ops for older servers.

### Dark record correctness controls

`BATCH_PIPELINE_AUTHORITATIVE_LABELS_ENABLED=false` preserves today's projection.
When enabled, successful batch pyannote turns persist `final:batch:<unit>` speaker
scopes, shared across that unit's projection parts. These scopes survive rollback;
enrichment skips conversation-wide AHC when any such segment is present, including
mixed live/WAL conversations. There are no enrollment-compatible worker centroids:
identities stay anonymous, owner-safe, and gaps carry explicit `batch_abstention`.
Existing manual receipts still apply; text, translations and segment IDs are retained.
Recovery output keeps legacy scopes and never claims pyannote authority.

`BATCH_PIPELINE_REQUIRE_LIVE_TARGET_ENABLED=false` is the default. When enabled,
projection with an explicit target waits if that row has not persisted; replay uses
the same transaction and receipt. This closes the WAL-before-live-create race
without adding a target lookup or weakening source/device/privacy checks. Captures
without an explicit target retain existing lineage and assignment policies.

`BATCH_PIPELINE_EMPTY_ASR_RECOVERY_ENABLED=false` preserves bounded GPU retries.
When enabled on the worker, nonempty VAD plus empty ASR after the padded retry
hands the unit directly to existing quarantine recovery. Empty ASR is never silence.
`BATCH_PIPELINE_RECOVERY_MODE=on` and the existing recovery UID allowlist run David's
recovery. `BATCH_PIPELINE_RECOVERY_ALL_ADMITTED=false` additionally permits the same
bounded sweep across already-admitted owners when enabled, replacing the owner
filter on the existing query. A bounded process-local document-ID cursor advances
past held/capped/running rows and wraps on an empty page, without a second query
or document lookup. The durable prepared/running token forbids repeated
paid STT after timeout, lost reply or process death. `failed_held` needs separate
operator disposition; no automatic reset or second paid attempt is permitted.

`BATCH_PIPELINE_SPEECH_EMPTY_MULTILINGUAL_ENABLED=false` keeps the existing CPU
recovery selector. When enabled, strict-VAD-positive empty units use Modulate
once within their paid intent, avoiding another Parakeet call for unset intake
language. Existing strict-VAD silence evidence remains required for silence.
The separate historical operator is dry-run default, owner/census/digest-bound
and capped at 67 units in an explicitly approved paid epoch 2; it preserves epoch
1 and only reconciles running calls. Valid results use normal sibling release
and upload completion. See [recovery and rollback](../batch-pipeline-serving.md).

`BATCH_PIPELINE_CORRECTNESS_METRICS_ENABLED=false` enables no counters by default.
When enabled, existing committed transitions emit
`omi_batch_pipeline_correctness_transitions_total{event,source}` and
`omi_batch_pipeline_correctness_audio_seconds_total{event}`. Events are admitted,
failed (terminal quarantine, once per unit), recovered (recovery settlement),
committed, projection_completed (one durable upload completion) and
empty_asr_attempt (raw GPU failures, may repeat). Commit sources distinguish
`gpu_pump` from CPU `ordered_merge`; aggregate across both processes.
`omi_batch_pipeline_projected_segments_total{authority=batch|legacy|abstained}`
counts newly persisted survivors, not input words or complete conversations.
`omi_batch_pipeline_recovery_recognizer_outcomes_total{modulate,soniox,speech,language_guarded,result}`
adds one sample per committed recovery settlement, read from the unit's own
recognizer receipts in the settling transaction. `modulate` and `soniox` are
`words|empty|error|refused|started|not_called`; `speech` buckets the held VAD
census as `none` (below the silence threshold), `under_2s`, `2s_or_more` or
`unmeasured`; `result` is `words|silence|no_recoverable_speech|failed_held`.
It shows how often our detectors measured speech while both recognizers
returned nothing, and each recognizer's answers on their own. Counters do not replace durable receipts. Projection completion establishes
canonical persistence and enrichment scheduling, not completed summary/client display.

Worker label/retry flags apply only to already-admitted work. Close admission everywhere to roll back, retaining worker, integration and
recovery drain paths. Unsetting producer flags does not remove persisted label authority or reset paid recovery intents.

## Durable live and desktop record admission (dark)

New sync batch custody has a default-on language exclusion controlled by `BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED`. A non-single-language
user needs a supported bound conversation language; a known unsupported effective language stays outside batch. Supported conversation
context becomes explicit LID input. Existing batch receipts and durable batch conversation owners keep their route without these reads. The
router applies the same decision before claiming a new batch owner or re-homing a legacy owner; an excluded new claim checks for a prior
batch content receipt before refusing. The exclusion runs before re-home, decode, LID and staging in every legacy mode: ON uses legacy
dispatch; draining/dark keeps the retry fence and client audio, with no legacy bypass (lead ruling 6a783e); before legacy drain, the lead
must qualify multilingual/unsupported batch routing through Soniox. Explicit false restores the former admission and LID input selection;
existing units are never rewritten.

With legacy ON, the `unknown_multilingual_conversation` branch is decided on audio (`BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED`, default on).
Input is forced to `multi`; the first unit's LID runs before any staging, and only a Parakeet-safe answer admits the upload. An unsafe,
low-confidence, skipped or refused sample keeps it on legacy. Known-unsupported languages are never sampled. False restores the full
exclusion.

A supported conversation pin is not capability proof for a multi-language user (`single_language_mode` false) whose own live speech shows a
language Parakeet cannot transcribe: at least 2 of the rolling `users/{uid}.live_stt_language_sessions_v2` rows with 10 or more segments in
batch-unsupported codes, making up 20% or more of the session's classified segments (`und` counts in neither; an ambiguous canonical code
such as `sr` counts as unsupported and is checked on audio). Such an upload returns `multilingual_profile`
(`BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED`, default on; false trusts the pin again):

- With legacy ON, sync intake samples it exactly like `unknown_multilingual_conversation` and logs
  `event=batch_admission_language outcome=reclassified`. A policy with live record enabled keeps its `multi` escape to legacy before
  sampling. The record lane has no sampler, so a new owner claim gives it to `legacy_final_pass_v1`.
- With legacy draining or dark, the upload is admitted to batch with input `multi`, classified per unit. Batch inheritance never takes such
  a user's supported pin, so this also holds for a conversation already given to `batch_sync_v1` (`pin_untrusted`). Explicit
  `single_language_mode` and an existing owner win. Note: `2026-11-26-multilingual-profile-routing.md`.

Per-conversation LID decision reuse (`BATCH_LANGUAGE_DECISION_REUSE_ENABLED`, default on): once a fresh intake probe for an upload with a
conversation id is a confident vendor answer (`audio_lid` evidence only, at or above the audio-LID confidence floor) naming a language
Parakeet does not serve, intake records it for the owner and conversation in `batch_pipeline_{stage}_language_decisions` for seven days
(`expires_at`). The row carries `owner_key` and `conversation_id`, so account and conversation erasure delete it. It is written in one batch
store transaction behind the standard write fence (`check_privacy`), after re-reading the row: a purge that finished first refuses the write
(`fenced`), and an earlier live decision is never overwritten. Both probe sites read it at most once per upload and reuse it as the same
`LanguageDecision`, so the frozen `stt_language*` proof is identical. A Parakeet-safe answer is never recorded or reused, and a stored
decision the current floors would call safe is probed again. Read or write errors probe as before and never fail the upload. False restores
per-unit probing. Note: `2026-11-30-lid-decision-reuse.md`.

Batch self-LID evidence is bound to the authenticated item's owner, segment and
versioned intake context. The worker requires nonempty job, content and source
provenance, a finite probability, and a probe duration matching the first 30
seconds (or the whole shorter item). Older millisecond-rounded probe durations
remain readable; confidence floors use the measured item duration so rounding
cannot turn a short clip into permission. Unsupported language evidence remains
available for multilingual recovery, never permission for fixed-language STT.

`BATCH_PIPELINE_LIVE_ADMISSION_ENABLED=false` is the sole new producer control.
When true, retained server-STT captures use the existing
`BATCH_PIPELINE_ENABLED` master switch, runtime `rollout_cohorts/_ramp`
`batch-pipeline` hash percentage and
private Firestore `batch-pipeline` cohort. The env percentage remains a fallback;
deploys omit it and admission warmup reads remote config before snapshotting.
See [runtime ramp migration and rollback](../runbooks/batch-runtime-ramp.md).
New in-progress rows
reserve `record_lane_owner=batch_live_v1` in their existing create write. Captures
already in progress at enablement reserve the same owner from the finalizer's
already-loaded revision using a conditional write, with zero extra reads on a
successful first claim. Failed claims reload and retry
up to three times inside the finalizer attempt. Exhausted contention queues durable
reconciliation without increasing the processing-failure count. HTTP acknowledges the current delivery; pusher reports the existing queued
response. With admission enabled, the legacy final pass claims its owner from its loaded revision before compute. Failed claims reload/retry
up to three times, with up to three scheduled rounds; only a stored batch owner transfers responsibility to the record lane. Persistent
contention fails explicitly at that bound. BYOK, E2EE, missing retention consent and unsupported/unspecified multilingual routes keep their
existing supported processing path. The closed Parakeet language vocabulary is shared with the STT policy; this switch never changes the
live provider wire.

Finalization registers a `record_pending` job before completing its durable job.
For batch-live records, the transactional privacy fence uses the canonical
user setting semantics: an absent user-level `private_cloud_sync_enabled`
field means enabled, matching `get_user_private_cloud_sync_enabled` and pusher
capture. An explicit user opt-out still refuses processing. The recording must
also explicitly retain row-level cloud sync permission and cannot use custom
STT; deletion, data-protection and privacy-generation checks still apply.
The pusher flushes the final buffered audio on finalize, conversation switch or
disconnect, then conditionally writes `record_audio_closed` only after every
queued upload succeeds. The transaction resolves `record_lane_owner` from the
conversation itself (`batch_live_v1` or `batch_sync_v1`); a reconnect carrying only
finalize can close an existing batch owner even with live admission disabled.
Legacy and unowned conversations never receive a seal.

Before accepting an unowned or batch-owned conversation's first audio frame, each session registers a `record_upload_sessions` token
transactionally and invalidates any old seal. Its value identifies the pusher pod (HOSTNAME) and process start time. A monotone
`record_upload_revision` changes on every new producer; CPU admission rechecks that revision and the closed barrier in its final enqueue
transaction, so a producer that starts and seals again during staging still invalidates the earlier snapshot. Immutable legacy owners add no
normal-path record metadata writes.

The successful drain removes that token before attempting closure. A bounded process-local registry (4096 token hints, one-hour idle TTL)
also remembers receipt-proven held tails and successful drains whose metadata clear failed. A later socket that registered its own token and
successfully drained the same user's same conversation re-clears those earlier tokens before sealing. Empty reconnects, still-active
producers, newer tokens and tokens minted by other processes are never certified by this recovery. A held tail is recoverable only when its
immutable media and manifest returned a commit receipt before ACK/queue delivery failed; a storage commit failure without a receipt stays
held until pod-recycle proof or operator repair. Token order is allocated before dispatching registration. Registry eviction only forgets
hints; durable tokens never expire. Re-clears emit `event=record_tokens_recleared count=1` without identifiers.

The seal transaction refuses while any producer remains pending, including an older socket still uploading or retrying: process death cannot
prove audio completeness. Terminal upload/projection failures and queue/buffer drops await a sticky `record_upload_failed=true` write, which
also invalidates an earlier seal and which a clean reconnect cannot clear. CPU admission independently refuses both failure markers and
pending producers. Metadata exceptions never terminate the audio upload queue: begin failures refuse sealing locally and attempt a
persistent failure marker; finish/seal failures leave unsealed debt. Legacy close requests remain queued through three metadata attempts;
exhaustion leaves durable repair debt. Durable close requests stay pending with capped jittered backoff.

Every durable close metadata call has a 30-second admission deadline. Its write outcome remains unknown at timeout: the close stays pending
and retries the same token-specific clear/transactional seal, which remain safe after a late success. A deadline frees one of four active
slots. A separate bound covers all unsettled writes, including abandoned calls: at most twelve with the default sixteen-worker pool. At this
bound no new call is submitted until one settles. `omi_pusher_record_close_abandoned_total{reason="deadline"}` counts abandoned calls.
Caller cancellation alone does not free admission before the deadline. The failure-map cap never retires a durable close. Metadata
degradation uses the canonical `record_fallback` contract. `omi_pusher_record_barrier_failures_total{stage}` distinguishes begin, finish,
seal, failure_marker and capacity errors from audio custody failures. If both begin registration and its failure-marker write fail, durable
failure knowledge is unavailable across reconnects. Audio custody remains the priority.

Refused seals emit `omi_pusher_record_seal_refused_total{reason}` and `event=record_seal_refused reason=...`, with the closed reasons
`producer_pending`, `upload_failed`, `not_batch_owner`, and `deleted` (including a missing row). The generic batch-owned finalizer also
reports a false registration return via `omi_record_register_refused_total` and `event=register_refused owner=batch_live_v1`, without
changing finalization or silent-backfill policy.

On durable-audio disconnect, a successful final tail commit requests inline closure after the projection worker has drained that
conversation, with one 20-second bound for projection wait and metadata finish. Timeout or a retryable metadata failure leaves the
background close request queued; a failed shutdown tail holds closure locally and keeps the producer token, without asserting permanent
custody loss through a sticky upload-failure marker. `RECORD_BARRIER_INLINE_FINISH=false` restores background-only closure; the default is
on, adds no per-frame Firestore reads, and preserves custody → projection → metadata ordering. The legacy non-durable uploader keeps
background-only closure. Pusher's uvicorn graceful timeout is 90 seconds: SIGTERM after the 15-second preStop sleep permits shutdown through
T+105, inside the pod's 120-second grace. Firestore `InvalidArgument` projection rejections drop that projection batch without setting
`record_upload_failed`: immutable audio and manifests remain in custody. They emit the bounded `projection/invalid_argument` failure metric,
degraded fallback and a content-free rejection log. These metadata transactions do not touch transcript or lifecycle fields. Steady-state
frames reuse the session token. CPU reconciliation waits for a successful receipt and the completed, retained conversation: a durability
barrier, not an upload-grace timer.

One-time no-job backfill: `backend/scripts/backfill_record_seal_nojob.py --next-file PRIVATE_CURSOR --server-flags-file PRIVATE_FLAGS`
discovers at most 128 `batch_live_v1` conversation references per page, including refused/already registered rows.

- **Plan/apply.** Default dry-run accepts `ro-prod` or `prod-operator`; it prints only counts, dispositions and `plan_sha256`. Apply
  requires `prod-operator` plus `--apply --approve-plan-sha256 DIGEST` from a fresh dry-run of the same page. The rollout lead owns both.
- **Cursors.** Keep cursor files in an operator-owned 0700 directory under Ephemeral scratch; the tool writes the next cursor atomically
  as 0600. For later pages pass the previous output as `--after-file` and a different `--next-file`; keep that input unchanged between
  dry-run and apply, and advance only after settling the page. An empty page ends the pass and resets the cursor but does not prove
  settlement: repeat passes until a whole pass has no eligible rows, then reconcile the aggregate no-job backlog. Revisit refused rows after
  remediation.
- **Flags file.** A string map of the serving role's admission settings (including `K_SERVICE` or `OMI_SYNC_STACK_ROLE`, and both current
  `BATCH_PIPELINE_PERCENT` and `BATCH_LIVE_STT_RETIRE_PERCENT` rather than stale environment fallbacks). Missing, nonfinite, out-of-range or
  non-nested ramps are refused before planning. The plan binds them; the operator laptop's environment never becomes the stored job policy.
- **Proof.** Token rows require the same fresh `--pusher-pods-file` and capture time as the repair below; bare tokens are refused. The tool
  shares the retained-tail proof and registers the deterministic `record_pending` job in the same transaction that clears proven-dead tokens
  and sets `record_audio_closed=true`. It never clears upload failures or admits privacy-excluded rows, and the normal drainer independently
  proves the tail again before admission.

Finalization retains native audio obligations before terminal fanout. A server
capture with an explicitly closed archive and an explicitly false audio-received
marker has no audio registration obligation only when it also has no upload
failure, pending producer or durable audio bounds. Such photo-only captures keep
ordinary photo finalization; silent backfill keeps its existing processing fence.
Unknown or unclosed audio remains retryable rather than being silently dropped.

Pusher dispatches begin, clear, seal and failure-marker transactions through `record_barrier_executor`, separate from the shared DB pool. It
defaults to 16 workers (`PUSHER_RECORD_BARRIER_EXECUTOR_WORKERS`) and 64 queued calls; saturated callers wait asynchronously. Shared DB
capacity defaults to 32 workers (`PUSHER_DB_EXECUTOR_WORKERS`). Both pools publish `omi_executor_task_active{executor,task}` and queued
gauges, plus `omi_executor_max_workers{executor}`. The pusher DB saturation alert sums task kinds per scrape target and fires at configured
capacity for 10 minutes. Tuning details: [pusher runbook](../runbooks/pusher-degraded.md).

The ship-on `record-seal-sweeper` CronJob in the batch worker chart uses only namespaced `pods: list` RBAC. Every five minutes it discovers
at most 32 existing pending jobs and reuses the exact-state retained-tail repair for at most 4 token-bearing rows
(`RECORD_SEAL_SWEEPER_DISCOVERY_LIMIT` / `RECORD_SEAL_SWEEPER_SEAL_LIMIT`, up to 128 / 64). Classification uses plain document gets with a
10-second maximum RPC timeout and no SDK retry; the final seal uses the same exact-state and privacy transaction. Live/unknown producers,
bare tokens, upload failures and stale/unavailable inventory never authorize a seal. It emits content-free phase progress plus one final
summary. `RECORD_SEAL_SWEEPER_BUDGET_SECONDS` defaults to 150 seconds (valid range 1..180), inside the 240-second Job deadline and
five-minute proof window. An incomplete plan never applies and no seal is attempted after `budget_exhausted`; a dispatched commit's
acknowledgment may be unknown until the next cycle rereads the row. Alerts, image and first-cycle acceptance (`mode=plan`, then
`mode=apply`) are defined in `backend/deploy/record-seal-sweeper/`; dev stays disabled because the proof is production-namespace scoped. Set
`recordSealSweeper.enabled=false` or `RECORD_SEAL_SWEEPER_ENABLED=false` to stop future runs. It never creates jobs for legacy rows.

One-time stuck-job repair: `backend/scripts/repair_record_audio_seals.py --ids-file PRIVATE_JSON` takes 1..128 exact pending job IDs, with
no discovery scan. Default dry-run accepts `ro-prod` or `prod-operator` (use the latter when retained-audio object reads require it) and
outputs only counts, closed dispositions and `plan_sha256`. Apply requires a separately authorized operator using `prod-operator` with
`--apply --approve-plan-sha256 DIGEST`; the fresh plan must match the approved digest, including source generation/digest proofs and
conversation/job state. Firestore emulator use is refused for both.

Dry-run-only `--diagnostics` adds aggregate proof reasons, read failures and decode outcomes outside the digest.
With `--cohort-file` it also splits distinct recordings in the exact list by private membership and omits the digest from output.
See the [three-job operator procedure](changes/2026-12-25-seal-proof-diagnostics.md) for private inputs and read limits.

The tool requires `record_pending`, a completed batch-owned retained conversation, no failed upload marker, no live/unknown producer, and
generation-pinned retained units whose last durable end covers both current and frozen `finished_at` (the same 100 ms tolerance as record
admission). Missing finishes, privacy refusals, conflicting overlaps, read errors and missing tails stay pending. The final write
transaction rechecks job/record state and privacy generation. It never clears a failed-upload marker, edits jobs or invokes processing. An
abandoned producer can be cleared only with `--pusher-pods-file PRIVATE_JSON` and `--pusher-pods-captured-at RFC3339`: capture a current
Kubernetes v1 PodList, filtering before persistence so the file contains no env/spec payload:

```bash
umask 077
kubectl get --raw '/api/v1/namespaces/prod-omi-backend/pods?labelSelector=app.kubernetes.io%2Fname%3Dpusher' | \
  jq '{apiVersion,kind,metadata:{resourceVersion:.metadata.resourceVersion},items:[.items[]|{metadata:{name:.metadata.name,namespace:.metadata.namespace,labels:{"app.kubernetes.io/name":.metadata.labels["app.kubernetes.io/name"]}},status:{containerStatuses:[.status.containerStatuses[]?|{state:{running:{startedAt:.state.running.startedAt}}}]}}]}' > PRIVATE_PODS_JSON
```

The List must carry resourceVersion; its file digest, capture time and normalized
pod inventory join the approval digest. The inventory is limited to five minutes
at plan/apply. Each token's pod must be absent, or every running container must
have started more than two seconds after its recorded process epoch. The same
margin must elapse before an absence inventory can prove death, accounting for
Linux boot-time/tick precision. Missing/unknown state is refused.
Only bare pre-identity tokens accept `--producers-stopped`, an explicit operator
attestation bound to their exact token map and approval digest. No TTL expires a
producer. The write transaction rechecks the exact map, privacy and capture state,
then atomically clears only proven-dead tokens and writes the seal.
The parser accepts Kubernetes [PodList](https://kubernetes.io/docs/reference/kubernetes-api/core/pod-v1/#podlist)
and kubectl's generic List form; missing list metadata is refused.
Keep the exact-ID file private (0600); do not publish it or exception text.

**Producer engines and proof coverage (contract 2, pushd custody C0).** A token's `producer_engine` names its writer: absent means the
Python pusher, `pushd` means the Go pushd, and any other value is never dead. A proof releases a token by pod absence or restart only when
the reader that built its single LIST recorded that the query covered that engine. `read_producer_pod_proof` (the sweeper and cluster
repair) queries `app.kubernetes.io/name=pusher` by default and `app.kubernetes.io/name in (pusher,pushd)` only under
`RECORD_PRODUCER_PROOF_COVERAGE=pusher,pushd` (chart value `recordProducerProof.coverage`; any other value refuses). File proofs, including
the operator file above, cover `pusher` only and always hold a pushd token; run the operator scripts only from a checkout whose probe passes
(`.github/scripts/admit_producer_proof.py contract --source backend --probe .github/scripts/producer_proof_contract_probe.py`).

Release verifies C0 `SERVING:` and two continuous clean hours (R-20261215-01) before enforcing the permanent floor
(`producer-proof-floor.json` and `PRODUCER_PROOF_FLOOR_REQUIRED: "1"` in `gcp_diarizer.yml`, from the main workflow checkout). Every
distinct Helm digest, preserve-live target and T4 repin must pass contract 2 or higher, including rollback and rehearsal; the record-seal
image job checks both pins. If a target fails, use an attested compatible digest and keep the floor in place.

Keep worker coverage at `pusher` through floor enforcement. On a subsequent worker train, Release can enable dual coverage after checking
the index and producer labels. Confirm the running repair and sweeper settings, a successful repair and a complete LIST covering both
populations before considering pushd's separate `recordProducerProofCoverage` serve gate. Narrowing coverage holds pushd tokens on
contract 2. Follow the inventory gate below before retiring dual coverage.

**Pushd rollback inventory (custody C2).** Release first routes capture back to Python, confirms that the pushd Deployment has zero desired
and observed replicas, and waits for repair with dual producer coverage. The hourly seal sweeper logs a `record_pushd_token_inventory`
receipt only after both its complete dual-label Pod LIST and the Firestore count succeed. An apply sweep examines up to 50 marked paths when
the count is positive, and removes a stale marker only after re-reading the producer map within the removal transaction; a reconciled marker
still counts in that run's receipt.

From the `backend` directory with the `ro-prod` tier, run `python scripts/record_pushd_token_inventory.py --context <prod-context>` with the
production context explicit. It prints the count, observation time, pod count, and up to 50 marked document paths; keep path output private.
The rollback readback needs 24 hours of hourly zero-count, zero-pod receipts, with gaps no larger than 75 minutes, and a zero final check no
more than 10 minutes old. A missing receipt, failed read, nonzero count or pushd pod resets the window. Release applies the source-pinned
Firestore index `conversations.record_pushd_tokens_held` and verifies READY before enabling the dual-label key. The permanent floor
continues to apply if the key returns to `pusher`.

`BATCH_PIPELINE_RECORD_PROTOCOL_READY` (code default `false`; opened in production) gates native record admission: closed, it defers before
archive staging and again before the final enqueue transaction, and `record_pending` obligations remain retained without expiry. Release
order for this protocol is consumer first: the Cloud Run CPU reconciliation/admission consumer serving, then every pusher pod on the new
image digest with zero old pods, then the control open (lead rulings 34e19f and 5dbd80). Rollback of admission is to close the control
again. The batch percentage is no proof of quiescence: the private batch cohort remains eligible at 0, desktop server-batch capture can
reserve new batch owners independently, and admitted work also drains. The retained-archive tail check refuses a tail whose last durable end
is earlier than frozen or current `finished_at` beyond 100 ms; it cannot prove that all older producer audio is present. Producer identity
and marker fields remain stored after a code rollback; older binaries do not enforce the metadata refusal contract.

The coordinator lists the already retained audio, verifies overlaps, and freezes
one-hour capture units as encrypted **reference manifests**, not copies of the
recording. Each owner/conversation-scoped raw reference pins its GCS generation,
PCM digest and exact sample slice. The worker authenticates/decrypts existing raw
objects and materializes the ordinary WAV contract. The existing artifact eraser
owns the temporary manifest only; its encrypted reference proof stays through
the 45-day receipt window for first late WAL uploads (GPU results retain their
24-hour cleanup), and privacy erasure is immediate; raw capture retention/deletion remains with its
original owner. `record_pending` uses the existing state/available-at query shape
and existing privacy erasure machinery; pending obligations have no TTL.

When live admission is enabled, named safety WALs and recording-session WALs
resolve the registered record before provider dispatch. An eligible in-progress
capture holds its WAL until finalization reserves the native owner. Another WAL
freezes its batch-sync or legacy dispatcher with a conditional owner write.
With the flag off, unowned named uploads perform no ownership reads or writes;
they use today's sync/BYOK dispatcher. Owners returned by existing provenance or
privacy snapshots route to their persisted dispatcher without another lookup.
No flag-off ownership discovery is added. A BYOK WAL targeting a known native
owner returns terminal HTTP 409 `record_capture_byok_conflict`, without Retry-After.
An unowned BYOK upload in the batch cohort retains the existing intake hold:
HTTP 503 `sync_batch_byok_unavailable`, with no sync-job creation or ledger claim.
Eligible server-STT WALs return the native public job only after exact
PCM interval/byte coverage is proven against its pinned references. A successful
proof aliases the existing upload-content ledger to that public job, so retries
survive artifact expiry and producer rollback. Upload 503s carry `Retry-After`.
A record wait uses an HTTP-date plus per-recording `retry_after_seconds` so
integer-only clients avoid an account-wide pause. One hour after capture end,
existing authorized coverage and receipt paths still run. Unresolved ownership,
missing prior receipts and unproven coverage return 409 `record_capture_conflict`
with local retention. On POST to `/v2/sync-local-files` or `/v2/capture-receipts/upload`,
[older phones](changes/2026-12-29-legacy-conflict-wait.md) get a scoped wait for this conflict
when `SYNC_LEGACY_CONFLICT_WAIT_ENABLED` is on (default). The request headers are
`X-App-Platform` and `X-App-Build` (Android 1789, 1795, 1815, 1841, 1851 or
iOS 1790, 1792, 1844, 1854, 1870, 1874). HTTP 503 carries
`{"code":"record_capture_pending","detail":"Retain local audio","retry_after_seconds":1800}`,
an HTTP-date `Retry-After` 30 minutes ahead and, with the standard retry mark enabled,
`X-Omi-Record-Retry: missing-jobs-v1`. Keep every file pending and retry that recording
after the wait. Other clients and flag-off keep HTTP 409
`{"code":"record_capture_conflict","detail":"Retain local audio","retryable":false}`.
Keep the originals and honor any existing daily retry. Neither response grants a
receipt, changes the binding, or alters archive retention. Every retry rechecks admission.

A [bounded exception](changes/2026-12-21-coverage-recovery-deadline.md)
keeps a verified Python coverage miss retryable for recovery-capable uploads in
a default-empty subset of the recovery cohort for up to three daily attempts.
New canary custody stops before the oldest WAL or committed unit reaches 29 days.
Age cannot authorize new custody or override rollout pins.
Privacy refusals stay closed. Storage failures remain paced.
A matching mobile session on the Python path can still have an open
server-batch recording with no jobs. From the one-hour deadline until 29
days after server creation, a private-sync recording in this state returns
503 `record_capture_pending` with `X-Omi-Record-Retry: missing-jobs-v1`
and a one-hour retry hint. The current session, device and source must
match. A retry rechecks custody. The hint neither confirms receipt nor authorizes another pipeline. Released clients can ignore the header.
All upload 503s with `record_capture_pending` carry it. Affected builds get [other temporary 503s in that form for old files](changes/2026-12-23-upload-retry-mark.md).
No path creates a legacy twin. Desktop uploads targeting an existing
from-segments row use the same projection contract and atomically reserve
`batch_sync_v1`; sync upload metering remains on the existing sync path. Native
live record projection does not charge the same live speech a second time.

For a closed job backed only by processed chunks, [signed phone original retention](changes/2026-12-22-signed-phone-original.md)
can keep a verified separate copy without proving transcript coverage. Failed writes can reserve capacity and delay merges.
Accepted originals have no automatic expiry. Conversation or account erasure covers every generation in both buckets.

Record projection is transactional against the original conversation ID. It waits
for finalize, replaces unannotated provisional segments within the capture unit,
and increments the existing sync transcript revision. That revision fences a
stale finalizer. Delayed full-transcript/socket writes yield after record
projection; field-scoped translation/manual mutations remain supported. Annotated
segments retain their IDs, edited text, translations and references through the
shared fail-closed speaker remap. Ambiguous remaps retain the annotated sentence and explicitly abstain from
acoustic attribution; the user's manual receipt still wins. Genuine VAD silence clears only unprotected
provisional speech; empty ASR with nonempty VAD retains #21981's recovery contract.
Persisted record ownership excludes both the old #21424 shadow/final pass and
automatic smart merge. Producer flag rollback never grants the old owner anew.

`GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED` defaults off. When enabled,
externally Go-pinned uploads for registered live recordings can replay existing
receipts after checking the exact files and current authority. A miss, batch-sync
owner or legacy owner gets a paced wait until the custody deadline above. A Python recording of a pinned owner [waits for its jobs while open](changes/2026-12-23-go-owner-missing-jobs.md), with no partial-retry write. A finished recording [waits while its own job is pending](changes/2026-12-23-pending-job-upload-wait.md), with or without a session.
Signed retry and recovery requests grant no new cross-engine custody. This
path never seals an epoch, transfers ownership, or submits audio to Go. See [external Go Record retries](changes/2026-12-17-external-record-replay.md).

`GO_BATCH_RECORD_WAL_ROUTE=on` additionally enables [new WAL handling](changes/2026-12-18-go-record-wal.md)
in the external settlement cohort. Unset and all other values are off.
Only fresh, trusted, matching non-desktop `batch_sync_v1` uploads with
supported bound language and no end checkpoint can enter the external
content journal. Workerd keeps its plan, epoch and privacy gates. A live
WAL can bind its original content ID to completed Go work only after the
canonical handle, seal, owner and generation agree. The request never
resubmits live audio. Other tails retain existing coverage and retry rules.
Disable the WAL switch to stop new routes. Keep settlement on during drain
and use the existing epoch seal and receipt projection for owner rollback.

### Rollout and read envelope

`BATCH_PIPELINE_LIVE_ADMISSION_ENABLED` must agree across CPU/listen/pusher/integration. Pusher resolves persisted batch ownership at every
retained close, independently of this producer flag. A finalize-only reconnect performs one transactional owner read, with a seal write only
for a batch owner without failed or pending uploads. Unowned/legacy closes may flush their pending buffer, but never gain a seal.
Integration pending-record scans run only while the flag is on. Already admitted ready GPU work continues through the serving path.

For rollback with pending registrations or first-WAL proofs to drain, close new admission with the batch master/percentage controls and
private `batch-pipeline` cohort membership while retaining the live flag and serving/recovery paths. Set the flag false after those
obligations resolve. Do not roll back to an image lacking the persisted-owner/reference-manifest protocol. Unsetting producer flags never
removes persisted label authority.

This table counts **additional** operations relative to the existing path; provenance/privacy and audio-metadata reads are reused.

| Path | Flag off, unowned: added reads / writes | Enabled or already-owned path |
| --- | --- | --- |
| Named sync ownership routing | 0 / 0 | Discovery: one conversation read, plus one session lookup if needed. New owner: one conditional field write. |
| Pusher close | One transactional read; no seal write for unowned/legacy | One transactional owner/failure/pending check, with an idempotent seal write only when eligible. Native producers also register and clear one token per session/drain. |
| Legacy final pass | 0 / 0 | One conditional owner write if unowned; each lost CAS adds one refresh read before a bounded retry. |
| Integration pending scan | 0 / 0 | At 20-second ticks, nominally 4,320 queries/day/process plus returned documents. |
| Record admission | Existing sync protocol only | Patch only `record_lane_owner` once if missing. Never set the conversation body. |
| Finalizer ownership claim | 0 / 0 | Loaded revision reused; each lost CAS adds one refresh read. Persistent contention adds one queued-job transaction. |

There are zero added reads per audio frame, provisional segment or pusher flush. With daily native registrations `N`, discovery WAL reads
`W`, session lookups `S`, scan documents `D`, held retries `R`, manifest fetches `F`, integration processes `I`, extra CAS reads `C` and
exhausted finalizer deferrals `J`, the native metadata envelope is approximately `4320*I + D + 19*N + W + S + 8*R + 5*F + C + J` reads/day,
before the artifact/admission/worker/projection protocol. An exact first WAL proof against `K` native units budgets up to `22+17*K` point
reads including routing; an aliased replay is `14+K` (`21+17*K` and `13+K` with a loaded owner). CAS and transaction retries multiply these
counts. These are source-derived formulas, not measured traffic; the caller-attributed Firestore budget must accept actual daily volume.

### Terminal empty recognition in the record lane

The default-off `BATCH_PIPELINE_TERMINAL_EMPTY_DISPOSITION_ENABLED` permits a
`no_recoverable_speech` result only after positive strict VAD, a GPU padded retry
that actually ran and returned empty, and an empty independent multilingual
recovery. The worker persists `worker_empty_evidence.padded_retry=empty` under
its lease only when the padded retry ran; units exceeding `min(120,
max_padded_seconds)` (>116s) skip the GPU padded retry and persist
`padded_retry=skipped_oversize` (`padded_retry_empty=False`), so CPU recovery
still attempts strict VAD / multilingual STT on them without terminal-completing
an empty multilingual response. CPU recovery pins the paid provider before
dispatch. This terminal empty span is distinct from silence,
adds no transcript words and no transcription usage, and releases successful
siblings through normal projection/client completion. The encrypted artifact
retains VAD and closed exhaustion evidence; correctness metrics count its captured
duration under `no_recoverable_speech` and shared fallback telemetry is degraded.
A completed upload may include `no_recoverable_speech_segments`; it does not claim
that these spans were silent. With at least two seconds of measured speech it also carries `speech_detected_no_text`, and the phone does not expire that copy by age for 60 days after confirmation; the storage cap and low-disk cleanup can still evict it, at lower priority. Uncertain/provider/validation failures remain held,
and no further paid intent is granted. The one-owner historical operator and old
GPU-canary VAD/explicit-epoch-2 route are documented in
[`batch-pipeline-serving.md`](../batch-pipeline-serving.md#terminal-empty-recognition-dark).

### Dark batch-covered live preview

`BATCH_LIVE_STT_RETIRE_PERCENT` defaults to `0` and uses the exact unsalted batch
admission bucket. Before the first live socket, listen requires the prepared
conversation's durable `record_lane_owner=batch_live_v1`, matching conversation
ID, current batch/live admission, private-cloud sync, platform keys, single
channel, a declared TDT-supported language with a fully supported expected-language
profile, and pusher enabled. Resumed legacy
records never qualify just because the owner is admitted. The already loaded
conversation snapshot is reduced to scalar eligibility fields; transcripts and
photos are never retained by this gate. A client-id create that loses the
idempotent race (another writer created the id after the probe) reads the stored
row once and snapshots it, the same as a resume, rather than pinning the socket
ineligible. Fresh capture resolves the privacy level
through the existing write resolver before stamping ownership, so E2EE remains
excluded and the write performs no second privacy lookup. No new Firestore scan
is introduced.

Selected sessions prefer configured `parakeet-window`, reusing the resident self-hosted TDT model. Window allocation, configured targets,
provider/model/language policy and the managed chain's health, account, capacity and failover gates remain authoritative; vendor failover is
still available. Admission is pinned before a cap-paused return and stays fixed on resume; selection is applied once per connection. While
the retirement percentage is positive, the entire eligible population (treatment and controls) is excluded from the separate live-demand
experiment; at zero, the previous live-demand behavior is preserved. There is no silent/none-preview mode. Batch ownership and final
transcript projection are unchanged. Unknown or unsupported language profiles retain existing live STT. Compatible listen **and pusher**
artifacts and all-live batch qualification must precede this ramp; Cloud Run deployment alone does not install GKE artifacts.

`omi_batch_live_stt_capture_audio_seconds_total{batch_cohort}` counts decoded capture;
`omi_batch_live_stt_provider_wire_audio_seconds_total{provider,batch_cohort}` counts successful paid PCM writes, including replay, with
admission pinned before dialing. Labels are only `admitted`, `eligible_control`, `ineligible` plus provider. Compare Soniox wire seconds /
capture seconds between arms; these are not vendor invoices. Missing series or zero capture exposure cannot establish savings. Disabling the
ramp takes effect on reconnect; drain existing WebSockets before claiming rollback complete.

First-summary deadline admission is permanent at 100% across all producers and workers (`FIRST_SUMMARY_UID_ALLOWLIST` is retired). Later
revisions and effects-only obligations retain their coalescing policy.

The scheduled backend-sync sweep is held off in production (`SUMMARY_DEBT_REPAIR_ENABLED=false`). When enabled, it admits at most ten
eligible completed server-minimum rows per two-minute tick, rotating a page of at most 100 rows behind a global lease. It respects manual
edits, deletion, privacy, BYOK, active owners and transcript revisions; it neither infers historical title provenance nor overrides
finalization jobs.

A lease-admitted finalizer processes its own completed server minimum before finishing its job, using the same summary gate and retry/fanout
fences. It still skips a completed row that already contains a summary or is excluded by the repair safety policy. The server-batch capture
handoff settles the conversation's `finalization_status` with its bound job in the same transaction; Home still shows transcription in
progress using the independent wait stamp. An authoritative discard also settles a queued conversation projection without changing the job
receipt or retained audio. A later verified speech or full silence projection can settle a historical queued capture handoff. Inspect its
durable job and actual output before diagnosing missing summaries.

The 120-second budget is dispatch, not model completion. Sync and finalization enrichment adapters use `postprocess_executor`, because long
transcription work occupies `sync_executor`. `omi_accept_to_summary_seconds` can include speech arriving after acceptance.
`omi_closed_to_summary_seconds` measures from the later of acceptance and the persisted `finished_at` (last speech); it includes the
silence-close delay. Unknown acceptance or future/missing finish timestamps emit no new sample.

The dark [durable expiry custody guard](../runbooks/sync-two-lane.md#durable-expiry-custody-dark)
adds `SYNC_DURABLE_REDRIVE_GUARD` and `SYNC_LEGACY_COMPLETION_CONVERGENCE`
(code/dev default false; enabled on prod `backend-sync` and `backend-sync-backfill`). Expired accepted requests move atomically into durable
`redrive_required` custody unless the content ledger already proves completion;
missing-job worker ACKs retain staged bytes. Scheduler gauges expose unresolved
custody and its nearest source/attention deadline. Legacy retries can converge
completed ledger results under their existing Redis run lock before provider work.

### Recovery and admission migration conformance

`tests/integration/test_recovery_admission_conformance.py` runs PL-057/072/086 through the production scheduler and recovery coordinator on
the simulator, Firestore emulator and Postgres. Vendor credit/uncertain replies retain the original speech and spent intent; a lost result
acknowledgment reconciles its existing object without another paid call. Refusal waits survive restart and allow same-owner siblings to
progress. Deletion must cancel before paid work or result upload, through the bounded revocation `cancel_fenced_recovery` on the shared
Store surface (resolving [#23761](https://github.com/BasedHardware/omi/issues/23761)). Local qualification requires
`OMI_REQUIRE_STORE_BACKENDS=all`; skips do not prove parity. Physical erasure and the serving privacy bridge remain separate gates.

## Durable mono pendant/phone quiet checks

### Overdue quiet recovery

Quiet member-conversation recovery uses the shared outbox replay authority:
its persisted rotating cursor and bounded concurrency prevent an overdue prefix
from monopolizing replay. Retirement, successor repair, per-row backoff, outcome
counters and arm counters remain owned by that path. There is no independent
quiet due query or additional Firestore index. Processing admission still
requires configured durable dispatch, an expired recording lease, account
permission and the normal lifecycle fences. Missing dispatch reserves a future
successor without admitting processing; restoring dispatch lets replay recover
the member exactly once.

Client projection binding keeps transcript hash encoding v5. Because v5 does
not bind `speaker_id_scope`, the binding helper rejects a stored transcript
whose unnamed voices span multiple scopes (including legacy unscoped voices).
A scope-only correction that changes Speaker A/A to A/B therefore cannot keep a
stale client projection. Owner and bound-person segments do not contribute to
this unnamed-voice scope guard.

`LISTEN_QUIET_FINALIZATION_ENABLED=true` is the default. Mono `omi` and `phone`
recordings arm one opaque `quiet-*` check in `conversation_finalization_jobs`
on session setup and every socket exit (including drain/network failure).
Arming on setup covers process death before teardown, including rows that gain
content later. Checks leave the conversation `in_progress`; they do not bind
`finalization_job_id`, increment the processing revision, or emit side effects.
The first due time is the persisted last-content time plus the configured quiet
timeout, including the stored calendar continuation window. The ordinary
120-second gap is the fallback for legacy rows lacking the timeout stamp.

At each wake, the check transaction re-reads the conversation and its recording
session lease. A continuing owner or later content reserves a new wake at the
later of the quiet deadline and lease expiry. An expired owner admits content
through the normal transactional `SERVER_RECOVERY` lifecycle path with
`require_cloud_tasks=True`. That admission rechecks status, content, protected
output, locks, discard/deletion, quiet time and the live lease. A reconnect
between evaluation and admission therefore wins; a reconnect with a new
conversation identity does not suppress the old row's obligation. Desktop
clean-close and multichannel processing keep their existing paths. Their
existing job bindings also fence any quiet check of the same row.

An at-ceiling row can never commit admission: the finalization binding grows the document, so a document at Firestore's 1 MiB limit fails
every redelivery identically (`InvalidArgument` 400). When admission fails with the row's own document-size rejection, the worker closes the
row through the oversized in-progress terminal (`close_oversized_in_progress_conversation` with `recovery_fences=True`). That separate
transaction re-asserts the admission fences: the row is still `in_progress` with no durable job, untouched since the check's own recovery
cutoff, its recording-session lease is no longer live, no account-deletion marker blocks access, and its estimated size is still within the
terminal headroom. It returns the live-listen sweep's bounded outcome tokens plus `recording_active` and `account_deleting`. Only `closed`
counts the degraded terminal
(`omi_fallback_total{component="pusher",from_mode="quiet_finalization_admission",to_mode="unstampable_terminal"}`). `closed` and `missing`
stop the due index; every refusal outcome leaves the check armed. The closed row keeps its transcript and has no generated summary, memories
or action items. A size rejection naming a different document retires the check as held (`last_failure_code=document_size_limit`, the row
untouched) rather than answering 5xx into an endless redelivery.

Only opaque job ID and dispatch generation enter Cloud Tasks. Session setup
stamps only a boolean BYOK requirement; credential-free recovery creates a
blocked BYOK job, never substitutes platform credentials. Each check
reserves its next generation before processing admission, so worker death,
duplicate delivery, task exhaustion and enqueue failure retain indexed replay
debt. Normal processing jobs retain their existing revision/lease/fanout fences.
The periodic outbox reconciler uses a 60-second default while this switch is
on (300 seconds when off). It owns due wakes for GKE listen, which keeps its
existing inline pusher route and needs no finalization queue binding to persist
checks; queue-capable producers can additionally schedule opaque Cloud Tasks. The independent fast in-progress sweep is eligible after five minutes
while this switch is enabled, using a due-content collection-group index (status, has_content, finished_at)
instead of rotating through historical empty stubs, with its bounded 2,000-row scan and
ten-admission tick cap; historical backlog drain time remains bounded by those
caps, not guaranteed for the whole fleet in a single tick. The original two-hour full scan remains always on, with its own cursor and
five-minute scan cadence, for markerless content and unknown legacy leases.
New recordings have
a per-conversation due item and do not depend on that legacy scan or a reconnect.

`omi_conversation_orphaned_unfinalized_total` is an unlabeled counter of observed quiet, content-bearing rows without a processing job and
without a live lease (including legacy-sweep admissions). Alert on a positive increase over a short window such as ten minutes; retries can
observe the same row more than once. This measures missing finalization handoff, not missing capture or STT ingress.

Deploy the queue-capable Cloud Run API/reconciler/worker consumer code before the GKE listen producer. Keep the Cloud Run
durable-finalization queue/handler bindings; GKE listen retains inline finalization. The declared due-content index must be READY before
rollout (enforced by the Firestore readiness release gate). Verify check creation, deferral for same-conversation continuation, a single
processing revision after lease expiry, and the alert signal. Kill switch: `LISTEN_QUIET_FINALIZATION_ENABLED=false` on **all** those hosts;
this suppresses arming, retires queued checks without processing, and restores the prior 2-hour fallback threshold. Already-admitted
processing jobs finish under their normal fences. Re-enable with `true`; resumed sockets and the legacy sweep pick up remaining debt.

### Held-audio staging transport custody

A live held fragment keeps the same immutable GCS identity across at most two upload attempts. Each socket timeout is 1.5 seconds, each
async wait is at most 4 seconds, and the whole upload window is 8 seconds including one 100–300 ms jittered backoff:
`min(0.2 * 2**(n-1), 1.0) * U(0.5, 1.5)` seconds. Retryable errors are transport timeouts/resets, HTTP 408/429 and 5xx; other 4xx are
permanent. Encoder workers finish before upload workers start; late upload workers retain encoded bytes only and cannot commit a held
receipt. Both encoder passes have their own 20-second subprocess timeout, outside the 8-second budget. The outer shutdown delivery deadline
still bounds the close waiter.

After an exhausted or permanent upload, the receiver keeps its PCM until an owner-fenced, encrypted emergency journal is created in the
existing `stt_cap_holds` staging collection. The journal contains at most 128 KiB of encoded Opus plus encrypted metadata, has no TTL, and
expires its writer lease immediately. The staging sweep restores the same immutable fragment, then appends and seals through the
fragment-claim ledger, so an ambiguous original commit and journal recovery cannot count the same audio twice. With fragmentation disabled,
the journal uses the original receipt ID and a separate recovery fragment ID. A permanent GCS error leaves the journal for later sweeps
after the permission/request fault is fixed; it cannot trigger a tight retry loop on the live socket.

Pending PCM is limited to 15 seconds per session (60 with fragmentation off) and 600 seconds across a pod. Reaching either bound forces a
flush/handoff before accepting more capture; no chunk is evicted. If both storage paths fail, ordinary flushes retain their PCM for the next
update. At a full bound or final close, an unconfirmed handoff fails closed: 1011 is reserved for inability to continue custody. Updater
exceptions are contained and logged until the session stop event. Sealing/refund failures after custody transfer do not revoke the durable
record or close the live socket.

Client close and lifespan shutdown flush pending publication through the same journal path, within listen's `SHUTDOWN_DELIVERY_SECONDS` (28
seconds). Already deferred fragments need no GCS availability on close. Unconfirmed bytes remain process-owned until publication completes;
a simultaneous failure of both durable stores is never a success acknowledgement.

Ramp signals: `omi_held_content_staging_retry_total{outcome}` has the closed outcomes `retried_ok`, `deferred`, `exhausted`, `permanent`,
`retained`. `retained` increments on each non-final flush that cannot reach either durable store and keeps PCM volatile; treat any new
`retained` increment as custody at risk even below the memory limit. Its WARNING is emitted at most once per hold per 60 seconds.
`omi_held_content_deferred_seconds_total` counts seconds handed to journals; `omi_held_content_pcm_custody_seconds` measures current
process-local held PCM and is an occupancy signal, not a heartbeat: an unchanged value is valid, so guards should use `retained` increases.
No user/session/object identities are metric labels.

### Retirement, replay controls and drain runbook

Sync assignment (`assign_sync_conversation`), smart-merge absorption, user deletion,
empty-generation deletion, discard, processing admission and terminal persistence
retire the owner's quiet check immediately after their lifecycle commit. Durable
dead-letter/BYOK abandonment, meeting receipt binding and merge rollback also
converge quiet debt attached to older jobs. Cleanup
re-reads the latest conversation and job in one transaction before calling the
shared retirement write: a concurrently reopened live conversation keeps its
successor check. Missing checks are never created. Worker deliveries still use a
generation fence; stale deliveries cannot stop a newer check. Refused arms also
retire an existing check when its owner is gone, merged, hidden or non-live.
Post-commit cleanup failures log `quiet_check_retirement outcome=deferred` and
leave indexed debt for replay. They cannot invalidate a committed processing
admission, terminal transition or deletion. Delivered replay workers still
surface their own storage errors for retry.
Deferred cleanup also emits shared fallback telemetry (`conversation_finalization`,
`inline` to `durable_queued`, `unavailable`, `degraded`). A successful synchronous
processing rollback restores an existing quiet obligation in the same transaction
as `in_progress`, with a new generation and immediate due index. No new obligation
is invented, and pre-admission deliveries cannot cancel the restored wake.

Reconnects reuse the deterministic conversation key and an earlier/equal waiting
deadline. `listen_quiet_check_arm_total{outcome="created|rearmed|reused|refused"}`
counts committed arm outcomes once per caller, outside SDK retries. For one new
eligible conversation with four reconnect/teardown calls, expect one `created`,
four `reused`, and one waiting row, unless a nearer deadline requires `rearmed`.
A terminal/donor arm must be `refused`, with zero waiting rows. Compare
`created + rearmed` to actual conversation/session lifecycle counts over the same
window; total arm attempts include reuse and cannot be called new-row inflow.
These counters measure arms; replay `retired` counts include historical debt.
Atomic rollback restoration preserves the existing row and is not a live-arm API call.

| Control | Default and bounds | Operational effect |
| --- | --- | --- |
| `LISTEN_FINALIZATION_RECONCILE_LIMIT` | Adaptive: 100; 500 when oldest overdue age is at least 300 s. Explicit values clamp to 1–2000. Invalid values use the adaptive default. | Total page size, shared with ordinary finalization jobs. |
| `LISTEN_FINALIZATION_RECONCILE_INTERVAL_SECONDS` | 60 s with quiet checks enabled; otherwise 300 s. | Delay between passes, in addition to work time; also affects serial recovery sweeps and singleton lease cadence. |
| `LISTEN_QUIET_REPLAY_CONCURRENCY` | 16, clamped to 1–16; invalid values use 16. | Outstanding quiet leaves per pass. 1 executes serially. |

The registry owns `quiet_replay_executor` (16 workers, 16 queued maximum), its
shutdown, active/queued task gauges and executor-health metrics. The coordinator
runs separately on `db_executor`; it joins every submitted leaf before releasing
its FSR admission. Each pass keeps at most the configured concurrency outstanding.
Terminal ordinary jobs and blocked BYOK rows lose `reconcile_after_at`, rather
than receiving another no-op claim and 60-second backoff indefinitely.

Drain procedure (configuration/deployment requires operator authorization):

1. Verify the receiving revision's release SHA and effective controls. Sample at
   least two complete passes: selected rows, duration, outcomes, oldest overdue
   age (aggregate replicas with `max`, never `sum`), due arrivals/departures,
   Firestore latency/errors, deferred-retirement logs and downstream
   Cloud Tasks/processing/vendor pressure.
2. Start with the adaptive default. If debt is not shrinking and pressure is
   clean, consider limit 500 / interval 30 / concurrency 16. After a full
   observation window, consider 1000 / 15 only if net departure rate improves
   without downstream pressure. Interval alone cannot fix a work-bound pass.
3. Estimate drain time from backlog divided by measured **net** departures,
   including pass duration and arrivals; a 500-row page is not 500/minute.
   Record arm outcomes separately to distinguish source inflow from recurring
   live wakes and the historical donor backlog.
4. Remove temporary limit/interval overrides after recovery. The adaptive page
   returns to 100 when age falls below five minutes. Throughput rollback is
   limit 100 / concurrency 1, acknowledging slower drain. Keep admission, BYOK,
   account and lease fences enabled; do not disable quiet checks to drain debt.
