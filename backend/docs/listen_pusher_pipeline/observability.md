# Observability

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

### Live STT observability

For backend-provider `/v4/listen` sessions, `omi_live_stt_accepted_total`
increments when the listener receives its first nontrivial audio frame. A
successful terminal is emitted only after a nonempty transcript has been
delivered to the client WebSocket. Provider failures finish the same attempt
through `terminate_live_stt_session`, preserving their bounded failure phase;
other attempts that end before delivery are classified during teardown as
`failure` or `cancelled`.

Inbound codec decode failures drop that WebSocket frame and leave the session
open. `omi_listen_audio_decode_failures_total{codec,client_platform}` counts
each dropped frame with bounded labels. The receiver writes the first failure
with payload byte count, declared codec, sample rate, bounded source and platform, then one
`listen_audio_decode_streak_exceeded` event after 50 consecutive failures;
neither log includes audio bytes or transcript text.

These metrics use only the closed `provider`, client `platform`, deployment
environment, outcome, and phase labels. They do not include transcript content,
user IDs, model revisions, or other high-cardinality request data. Custom-STT
sessions are excluded because the backend does not own their provider socket or
provider attempt lifecycle.

`omi_stt_language_constraint_total` counts the actual forced, hinted or auto
mode at each adopted live connection. `omi_stt_output_language_segments_total`
counts in-profile, out-of-profile and undetermined finalized segments by
provider, bounded primary group, routing arm, and declared/learned profile source. Soniox final-token language
and an optional Velma final-utterance language take priority; otherwise the
receiver detects from at most 512 characters of segment text off-loop with a
24-letter minimum and 0.95 confidence floor. It logs one `live_stt_language_summary` at session close
with codes and counts only. No transcript text reaches these metrics or logs.
With `STT_LEARNED_LANGUAGE_PROFILE`, session close also schedules a bounded
20-session per-user code-count update. At least three sessions are needed before
the learned set routes a multilingual session; failures fall back to the declared
prior without stopping transcription or teardown.

Session-level headline SLI (2026-09-26): teardown also emits exactly one
`omi_live_session_transcript_outcome_total{outcome}` per backend-STT session —
`transcribed` once any nonempty transcript batch reached the client,
`no_transcript` otherwise (STT-terminal sessions never get the short-session
excuse), and `too_short` for clean teardowns of sessions with under ~10 s of
audio or zero VAD speech. The unit is one accepted WebSocket, so a client
reconnect counts once per socket. Per-provider traffic lights complement it at
the connect seam: `omi_stt_provider_connect_total{provider,outcome,
error_class}` (recorded on both the legacy order and the configured chain),
`omi_stt_provider_circuit_open{provider,kind}` mirroring the process-local
breakers, and `omi_stt_provider_retired{provider}` exporting the deployment's
`STT_RETIRED_PROVIDERS` (default `deepgram`). See
`backend/docs/operational/windowed-live-stt.md` for the alerts.

The new live-STT recovery behavior described below — enlarged replay retention,
paced prefix replay, the recovery controller, and its metrics — is gated by
`STT_FAILOVER_RECOVERY_ENABLED`, which defaults to `false` in code and remains
`false` for dev listen; prod listen chart/runtime values set it to `true`.
The mode is pinned once at session start; in-flight sessions
and successor legs keep it even if the environment changes, so toggling the
variable only affects new sessions (or replacement pods). When off, sessions
run the pre-recovery paths: the 135-second capture cap and legacy reconnect
budgets, plain `asyncio.Queue` provider send queues without writer pacing, the
legacy finalize/EOS order, and legacy circuit rejection semantics; the new
recovery metrics register but stay at zero. When on, including prod listen
after the stable Helm rollout, the recovery paths below apply. See the rollout
gate in
`backend/docs/operational/windowed-live-stt.md`.

Recovery-armed initial paid legs and recovered successors use the independent
paced tail, including when the replay prefix is empty. Its supervised pump
waits for bounded send-queue headroom; capture and disconnect observation
continue while wire delivery waits. A stalled writer still times out within
the adapter's two-second queue bound. On later failover without a window replay
ring, the old wrapper transfers its unwritten tail to the next successor before
abort, preserving capture timestamps and debiting confirmed writes. This path
retains the 26-second tail admission cap and 28-second packet residence bound;
overload/expired backlog keeps the existing failure/skipped-audio accounting. A synchronous enqueue that latches a typed
capacity failure retains that cause; it does not open a provider-outage circuit
as `send_failed`. Flag-off sends retain their original behavior.

