# Live listen

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

## Go batch session admission

`LISTEND_DIRECT_PERCENT` is a per-owner percentage in [0, 100] with default
zero. Its independent salt is `listend_direct_v1`. At zero, no direct clients
open. At a positive setting, listend can open or resume a verified owner's
English mono Opus batch recording without a Python listen socket. The
[receipt adapter](changes/2026-12-21-listend-batch-receipts.md) requires
mobile shared-receipt enrollment, matching device and an indexed quiet
check. [Fresh recordings](changes/2026-12-21-listend-fresh-batch.md) must
also pass the separate mobile and pipeline cohorts. Their initial claim
creates the indexed check. Unsupported requests retain the existing proxy or LEP1 selection.
[Passive socket measurements](changes/2026-12-21-listend-direct-readiness.md)
separate local handshake candidates from actual direct upgrades.

[Offline Soniox replay](changes/2026-12-21-listend-soniox-replay.md)
accepts only an explicit zero replay percentage. Its [native persistence differential](changes/2026-12-21-listend-live-segments.md)
runs against local emulators only. The [shared producer fence and Home receipts](changes/2026-12-21-listend-live-fence.md)
cover explicitly marked replay rows. The [loopback session harness](changes/2026-12-21-listend-live-orchestration.md)
exercises the mobile handler through disconnect and drain. No serving route enrolls these rows.

## Windowed live transcription deadlines

Prod listen explicitly sets `PARAKEET_WINDOW_REPLICA_RECOVERY_ENABLED=false`
pending censorship of deadline-capped POST timeouts; the rollout lead reviews
this override by 2026-11-06 under the
[window operations contract](../operational/windowed-live-stt.md). The code default
remains on. When enabled, live windows use per-GPU replica recovery when the configured internal
HTTP family endpoint has fresh DNS and pressure samples. Each listener keeps a
bounded replica quarantine: a failed POST opens only that GPU for 120 seconds,
then 240/300 seconds after failed single half-open probes. Missing or stale
pressure samples cannot erase a DNS-ready GPU's quarantine. Real outages still
fall through to the existing vendor recovery path after bounded attempts.

An error or empty answer gets at most one retry on a distinct eligible GPU,
inside the original POST and first-text deadlines. Empty retries are bounded to
one per empty episode and preserve PCM, replay anchors and emission order;
silence is not outage evidence. The first attempt reserves retry time only when
another GPU is eligible. Pre-POST semaphore expiry, local pool pressure and
signalled GPU queue pressure do not quarantine or retry. Auth, quota, rate and
bad-input rejections retain their existing hard refusal behavior.

An already scoped socket may use one initial service-VIP POST during the
admission owner's bounded pressure grace, only before any direct attempt and
while its family circuit remains closed. It cannot use the VIP on later windows
to bypass known quarantines. `PARAKEET_WINDOW_REPLICA_RECOVERY_ENABLED=false`
restores service-VIP/no-retry/family-breaker behavior for new sockets; existing
sockets retain their original mode. Attempt outcomes, including owned-deadline
timeouts and external cancellations after POST start, are visible in
`omi_stt_window_replica_attempts_total{outcome}` without IP metric labels.
The [window operations contract](../operational/windowed-live-stt.md) owns recovery
telemetry and rollout acceptance. No Modulate credentials or quota are changed.

Parakeet packing is independently gated by `PARAKEET_PACKING_ENABLED=false`
on the GPU service. When enabled, `/v1` and `/v2` historical uploads enter the
same scheduler as live windows, one at-most-120-second GPU quantum at a time.
Queued live windows always win the next dispatch; a running kernel cannot be
preempted. Whole-file `/v2` speaker clustering retains the original audio and
absolute segment times. This changes neither window session admission nor the
2 requests / 35% capacity decision. The independent `PARAKEET_EXPLICIT_CUDA_GRAPHS`
flag persists the existing CUDA graph selection across NeMo timestamp setup.
The [packing runbook](../runbooks/parakeet-packing.md) owns the demand-scaler train,
warm floor, mixed-load gates and rollback.

Startup continuous speech selects its first POST after
`min(PARAKEET_WINDOW_PACE_SECONDS, PARAKEET_WINDOW_FIRST_POST_SECONDS)`
admitted seconds (first-post default `8`, normal pace default `15`). Earlier
VAD pause/idle flushes still apply. While a first-text or progress watchdog is
armed and rescue is allowed, the default-on
`PARAKEET_WINDOW_FIRST_TEXT_CUT_ENABLED` releases a nonempty answer's held tail
through the timestamp-preserving cut when no ordinary segment can emit. An
answer that already emits a completed segment keeps its unfinished tail anchored.
Otherwise even a healthy answer can wait until the 24-second context cap, past
the 12-second watchdog, including at the production six-second pace. Outside an
armed watchdog, normal sentence anchoring applies; POST pacing is unchanged. Empty or stalled POSTs retain
the deadline and exact fallback replay. Rollback: set first-post seconds to `15`
and first-text cut to `false`; neither setting changes the cost gate.

`PARAKEET_WINDOW_DEADLINE_CUT_ENABLED` defaults to `false` in code and
both listen manifests. Qualification must explicitly enable it in the target
listen cohort. While enabled, a successful nonempty POST can release its held
tail through the existing timestamp-preserving cut only when the remaining
first-text/progress deadline is at most
`PARAKEET_WINDOW_DEADLINE_CUT_POST_LATENCY_SECONDS` (default `1.2`, approximately
the observed POST p95; invalid/nonpositive values use the default). A normal
progress POST after six seconds of capture retains sentence anchoring. Neither a
full audio pace nor the next pacing wait increases the allowance.

Emitted text advances the existing capture anchor and cancels the applicable
deadline. Empty answers and stalled in-flight POSTs retain the original deadline
and replay/failover behavior. This opt-in mitigation only rescues a nonempty
answer returning near expiry; it does not extend the deadline or guarantee
survival for a held answer returned earlier. Forced releases remain included in
`omi_stt_window_forced_cuts_total`.

## Pressure sampler recovery

Window admission retains last-good replica observations for at most 60 seconds
by default, with the existing quorum and conservative unknown-pod accounting.
`PARAKEET_BATCH_PRESSURE_MAX_SNAPSHOT_AGE_SECONDS` accepts 15 through 60 seconds;
setting it to `15` restores strict behavior. Values above 60 fail closed.
After `PARAKEET_BATCH_PRESSURE_RESET_AFTER_FAILURES` (default 3) sweeps without
a new quorum, listen recreates the sampler HTTP client and rediscovers the pool.
Fetches have a three-second deadline; admission performs no pressure network
requests. The monitoring live-STT rule `omi-stt-pressure-sampler-stuck` detects
per-pod zero freshness for thirty minutes and a frozen progress timestamp. Full
operational contract: [windowed live STT](../operational/windowed-live-stt.md).

## Background vendor socket pause

`LISTEN_CLOSE_VENDOR_STT_ON_BACKGROUND_PERCENT` defaults to `0`. Backend Listen
assigns owners deterministically at WebSocket startup. A session can pause its
paid provider only after an explicit background report and a lifecycle read
showing the current recording has native batch ownership, durable content and
published audio. The raw archive and PCM relay continue through the pause.
Foreground demand starts a fresh live provider connection and capture epoch.
See the [Stage 1 rollout](changes/2026-12-08-background-vendor-stt.md) and
[exposure and custody checks](changes/2026-12-17-listen-stt-idle-and-custody.md).

## Demand-driven live provider lane

The `/v4/listen` runtime owns the dark-by-default live-demand policy. Existing
`client_state {foreground, transcript_visible}` reports affect provider selection
only for allocated, declared-English single-language sessions. Unknown, malformed,
mixed or unreported state requires the vendor path; any active real-time app,
developer webhook, or admitted v2 mentor consumer does too.

With `STT_LIVE_DEMAND_ENABLED=true`, every listen socket registers authenticated,
stage-scoped Redis presence, including sockets outside the routing cohort. The
server generates the socket identity; payloads cannot supply another user's
identity. Hidden state remains valid while the socket heartbeats. Stale/missing
presence and dependency failures require a vendor. Deploy presence globally at
zero allocation and drain older pods/sockets before admitting a canary.

`STT_LIVE_DEMAND_PERCENT` and the private Firestore `stt-live-demand` cohort
select routing membership. The old UID env list is a migration fallback only. `STT_LIVE_DEMAND_MIN_DWELL_SECONDS` defaults to 15: stable
hidden demand admits the existing Parakeet window leg, while visible/unknown
or consumer demand returns to vendors immediately. Existing window allocation,
capacity, pressure and recovery controls remain authoritative. Non-English,
multi-language, BYOK, custom, multi-channel, onboarding and phone-call routes
retain their existing selection.

A replacement connects while the old leg serves. Before retiring that leg,
listen rechecks shared demand and consumers, snapshots unanswered capture, and
fences old callbacks. New audio enters the existing ordered replay/live-tail
pump. Refused or dead cheap candidates keep the healthy vendor and pin the
session to vendors; a dead previous leg belongs to ordinary transport recovery.
The demand coordinator is a supervised lifetime task, so its failure cannot
leave an adopted cheap lane without future visibility reconciliation.

