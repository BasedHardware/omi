# Entitlement and caps

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

## Fair-use decay switch

`FAIR_USE_THROTTLE_DECAY_ENABLED` defaults on. `false`, `off`, or `0` restores
restrict-only decay. Enabled state reads persist throttle → warning after
`throttle_until`, then warning → none after the written seven-day
`warning_until` quiet period. Restrict gates remain unchanged. See the
[decay change note](changes/2026-11-04-fair-use-throttle-decay.md)
for legacy recovery and telemetry semantics.

## Cloud admission

`CLOUD_ADMISSION_GATE_ENABLED` defaults to false. Sync uses monthly credits
and its existing lock policy. Batch admission retains the intake funding
probe and parking. Listen uses the same monthly credits for transcripts.
The [admission contract](../../utils/ADMISSION_CONTRACT.md) describes
`omi_cloud_admission_shadow_total{reason}` and its coverage.

Only explicit `true` enforces the new policy. Basic then has no recurring
cloud seconds. A verified declined first trial charge grants 48 hours once,
independent of notification delivery. Sync returns 202 `kept_on_device`
with reason `keep_on_device` only with `X-Omi-Phone-First: 1`. Otherwise the
definitive refusal is 429 `cloud_admission_refused` with Retry-After 86400
and no rate-limit reason header. Unresolved lookups return 503 with
Retry-After 60. Neither refusal takes custody or parks the upload.

## Funded transcription cap

The SCA-1750 watch-only phase uses a shared transactional shadow ledger for
verified monthly billing, operation reservations, and daily-budget PTT settlement.
`STT_FREE_ALLOWANCE_WATCH_ENABLED` defaults to `true`; `false`, `0`, `off`, or `no`
stops new observations/reservations. Existing confirmed operations may still settle.
The core ledger has no cohort or rollout gate. Serving admission results and wire
payloads remain unchanged. Async observations wait at most 2.5 seconds; sealed GPU
authorization uses at most 100 ms of remaining authorization budget. The
[change note](changes/2026-11-12-free-allowance-watch.md)
documents billing-unit settlement, conservative expired holds, baseline proof,
metrics, emulator coverage, and the full-day reconciliation gate before enforcement.