A client disconnect with code 1006 is a cancellation unless separate terminal
STT or runtime failure evidence exists. Recovery's graceful drain eligibility
is separate from that label. Any-text attempt success is irreversible, so later
STT loss needs a session-close gate; see the comparison notes in
`backend/docs/runbooks/listen-stt-careful-rollout.md`.

For an allocated windowed-TDT session, listen retains a bounded 90-second
capture-positioned PCM ring. Delivered window segments advance its finalized
sample boundary. If the socket dies after accepting audio, the receiver starts
the replacement provider epoch at the first unfinished sample and replays that
audio before sending the current unsent chunk. Replay uses 1x audio-time pacing,
a 20-second prefix budget, and a 5-second setup bound. Its armed audio slot
absorbs sub-frame timer oversleep without accumulating drift; a slip of one
frame or longer discards missed-slot credit instead of bursting. A longer unanswered ring
is cut to its newest 20 seconds with a bounded skipped-seconds metric; this
explicit cut is not an emitted-text safe trim. Live ingestion continues into a
bounded 26-second ordered PCM tail, which drains before EOS on departure;
undelivered teardown cuts are metered. A replacement adopted while the
client is closing inherits the drain before its tail pump starts, still
inside the original shutdown deadline. On recovery-armed sessions an ordinary
client disconnect owns one absolute shutdown deadline: the receiver keeps
already-connected prefix and tail delivery, queued wire writes, EOS, and final
provider callbacks inside a 28-second delivery budget, then allows up to 2
seconds of bounded cancellation/abort cleanup, while the transcript consumer
stays alive until the bounded STT drain completes so last provider callbacks
persist before finalization. That overall ~30-second bound is shared by the
monitored persistence drain and the cancellation-acknowledgement wait on the
session supervisor, and teardown plus conversation finalization always run
afterwards; flag-off sessions keep the legacy supervision order unchanged. See
the replay pacing and latency contract in
`backend/docs/operational/windowed-live-stt.md`. A full ring triggers failover
before an unfinished sample can be evicted. The replacement epoch stitches
provider-local transcript times onto the original capture sample axis.
Parakeet's `/batch/metrics` exports total and live-lane pending count and oldest
queue wait. Listen resolves every ready GPU pod through the chart's headless
Service and polls them off the session-start path. A replica is busy at four
live requests pending or 0.75 seconds of oldest live wait; admission uses the
busy-plus-unknown share of the ready pool. Per-replica last-good live samples
survive a failed poll for at most 15 seconds.
Admission requires the configured minimum and a strict majority of ready replicas
to report fresh telemetry; busy plus unknown replicas reaching half the pool
stands down. A single hot pod in a larger healthy pool does not deny the fleet.
DNS failure and lost quorum still stand down; admission performs no I/O. The
window POST explicitly marks its live lane; unmarked requests remain backfill.
Each live POST also carries `X-Omi-STT-Timeout-Seconds`, the caller's remaining
POST budget sampled at local STT-semaphore admission. The service converts it
into a monotonic queue deadline — request start plus the lesser of the supplied
budget and an 8-second cap, defaulting to 8 when the header is absent; a
malformed, non-finite, or non-positive budget is rejected 400 before the upload
is written. Queued live requests are pruned when the caller cancels or the
deadline expires; owned uploads are unlinked only while still pending, since a
dispatched batch owns its files until GPU completion. An expired queued request
fails with a bounded 503 counted as a `queue_timeout` lane refusal. That expiry
is signalled on the wire with `error: 'queue_timeout'` in the JSON body and an
`X-Omi-STT-Error: queue_timeout` response header. Listen classifies only that
exact signal — a 503 carrying the header — as a `capacity_full` window death
with the bounded `queue_timeout` capacity subtype, so queue expiry fails over
without recording a serve circuit strike or inspecting the body. An unmarked
503 keeps the existing `provider_5xx` behavior. Old listen ignores the new
signal and records one serve failure for the 503, immediately opening its
process-local Parakeet serve-error circuit and failing over; it retains the
false-provider-failure risk until upgraded. New listen against old Parakeet
sees no marker and preserves that existing behavior. Deploy listen first, then
the Parakeet image through the existing `gcp_parakeet.yml` workflow, to avoid
introducing signalled queue expiry while old listeners remain. Backfill
requests ignore the header and never carry a deadline.
Within the 20-second replay audio budget, a partial replay retains un-emitted audio, including bytes accepted by
a replacement that dies before returning text, for the next vendor leg. The
ring continues across downstream providers; emitted capture positions trim it.
A failed replacement is excluded by its actual provider, including a rejection
at the final health check, and the receiver tries the remaining eligible chain.
Callbacks from an epoch retired for replay are fenced, including callbacks
queued on the listen loop, so the failed epoch cannot duplicate replayed words.
The retained window span bypasses downstream VAD gating and finalize signals
during replay: speech admitted with window gain cannot be discarded by a
different downstream VAD decision. Ordinary sends keep their existing gate.
Each adopted replacement gets 15 seconds of new capture headroom while it
processes a potentially full source backlog. The bounded target-and-time
recovery controller (unique targets within the shared episode) bounds
retention at 150 seconds; stalled un-emitted audio still fails over
before eviction. This ceiling grows from the original 90-second ring only
while a replacement is handling its replay obligation. As soon as transcript
progress leaves at most 75 seconds of capture, the cap returns to 90 seconds
without evicting pending audio, leaving the full 15-second headroom free.
A later replacement can reserve headroom again.
The ring survives until session teardown, but emitted text continuously settles
its contents; healthy continuous speech normally retains only its current tail.
150 seconds of mono PCM16 is 2.4 MB at 8 kHz, 4.8 MB at 16 kHz, or 14.4 MB
at 48 kHz. With the ordinary 30ms flush floor, owned Python ring objects add
about 0.565 MB per ring. At 60 sessions/pod and three post-failover sessions,
the conservative 16 kHz planning allowance for these changes is about 16 MiB of added
RSS (14 MiB of measured owned ring objects, plus shadow VAD and allocator margin). This is additional
to the old post-adoption path, which cleared the ring; it is not merely the
45-second increase. Provider queues and model memory are separate allocations.
Replacements with ordinary VAD disabled use a shadow gate
for replay accounting only: every byte is still forwarded, and it introduces
no finalize signals. Settled silence retains the same recent 15-second tail
instead of filling the ring on an otherwise healthy idle replacement.
Downstream capture-progress bookkeeping activates when each window-origin
replacement is created, even if the preceding epoch has fully settled the ring
and its replay snapshot is empty. New speech still remains pending until that
replacement emits text; silence trimming cannot discard it. A session that
never fails over does not track that extra progress.
`testing/bench_live_leg_send.py` compares real class implementations against a
pinned pre-PR Git revision using identical synthetic PCM and deterministic
dependencies; vendor I/O and ONNX inference are excluded. Its `--ring-memory`
mode measures retained ring objects at the normal 30ms flush floor.
Window POSTs mark their
request so `parakeet_prerecorded_requests_total` excludes live canary errors
while covering the batch path used by sync backfill.