Pusher continues receiving the adopted transcript/audio and running its existing
fanout; it does not select this demand lane or need these four env variables.
Listen exposes `omi_listen_live_lane_seconds_total{lane,reason}` and
`omi_listen_live_lane_switches_total{from_lane,to_lane,reason}`. Shared
`omi_fallback_total{component="stt_live_session"}` records provider and gate
failure causes. These session-wall seconds complement actual paid-audio meters.

Rollout, lease/capacity details, test acceptance and rollback belong to the
[demand-driven live STT runbook](../operational/demand-driven-live-stt.md). The
lead starts at at most 5% and waits at least 12 hours before any expansion.


Parakeet `/v3/stream` receives literal `finalize`, flushes its remaining
transcript segments, then sends WebSocket close 1000 after every tail send has
succeeded (including an empty tail). Returning without that frame previously
made production callers observe synthetic 1006. Client disconnects and failed
flush/tail delivery retain their existing failure lifecycle; session cleanup and
admission release run in every case.

The standalone `POST /v1/stt/transcribe` Parakeet proxy uses the shared
managed-transcription allowance before calling the provider. It probes the
uploaded media duration and rejects a file that exceeds the remaining allowance;
successful provider responses increment root `hourly_usage.transcription_seconds`
by that duration, rounded up to a second. Deepgram BYOK cannot exempt this
Omi-managed Parakeet call. This proxy does not measure VAD speech or change the
live-listen, offline-sync, or locked-conversation policies.

Hourly usage writers also maintain [monthly totals](../monthly-usage-totals.md) in
the same commit, under the existing sync receipt when present. The reader lever
`usage_month_total` stays off until every writer has that contract; warm monthly
allowance refreshes then read one durable total. Resets invalidate it atomically.
This changes read work, preserving the existing allowance and reservation policy.

Admission and usage recording are not a distributed monthly reservation. The
proxy probes the seekable upload spool and initially checks allowance before
acquiring a provider slot, then rechecks allowance after queueing. It holds its
four-slot semaphore through the usage write attempt, bounding dispatched but
unaccounted requests to four per serving process/event loop. A failed usage
write emits fallback telemetry and returns the completed transcript, avoiding
a retry-driven duplicate provider call. With healthy, launched monthly accounting, the conservative overshoot bound is
`N × D` seconds, where `N ≤ 4 × P` for `P` serving processes and `D` is the maximum
accounted media duration admitted per request. The finite allowance check bounds
`D` by the plan allowance; the configured production Parakeet one-hour file cap
normally narrows it further. The semaphore is not shared across replicas, and an
accounting-write outage does not have this finite cumulative bound.

> Last updated: 2026-09-30 (safety-WAL segments bind to their live rollover generation through `external_data.recording_origin_id`, staged by the private Firestore sync-lineage-resolve cohort, kill switch SYNC_LINEAGE_RESOLVE_ENABLED=false; same-occasion smart merge at finalization (default on, kill switch CONVERSATION_SMART_MERGE_MODE=off); S1 capture-evidence exploratory dark write; live STT language profile, Soniox hints and conformance telemetry; optional Parakeet final-pass shadow; conversation-wide speaker resolution for sync-captured conversations; Cloud Run sync shares the diarizer ILB via `HOSTED_SPEAKER_EMBEDDING_API_URL`; cross-device overlap linked without discard at finalization; provider-scoped speaker identity and bounded clustering; durable meeting receipt; bounded client-kind propagation; end-of-conversation wake-word command adjudication; private conversation start-location provenance; explicit finalization capability admission; semantic release probes; identity-bound Pusher promotion receipts; bounded sync empty-retry with phase-attributed failure telemetry)

Conversation finalization notes and opted-in mobile/app chat use shaped invocation
when `OMI_SHAPED_AGENT_MODE=on` on prod backend, backend-sync,
backend-sync-backfill, backend-listen, and pusher.
The legacy notes writer and shaped comparison/shadow branches have been removed.
`cohort` now serves the same shaped path as `on` for every UID. Episode evidence
capture and its ENABLED/PERCENT flags are retired; rich roster and screen inputs
continue under their own flags, without constructing unconsumed evidence items.
An off, unset, or unknown mode disables shaped serving; restoring the legacy
notes/mobile chat path requires an image revert, not a flag flip. Stateless chat
generation remains on its separate OpenAI-compatible runner.

Dev finalization hosts declare the same shaped mode as prod. Admission requires
`OMI_SHAPED_AGENT_MODE` on every finalization host and enforces literal agreement.
Explicit-cache options pass through `get_llm` after BYOK model resolution; notes,
structure, chat and memory content breakpoints require that resolved model to be
GPT-5.6-family or Luna. Unrelated STT keys do not disable OpenAI cache opt-out.

>
> These diagrams document the real behavior observed during E2E testing with
> live services (backend, pusher, STT providers, embedding API). Update when the
> pipeline changes.