`STT_CAP_DISPATCH_ENFORCEMENT` gates provider creation and audio sends through a
shared live admission state, including multichannel, replay and replacement legs.
Denial preserves receiving and existing audio storage paths; accepted provider
work drains. Custom/on-device STT and flag-off metering retain their behavior.
Sync and batch spend refusal is separately **default on** via the kill switch
`STT_CAP_OFFLINE_ENFORCEMENT=false`. New sync uploads refuse before staging.
Language probes, confirmation retries, multilingual recovery, queued
GPU authorization, worker microbatches and batch vendor dispatch recheck current
allowance. Unselected/disabled legacy batch scope cannot permit capped cloud
spend. Admitted BYOK funding and reviewer/paid-through resolver access are preserved.
Live scope remains unchanged. Bounded per-path decisions appear in
`omi_stt_cap_dispatch_decisions_total{path,outcome,reason}`; the
[offline release/rollback contract](../stt-cap-dispatch.md#offline-allowance-enforcement-default-on)
owns deployment coordination and the metric window. PTT voice-message is follow-up.
The [dispatch contract](../stt-cap-dispatch.md) also documents sync holds, recovery,
BYOK funding, additive metrics and the per-client activation decision.
The cap proxy forwards provider-specific finalize arguments, including window
VAD `finalize(vad_pause=True)`. `STT_CAP_FINALIZE_FORWARD_ENABLED` defaults on;
false/0/off uses generic finalize without reopening held providers. That emergency
mode can flush sub-second speech fragments earlier because it omits the ordinary
speech guard. See [windowed live STT](../operational/windowed-live-stt.md) for bounded
local-send phase/exception attribution and the listen-train acceptance checks.

### unlimited_v2 backfill/import daily transcribed-hours cap

`UNLIMITED_V2_BACKFILL_HOURS_CAP_ENABLED` (default `false`) and
`UNLIMITED_V2_BACKFILL_HOURS_CAP_HOURS` (default `24`; prod Cloud Run on at 24 since 2026-11-18; prod backend-listen pinned off until the follow-up after the SCA-3516 listen roll) are a separate
admission cap for the `unlimited_v2` plan. It counts the `transcription_seconds`
already recorded on `users/{uid}/hourly_usage` for the current UTC user-day — the
same basis `unit_cost_user_day.tx_sec` uses — and defers sync **backfill** uploads once that day reached the cap level. It is
enforced only at sync upload admission; live listen, fresh capture, sync segments
and batch units never consult it. The meter is the total day seconds (it cannot separate backfill from live
seconds); the admission lane is the exact separation for the work being admitted.
Above the cap the upload gets the retryable 503 `backfill_capacity` with
`Retry-After` to the next UTC day, before any audio is consumed; no server hold is
created. Free, Plus and the deprecated paid tiers are unchanged in both
modes, and an unreadable plan or meter read admits transcription. Deployment,
readback and activation: [runbook](../runbooks/unlimited-v2-backfill-hours-cap.md);
rollout note:
[change note](changes/2026-11-14-unlimited-v2-backfill-hours-cap.md).
Sync recovery fences a provider-bound `dispatched` receipt before paid STT or
ingestion, and atomically checkpoints ingest proof alongside the conversation.
Before every new recovery provider intent (including retries), an always-on,
shared Redis Lua token bucket admits both audio seconds and one intent. Defaults
are 60 audio-hours/hour and 12k intents/hour with at most one minute of burst
credit. Pacing denial or Redis failure checkpoints `next_attempt_at` on the hold
without creating an attempt or metered charge; release preserves that deadline.
The durable sweep rotates owners in one-candidate rounds, newest-first inside
each user's consent/cutoff. Sealing, cleanup and cached-result settlement remain
independent. See [recovery pacing](../stt-cap-dispatch.md#shared-recovery-pacing)
for settings, telemetry and operational limits.
Known non-calls clear the intent. After 30 minutes, ambiguous work reconciles
from that proof or gets one second dispatch; a second ambiguity retains the audio
as failed reconciliation. Successful siblings finalize independently. Flagged
oversized GPU empty-result retries become held work without a failure attempt;
the unflagged retry follows main's behavior.

Live and held-backlog recovery execution require the authenticated owner to match
`STT_CAP_DISPATCH_COHORT` and the original lane to match
`STT_CAP_DISPATCH_LANES`. Empty cohort admits nobody; both manifests keep the
switch false, cohort empty, lanes `live`. Listen's receiver and each provider
constructor name the UID and live lane. Pusher retains its existing source/import
and shutdown closure; it does not own another PCM hold sink. Recovery of a live
hold stays live through the shared sync segment processor, even while sync/batch
are disabled. Missing legacy hold origin maps to sync, explicit unknown origins
stay paused. A reserved excluded backlog source can yield to a later live hold
only after an ownership/month-fenced transaction proves it never dispatched and
refunds its chosen estimate once; receipts, leases, text claims and uncertain
reads retain the reservation. Even empty/null lease-token or piece-plan keys
and missing/nonzero retry timestamps retain claim history. Flag-off and custom
STT bypass admission before request identity is read; active non-custom calls
still require the authenticated UID and live scope. See [cohort, provenance and ramp](../stt-cap-dispatch.md#cohort-and-lane-rollout-david-2026-10-18)
for the dazheng-owned rollout, three-hour 5% soak, rollback and #22352 dependency.

## Ladder budget refresh and execution admission (default off)

With `LADDER_V1_BUDGET_ENFORCEMENT_ENABLED=true`, selected funded ladder/Free live sessions
install the shared provider admission state even when legacy dispatch remains off.
It carries remaining units and debits accepted PCM at the pinned provider speech
rate. A packet exceeding the estimate is suppressed while capture continues.
There is no per-audio-chunk I/O. Full scans run at session start, every 900 seconds,
and on subscription invalidation. At >=90% used or below two minutes at the maximum
managed speech rate, the 60-second flush refreshes only the current hour, today's
gateway day and today's API day, combining them with the session's closed-bucket
sum. Rollover closes the old buckets once; backdated writes reconcile at 900 seconds.
The existing flush subscription is reused. Unavailable snapshots retry after
60 / 120 / 240 / 480 / 900 seconds, capped at 900; successful reads reset backoff.
Custom STT without a funded socket keeps the 900-second cache.

Near-cap external usage is detected within a 60-second flush plus persistence
latency. Far from cap, concurrent external spending can remain unseen for 900
seconds. This is not a distributed reservation; accepted provider queues and
already-admitted batch work may drain. Sync execution and each GPU ASR microbatch
reauthorize with the current ladder allowance. Exhausted uploads use durable
holds instead of a ladder 402 or locked transcript; explicit backlog choice or a
fitting upgrade intent recovers them and checks the current allowance again.
Reset does not process backlog. All conversation sources preserve capped transcripts
with `processing_deferred=true`; first-open cannot consume that backlog. See
[funded halt and choice](../ladder-v1-cutover.md#funded-halt-and-user-chosen-backlog-david-2026-10-18). Ladder-only activation bypasses legacy monthly seconds.

The month reader batches only elapsed day refs, never future days. A normal near-cap
minute costs three ledger reads plus the existing subscription read. The required
900-second full scans still add periodic spikes: at H=408 hourly documents / D=17
elapsed days, ordinary / amortized reads per minute are 1 / 30.47 at 0% and 50%,
and 4 / 33.27 at 95%, versus the prior 30.53 / 30.53 / 444 averages. Rollover adds
one closing-hour read and, at midnight, two closing-day reads. See the complete
[failure/read-cost model](../stt-cap-dispatch.md#ladder-v1-admission-in-21488).

Unprojected seconds receive the pinned provisional speech rate without a silence
ratio; unpriced gateway attempts receive the standard-chat estimate. Atomic
unpriced-quantity counters keep priced seconds/events out of residuals. Newly
attributed quantities and units remain separate from history. For each ambiguous
historical leaf, charge `max(historical priced units, unknown-provider proxy)`
once, plus separately attributed new units. Ambiguity never raises a 503 or denies
a paying account until reset. Residual and historical ambiguity histograms
(`omi_ladder_unprojected_*`, `omi_ladder_ambiguous_priced_*`) and the shared degraded
fallback metric expose uncertainty without user labels or historical writes.
Repeated evaluations are observations, not unique usage.
With ladder flags off, shadow totals and #21866 dispatch behavior remain unchanged.
No switch or deployment binding is activated.

## Dark at-cap choice contract

`HELD_CONTENT_ENABLED` defaults to `false`; `X-Omi-Held-Content: 1` is also
required for `GET` and `PUT /v1/users/budget-choice`. Missing/unknown capabilities
receive 404 before route auth and any choice or allowance read for a valid body.
Malformed PUT JSON can return 422 before dependencies; it performs no Firestore reads. This foundation does not change
sync/listen admission or existing `is_locked` rows.

The API uses the existing UTC calendar-month usage bucket (including annual
subscriptions). One metadata-only document at
`users/{uid}/budget_choice/current` holds the period, `on_device` or `upgrade`,
and `dont_ask_again`. Identical writes are idempotent; conflicting writes in the
same period return 409. A new period logically expires the old choice and
replaces the same document, avoiding unbounded history. Delayed older-period
writes cannot overwrite a newer choice. Each transaction attempt also checks the
current UTC month after its read, so a request delayed by allowance resolution or
a transaction retry returns `409 budget_period_changed`, including identical
replays of an expired choice. The [hermetic custody acceptance and proposed
graduation ramp](../runbooks/held-content-acceptance.md) covers this boundary.
`upgrade` records intent only; managed
processing still requires a positive answer from the existing allowance resolver.
A lookup failure or platform trial paywall is `unavailable`, never a cap hit.
`X-App-Platform` reaches the allowance resolver. Drifted BYOK recovery clears
invalid keys before this route; it cannot grant managed access. GET and PUT share
a boost-exempt six-per-minute UID limit, failing closed before monthly usage
reads when Redis is unavailable. The plans API alone owns storefront visibility;
this response makes no upgrade-availability claim. Responses are typed OpenAPI
models with generated wire DTOs, not manual client JSON adapters. The API adds no entitlement,
quota, provider, subscription, or captured-content mutation.

Do not enable this flag before capable clients, capture custody, recovery and
on-device continuation are implemented and verified. In particular, staged sync
audio expires after one day and is not a safe month-long hold store. Client WAL
custody must survive a hold until successful processing, within the existing
retention contract. No new client capability is advertised by this foundation.

### Flagged ladder usage admission

`LADDER_V1_BUDGET_ENFORCEMENT_ENABLED` (default OFF) lets the shared allowance
resolver use the monthly blended ledger for Free and ladder-price subscribers.
At 100% it selects the on-device allowance, never a captured-content lock. Raw
sync admission returns the structured at-cap choice before consuming device
WALs. `LADDER_V1_LANE_METERING_ENABLED` (default OFF) attributes hourly shadow
writes to live, batch, on-device or unknown lanes without double-charging the
feature total. See [ladder cutover](../ladder-v1-cutover.md) for ramp prerequisites,
partial-coverage limits, the choice API and rollback.
### Flagged mobile on-device overflow

`mobile-on-device-overflow` is default off. Mobile phone-only WAL records
exclude audio from automatic and manual cloud drains; native batch files use
`omibatchoverflow` in the existing recordings directory. The runner decodes
bounded 30-second windows without diarization and submits transcript text to
`POST /v1/conversations/from-segments` with a stable `client_session_id`.
`stt_provider=on_device:<engine>` survives the canonical ingest seam. Identity
remains one unnamed voice; the engine token is provenance, not a speaker claim.
Optional Foundation Models summaries use the existing hash-bound
`client_processing` display projection (`runtime=local`). Unsupported devices
submit text for ordinary cloud processing; this path does not send audio to live
STT or charge live transcription hours. Phone-only mode submits nothing and
keeps transcript-only conversations in the account-owned local WAL index.
`/reprocess` processes the existing transcript and does not re-transcribe audio;
mobile therefore hides the cloud re-transcription action for these recordings.

### Default-on free-tier capability fold (2026-10-18 ruling)

`cloud_screen_vectors` is versioned in the plan catalog: ladder Free and Plus
lack it; Pro/Architect and every recognized paid legacy price retain it. Legacy
Plus is distinct from ladder Plus. The subscription response exposes the additive
`cloud_screen_vectors` boolean from the real subscription, independent of the
synthetic BYOK display plan and processing allowance. An unknown paid allowance
still waits for server admission; capability is never a funding signal.

The Gemini proxy refuses `embedContent`/`batchEmbedContents` with structured
402 `plan_gated`, `trigger=screen_context`, `upgrade_plan=operator` only when
`X-Omi-Local-Embeddings: 1` is present, the account lacks that capability, and
`CLOUD_SCREEN_VECTORS_EMBED_REFUSAL_ENABLED` is not exact `false`. Absent or
unknown headers preserve old-client behavior. Validated Gemini BYOK is exempt.
Generate/stream gates retain their existing policy.

When ladder budget admission or halt-at-cap denies processing, a valid schema-v1,
transcript-hash-bound `client_processing` summary is a display projection only.
The raw transcript and model-free title remain server-authored. The row is
`processing_deferred=true`, `deferred=false`, `status=completed`: visible but
waiting in the explicit-choice backlog, never a terminal deterministic minimum.
No provider, canonical memory/task extraction, app fanout or first-open obligation
is launched. Summary-vector indexing skips budget-waiting rows even after reset;
automatic merges cannot consume them as donors or predecessors. No summary retains the same raw deferral. Unchosen retries, refresh
and reset preserve both projection and backlog; only the existing month-scoped
choice or fitting accepted upgrade intent permits funded processing.

`CLIENT_SUMMARIES_AT_CAP_ENABLED` defaults on; exact `false` rejects new summaries
on from-segments/finalize/late-bind ingress and keeps ordinary cap deferral.
Stored projections survive rollback and processor persists omit them so a stale
worker cannot overwrite a newer ingress mutation. The old basic embed/eager gates,
local-processing flag and UID cohort are retired; their env values have no effect.
Upstream retired memory suppression, leaving no backend cohort consumer;
`FREE_TIER_EMERGENCY_STOP` and the unused backend control plane are retired too.
The existing remote `free-tier-kill-switch-v1` still covers macOS local inference
through its client adapter; it grants no cloud entitlement.

## Cap-held live audio and durable redrive

Listen owns denied PCM before provider replay. Its sink accepts at most 15 seconds
of volatile PCM, persists short encrypted fragments and composes each continuous
minute into one immutable held source. It freezes staging before composition;
expired staging and post-publication fragment cleanup resume from server sweeps.
Live immutable uploads use generation-zero puts and one transport retry, each
with a 1.5-second socket inactivity timeout and a 4-second async wait deadline
(including encoding, executor queueing and 412 verification). The upload wait
therefore returns within 8 seconds plus event-loop scheduling. A late worker
owns only upload/scratch; only the coordinator can proceed to the unchanged
Firestore transaction. A 412 is adopted only after generation, bounded size and
opaque capture metadata verification. Unknown outcomes retain their identity,
futures and any known generation; recovery never deletes an uncertain source.
The 8-second bound covers uploading one fragment, not an entire flush: summary
initialization, capacity, receipt transactions, recovery, sealing, queue draining
and lock waits retain their existing budgets.
Single-channel cap decisions can arrive out of capture order: queued provider
suppression callbacks may precede the receiver's decision for older PCM.
`OrderedCapture` assembles the already-deduplicated denied spans by integer
capture sample before encoding or allocating a source group. Only adjacent
samples with the same owner, rate, UTC month and compatible wall projection
join. The queue shares the existing aggregate 15-second PCM bound; pressure,
close and explicit barriers drain it immediately, and its original monotonic
age survives transfer into the encoder buffer. Periodic updater ticks do not
publish isolated short callback runs before the bound/age. This prevents
arrival-order clock discontinuities from minting single-part source groups.
The fragment kill switch retains the original capture writer. Direct append
paths (including multichannel) keep their transition-tail grace below.

Transition/resume force-flushes give PCM tails below 250 ms a one-second grace
from buffer opening. Compatible capture can join before encoding; channel,
conversation owner, rate, UTC year/month and the existing 100 ms continuity
check still partition buffers. Real boundary changes publish the old tail;
close and custody pressure bypass grace. The one-second updater publishes an
expired deferred tail even without more audio. Normal 15-second custody and
four-fragment/minute limits are unchanged. `omi_held_content_transition_tail_total`
has only `outcome=coalesced|sealed`: a deferred tail either receives compatible
capture or is queued without a neighbour. Short final audio remains valid.

V4 purge retains `terminal_receipts` on the existing
`users/{uid}/stt_cap_holds/{hold_id}` tombstone. Schema version 1 contains `pieces`
(an array of opaque SHA-256 piece IDs, `outcome`, source `seconds`, `attempt`,
`provider`, and `conversation_ids`) plus the union `conversation_ids`.
Outcomes are `transcribed`, `settled_empty`, `empty_plan` or `failed`; an empty
VAD plan gets one source entry with attempt 0 and provider null. Ingest proofs
are re-read before purge because they may be newer than the coordinator's row.
Only allowlisted fields survive: no audio paths, text, provider results, plans
or encrypted metadata. The same tombstone retains publication fragment IDs and
its existing lifetime (no TTL; owner account erasure removes it). A sibling
collection would split that barrier/retention authority without adding value.
Legacy non-v4 erasure is unchanged. Failed reconciliation still retains audio.
A final summary checkpoint writes `seconds=0.0` whenever count becomes zero,
in the same fenced transaction; positive-count summaries keep fractional seconds.

Pusher receives admitted audio/transcripts and has no duplicate cap-held PCM sink.
Both lifespans await the lightweight sink registry before background drain/HTTP
teardown; socket close flushes tails. GKE grace is 120 seconds with a 15-second
preStop and a 60-second uvicorn session-drain bound, leaving 45 seconds for the
30-second custody flush plus existing 10-second drain. The flush coordinator
returns after its wait bound without gathering cancellation-resistant closes;
storage-executor publication leaves retain scratch/PCM until actual IO finishes,
even if event-loop shutdown cancels the async publication task. Process hard
termination can still lose the at-most-15-second undurable tail.

`POST /v2/cap-hold-recovery/sweep` uses sync Tasks OIDC and awaits bounded work.
Production Scheduler calls it every two minutes; independent persisted discovery
cursors visit processing choices, abandoned staging and cleanup. Five owners run
concurrently on existing executors, each considering up to 100 items over bounded
ten-row pages with a monotonic 900-second next-item/next-piece budget. Durable
intent remains processing after a budget stop; a pre-cutoff unsealed source keeps
that choice open until sealing preserves its original creation/listing times. Only existing
same-month user/upgrade consent may process audio. Existing UID/hold/text leases,
cutoffs, reserved estimates, abuse and allowance checks still own admission.
`STT_CAP_RECOVERY_COHORT`, when present, additionally intersects effective dispatch
membership for consent/upgrade, API enqueue, redrive owner visits, worker entry,
manifest recovery and every provider attempt. It shares dispatch's `uid:`, `pct:N`
and `all` grammar; unset leaves existing scope unchanged and malformed (including
empty) denies recovery. It never changes listen-side hold admission or staging
seal/cleanup. The private probe identity is supplied through the private-values
path, never committed; see [recovery-only probe narrowing](../stt-cap-dispatch.md#recovery-only-probe-narrowing).
Process death cannot erase the choice or require a client wakeup. The fixed
60-second memory wakeup and processing self-respawn are retired.

Held STT uses one provider POST per persisted dispatch attempt and encrypts
nonempty provider results before ingestion; restart reuses those results and the
original provider/model. The whole proposed document cache budget is 768 KiB;
a usable oversized or aggregate-budget-miss response proceeds directly to ordinary
ingestion without caching, preserving earlier caches. Its crash uncertainty lasts
through atomic ingest proof. No size-only failure forces another vendor call. A kill
between vendor acceptance and the result checkpoint can still repeat a paid call.
The [durability runbook](../runbooks/cap-hold-durability.md) owns the two-attempt bound,
retained uncertainty, kill switches, three new group indexes, deployment order,
15-second SIGKILL residual window and measured cost increase. Enforcement flags
remain off; this source change does not activate the cap cohort.

## Paid-plan release of parked Go chunks

workerd holds an uncovered owner's Go session chunks at admission and fails them six days
later; the stored copy stays until the bucket deletes it by age (14 days).
`utils/batch_pipeline/go_paid_release.py` releases held and expired chunks once the owner is
covered, and `resolve_transcription_allowance` is the only answer to who is covered. The answer
goes to workerd in the signed `X-Omi-Allowance` header an upload uses, so no second plan rule
exists. No limit (paid, trial, prepaid, promotion, reviewer, declined-charge grace) releases
everything; a finite allowance (Plus, support credit) releases the oldest audio that fits and is
reserved once in the owner's month, and settling gives back what the audio did not use. The Free
plan's monthly minutes are not cover: that audio waits for the owner's own Process choice.

**Asked for in the same commit.** `users_db.update_user_subscription`, the prepaid Shopify claim,
support credit and both grace grants write a `go_paid_releases` intent in the transaction that
stores the cover. A crash cannot separate them, and when an app refresh and a webhook race, only
the one that changes the plan writes an intent. `reconcile_go_paid_releases` (60 s, own lease,
only where the Go transport is configured) resolves the allowance again, answers due intents and
retries with backoff for six days. An owner who is no longer covered releases nothing.

**Reviewed before expiry.** Six hours after the last review ends, the same loop walks every owner
through workerd (`POST /internal/batch/session-cover-due`, backend identity), up to 200 a minute, for
those whose held audio expires within a day, or already expired and is still stored. It then resolves
25 of them a minute, oldest audio first. An owner whose check fails is asked again before anyone
behind it, once a minute and five times at most, then goes round again at the end of the list. A
writer that never asked cannot lose audio. Released speech never counts as fresh, so fair use does
not judge someone who has just paid by days of held audio.

**Expired audio** is a chunk that failed with `settled_at >= allowance_deadline`. It stays closed
when it failed for another reason, when its stored copy is gone, due for cleanup or within hours
of the age limit, or when an owner privacy purge or a handback to Python came since. Held and
expired audio alike stays closed when its conversation or account is deleted, its owner is
refused or its recording has a retention hold. No deadline is extended. Before it reopens expired
audio, workerd asks the bucket for the exact copy the row names. A missing copy stays closed and
uncharged; any other storage error fails the call, which is retried. One call looks up 512 copies,
or more until one is found, and the next call takes the rest.

**Bounds.** Released audio starts at 4 seconds per second per owner, at most 8 h per call (a plan
save asks again for the rest) and about 100 h a day for plan saves and the review together; past
that it waits for the next day. The review stops at 70 h, so its backlog never makes someone who
has just paid wait. If Redis cannot be read, nothing is released until it can: the bound
holds and every request is kept. `BATCH_GO_COVER_RELEASE_ENABLED=false` makes the review a dry run that logs the same
`event=go_cover_review` totals, and a saved plan then releases only what workerd's own plan read allows.