Previously `stt_live_session ... outcome=exhausted` meant an individual
replacement hop died before producing text, even when selection continued.
These failed hops now emit `degraded` when another candidate is being tried;
`exhausted` is reserved for no remaining replacement path. Budget/auth deaths
map to `quota`/`auth`; other typed deaths (and untyped closes) map to `other`,
with a bounded log-only `subtype` (`modulate_serve_error`, `connection_lost`,
etc., or `untyped`). The shared fallback metric dimensions remain unchanged.
Only an actual failure to find a serving replacement terminates live STT,
emitting `stt_failed` and closing the client WebSocket with 1011; recovery then
requires a client reconnect. Configured and circuit-open candidate skipping
continues to be enforced by the connector.
A typed chain exhaustion on a mid-session rebuild
(`LiveChainExhausted` from the managed dial) is classified evidence, not a
crash: the rebuild arms log one
`STT failover chain exhausted` ERROR line (FC-typed-failure-collapsed-to-generic)
while the `omi_fallback_event ... outcome=exhausted` WARNING and the typed
`stt_failed` client status carry the operational signal. Untyped dial faults
keep the `STT failover connect raised` traceback for diagnosis.
A process-local full window and its five-second capacity cooldown are skipped
in static/shadow serving as well. A refused or circuit-open Parakeet primary
cannot block the remaining non-account rescue leg. Terminal rebuild failure
is latched under the receiver lock; replay-ring pressure uses the same
idempotent client-close path as an ordinary send failure. Queued audio and
monitor observations therefore cannot repeat an exhausted chain.
A managed session may make one additional Soniox connection after that leg's
previous transport loss (`connection_lost` or `send_failed`), only when its
local circuit is closed and no untried configured Deepgram rescue is available.
The failed window never re-arms. Rebuilds share the bounded target-and-time
recovery controller rather than counting distinct providers. Each 60s
episode ends on the first nonempty successor transcript or, for an adopted
but silent successor, on five continuous seconds of observed-connected dwell
after adoption; the connected-dwell proof clears only the deadline — pending
leg settlement still requires real text or the terminal path. A successor
dying before either proof keeps the original episode's remaining budget;
one dying after the release opens a fresh 60s episode, and a session is
bounded to twenty such episodes. The unique-target ledger, dial count, and
that single Soniox re-entry grant span all of a session's episodes. A proven
recovery — the successor's first nonempty transcript, or the five-second
connected dwell — rebases the ledger onto the identity the session actually
adopted: identities that earlier episodes paid for stop counting against the
session, so the next ordinary provider death still has untried legs instead
of exhausting a healthy chain. An adoption with no bound identity (legacy
reconnects and sockets that bypass the reservation seam) proves the episode
without a rebase. The receiver-side session failure sets follow the same
evidence: adopting a hop clears only the adopted identity (and its family's
recorded failure, with the paired rebuild counter); families that never
re-dialled stay condemned for the session, and provider-level circuit
breakers remain the cross-session authority.
Concurrent last-resort handshakes retain the configured circuit probe limit.
A session waits at most 12 seconds for an occupied non-account probe slot;
account benches and window shedding are never forced. At the 300ms default
liveness grace, 35 otherwise healthy serialized handshakes take about 10.5s,
excluding provider connection latency. Actual completed text still determines
recovery. Exhausted STT fallback children are exposed at zero on process start,
so a first burst after the first scrape is visible to Prometheus `increase()`.
Late upgrade rejection recovery also applies to control sessions that started
on Soniox or Modulate: an eligible next provider is attempted before terminal
closure. These sessions do not have the window replay ring, so preserving their
un-emitted cross-provider tail remains outside this change. A follow-up would
need a replay ring and emitted capture accounting for all managed sessions;
60 filled 90-second PCM16 rings at 16 kHz require about 165 MiB of payload
(about 186 MiB including normal ring objects), before allocator and VAD costs.
Before the first window transcript, 12 seconds after the active speech episode
starts or four consecutive empty speech-containing POSTs ends the Parakeet leg.
A fully answered-empty episode with less than one admitted second and at least
five trailing capture-silence seconds cancels that deadline and resets the
empty streak. New speech starts a fresh 12-second budget; unresolved audio or
an episode of one second or more retains its original deadline. The death path
replays all untranscribed capture from the 90-second ring to the next vendor;
the failed provider is excluded for that session. After first text, window
formation and emission continue without this startup bound.