Backend-listen and pusher share the private Firestore `dream-agent` cohort in
their deployment environment; no UID env binding is required. Existing
conversation/memory/task post-write hooks signal the hourly backend-sync sweep.
Required memory submissions also normalize inline after their canonical capture
commits (one Flex attempt, 12-second batch budget). The same existing scheduled
Dream sweep retries pending stragglers independently of Dream cleanup capacity;
historical required intake remains hidden until the separate retrospective
dedupe ramp admits it. Conversation-derived candidates in the speaker-evidence
serving cohort require owner-bound quote evidence before paid work, and source
revisions are fenced at canonical apply. Original capture is retained. See the
required-intake ownership, switches and cost/ramp in [the Dream runbook](../runbooks/dream-agent.md#memory-intake-is-independent-of-dream-cleanup).
Shadow writes only admission state and encrypted reports, preserving finalization, user records, questions and vocabulary. See [the dream runbook](../runbooks/dream-agent.md).
Live and offline-sync keyterms come from one per-user vocabulary (`utils/llm/known_spellings.user_vocabulary`):
preference terms (Omi first), accepted Dream spellings, trusted People names, then proper nouns that recur in
memories; at most 100 terms, explicit terms first. Parakeet takes them as keywords. Modulate Velma-2 takes them as
`custom_terms`, which carry no fee: managed live sessions send them in the first text frame before audio, and the batch
provider stage sends them in the request's `config` form field.
**Omi never sends custom vocabulary to Soniox**, live or batch: Soniox bills context as input tokens on every request
and config frame (idle reopens included), so its configs carry no `context` (David 2026-12-14).
`DREAM_AGENT_VOCABULARY_STT` defaults on; `false` restores the preference terms alone and sends Modulate no `custom_terms`.
`USER_VOCABULARY_MEMORY_SEED=false` drops the memory nouns. Memories are read fresh on every request; trusted
People names are shared in Redis keyed by the People generation, so a dismissed or renamed person stops at its
write. A read that misses the 0.75 s connect budget uses existing terms with fallback telemetry.

Conversation processing adds a shared **Known spellings** block from Dream vocabulary
(including aliases) and trustworthy active People names. `CONVERSATION_KNOWN_SPELLINGS` defaults
to `true`; set it to `false` to disable the block and its reads. The block is capped
at 60 canonical entries and 1,500 characters, including grounding instructions:
use a spelling only when the transcript clearly refers to it, never invent a
reference or infer attendance/identity. Summary, action-item, app-summary and
transcript-memory prompts share it; each source is read at most once within a
processing run, with a fresh scope for a separately deferred extraction. Read
failures retain available context and emit fallback telemetry. No extra LLM call
is made. Spellings are per-user context after the shared cache breakpoint, never
part of the shared prefix bytes or cache eligibility. Shaped notes carry them as
a separate per-user field alongside their capture evidence.

People names require a nonempty stored speech sample, a positive `label_evidence`
counter (`manual_labels`, `card_confirms`, `card_picks`, or `auto_confirmed`, all
authored by user assignments/answers), or retained aliases from the explicit
rename transaction. Creation has no origin marker, so timestamps and derived
confidence alone do not qualify a name, including a multiword name. Single-token
filler/common words and demonyms, letterless names, and dismissed people are
excluded even when evidence exists. Unconfirmed CJK fragments therefore cannot
enter the block; confirmed names in any script can. Old People aliases are not
rendered, because an old filler alias could cause the model to invent a reference.
Dream vocabulary and its aliases retain their own authority.

The speaker-resolution step seeds the spelling cache from its already-read full
People list. If that step did not read People, spelling hints use one collection
query capped at 200 documents, without voice-learning projection transactions.
Filtering the already-read list may scan past junk entries without additional
Firestore reads, retaining at most 60 names. Both paths retain the per-run cache;
an empty reused list does not trigger a second query.

Modulate batch language is selected by utterance word totals, breaking ties by
total duration. Utterances under three words do not vote when any longer utterance
exists. Missing detection uses the requested language or `multi`, including empty
results. Sync retains its existing chunk-merge language behavior: persisted
`TranscriptSegment` records have no per-segment language for a conversation-wide
weighted recomputation.

New batch sync pieces inherit the bound conversation's recognized language,
then the user's configured language, before unit-level routing. Recognized
codes come from the Modulate and prerecorded Parakeet policies; auto, multi,
unknown and invalid values do not count as declarations. Only when both are
unknown does per-piece self/vendor LID run, including in single-language mode.
Short ambient-dominated clips cannot override known context. The authenticated
audio context and projection binding freeze the inherited language; the worker's
unsupported-language barrier still applies. The default-on kill switch is
`BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED=false` on intake hosts; it restores
the former input selection for new units without rewriting existing work.

For v1 live persistence, delayed first words and reconnects retain the earlier
capture start and project their offsets against it. Missing or invalid stored
starts use the session's first-audio clock. The v2 origin pin remains unchanged.
Language inheritance needs a backend-sync release; the origin fix needs a
backend-listen release. See [batch serving operations](../batch-pipeline-serving.md#language-inheritance-for-sync-pieces).

The live calendar stamp includes the meeting title (an empty string when absent)
so it is a valid `CalendarMeetingContext` for finalization and summarization even
when its scheduled window makes continuity hydration unnecessary.

Live calendar-backed conversations with content retain their conversation across
silence until the stored `external_data.calendar_meeting_context.start_time` +
`duration_minutes` + 120 seconds of grace. The stored calendar event id owns this
window; screen-derived identity does not extend it, and meeting-treatment
eligibility does not gate it. Reconnect admission, continuation-pointer lookup,
and the active lifecycle loop use the same deadline. The window never shortens the
ordinary or user-configured silence deadline: speech after the scheduled end, or a
longer silence setting, keeps that deadline. Source/device/lock partitions
and empty-generation deletion keep their existing checks; non-meeting recordings
keep the 120-second silence rule. The continuation transaction reads the complete
conversation metadata, including the stored calendar context, without decoding
transcripts; compressed rows use the durable `has_content` marker. If only an
existing calendar event id is available (partial meeting context, external
calendar event id, or a linked Google event), the same paths read that exact
`users/{uid}/meetings` document using the calendar source + event id natural key.
They never infer a meeting from an overlap query. Missing/mismatched records keep
the ordinary silence deadline; lookup faults emit fallback telemetry.

`PATCH /v1/conversations/{id}/assign-speaker/{speaker_id}` accepts optional paired
`start` / `end` query parameters in conversation-offset seconds. Only complete
segments inside `[start, end)` are assigned; segments crossing a boundary stay
unchanged. Range edits write segment-only manual receipts and never promote their
labels or rejections to a whole voice or a future rollover. Omitting the range
retains the existing whole-cluster assignment, including clearing older selected
overrides. Stable-id redirects select the range on the donor's original timeline.

The live path observes a run of at least ten distinct segments on one scoped
speaker plus three consecutive rejected voice matches. It emits one
`omi_live_speaker_collapse_total` increment and an `event=live_speaker_collapse`
log per run, with segment/match counts only. A different voice/provider scope or
conversation resets the observation; accepted matches reset the rejection count.
This signal does not change diarization, thresholds, provider choice or labeling.

Conversation responses project the internal receipt's `capture_evidence.coverage`
into optional `capture_coverage` (`mapped` / `incomplete` / `unknown`). Internal
source-position receipts remain excluded from the wire. A committed-proof
`incomplete` whose lifetime is complete with zero conflicts states a ledger
bound (evicted proof runs, transcript-note overflow), never observed loss —
observed loss fails the snapshot before an envelope exists — so the projection
serves `mapped` there and `unknown` for the overflow stub; only observed loss
serves `incomplete`. Mobile conversation
detail shows the localized “Partial recording” chip only for `incomplete`; legacy,
unknown and mapped rows stay quiet. No conversation-list placeholder is added.

Phone safety-WAL uploads may carry the client recording id and audio interval.
Listen creates a new server recording id and conversation on a silence
rollover, while the phone tags all WALs with `client_conversation_id`, stored
on each live generation as `external_data.recording_origin_id`. Sync binds each
VAD segment to the one generation whose source, device, lock and interval
(5 s early, 60 s past its last word) hold it; donors resolve to their survivor,
and a strictly contained multi-canonical overlap decides in a fixed order — the
phone's stamp among rows a visible (not deleted, not discarded) covering
canonical proves, then the single canonical backed by a validated committed
live run covering or exactly adjoining the segment's decoded source frames
(ownership evidence only; the segment is still transcribed), then a lone
visible canonical — otherwise the segment keeps no target under
`ambiguous_pending`, rechecked against a fresh lineage read at most three
times before the retryable
failed-segment path — and straddles split. Missing or non-deciding frame
evidence (no decoded map, or none projected) is an ordinary abstain, not a
failure: two visible covering canonicals stay pending while a lone visible
canonical wins. Otherwise a segment keeps the phone's
`conversation_id` stamp or the unbound path, which never adopts a live row.
Bound segments lexically repeating a live window drop only when independent
source-frame evidence proves the repeat — a unique `sync_vad` receipt per
incoming segment whose touched frames the live row's `origin=live` snapshot
positively covers — or it is a same-capture exact retry: normalized identical
text at an identical absolute range or segment id, AND a shared nonempty
`sync:` scope with the stored line (a scope match alone never authorizes a
lexical drop); lexical or exact-range text alone never suppresses
(`SYNC_LINEAGE_LIVE_DEDUPE_ENABLED=false`, same allowlist). All-repeat uploads
acknowledge without writes or enrichment, and `SYNC_LINEAGE_RESOLVE_ENABLED`
off restores whole-batch binding. One level earlier, uploads carrying the
opt-in S1 source-position signal additionally trim source frames covered by a
committed live transcript proof before VAD/STT (`SYNC_WAL_AUDIO_COVERAGE_ENABLED`,
default on, same allowlist): only `committed_transcript_v1` envelopes authorize
trimming and receipt-only snapshots abstain, while the proof's receipt wall
anchors must independently reproduce the decoded WAL basename clock and
geometry within 2 s — a negative lifetime check that rejects stale or
competing reuse of a capture root rather than treating time agreement as
proof; recall stays conservative and very close cross-socket root resets
additionally rely on the independent app root-rotation release: kept frames become derivative WAVs under a
`.coverage/` sibling named by phone-clock offset — a kept interval may also
carry up to 0.25 s per side of already-received context frames (small bounded
duplication; non-contiguous captures are never concatenated) — while missing,
malformed, conflicting or out-of-bounds evidence retains the original audio,
and an upload without the claim costs no lookup. The lexical receipt matcher
stays disabled on this production seam — it is invoked with no WAL context
with which to prove live ranges — so only committed frame proof suppresses
audio; exact sync-scoped retries at intake remain unchanged, and the bounded
context margin conservatively preserves repeats. Derivatives are internally
marked `coverage_trimmed` so the 1 s VAD minimum admits genuinely new
sub-second slices; unmarked audio keeps the floor unchanged. The live-dedupe switch also gates the lineage
diagnostics added with it: on, a clean no-row lookup probes the recording id
once (`id_probe`, ceiling 16), each resolve line counts returned candidates
only, and stamp-fallback live appends bucket extent growth on `span_delta_bucket`
(`sync_lineage_append` or `sync_lineage_stamp_append`); off restores the main
query set and log format — no probe, no stage counts, no stamp-append marker
or line.
See `backend/utils/sync/ARCHITECTURE.md`.

Staged rollout uses the private Firestore `sync-lineage-resolve` cohort to limit
per-segment binding. Missing Firestore fields retain legacy env membership;
empty or absent legacy lineage keys preserve enable-all, including dev.
The kill switch wins over binding admission. Sync appends to live targets always
preserve the live origin, and fresh speech on any `sync_live_target` always
advances its revision regardless of cohort membership or the lineage kill
switch. The metadata-only listen origin stamp stays under the kill switch alone.
Cloud Run preserves omitted live allowlists; listen retains its legacy chart
value until a separate removal PR after seed and verification. Read errors deny
cohort membership. Refused eligible uploads log
`event=sync_lineage_resolve outcome=not_allowlisted` with no ids. The metric
comes from backend-sync, which is not scraped, so logs are the watch source.
See [private rollout cohorts](../runbooks/rollout-cohorts.md) for seeding, cache
expiry, deploy ordering and rollback.
Per-segment binding always requires a complete validated S1 upload claim set
for the exact uploaded basename set, after the lineage kill switch and cohort
admission. Absent, invalid or incomplete claims fall back to the pre-lineage
whole-batch resolver; a post-decode mapping-count mismatch takes the same route
before VAD. Each refusal emits one bounded `s1_refused` outcome with a closed
reason and no ids, names or claim content. The former S1 requirement flag was
graduated on 2026-10-20; lineage admission and its kill switch remain authoritative.
Widen only after the 48 h log gates in `ARCHITECTURE.md`, then watch 24 h.
Stored sync donors consolidated into live rows now use the same lineage uid
allowlist and `SYNC_LINEAGE_LIVE_DEDUPE_ENABLED` switch. Assignment and smart
absorb freeze the transactionally read live transcript/evidence, then apply
committed frame coverage with the documented residual lexical safety checks,
lexical repeat proof without WAL context, and proven exact retry. Novel or uncertain speech stays;
time overlap alone cannot drop it. Live committed evidence survives sync
receipt aggregation. Rollback: `SYNC_LINEAGE_LIVE_DEDUPE_ENABLED=false` or revert.

Each committed admitted donor consolidation attempts at most one content-free
`event=sync_lineage_resolve stage=bridge outcome=bridge_clear|bridge_overlap|bridge_unknown`
after commit, with bounded operation, target-kind, donor/proof counts, retained,
dropped and overlapping seconds buckets, four numeric donor duration fields rounded
to 0.1 s, and a closed incomplete reason. Post-commit emission is at-most-once;
a lost line is unknown. Reconcile short counts with conversation revision metadata.
Retries and receipt-only cleanup emit none. `created_clear` certifies creation
time only; retained bridge overlap requires triage and incomplete measurement
is unknown. Both block widening. Include transferred donor speech in both the
doubled-speech numerator and denominator, counted once per source segment. Sum
`appended_seconds_overlapping_live` plus `donor_seconds_retained_overlapping_live`
for the numerator, and `appended_seconds` plus `donor_seconds_retained` for the
denominator. Incomplete or missing measurements block widening.
Both legacy intake and batch projection emit fresh append and stamp markers
through one post-commit consumer. Append timing observes final survivors
independently of the dedupe policy, including fleet safety dedupe. Filter append
lines to `lineage_admitted=true` for the cohort widening formula. On cohort live
targets, capture-proof plus lexical lineage dedupe composes with fleet fuzzy
dedupe: lineage lexical drops and exact retries run first, then the unchanged
fleet pass runs on their survivors. Refactor proposals may not override lineage
lexical abstentions; non-cohort fleet policy is unchanged.
Finite zero-length donor intervals contribute zero seconds without invalidating
the bridge; inverted/nonfinite donor timing remains unknown.
Bridge observations have a separate denominator from resolver decisions and
new-row observations. Field values and caps live in
[`utils/sync/ARCHITECTURE.md`](../../utils/sync/ARCHITECTURE.md).

Gate 3 uses the id-free `event=sync_lineage_resolve stage=assignment` creation
outcomes `created_clear|created_overlap|created_unknown`. Only lineage-admitted,
S1-validated creates emit; unknown includes a closed `incomplete_reason` field,
and every reason remains unmeasured and blocks widening. Clear/overlap omit it.
Classification reuses assignment's transactional read cache. A lineage-eligible
stamp-gap reroute with retained new speech, or a rejected explicit target falling
to temporal assignment, first runs bounded metadata discovery
once outside the transaction, then restarts with its candidate hints and diagnostics.
The reroute rechecks all fences and live candidates transactionally, using the same
bounded lookup as untargeted intake. Candidate hints are observation-only and
never become reroute targets. Retained explicit targets and stamp-gap repeat-only
acknowledgments add no discovery query. Creates that never run discovery report
`discovery_skipped`; `not_recorded` is reserved for missing diagnostics. See `utils/sync/ARCHITECTURE.md` for the closed count buckets and
lookup-completeness rules and ordered reason set.
The full API `backend-integration` image also mounts sync and listen routes and carries the same gate. `desktop-backend` has a separate router set with neither site. Deploy renderers reject missing or divergent prod literals and chart drift. Persisted refresh debt from an admitted append survives narrowing without reappending speech; open live rows leave that refresh to finalization. Stage the chart before gated code, drain sync work across mixed writer revisions, and use only a compatible historical Helm release for rollback. See the deployment details in `utils/sync/ARCHITECTURE.md`.


The bounded lookup filters by both start and finish so an old stamp-extended
row cannot hide behind newer generations; a truncated overlap set proves no
binding. The read projects the lineage routing field paths only — widened to
each row's `capture_evidence` envelope solely when the tiebreak could decide
(safe-overlap admitted, dark write on, a decoded segment map present), under
the same document ceiling. With lineage enabled, sync defers enrichment for an open live row,
and fresh live speech advances the revision fence after sync has enriched it.
Sync preserves a pinned live origin when the WAL begins earlier; pre-pin
speech is retained but marked unplaced for playback. The index must include
`finished_at` as well as `started_at` before this query can serve; a missing
index degrades to the origin-row lookup plus stamp fallback.

The backend-to-Pusher binary protocol accepts only opcodes `100` through `105`.
Audio frames (`101`) require the four-byte opcode, an eight-byte timestamp, and
PCM payload; JSON opcodes require an object payload, with transcript, finalization,
and speaker-sample fields validated before they enter background queues. Malformed
or unknown frames close the session with a protocol error instead of reaching
application processing. The backend-to-Pusher WebSocket query also carries the
bounded `client_kind` resolved from the listen connection headers. Pusher forwards
that bounded value to webhook delivery and inline finalization journey metrics;
it never forwards a raw client header as a metric label.

Client journey terminal counters carry a closed `reason`: the existing
`CLIENT_JOURNEY_ISSUE_CLASSES` vocabulary for failure, degraded and unknown
outcomes, or `none` for success and cancellation. Unrecognized caller values
collapse to `unknown` before emission. The Core Features breakdown labels
pre-deploy series without this label as `legacy_unlabeled`; the duration
histogram keeps its existing journey/outcome dimensions.

Transcript, speaker-sample, audio-webhook, and private-cloud queues are bounded.
Buffered audio also shares a per-session byte budget, so variable-size payloads
cannot bypass item-count limits. A failed or cancelled backend-to-Pusher send
retains the pending item for reconnect replay; buffers are cleared only after the
send completes. Finalization opcode `104` carries the durable job id and dispatch
generation, and Pusher claims that Firestore-owned job before processing.

The opt-in pCloud backup completion (#20213/#20498) uses finalized conversation
fanout, not the live UID-only raw-audio webhook. Registered transports sign the
account, destination path and redacted payload, preserving existing idempotency
and SSRF pinning. The standalone service acknowledges only durable admission,
then exports consented files through leased, per-file-checkpointed jobs. Audio
reads use canonical saved-audio identity and recheck account/app/conversation
access; no independent buffer may guess conversation boundaries or retain a
discarded recording for the next conversation. Architecture, unprovisioned
runtime bindings and release checklist: [`plugin-transport.md`](../plugin-transport.md).

The optional cached-evidence alternatives, encrypted shadow receipts, cohort,
metrics and promotion criteria are documented in the
[speaker grouping shadow runbook](../speaker_grouping_shadow.mdx).

### Connect-time audio format admission

`validate_audio_format` (`backend/utils/transcribe_decisions.py`) runs before any
decoder or buffer is built. `sample_rate` must be one of 8000, 11025, 12000,
16000, 22050, 24000, 32000, 44100 or 48000 for every codec (opus narrows that
to opuslib's set, and bare `lc3` is refused); anything else closes the socket
with 1003. Released clients send 8000 (the query default, pcm8), 16000 and
48000 (phone calls). The query value sizes per-session buffers, so an
unbounded rate could allocate gigabytes and OOM-kill the listen pod;
`AudioRingBuffer` also caps its own capacity at 48 kHz as a second guard.

### Speech-profile onboarding handshake

Question-based speech-profile sessions connect with `onboarding=enabled`. After
the mobile listener is subscribed, it sends `{"type":"start_onboarding"}`. The
backend answers with question index `0` and treats duplicate start messages as
no-ops, so the first prompt cannot be emitted before the client is able to
consume it. Subsequent answers or `{"type":"skip_question"}` advance the same
server-owned question index.

### Custom STT without raw audio

With `custom_stt=enabled` the app's composite socket forwards the custom
provider's segments as `{"type":"suggested_transcript","segments":[...]}`, and
it forwards binary audio only when "send raw audio to Omi" is on. With it off
no frame reaches `_mark_first_audio`, so the receiver anchors the session clock
from the first suggested transcript instead: `first_audio_byte_timestamp =
now - max(segment end)` (`custom_stt_clock_origin` in
`backend/utils/transcribe_decisions.py`; custom segment times count from the
provider stream's start, and non-finite or negative ends count as 0, so the
origin is never in the future). Only the origin is set: the first-audio funnel, live-transcription
journey and usage window stay untouched because no audio was accepted. Without
an origin the legacy persistence loop dropped every batch and the empty
conversation was deleted at close. An origin already set by audio is never
moved.

### Provider STT stream ends

The client side ([listen websocket close metrics](observability.md#listen-websocket-close-metrics)) is listen's own websocket. The provider side is every Modulate and Soniox stream, counted once per stream in `omi_stt_provider_stream_end_total{provider, closer, code_class}` (`utils/stt/provider_stream_end.py`) and logged as one `STT provider stream end` line.

- `closer=vendor`: a vendor error frame, close frame, clean EOF or transport drop ended the stream. A drop with no close frame either way is `code_class=1006`.
- `closer=us_timeout`: our keepalive ping went unanswered (sent `1011`), our drain gave up waiting for the vendor's done/finished frame, a failover serving check timed out, or Soniox idle-closed the socket.
- `closer=us_drain`: the pod is draining. Either the listen session ended with `1012`, which uvicorn sends to every websocket at shutdown, or the `utils/stt/pod_drain.py` SIGTERM marker is set. A transport drop after SIGTERM counts here, not as `vendor`. A vendor error frame stays `vendor`.
- `closer=us_failover`: we replaced the stream, or rejected a replacement candidate, mid-session.
- `closer=us_client_gone`: any other session teardown (the client left).
- `code_class` is `1000`, `1001`, `1006`, `1011`, `4xxx`, `other`, or `none` when no close frame was seen.

The log line adds the received and sent codes, the typed reason, a sanitized close diagnostic, a session-age bucket and the vendor's `request_id`. The request id comes from an allow-listed handshake header (`x-request-id`, `cf-ray`, `x-amzn-trace-id` and others), or from a `request_id`/`trace_id`/`session_id` field in an error frame, and is logged only when it matches a strict id shape. The vendor error lines (`Modulate streaming error`, `Soniox stream closed`, and the others) and refused handshakes (`STT provider connect rejected`) carry the same `request_id`. Once per process and provider, `STT provider handshake header names` lists the header names the vendor returned (names only), so the allow-list can be checked against what the vendor actually sends.

`omi_stt_provider_connect_seconds{provider}` measures successful connects, from the first attempt (Soniox retries included) until the stream accepts audio. `omi_stt_provider_first_text_seconds{provider}` measures from the first audio written to the stream until its first text, partial or final.

### Dev-only parity-pack capture

For local conformance debugging only, the listen runtime may write a restricted
local cassette. It starts after listen has selected its STT service and accepts
only an exact Firebase UID from `OMI_PARITY_PACK_ALLOWED_PRINCIPALS`. Capture is
off unless all of `OMI_ENV_STAGE=dev`, `OMI_PARITY_PACK_CAPTURE=1`, and an
absolute, outside-repository `OMI_PARITY_PACK_ROOT` are present. No Helm or
production setting enables it.

When enabled, the receiver records decoded client PCM (including each
multi-channel PCM stream), successfully forwarded STT audio, and provider
transcript callbacks. The runtime persists the anonymous cassette during
teardown. Events and raw audio retained in memory are bounded (1,000 events or
8 MiB of audio); once either limit is reached, remaining capture events are
dropped. Capture initialization, observation, and persistence errors are
isolated from the listen path.

### Terminal STT provider failure

Provider initialization failure, a latched dead provider socket, or an audio
send failure is terminal for the current client WebSocket. The backend first
awaits a bounded `service_status` event (`status=stt_failed`, semantic
`outcome`, provider, retryability, and one of the documented reason codes), then
closes the client with code 1011 and reason
`transcription_service_unavailable`.

The send boundary clears its local audio buffer only after the provider socket
accepts the chunk. On failure, the bytes remain in that buffer until normal
session teardown frees it; they are never cleared while the client connection
stays open and appears healthy. The client close is the recovery signal for
mobile and desktop reconnect/fallback logic. The backend deliberately does not
replace a provider socket in-session because maintaining transcript timestamp
continuity across that handoff requires a separate state model.

#### Provider re-admission pacing (serve-error bench)

A provider that dies mid-session (a typed serve error, e.g. Modulate/Velma
`modulate_serve_error`) benches its process-local selection circuit
(`utils/stt/provider_resilience.py`). The bench **escalates**: each further
serve death in an unbroken benching cycle doubles the window from the
baseline (180s default) up to 8x, and the ladder resets only on a full close
(a probe that actually served). While such a bench stands, re-closing the
breaker requires **serving evidence** — the probe session delivering a
transcript segment or the provider's done frame (`SafeModulateSocket`
health callbacks, attached by the connect seam) — never the 0.3s
post-connect liveness grace alone, which a doomed stream passes before the
fault kills it. The `/v3/speech-profile/stt-availability` pre-flight answers
from the same breaker, so an escalated window also extends the "primary
down" answer clients see; it flips true the moment the window lapses.
Operational detail: `backend/docs/operational/modulate-serve-error-bench-escalation.md`.

```mermaid
sequenceDiagram
    participant Client
    participant Backend as Backend (/v4/listen)
    participant STT as STT Provider

    Client->>Backend: Audio bytes
    Backend->>STT: Send buffered audio
    STT--xBackend: Socket dies or send fails
    Backend-->>Client: service_status(status=stt_failed, outcome, provider, retryable, reason)
    Backend--xClient: Close 1011 (transcription_service_unavailable)
    Note over Client: Reconnect or activate local recovery
```

### 2.2 Pusher release qualification

Image readiness is not finalization readiness. Development promotion records an
identity-bound receipt containing the source SHA, immutable image digest,
qualified contract fingerprint, rendered chart fingerprint, live Deployment
configuration, Deployment generation, and every ready Pusher pod identity. It
then sends the committed PCM fixture through the public authenticated
`/v4/listen` route and requires all three semantic observations from the same
capture: the expected transcript, an opcode-104 durable handoff attributable to
the candidate Pusher workload, and terminal completed-conversation readback.
`NOT_RUN`, missing, stale, contradictory, or identity-mismatched evidence is a
failed qualification.

Production promotion consumes that exact development receipt and immutable
digest; it does not rebuild the image. Before ordinary production mutation, a
separately protected isolated canary pairs a one-replica listener with a
one-replica candidate Pusher and routes the listener only to that Pusher. The
same authenticated real-audio probe must complete through the candidate and
produce its own identity-bound receipt. Canary resources are removed on both
success and failure. The normal rollout records a new live receipt after Helm
converges. Automatic rollback remains disabled until a previous release has an
explicit image, configuration, schema, and protocol compatibility attestation;
failure stops promotion instead of guessing that the previous revision is safe.

Finalization failures emit only the bounded
`omi_capture_finalization_failures_total{reason}` counter. Allowed reasons are
`memory_fence`, `memory_config`, `provider`, `stale`, and `processing`; raw
exceptions, user IDs, conversation IDs, and transcript content are excluded.
The production alert treats `memory_fence` or `memory_config` as an immediate
stop-the-line signal because they indicate that a finalization host cannot
honor its declared canonical-memory capability.

## 8. WebSocket Task Supervision

`routers/listen/runtime.py` and `pusher.py` use an `asyncio.wait(FIRST_COMPLETED)` supervisor loop instead of `asyncio.gather()` to manage background tasks. This prevents ghost connections where a hung background task blocks cleanup forever.

**Supervisor exits on:**
- Client disconnect (receive task completes)
- Background task crash (exception)
- Lifetime task normal completion (e.g. heartbeat inactivity timeout)

**Supervisor re-waits on:**
- Finite task normal completion (e.g. `process_pending_conversations`, `speaker_identification_task`)

The pending-conversation sweep (`pending_convos`) isolates each earlier conversation it finalizes: a row whose finalization raises is logged (`Listen pending finalization failed stage=...`) and left for the next session's sweep, and the remaining rows still run. It must never crash the supervisor, because a row that fails every time (for example a document at Firestore's 1 MiB limit) would otherwise end every reconnect for that user seconds after it starts. The log carries a bounded `reason=` (`document_size_limit`, `expired_transaction`, `contention`, `other`) and `document=` kind, never the Firestore message, which names the document by its uid-bearing path. Contention and expired transactions are transient and are retried by a later sweep. A rejection at the 1 MiB ceiling that names the row's own document is permanent, so instead of retrying it on every reconnect the lifecycle owner closes the row `in_progress` -> `completed` (`close_oversized_in_progress_conversation`): the two-byte-shorter status is the one write such a document still accepts, the transcript is kept as stored, and the deterministic title is added only if it fits. It is fenced in-transaction on the row still being `in_progress` with no durable job, not discarded/deleted/deferred, untouched for an hour (`update_time`), and estimated within 64 KiB of the ceiling; any refusal leaves the row as it was and logs `close=<outcome>`. The closed row has no generated summary, memories or action items.

The CURRENT session's legacy live persist loop (`TranscriptProcessor.process_loop`, flag-off, resumed, custom-STT and multi-channel drains) answers every permanent Firestore write rejection in-band, not just the 1 MiB ceiling. The loop classifies each failure (`_handle_oversized_legacy_persist`, `is_permanent_firestore_write_rejection`) and splits them: permanent rejections — the document-size 400, a permission-denied row, or a row whose every field-bearing write is refused by policy (`FAILED_PRECONDITION`/`PERMISSION_DENIED`) — must move to storage that still accepts the speech, while transient rejections keep the whole-batch retry. A permanent rejection shrinks the retried batch: when more than `LEGACY_PERSIST_SHRINK_FLOOR` (4) segments are retained, the newest tail is dropped each attempt (bounded so saturation cannot grind the backlog one-segment-per-8s for hours); at or below the floor the batch is kept whole, `omi_fallback_total{component="other",from_mode="live_transcript_persist",reason="document_size_limit"}` counts each rejection, and the generic `Live transcript persist failed; retained ...` error is reserved for transient failures. The mid-session rollover (`create_new_in_progress_conversation(rollover=True)` — the same recovery the no-merge-result path uses) is probed at most once per 60 seconds when the retained batch is at or below the floor, or when a full-cap backlog has survived a hundred rejections (`LEGACY_PERSIST_STALL_REJECTS`, ≈5 minutes of live traffic at the 8s cap) without shrinking — the all-day storm shape where every tail drop was instantly replaced by new speech and the oldest speech never reached the write boundary. The probe keeps the speech queued so it lands on the fresh generation; a failed probe is logged and absorbed, never fatal to the session. The same permanence rule holds one layer up in pusher: when the storage authority's account-deletion write fence (`DestructiveOperationInProgress`) refuses a private-cloud batch upload, the session latches on the first refusal — the queued backlog drops with its byte budget released, later chunks drop at admission, one `Private cloud sync stopped: account writes are fenced by a destructive operation` warning replaces the per-batch retry errors, `omi_fallback_total{component="pusher",from_mode="private_cloud_sync",to_mode="drop",reason="policy",outcome="exhausted"}` counts it once, and the WebSocket still closes 1000 (the fence is policy, not a session fault); every other upload error keeps the three-attempt retry ladder.

After supervisor exit, remaining tasks drain with `BG_DRAIN_TIMEOUT` (30s) before force-cancel. A durable private-cloud worker with record barrier debt transfers to a tracked process owner if it still needs to drain; `PUSHER_MAX_CLOSED_RECORD_DRAINS` sets the per-process closed-worker cap (default 32, clamped to 8..128; invalid values use 32). The prod pusher values set 64; 128 requires a separate retained-PCM byte budget before production use. The process logs `event=record_closed_finish_cap value=N` once at first socket initialization. It keeps the original projection and retries transient finish metadata errors with per-close exponential backoff (equal jitter, 1–2 seconds initially, capped at 30–60 seconds) rather than abandoning the token after three attempts. At most four close metadata operations hold active admission per process; deadline-bounded abandoned calls use the separate capped allowance described below. A deferred retry preserves the close request and producer fence. The queue and close scan account for each conversation independently and process a bounded snapshot, so later recordings cannot require the entire socket queue to empty before an earlier token clears. Projection/tail failures and SIGTERM retain the durable producer fence. At capacity the worker is still cancelled. With `PUSHER_ABANDON_EVICTED_TOKENS` (on unless set to `off`), one of at most `PUSHER_MAX_ABANDON_RECORD_DRAINS` process-owned metadata coordinators (default/prod 4, clamped 0..16) first waits for worker settlement and every socket storage/record-barrier executor future, including deadline-expired writes, then transactionally adds `abandoned_at` to each exact remaining token owned by that socket (including its own pending clear). Inherited pending clears from another socket are excluded: their writer settlement is not proven by this eviction. Full coordinator admission starts no new task, leaves the token fenced for existing process/pod-death repair, and logs `outcome=abandon_overflow`. Registration candidates survive cancellation racing a late begin response. Abandonment never clears a token or seals; the registry forgets its recovery hint immediately, and normal clears refuse abandoned tokens, including stale reconnect recovery snapshots. Admission refusal or write failure retries with bounded jittered backoff while the process lives; process death still permits the existing pod proof. A finite `abandoned_at >= process_started_at` attests stoppage without pod proof, but repair still requires archive discovery and retained-tail validation before clearing the fence and sealing. Setting the kill switch to `off` restores cancel-and-strand; roll the cap back to 32 independently. Durable custody, PCM reads, uploads and projection refresh use the existing shared `storage_executor` (128 workers), with its original queue behavior. Socket tracking shields and waits for the actual futures, including queued work; it does not reroute submissions or refuse custody before ACK on a separate pool. Closed-worker and coordinator counts do not bound retained PCM or total pod RSS. Closed outcomes are logged as `event=record_closed_finish outcome=retained|completed|failed|cancelled|capacity|abandoned|abandon_overflow`; completion is worker settlement, not seal success. See the [durable audio runbook](../runbooks/audio-durable-outbox.md#recovery-and-acceptance). The connection gauge (`inc`/`dec`) is always paired in `try`/`finally`.

### Rolling-update socket drain

A Listen or Pusher pod no longer closes every socket at SIGTERM. Its preStop hook calls the loopback-only `POST /__internal/drain?wait=true` (`utils/ws_drain.py`). Readiness flips to 503 at once (Listen `/v1/ready`, Pusher `/ready`; liveness and the LB health check stay on `/v1/health` and `/health`). After 20 s for NEG deregistration, each tracked socket closes with `1012` at a uniform random offset inside the window: `LISTEN_DRAIN_JITTER_SECONDS` (default 240) or `PUSHER_DRAIN_JITTER_SECONDS` (default 180). `0` is the legacy path: readiness flips, nothing closes early, and uvicorn closes the rest with `1012` at SIGTERM. Listen closes the client socket and lets the session run its ordinary teardown. `listen_rollout` counts those `1012` ends as planned. The SIGTERM-only `pod_drain` marker stays unset, so sessions still open during the window keep local BYOK finalization and STT recovery. Pusher closes between frames, as uvicorn did, and acknowledges each close. The drain holds SIGTERM until every close is acknowledged, or for at most 25 s (one listen heartbeat). backend-listen replays its buffered runs on `1012`. Each socket closes once, so each client reconnects once. The LB must hold a removed endpoint's connections for the whole window: Listen's backend service needs `connectionDraining.drainingTimeoutSec >= 300`, and Pusher's BackendConfig sets 240. Grace is 360 s on both charts.

### Translation admission and output truthfulness

After connect preferences load, `TranscriptProcessor` construction binds the
existing `LiveLanguageProfile.expected` to the coordinator. These are spoken-language
priors, not reading preferences. The permanent profile gate defers short
out-of-profile detections locally. Expected foreign detections require agreement
between raw and filler-cleaned local reads; expected foreign clauses can still
override an English-dominant mixed turn. A >=40-letter, >=0.95-confidence sample
on both reads establishes an unlisted language for that conversation. Without a
profile, short Latin-script guesses defer until substantial evidence arrives; a
clear non-Latin script can establish its language sooner. This may delay genuine
short Latin-script speech without a profile. Deferrals never poison shared negative
caches. Provider-echoed target codes alone cannot write a negative cache entry for
unchanged foreign source text. Conversation changes discard queued work and prior evidence.
The phone-call interpreter bypasses the profile admission gate to preserve short
foreign replies; it still applies the output guard before writing a badge.

The permanent output guard rejects empty/case-only rewrites and conservative
near-copies before cache publication and segment persistence, including legacy cache hits.
Token-multiset Dice >=0.80 requires independent target-output evidence and either English
grammatical edits or separately confirmed target-language lexical edit spans. Foreign
edits in mostly English text remain translatable. This is a bounded heuristic, not a
semantic guarantee; the live demand gate does not disable these quality filters.
`omi_translation_decisions_total{target_lang,decision,reason}` records admission/guard
decisions; `omi_translation_skip_total` counts skip, defer and rejection reasons. Neither
counter measures shown badges or fleet correctness. No user text enters labels or logs.
Historical translations, client rendering, STT routing and billing are unchanged.

The backend-only [on-demand translation contract](../translation-on-demand.md)
adds socket-local `client_state` demand with an optional renewable lease,
source-fenced display materialization, and an explicit bounded detail-read
request. Per the owner decision of 2026-09-29 these switches ship enabled
(default on) with kill switches back to legacy behavior. Current clients send
visibility edges but do not renew a lease or opt into detail translation.

### Soniox idle transport

Soniox bills a real-time stream for every connected second, keepalive silence
included, so the idle close is default-on. The code default for
`SONIOX_IDLE_CLOSE_SECONDS` is `45` seconds, the value prod listen ran since
2026-10-06; prod listen pins `20` seconds (SCA-3656, 2026-12-18) and dev or
other hosts keep the code default. Rollback removes the pin or sets `45`. `0`,
a negative value, `inf` or `off`/`false` is the kill switch and preserves the
always-connected adapter and keepalive wire behavior. Unset, blank or unreadable
values keep the default. Positive values below `20` seconds clamp to `20`, with
one warning per process.

Two triggers start a planned close:

- **VAD silence.** Continuous active-VAD silence for the threshold, after the
  gate's hangover has released the word boundary. Until the leg has heard any
  speech the threshold is the 20 s floor (`trigger="pre_speech"`): there are no
  words to finalize and no speaker scope yet, and the first onset reopens it.
- **No client frames.** `SONIOX_IDLE_NO_FRAMES_SECONDS` (default `10`, floor
  `10`, `0` disables only this trigger) of wall time in which the client sent no
  frames at all, in any VAD mode. VAD only runs on arriving frames, so a
  backgrounded app or a dropped pendant otherwise holds a billed socket open on
  keepalives until the session ends. If the last frame carried speech or its
  hangover tail (or any ungated audio), the close waits the 4 s VAD hangover on
  top of the interval, so it never finalizes inside that tail. A per-socket
  watchdog wakes once per interval; the next frame reopens through the same
  onset path below.

`SONIOX_IDLE_REARM_SECONDS` defaults to 60 seconds (floor 5).
`SONIOX_IDLE_MAX_CLOSES_PER_HOUR` defaults to 12 ordinary closes per rolling
hour. Both triggers share one receiver budget through provider replacement.
Each reopen starts a new provider speaker scope.

`SONIOX_IDLE_CLOSE_REFUSED_ENABLED` defaults on. After either limit refuses
a close, allow one extra keepalive interval (10 seconds) of continuous idle
before draining, or close sooner if the normal budget allows it. At the hourly
cap, also wait out the reopen cooldown. Speech, pre-roll or hangover audio
cancels the pending exception. Set `false`, `off`, `no`, `disabled` or `0`
for new sessions to restore both strict limits. Other providers are unaffected.

The first raw VAD silence decision starts a monotonic timer. After the threshold
and the normal VAD hangover, a skipped-silence chunk schedules a planned close:
queue `finalize` behind admitted audio, queue the empty end-of-audio frame, drain
final tokens for at most twenty seconds, then close/abort the paid transport. The
last utterance's final tokens arrive only after `finalize`, and the receive loop
flushes the last committed word when the drain completes, so an abort before
Soniox's `finished` loses them; the cap stays below the thirty-second onset buffer
that holds speech resuming during the drain. The
logical leg stays alive and owns its pending text through that drain; this is
neither a provider death nor a recovery episode or router health observation.

On the next onset, VAD returns its retained original PCM pre-roll followed by the
onset chunk. The serving send boundary holds that packet until the old receive
loop has finished. With `STT_IDLE_REOPEN_COST_RESELECT_ENABLED` set true, a
managed recovery-enabled leg requests a planned `normal_close` handoff instead
of invoking its stored Soniox factory. The ordinary configured chain rechecks
cost stages/bench, user allocation, language capability, account health and cap
admission, so recovered Parakeet or Modulate can serve the next leg. Session-local
failed-provider exclusions are cleared for this fresh selection; fleet benches
remain authoritative. The handoff uses the existing capture replay/adoption pump
and bounded budgets without charging a failure episode or voting Soniox unhealthy.
The old VAD's exact admitted pre-roll/onset is retained across direct sends and
ordered tails; only capture proven accepted by successor replay is removed.
Admission validates the buffered onset but defers its debit on the suspended
vendor; the selected successor owns the one funded dispatch. The decision is
pinned with that onset, so an in-flight switch change cannot leave a deferred
charge on the stored-factory path. The exact remaining allowance still delivers
its last admitted chunk, and switch-off keeps the existing debit boundary.
The flag is default off since the 2026-10-27 first-text regression: at fleet
scale the per-onset teardown/rebuild churn saturated the window cap, exhausted
recovery chains and terminated sessions, and first text moved to the user's
next utterance (listenlat RCA; unset or `false`/`0`/`off` keeps the in-place
reopen through the same captured Soniox endpoint/config). Legacy
unmanaged and recovery-disabled legs retain their existing raw reopen.
Dial time adds transcript onset latency; capture keeps
its original positions. Provider timestamps restart at zero on the new socket;
its callback rebases onto the next accepted provider position in the existing
compact capture send ledger, or cumulative admitted audio when that ledger is
absent. WallTimeMapper / the capture ledger then
projects wall and capture positions. A socket epoch also resets local speaker
IDs so a restarted provider ID cannot impersonate an earlier speaker. A
failed dial enters the ordinary failover boundary; its retained admitted onset
packet bypasses re-scoring on the replacement and queues behind any recovery
tail. Only capture spans already proven admitted by replay are removed, so
pre-roll survives without duplicate delivery. Account/config rejections remain
real failures even if they arrive during the planned drain.
Shutdown while closed never opens a socket just to finalize the session.

The `omi_soniox_idle_*` close/reopen/failure counters (including
`omi_soniox_idle_closes_by_trigger_total{trigger="vad"|"pre_speech"|"no_frames"}`,
`omi_soniox_idle_drains_total{outcome="drained"|"timeout"}` and
`omi_soniox_idle_close_refusals_total{reason="rearm"|"cap"}`, counted once per
idle episode the re-arm floor or hourly cap kept on keepalives), the
`omi_soniox_idle_silence_gap_seconds` histogram (active-VAD silence from the
first silent frame to the next speech, the clock the close threshold reads,
whether the gap stayed open or was idle-closed; it prices any threshold before a
cohort runs), reopen latency
histogram and estimated connected-seconds avoided counter register only for
flag-on Soniox transports. `omi_soniox_connected_seconds_total{provider,demand_cohort,origin,visibility,fallback_reason}`
counts the wall time every Soniox websocket is actually open, flag on or off,
flushed by the writer about every 10 s and once at close. Each flush interval is
split at the client's `client_state` transitions, so a session that goes
background mid-stream is attributed to the bucket in force for each second;
`visibility` is `visible|foreground|background|unreported` and `fallback_reason`
is `none|policy|archive|claim` (the custody fallback that opened the transport,
sticky for the session and carried across reconnects). That is the billed
quantity: compare Soniox by connected hour, and divide
`omi_stt_provider_wire_audio_seconds_total{provider="soniox"}` by it for the
share of billed time that carried audio. Avoided seconds measure the actual closed interval, excluding
the close drain. These are estimated connection savings, not vendor invoices.
Connected and provider wire meters (including the batch-cohort wire mirror) pin
`origin` at raw transport construction: `initial`, `idle_reopened`, or
`replacement`. A raw Soniox reopen is `idle_reopened` even with cost reselection
disabled; managed idle handoffs label every newly constructed candidate the same
way. Ordinary subsequent managed legs use `replacement`. Sum across origins for
the former aggregate. Existing pre-deploy series have no origin and cannot be
used to infer historical reopen share.
The fake-mode local soak establishes byte preservation and lifecycle behavior;
it does not measure real provider handshake latency or acoustic quality.

### Accepted replay sends and translator coverage

`LIVE_CAPTURE_WINDOW_TRANSLATOR_SENDS` defaults to `false` in code, the runtime
env overlays and listen/pusher Helm values. ON records successful raw replay
prefix sends before both the paced recovery pump and the legacy cross-provider
rebuild adopt a live-tail wrapper. Managed legs already account for replay and
are excluded from this extra wrapper. The prefix's compact provider axis begins
at zero and continues into tail sends; original capture sample references are
retained through each accepted send.

ON also registers a managed leg's accepted PCM immediately after `raw.send`
returns exactly `True`, before a subsequent `finalize` can fail. That failure
still fails the send boundary and follows the existing recovery policy. False,
raised and unobserved sends grant no new proof. Repaired epochs require complete
provider sample coverage and a strict wall projection; tolerance-sized overshoot,
VAD holes, wall hiatuses and compacted anchors remain unplaced with text kept.
Stored/public schemas, STT selection, transport pacing and audio storage stay
unchanged. OFF preserves the previous ordering and replay send path. The shared
send mapper always treats an exact exclusive end as belonging to the preceding
send and refuses capture gaps, duplicates or reorders within a window; this
correctness repair also applies with the switch OFF. Turning the
switch off prevents new repair registrations; accepted evidence already recorded
in an epoch is retained until that epoch ends.

### Live capture-window attribution

`omi_audio_timeline_outside_sends_total{provider,send_path,subreason}` adds bounded
geometry to `translator_outside_accepted_sends`: `empty_map`, `before_first_send`,
`after_last_send`, `interior_hole`, or `evicted`. These describe the retained send
ledger, not an inferred provider fault. Empty maps can indicate missing replay
registration; after-last refusals can be either an omitted prefix or actual
overshoot. Existing refusal, past-send, and stored-segment counters keep their
names, labels and counting semantics. This sibling counter counts outside-send
rejected segment translations, independently of persisted rows. A callback with
N refused segments increments it N times; retries recount. It stores no session
identifiers.


`omi_live_audio_capture_windows_total` keeps its existing labels and committed-version
semantics. The additive `omi_live_audio_capture_attribution_total{population,reason}`
counts the same versions (`population="version"`) and first stored segment IDs
(`population="segment"`) separately. An absorbed provider fragment that never exists
as a stored segment is not a distinct segment. The transaction snapshot, including
its replay receipt, determines first commits; no session ID is a metric label.
Counters observe acknowledged successful writes, not an exactly-once durable ledger.

Reasons are bounded in `config/live_capture.py`: translator refusals, send-map eviction,
anchor compaction, merge unknown side/gap/invalid window, partial redistribution,
custom STT, multi-channel, kill switch, and missing metadata. `inherited_unknown`
identifies an already unknown stored contributor counted again; the original cause
is not reconstructed after restart. A merge reason takes precedence over a fresh
contributor's refusal. Attribution travels in transaction-local metadata and is never
stored in a transcript or exposed through the public conversation API.

### Delayed-final capture retention

`LIVE_CAPTURE_WINDOW_RETENTION` defaults **off** in code, runtime overlays and GKE
values. Off retains 64 capture anchors and 4096 accepted-send spans. On admits
512 anchors and 16384 spans per map (including the Soniox shadow map). Clocks/maps
snapshot their bounds at construction, so disabling the switch affects new clocks
and provider epochs; existing ledgers remain bounded by their admitted limits.
No PCM, text or IDs are added to these ledgers. Retained rows still originate only
from decoded receiver observations and successful accepted sends. Compaction,
eviction, discontinuity and invalid-interval refusals remain fail-closed beyond the
new limits. Ownership history, audio format, embedding cache keys and resolution
status policy do not change. This flag cannot repair unknown merged text or fill
VAD gaps; measure first-commit attribution before promoting it.

### Half-open capture-window projection

`LIVE_CAPTURE_WINDOW_STRICT_PROJECTION` is independent of retention and defaults
**off** in code and every runtime declaration. ON projects legacy windows as
half-open sample intervals: an exclusive end exactly at a wall anchor uses the
preceding interval, and an interval crossing any positive observed wall
discontinuity refuses its capture window (`translator_discontinuous_interval`).
Compacted anchors still refuse. This applies within the original 64-anchor horizon
as well as old retained anchors. OFF preserves the former endpoint projection,
including its hiatus weakness. V2 translation always uses the same strict helper;
`AUDIO_TIMELINE_V2` stays off. Transcript text survives refusals; no gap is filled.

### Receiver-proven live merge unions

`LIVE_CAPTURE_WINDOW_MERGE_UNION` defaults **off** in code and every deployment
surface. With ON, each translated known piece can carry a private fixed-size
snapshot of its provider epoch, strict half-open window and contiguous accepted
send run. Accepted runs coalesce only when both provider and capture sample axes
are adjacent; strict wall anchors split the run. A positive-gap text union is
known only if both pieces have matching window proofs from the same epoch and
one snapshot covers the entire union. Received silence counts as audio; failed
or missing sends, VAD skips, wall hiatuses, compacted anchors and epoch changes
cannot be bridged. Legacy endpoint projection is not upgraded by this switch.

The transcript processor retains only one proven mutable tail per conversation,
up to 32 recent conversations, for this session. Each transaction validates its
snapshot window against that sidecar before merging. Successful writes return
the new tail proof separately from storage. Restarts, older tails, changed
transaction windows and uncertain write acknowledgements can reduce recovery;
no provider connection or raw audio is retained, and no epoch identifier or proof
enters stored transcripts, client projections or inbound diagnostic cassettes.
The receiver omits the proof from the copy sent to diagnostic capture while keeping
it on live transport. OFF preserves legacy text/window payloads and counters.

ON never changes row count, text, order, speakers or timing. It only retains the
union capture window when two known windows merge across a positive gap fully
covered by the receiver's accepted-send proof. Every merge involving an unknown
side keeps legacy absorption and clearing, regardless of punctuation, titles,
callback boundaries or row size. No row splitting or sentence-boundary heuristic
is introduced by this switch. Partial cross-speaker redistribution still clears
both windows because it lacks per-word proof. Manual protection, speaker scopes
and durable replay receipts retain precedence. Recovered unions
use the existing `known_window` attribution; there is no new metric label.
Capture placement and conversation-wide resolution still require stored-audio
span validation.

Completed conversations retain meeting-treatment audit receipts and notes on the
conversation surface. Finalization, reprocessing, and receipt backfill do not post
capture or meeting-note cards into Chat; rich conversation links remain available
in agent replies to a user message.

Malformed allocation values encountered by the configured live-STT chain's
hard-permission pass produce `ProviderChainUnavailable` with a bounded five-second
retry in ON, SHADOW and OFF modes. No provider is dialed and no provider-failure
vote is written when permission cannot be established. The selection seam emits
`router_error` and `config_incomplete` diagnostics without the raw configuration
value. The kill switch retains the same permission checks.

### Static-routing first-text comparison

Ship the instrumented binary with prod listen on/100 first. After at least
60 minutes on that image, a separate stage-1 change keeps `STT_ROUTING_MODE=on`
with `STT_ROUTING_ON_PERCENT=95` (approximately 5% static managed accounts),
pinning `image_tag` to the same instrumented image.
`omi_stt_routing_cohort_window_first_text_seconds{routing_arm}` mirrors the
existing Parakeet-window first-speech-to-first-emitted-text timing once per
emitting leg. Socket construction pins the existing intent-to-treat arm through
background work and provider recovery. Labels are only `off`, `shadow`, `on`;
unmanaged sockets do not contribute. Other providers' first-text timing remains
outside this window metric. Existing histograms are unchanged. Stage gates,
sample floors, inverse percentage direction, and same-image rollback are in
[Live STT routing](../runbooks/live-stt-routing.md#static-routing-cohort-ramp-stage-1).

### Live STT escape and bench cascades

When every available target is below stage 100, the cost router's escape
excludes stage-0 targets while a stage-5+ target exists. Its lead is the
lowest observed failure-rate candidate with at least 30 admitted outcomes;
without a proven candidate, existing stage ordering applies. Ties retain the
existing lead. Modulate's 25→100 promotion is held while Soniox is stage ≥5
and no other eligible target is full share. Eligibility uses the serving user's
language, config-ramp cohort, configured capacity signal and known account
quarantines. The guard follows
provider families, including custom registry IDs. The selector also projects
Modulate's effective stage to at most 25 for that request, even when another
language or cohort previously promoted its persisted global state to 100.
Escape-vote admission uses the same projection, so Soniox's served outcomes
still count outside its re-entry cohort. Raw health counters and generations
are preserved; `omi_stt_cost_routing_decisions_total{reason=sole_primary_guard}`
counts projections. Both CAS scopes check the actual serving language.
These default-on guards have independent
kill switches in `config/live_stt_resilience.py`.

A cost-gate bench atomically records a 90-minute source deadline in a separate
identity-scoped Redis key. Snapshot refresh shares it with cold pods even after
the source begins recovery. Failed shared writes also read persisted deadlines
before transitioning, so a stale snapshot cannot miss a new bench.
The same target-state CAS compares every source deadline used for that vote;
a changed deadline rejects the write without side effects and re-probes on
each bounded retry. A source bench cannot slip between the read and commit.
During that window, failures on other targets keep
their denominator, failure rate, CUSUM and sustained breadth, but are excluded
from the eight-failure burst count. A fixed-width `!` marker in recent failure
fingerprints preserves the existing GateState wire schema; older pods count
marked failures conservatively. Sustained thresholds, trial rejection and
overflow-outage detection are unchanged. The 90-minute bound covers the Oct 28
19:43→21:04Z pulse (81 minutes) and Oct 20 13:10→14:20Z pulse (70 minutes).
The Oct 20 13:44Z sustained CUSUM bench remains valid; escape ordering protects
the subsequent trial. `omi_stt_cost_routing_ignored_deaths_total` with
`boundary=failover_surge` counts only exclusion from burst evidence.

Rollback: set `LISTEN_STT_ESCAPE_BEST_RATE_PRIMARY_ENABLED`,
`LISTEN_STT_SOLE_PRIMARY_HOLD_ENABLED`, or
`LISTEN_STT_FAILOVER_SURGE_CENSOR_ENABLED` to `false` to restore that guard's
previous behavior. No routing-state reset is required.

## Pushd realtime app integrations

Go pushd delegates realtime transcript dispatch to the private backend-sync route
`POST /internal/pushd/realtime-integrations`. Its JSON body has `request_id` and
`uid` (1–128 characters), `client_kind` (at most 32 characters, default
`unknown`), optional `conversation_id` (at most 256 characters), and `segments`
(at most 256 objects); the complete body is capped at 64 KiB. The endpoint
requires an OIDC token with the configured audience and a dedicated caller
service account that does not match any existing task or speaker-task caller.

Python checks the fresh account-deletion marker and enabled app catalogue before
claiming a request. A per-user/request Redis lease and effect ledger suppress
duplicate work, refresh ownership while accepted work runs, and preserve
started external effects across lease takeover. Processor calls, FCM sends,
durable app messages and Redis listen publication use the request token; a late
old token cannot publish or write a message. Deletion authority errors fail
closed. Go forwards a stable per-session request ID and accepts only an accepted
or duplicate receipt; timeout/unknown outcomes have no Go fallback or retry.
Python remains the owner of app lookup, signed webhook delivery, health, usage,
proactive processing and user-visible sinks.

The [adapter](changes/2026-12-11-pushd-app-integration-adapter.md) defaults off in pushd
and backend-sync. The chart stays at zero replicas until separately approved.
Authorization and a backend-sync capacity check are required. Rolling seven-day
p99.9 peak concurrency must be at most 50% of measured free backend-sync capacity.
[Writer routing](changes/2026-12-21-pushd-writer-route.md) defaults to Python.
Only `serve:N` selects a Go cohort for new sessions. Reconnects keep the original writer.

Audio-bytes apps use the sibling route `POST /internal/pushd/realtime-audio-bytes`
behind the same gate, flag and caller identity. The body is the batched raw PCM
(`application/octet-stream`, at most 4 MiB + 4 KiB); `X-Pushd-Uid` and
`X-Pushd-Sample-Rate` (8000–48000) carry the owner and rate. The route returns
`202 {"outcome": "accepted"}` and runs `trigger_realtime_audio_bytes` in one of
24 per-process background slots (503 when full); that function keeps its own
account-deletion check, app lookup, delivery, breaker and health. Pushd makes one
attempt per batch and never retries, as the Python pusher drops optional audio.

### Listen packet projection writer

`LISTEN_PACKET_PROJECTION_QA_OWNER_SHA256` defaults unset. Only an exact lowercase
SHA-256 of one synthetic QA uid in framed custody opts in. The authenticated Python
Pusher advertises `x-omi-listen-cuts: 1` on a timeline-v2 16 kHz upgrade. Python
Listen may send opcode 106 on that socket for durable mono Opus. Ordinary 101
remains valid. Legacy, Go, mirror and unsupported producers supply no proof.
Timeline, close watermarks (PCM bytes) and custody ACKs are unchanged.

Little-endian `<Id16sHH` carries opcode, projected start, stream UUID, recording ID
length and cut count. The ID follows, then up to 512 `<QIHHH32s32s` rows (packet
sequence, WAL prefix offset, packet samples, offset, count, packet and PCM SHA-256),
then PCM16. Retry and overlap trim cuts with the accepted bytes. Pusher persists
`listen_cuts_v1` on framed checkpoints. The create-only chunk carries the original
`framed_receipt` and a `listen_stream_v1` lookup key.

After selection the Python writer checks published regional routes, current original
generations, manifests and media, decoding from sequence zero across Listen packs.
Only complete proof adds `pusher_window_v1` and `listen_packets_v1` to encrypted
references. Each range pins media and manifest, inclusive packet numbers, half-open
WAL bytes including prefixes and exact mono sample offsets in packet, pack, chunk
and job. No reader grants replay from this evidence.