The same authoritative attempt emits fail-open PostHog product events:
`Transcript Started` at first nontrivial audio and exactly one of `Transcript
Completed`, `Transcript Failed`, or `Transcript Cancelled`. Those events carry
the durable recording/conversation IDs, selected provider/model/language,
bounded source/platform, terminal phase, and session duration. The user
ID is used only as PostHog's `distinct_id`; transcript content and raw provider
errors are never included.

The separate `Listen Socket Zero Transcript` product event is diagnostic, not
the outage denominator. It is coalesced per UID in a five-minute process-local
window, carries only a 16-hex SHA-256 recording correlation plus the coalesced
count, and is bounded to 10,000 recent UIDs. Every socket still increments
`omi_live_session_transcript_outcome_total{outcome="no_transcript"}` before
coalescing; that Prometheus series remains the authoritative outage signal.

### Listen loop health metrics

Four process-level series watch the listen HPA retune (D0b: CPU 55%, socket guards 35 ws and 16 LB requests per pod):

- `omi_listen_event_loop_lag_seconds` (histogram): `asyncio.sleep` drift beyond the probe interval, one probe per process.
- `omi_listen_frame_processing_seconds{codec}` (histogram): wall time from receiving one client audio frame to being ready for the next receive. `codec` is a closed set: `opus`, `aac`, `lc3`, `pcm8`, `pcm16`, `multi_channel`, `other`; anything else maps to `other`.
- `omi_vad_windows_total` (counter): Silero windows inferred by the streaming VAD gate.
- `omi_vad_inference_seconds_total` (counter): wall seconds inside VAD gate inference, including conversion and buffering calls that complete no window.

No series carries uid, session or conversation labels.

`LISTEN_LOOP_METRICS_ENABLED` is the kill switch. It is on by default; `false`, `0`, `off` or `no` disables it. It is read when the probe starts, once per session for frame timing and once per VAD gate, so a change takes effect at the next process start.

The lag probe is a process-wide task started from an empty `contextvars.Context`, so it never keeps the first session's BYOK keys or uid alive. `run_listen_session` starts it on each session (idempotent per loop). All four series are on the default registry that listen `/metrics` serves. The label-less lag histogram and VAD counters export zero-valued series from import, so every listen pod running #22397 or later shows `omi_listen_event_loop_lag_seconds_count` before any session. `omi_listen_frame_processing_seconds` has a `codec` label: its child appears, at zero, when a session enters its receive loop, so an idle pod without it is healthy and a zero `_count` does not mean a frame was timed. If `job="backend-listen-metrics"` has no `omi_listen_event_loop_lag_seconds_count`, check the listen deployment's image tag before you suspect the code: Cloud Run `backend` series can appear while listen still runs an older image.

D0b watch: `histogram_quantile(0.99, sum by (le) (rate(omi_listen_event_loop_lag_seconds_bucket[5m])))` must stay under 50 ms for 24h after the retune rolls, and before the HPA floor is lowered.

### Listen websocket close metrics

Each session that reaches teardown counts once in `omi_listen_ws_close_total{code_class, initiator, held}` (`utils/observability/listen_close.py`). The labels record the **first** close the server observed; a later close-frame echo of the same end doesn't change them.

- `initiator=client`: a `websocket.disconnect` frame read by the receive loop, or by teardown's bounded drain, carrying the client's code. ASGI reports a peer that left without a close frame as `1006`. A send-side `WebSocketDisconnect` (heartbeat, events, segments) is not an observation, because Starlette reports every send failure as `1006` whatever the peer sent. When nothing has been observed and the receive loop has exited, teardown reads queued messages, discarding data frames, until a disconnect arrives or `CLOSE_FRAME_DRAIN_SECONDS` (0.25 s) runs out. Only then does it close.
- `initiator=server`: a `websocket.close` returned, either teardown's `close(code=close_code)` or the terminal STT close in `utils/stt/live_failure.py` (teardown then skips its own close).
- `initiator=unknown`: no frame was read and no server close returned. `code_class` is then the server's intended `close_code`.
- `code_class` is one of `1000`, `1001`, `1006`, `1011` or `other` (application codes such as `1008` and `4xxx` count as `other`). `held` is `true` when the session was cap-held at teardown start (`receiver.cap_paused` or `live_hold.paused`).

`omi_listen_ws_close_finalize_seconds{initiator, held}` measures the time from that first observed close (or teardown start, if none was observed) to the end of teardown. Pre-session rejections in `_admit`/`_bootstrap` and the decoder-initialisation close never reach teardown, so they aren't counted. No series carries uid, session or conversation labels, and every series is zero-initialised at import.

### Relevance decision analytics

After successful processing persistence, the final relevance decision is enqueued
through the shared backend PostHog helper as `Relevance Decision Recorded`.
Properties are only `conversation_id`, enum-like `reason`, optional `arm`, and
boolean `discarded`; no transcript or user content is emitted. Deferred desktop,
deterministic minimum, and enriched processing each emit once per stored decision,
after the persistence fence. Capture failures never fail processing. This bridge
supports per-conversation joins to opens going forward (EXP-004 closure); it does
not backfill the stopped keep-all sample or change intake, promotion, or relevance.

Recovery verification fingerprints the original stored transcript and audio ids.
Both kept and explicitly discarded recovery results preserve those capture fields
and their speaker metadata transactionally. Model normalization must not rewrite
the raw encoding or replace audio appended after the processing snapshot; only
structured enrichment and lifecycle fields belong to the recovery result.

Verification refusals still page critically for content shrinkage, job-binding
mismatches, and terminal failures. Only the sweep that wins the cursor CAS emits
those pages; observers that lose the same cursor generation cannot multiply a
single refusal into a fleet-wide alarm burst. Standalone verification pages
immediately. Recovery never regenerates admitted audio from old chunk snapshots.

Owner continuity decisions use one final Firestore transaction snapshot for the
receiving receipt, original acoustic donor and immediate rollover donor (at most
three projected documents). Live arbitration/publication runs synchronously after
the snapshot and generation check, so a receiving correction during earlier
awaits cannot be replaced by a stale automatic owner suggestion.

Snapshot unavailability is kept separate from the receiving receipt. A failed
final transaction passes only already-known receiving rejections/retractions.
One publication gate stops manual, automatic, carried and shortened owner naming
and continuity renewal whenever final authority is unavailable.

### Live capture inactivity observation

`omi_listen_live_no_audio_sessions` counts open backend-STT sockets in either
state: no accepted, decoded frame within 300 seconds of admission; or, after
the first decoded frame, no raw byte frame longer than two bytes for 300 seconds.
The 10-second heartbeat samples the existing receive timestamp and resets a
monotonic timer only when byte activity changes. Control messages do not reset
it. Audio arrival/resumption or teardown removes the socket. Custom STT is
excluded because it sends client transcripts. The gauge has no customer labels
and starts at zero; a transition logs `omi_listen_capture_idle`. This observes
inactivity without forcing a disconnect. Intentional idle clients can contribute.
It cannot see a pendant wedge when the app never opens a backend socket. After
the first accepted frame, undecodable/unknown-channel frames count as raw byte
activity; the decode/drop metrics cover those separate cases. Calibrate fleet
alert thresholds against the idle baseline before paging.

### Demand ramp telemetry

Listen pins `demand_cohort=admitted|eligible_control|ineligible` once before
initial provider selection, using the demand allocation and existing safety
predicates. Eligible controls include flag-off sessions; ineligible includes
BYOK, multi-channel, custom STT, onboarding, phone calls, recovery-off and
unqualified language shapes. Visibility, handovers, recovery and kill-switch
observations never reassign this intent-to-treat cohort.

The transcript-outcome, recovery-attempt, configured-chain-exhaustion,
terminal-after-text, window-first-text and serving-lane metrics retain their
names and gain that label. Aggregate queries must sum across it; histogram
queries retain `le`. Existing monitoring definitions already aggregate these
series. Completed-session exhaustion is separately exported as
`omi_listen_demand_exhausted_sessions_total{demand_cohort,outcome="yes|no"}`;
this counts sockets once, whereas chain exhaustion and fallback detail count
hops. `omi_listen_demand_failure_detail_total` exposes bounded
`first_text_deadline|capacity_full|replay_ring_overflow|gate_unavailable|other` reasons and capacity subtypes without
changing the shared `omi_fallback_total` schema.

`omi_stt_provider_wire_audio_seconds_total{provider,demand_cohort}` counts PCM16
seconds **after successful transport writes**, once per actual write including
replay. Soniox and Modulate observe their async websocket writers; Modulate
excludes a prepended WAV header. Deepgram observes the synchronous websocket
below the SDK's exception-to-success conversion. Failed writes, JSON controls,
keepalives and EOS do not count. These are successful local transport writes,
not vendor acknowledgements or invoices. Only listen-created transports count.
Pair wire seconds with `omi_listen_demand_capture_audio_seconds_total{demand_cohort,visibility}`
(decoded mono capture before VAD/replay, one increment per decoded frame so each
captured second is attributed exactly once, labelled with the `client_state`
bucket in force: `visible|foreground|background|unreported`) and
`omi_listen_live_lane_seconds_total` (adopted
serving wall time, including silence). Capture increments during ingestion;
controls flush lane seconds at teardown, admitted demand sessions also flush
periodically. Use drained controls for a complete lane-time comparison.

`omi_listen_demand_output_seconds{demand_cohort,trigger}` measures first decoded
audio to delivered text (`first_output`) and a valid hidden-to-visible report
to the next delivered text (`visible_return`). Repeated visible heartbeats do
not reset the wait. Invalid reports preserve the last valid telemetry visibility
and its pending wait; routing still treats invalid state as unknown. It includes
provider/replay delay and time without speech;
compare matched exposure. `omi_listen_demand_output_events_total` counts
`started|delivered|no_output` waits so censored latencies cannot look healthy.
A wait ends without output at teardown or when the client leaves visibility.
No UIDs, session identifiers, text, audio or unbounded provider names enter
these metrics. Telemetry changes neither admission percentages nor policy.

Demand telemetry is optional at every session boundary. Bootstrap pins the
admission decision independently of instrumentation and does not access the
receiver before `_build_components`. Receiver construction applies the cohort
to its optional lane meter. Bootstrap-only runtime construction initializes
telemetry and recovery pins without requiring `__init__`. Missing or faulty
telemetry resolves to `ineligible`; failed label binding, counter/histogram
updates, lane observations and wire observations cannot interrupt bootstrap,
audio writes, transcript delivery or teardown. Missing measurements remain a
ramp HOLD, never evidence of healthy exposure.

## Mobile recording reliability reports

Mobile installations with reporting enabled post allowlisted recording intervals and phone acknowledgment times to `POST /v1/mobile/chunk-diagnostics` under the authenticated account. The mobile flag is `mobile-private-chunk-diagnostics`. Ingestion requires `MOBILE_CHUNK_DIAGNOSTICS_ENABLED=true` after the serving database TTL is active. Each report covers at most 30 days and contains up to 64 pages of 200 chunks. Account deletion and the serving deletion fence apply. Opening Diagnostics requests the full eligible retained timeline with a one-minute cooldown. The 12-hour report includes newly completed and outstanding chunks.

Page zero can include up to 192 `capture_intervals` from the last day, newest first for selection within the body limit, sent in chronological order. Each row contains only millisecond bounds and integer counts. A missing report, interval or field is unknown. Only an observed Dart pendant subscription can report `ble_frames: 0`. A gap over 30 seconds between checks cannot establish zero. A zero describes delivery to the phone capture callback and cannot identify a hardware fault.

- `ble_frames` counts frame starts, excluding continuation fragments. `persisted_frames` counts journaled starts and frames in newly durable pendant WALs. A WAL can seal later than ingress. An uncertain journal tail may still need boundary evidence.
- `upload_attempts` counts journal Put attempts and dispatched WAL batches. `receipts` counts verified journal leaves (including recovery by Offer) and accepted WAL files. A single attempt can settle multiple ranges.
- `pending_ranges` and `pending_wals` are end-of-interval snapshots of unacknowledged journal leaves and eligible post-enrollment disk WALs awaiting upload. Never sum these snapshots. Journal and WAL coverage can differ. Native-only capture and the independent ring reader do not establish a live Dart subscription.

Named support operators can post `uid`, a 12-hour UTC `window` and the optional `after` cursor to `/v1/admin/chunk-diagnostics/lookup`. Follow `next` for additional pages. Distinguish capture intervals, server acceptance, server completion and mobile confirmation. Missing evidence is unknown. See the [report fields, retention setup and cost examples](changes/2026-12-02-private-chunk-timeline.md).

## Go Batch first-summary cohorts

Workerd measures cohorts by default when intake is enabled. Release must verify
manual migration 015 and the serving Python receiver before installing enabled
workerd. Set the Helm boolean `intake.summaryCohort=false` to disable measurement.
Non-intake pods never mount the revision file. The enabled chart projects the
pod's `omi_image_revision` label (40 image-digest characters)
read-only via the Downward API. Workerd reads it once at startup. A missing or
invalid revision disables measurement. Workerd freezes the first eligible close and that
revision before enqueue or a racing reopen. The close clock uses the earlier of
published Finish and last chunk plus ten minutes. Eligibility also requires a live
conversation, a positive fully flushed revision and no pending or reserved chunks.
This measures a different interval from capture end to summary.

Workerd sets `go_summary_cohort=true` on the existing outbox write. Both Python
consumers use its private `go_session_summary` binding for this claim. Only the
first usable conversation write reports Firestore's successful commit time to
`POST /internal/batch/session-summary-delivery` with the existing session owner
proof. The body contains `session_id`, `conversation_id` and RFC3339 `committed_at`.
The response contains only `recorded`. Workerd updates a matching live obligation
once under the owner and deletion fences. No polling, additional Firestore reads,
or provider retries are required. A crash or failed callback can leave an accepted
dispatch unobserved. `omi_go_summary_callback_total` splits recorded, unmatched and
error counts by serving revision. Keep identifiers out of logs and metrics.

Use the [readback procedure](../../../backend-go/internal/adapters/sessionstore/README.md#summary-readback)
for the five outcomes. Disabling the switch stops new markers and receipt writes.
Already marked work can still send a single observation while draining.
