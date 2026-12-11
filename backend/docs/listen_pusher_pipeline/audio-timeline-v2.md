# Audio timeline v2

Part of the [Listen + Pusher pipeline](../listen_pusher_pipeline.mdx).

### Audio timeline v2 (AUDIO_TIMELINE_V2, dev-only until promoted)

The flag-off capture clock exposes `omi_audio_timeline_segments_total{mode="legacy",outcome="mapped|rejected"}`
for the accepted-send denominator and `omi_audio_timeline_rejects_total{mode="legacy|v2",reason="...",provider="..."}`
for bounded reject reasons. Reject and mapped children appear on events only;
idle exporters no longer pre-create their mode × provider × send path × reason
products. Use the scrape target's `up` to check exporter liveness.
`omi_audio_timeline_mapped_total{mode="legacy|v2",provider="..."}`
attributes successful mappings to the same closed provider set (Modulate,
Soniox, Deepgram, Parakeet, unknown). Callback failures are separate batch
events in `omi_audio_timeline_callback_errors_total`; they do not inflate the
segment reject denominator. These counts contain no user or session labels.
A mapped legacy segment follows the existing v1 timestamp path, including the
active gate's remap for non-passthrough providers; the mapping only attaches a
private capture window for live speaker identification.

`SONIOX_CAPTURE_AXIS_DIAGNOSTICS=false` is measurement only. When enabled,
each actual Soniox socket retains queued/written PCM sample counts and two
monotonic clock anchors, with no audio or transcript retention. It measures raw
original final-token ends before preseconds subtraction, idle-reopen offset,
VAD remap or managed leg rebase. `omi_soniox_capture_axis_delta_seconds` has
bounded reference/phase/write_state/queue labels: token minus written/queued PCM,
connection/first-write elapsed time, queued minus the compact managed ledger,
and optional provider `total_audio_proc_ms`/`final_audio_proc_ms` minus written
PCM. Those processing fields are measured as reported, without assigning them
clock semantics. Each observation is one response with original final tokens
(maximum final-token end), rather than a persisted segment or distinct ID.
Processing-field observations can also occur on responses without tokens.
Signed buckets are seconds; use bucket/count distributions, not rate of signed
sums. `inflight` marks a wire write awaiting completion: only `settled` events
can establish overshoot beyond successfully written PCM. Successful text
keepalive/finalize/end and binary audio frames have bounded sibling event counts;
control frames add zero samples. The sibling
`omi_soniox_capture_axis_comparison_total` joins wire overshoot (greater than
100 ms), exact queued/compact-ledger conservation, phase, write state and queue on the
same response. `queue=drained|backlogged` compares written and queued samples exactly
at response receipt. `settled` alone can still have backlog. Query
`ledger="equal",queue="drained",write_state="settled"` on the joint counter for
conserved, drained PCM; every delta histogram also has the queue discriminator.
Histogram marginals do not additionally select ledger equality. The full static
label Cartesian product is at most 1,150 series per process including `_created`:
56 histogram children x 16 samples, 96 comparison children x 2, six event children
x 2 and 25 validation-detail children x 2. The 100 ms threshold is diagnostic only. Numeric overshoot
samples log at most four times per socket and once per minute per process;
no audio, text or identity is logged. Missing ledgers and diagnostic errors count
separately. Constructor, binding, queue/write accounting, response, getter, metric
and log failures disable diagnostics for that actual socket and attempt one bounded
`diagnostic_error` increment without changing connection, PCM or parsing. If the
error collector itself fails, transport still proceeds. All four new families
(including HELP/TYPE) are hidden from scrapes while the switch is OFF, even after
an ON observation; existing families keep their registration and data. Admission
remains pinned at socket construction; runtime OFF hides old samples immediately
but new socket construction/restart is needed to remove existing socket state.
Initial and idle-reopened transports have separate phase labels;
reopened ledger references subtract the exact configured provider resume offset.

When diagnostics are enabled, the Modulate control also emits
`omi_audio_timeline_elapsed_validation_detail_total` by
`map_refused|no_gate|invalid_interval|vad_uncovered|classified`. A missing
compact interval records `map_refused`. A valid interval outside the retained
raw VAD decisions records `vad_uncovered`. This counter observes placement
evidence. Soniox timing uses the separate capture-axis measurements above.

`SONIOX_WIRE_LEDGER` defaults to `false` in code. Production listen and pusher
declarations are enabled; other services and dev stay off. New
managed Soniox transports snapshot it. ON carries receiver-observed capture
spans through the VAD output, replay and idle-onset queues, and registers them
only after the actual binary WebSocket write succeeds. Every emitted sample
consumes compact provider time; missing, malformed, partly unknown or
out-of-receiver capture spans reserve an unplaceable provider interval. A
prefix emitted before binding is also unplaceable. Later known sends cannot
slide backward across that interval. Failed writes grant no capture proof.
The provider cursor is separate from the emitted-PCM ledger. Only a final
`<fin>` response to the sole outstanding finalize, received before any subsequent
audio write begins, may anchor the cursor. Both `total_audio_proc_ms` and
`final_audio_proc_ms` must report the same nonnegative integer position, exactly
representable at the configured rate and no earlier than the cursor. The delta
reserves a provider-only hole with no capture or ownership proof. Token endpoints
and ordinary progress responses never authorize padding. A write begun before
acknowledgment, even if it completes afterward, is unplaceable; subsequent PCM
remains unplaceable until a later uncontested finalize establishes an anchor.
A single valid acknowledgement racing PCM preserves control association and
may recover at a later uncontested checkpoint. Duplicate or unsolicited `<fin>`,
combined `<fin>`s, overlapping controls whose identity is unprovable, malformed
progress or a contradictory/regressing/repeated position permanently lose
association on that socket. A repeated exact position cannot distinguish a
duplicate from a new zero-padding control; it is conservatively refused.
After loss, no number of sole-pending, PCM-conserving reports can grant capture.
Only a fresh transport with a new local clock (including idle reopen) recovers;
the wire carries no independently verifiable control IDs. On reported-only
clocks, legacy reported-hole/display-origin bookkeeping continues after loss
so visible timing and idle rebase match main. That cursor is never capture
proof: uncertainty stays latched and all later sends carry no capture spans.
Every successful binary write still counts as emitted PCM regardless of origin.
With the wire ledger enabled, placement uses compact sends with reported holes
and retains strict observed-send containment. Unknown text persists without an
audio window. OFF retains the compact admission-time ledger exactly.

Live sockets use the reported clock when the wire ledger is enabled. The
[2026-11-23 Soniox probe](changes/2026-11-23-soniox-ordered-clock-unreachable.md)
found that both v5 and v6 acknowledge the exact sent cursor. The ordered clock
remains covered by synthetic tests.

`other_refused` counts refused translator candidates outside retained raced-PCM
attribution, not a single causal cohort. It includes nonnumeric/nonfinite and
zero/reversed intervals, missing/unknown send origins, padding holes or outside
accepted sends (including early token-edge jitter), provider/capture or wall gaps,
collapsed intervals and compacted/evicted proof. Historical races outside the
bounded diagnostic history also land here. On the new path, unverified predictions
can temporarily land here. Existing capture-window attribution and outside-send
geometry counters further describe these reasons; this aggregate alone cannot
split a production count into causes. A whole continuous capture window across
a hole/gap, or without receiver evidence, is not provable. Race verification can
recover some candidates even when this label obscured their race attribution;
zero-duration source text does not prove an audio duration in clock-only mode.

Idle reopen freezes its provider offset after the old writer and receiver drain,
including any acknowledged provider-only padding. The replacement transport starts
a fresh local clock. Its diagnostic origin uses emitted PCM independently;
provider padding is never called queued, written or ledger PCM. The diagnostic
ledger reference includes emitted samples with unknown capture origins.
Idle callbacks preserve the full rebased native token interval for capture
translation. The previous socket's visible endpoint can exceed an uncertain
reopen origin; clipping against that endpoint must never shorten the interval
tested for containment. Clock-only translation applies the identical OFF/ON
visible monotonic clamp afterward, including for refused tokens. Projected mode
keeps its own wall projection. Private visible-time metadata is consumed before
the receiver sees the result; a cross-gap token remains without a capture window.
Pusher carries an inert mirror declaration; managed Soniox sockets run in listen.

Wire-ledger rollout uses ON-only bounded counters, independent of the existing
capture-axis diagnostics gate. OFF creates no collectors and changes no values
even if a previous ON socket registered them in the same process:

| Counter | Semantics |
| --- | --- |
| `omi_soniox_wire_ledger_finalize_checkpoints_total{outcome="clean\|raced\|missing_ack"}` | Each begun finalize control settles once. `clean` is a sole, uncontested, exact nonregressing position, including zero padding; `raced` includes subsequent/in-flight audio, overlapping controls and invalid/missing positions on a received `<fin>`; `missing_ack` settles outstanding controls when the receive loop ends, including timeout/cancellation. Unsolicited/duplicate acknowledgments settle no controls. |
| `omi_soniox_wire_ledger_provider_holes_total` | Positive reported holes actually registered on the bound logical epoch, including pre-binding padding registered once at bind. |
| `omi_soniox_wire_ledger_provider_hole_samples_total` | Total registered hole samples; convert with the configured wire rate, independently of emitted PCM. |
| `omi_soniox_wire_ledger_intervals_total{outcome="known\|unplaceable_by_race\|other_refused"}` | One outcome per translator candidate, before persistence/merging. `known` grants an observed-send window. A refused native interval overlapping PCM emitted while the finalize clock was uncertain is `unplaceable_by_race`; unknown origins, provider padding, capture gaps and other refusals are `other_refused` unless they also overlap that uncertainty. |

Race attribution retains at most 4096 coalesced provider intervals per epoch.
Checkpoint telemetry settlement never resets pending provider controls or
anchors later queued audio. Finalizes begun after receive termination count
as missing acknowledgments immediately; repeated teardown counts nothing twice.
It cannot authorize a window. Late refusals beyond this attribution history
fall into `other_refused`; the capture map still fails closed independently.
Unbound emitted prefixes remain unknown-origin refusals. New socket clocks
start fresh after idle reopen; prior logical-epoch race history stays available
for delayed intervals. These are local evidence cohorts, not provider-confirmed
source-word boundaries or counts of distinct persisted segments.

Live rollout gate metrics use the `mode="reported"` label:

| Metric | Unit and settlement |
| --- | --- |
| `omi_soniox_wire_ledger_controls_total{mode,outcome="sent\|verified\|mismatch\|unverified"}` | `sent` counts successful finalize WebSocket writes. Each settles exactly once: verified identity and position, mismatch on association loss, or unverified on a normal PCM race, teardown or a later control on a locked transport. Acks inside a send await defer settlement until that write succeeds; failed writes count neither sent nor settled. At drained transport closure, sent equals the sum of the three settled outcomes. During operation their difference is pending successful controls, never a failure fraction. |
| `omi_soniox_wire_ledger_association_lost_total{mode}` | One irreversible association-loss event per socket, including ambiguous acks or failed transport writes; never one per later ack. Ordinary teardown with missing acks is unverified, not a new loss event. |
| `omi_soniox_wire_ledger_sockets{mode,state="placeable\|uncertain\|association_lost"}` | Active socket occupancy. `uncertain` marks a reported PCM race. `association_lost` stays locked until a fresh transport. Close releases occupancy exactly once; late queued writes cannot re-enter it. Integrate uncertain/lost occupancy over time for socket-seconds of refused coverage. |
| `omi_soniox_wire_ledger_recoveries_total{mode}` | Reported uncertainty recovered with intact association. Association-lost sockets have no same-socket recovery. Fresh clocks start placeable; inspect idle/reconnect counts separately. |

Stop rollout on **any mismatch or association-lost delta > 0 pending diagnosis**,
any false known window, or unexplained missing-ack cohort growth. There
is zero tolerated mismatch percentage. Compare sent and settled units over intervals including drain; use the old clean/raced/missing_ack cohorts
to distinguish ordering from verification. Conserving actual PCM, candidate
refusals/known fraction, distinct and committed coverage, fallback occupancy and
independently inspected known placements are all required together. A lower
refusal rate alone is never success. Prior proven prefix windows stay valid;
new PCM on a locked socket loses known coverage through its remaining lifetime. Text and wire bytes remain intact.
The anomaly frequency and fleet coverage cost require these new cohorts; no
production-data reads or fleet-rate estimate are implied by synthetic tests.
There is no expected reduction in `wire=past` or
`total_audio_proc_ms` minus written PCM: ON retains every finalize frame and
provider-only padding. R12's finalize-suppression drift-collapse criterion is
superseded. No production cohort or enablement is established by local tests.

Soniox uses its compact send map for placement. The managed Soniox capture-axis
probe measures provider timing independently of placement. Mapped Modulate
control segments still contribute to `omi_audio_timeline_elapsed_validation_total`
by speech outcome using bounded raw VAD decisions.

V2 keeps every emitted provider segment as text. Intervals crossing a VAD
discontinuity, missing their owner, or arriving after owner closure are retained
as `audio_alignment=unplaced` on their proven send owner. If no owner is
provable, the current row is an explicit, counted degraded fallback. Their persisted
`start=end=-1` cannot resolve to a v2 audio span in released clients, which
seek by `start` alone. They are excluded from clip and speaker embedding work.
The v2 persistence drain retries uncommitted text with stable IDs and bounded
backoff. A successful owner write is excluded from later retries even if a
different owner or photo write fails in the same drain; photos retry separately.
After five failed v2 retries, each still-uncommitted segment moves once to
the legacy segment transaction with its original ID and SEND owner, at
`start=end=-1` and `audio_alignment=unplaced`. The fallback queue remains in
the session drain with an eight-second retry delay if that transaction is also
unavailable. The listen supervisor has a bounded shutdown drain, so this
in-memory queue cannot survive a process loss during a simultaneous legacy
store outage; a durable external dead-letter would be needed for that stronger
guarantee. No v2 marker or speaker clip is created by the fallback.
Mapped rows retain their accepted capture-run start for live merging; rows
across a skipped VAD gap stay separate so merging cannot invent a wider window.
The expected remaining speaker-recognition gap is the fraction of segments
without a proven capture window; production per-reason and per-provider counts
are still needed to size that gap before any v2 production flag change.

`AUDIO_TIMELINE_V2` admits **new eligible recordings only**: single-channel,
server-STT live capture on a fresh conversation. Existing sockets, resumed v1
conversations, multi-channel mixes, custom/BYOK STT, offline WAL sync and
manually merged rows always stay v1. The flag is read at the call boundary
(`config/audio_timeline.py`); flag off preserves v1 transcript coordinates and wire behavior.
Legacy storage additionally retains known private capture windows as described below.

One coordinate. A per-listen-socket integer capture sample cursor
(`utils/audio_timeline.CaptureTimeline`) owns the order of decoded PCM16 mono.
The first anchor is the first accepted decoded frame; a later anchor is set
only at a measured inter-arrival hiatus (both wall estimate and monotonic gap
beyond 2 s — a wall-clock step can never mint an hour of recorded audio).
`conversation.started_at` is pinned once, transactionally with the typed
`audio_timeline: {version: 2}` marker, to the wall projection of the first
accepted audio sample of that conversation (fenced in
`update_conversation_segments`: once pinned, stale `started_at` writes are
ignored). Only a conversation admitted as v2 from its first audio may pin:
a resumed row adopts its persisted `started_at` (datetime, number, or ISO
string) as a non-pinnable projection origin and never gains the marker; a
row whose `started_at` cannot be parsed is locked to legacy projection for
its lifetime. The first segment of a v2 conversation may therefore start
after 0.

Provider times. Every selected provider socket — initial fallback and
send-path failover — gets its own epoch translator created at callback
creation. Sockets record only sends the provider accepted (pre-roll spans
included through the VAD gate; the legacy direct socket still records sends
when VAD is disabled or fails to initialize; SafeDeepgram keepalives are never audio);
provider timestamps map through those spans to capture samples, then to the
wall axis, before `_enqueue_stt_segments`. A zero-duration provider point
inside an accepted send gets a one-sample capture window and a `recovered`
counter. Out-of-range, evicted, reversed and collapsed intervals retain
their transcript text at a zero-duration capture anchor with persisted
`audio_alignment: unplaced`; they carry no speaker-ID window and cannot
qualify for an audio-backed speaker prompt. `rejected` and `unplaced` count
these cases, with bounded reasons (`outside_accepted_sends`,
`evicted_interval`, `zero_length`, `collapsed_interval`). The clock never
clamps them onto a neighboring epoch. Straddling-generation segments still
follow the owner fence. Two *different* provider times never clamp onto
one capture sample: the send map's edge tolerance accepts a single endpoint
overshoot past a span end (the provider's tail buffering), but an interval
that would collapse to one point fails closed instead of fabricating a
zero-length segment at a span edge (the 2026-09-26 dev collapse). The
windowed TDT leg enforces the same rule at the source
(`WindowedParakeetSocket._materialize`): emitted positions are the honest
window-relative mapping, its emission boundary is snapshotted in the
socket's own stream seconds *before* the callback rewrites `start`/`end`
onto other clocks, and TDT timestamps at/beyond the posted window duration
or re-detections of already-emitted audio are dropped and counted in
`omi_stt_window_emission_drops_total` rather than emitted at a fabricated
position. The window replay ring uses that emitted anchor, mapped through
the provider epoch's accepted-send spans onto capture samples, as its trim
floor. It retains every later capture sample during an in-flight POST and
replays from the floor on failover; VAD-gated gaps do not move the provider
anchor onto the wrong capture position. A 90-second ring overrun fails the
window leg before accepting another chunk if un-emitted speech still needs
the space. The window socket's VAD speech spans are pruned with its POST
anchor; rapid VAD flicker coalesces adjacent spans within the 1,024-entry
bound while retaining every speech sample. Near the PCM buffer limit, a long
unfinished TDT tail at the context cap is forced out if an earlier tiny
segment would advance the anchor slower than one POST pace; earlier and normally
progressing windows keep their sentence boundary. Because VAD can admit fewer
provider seconds than the capture ring retains, the window also cuts a held
TDT tail when projected capture lag reaches two thirds of the 90-second ring.
The remaining third is headroom for another paced POST; it is not a guarantee
that a cut can advance the anchor. Empty responses provide no held tail to cut,
and very short text can make insufficient progress. A stalled leg still fails
over before replay audio is evicted, with its own bounded reason
`replay_ring_overflow`: replay lag is session-local, so it is neither
`capacity_full` nor provider-health evidence. `capacity_full` fallback logs
carry a bounded `subtype` identifying PCM buffer, admission, or queue-timeout
capacity without adding a metric label.

When no admitted speech is awaiting an answer, the ring retains **15 seconds**
of recent VAD-negative capture before trimming settled silence. This is the
full default streaming replay horizon, rather than the 300 ms VAD pre-roll,
and preserves a generous recent margin for VAD misses. Silence alone cannot
fill the 90-second window ring. A fresh 40 ms blip after a full silence ring
previously admitted 280 ms with pre-roll and failed on the next packet,
before the 12-second first-text deadline (armed on speech send) was due.

Managed window sessions retain the original VAD end-of-speech POST and
1.5-second provider-silence / 2-second wall-idle paths for ordinary utterances
with **at least one second of unresolved VAD-admitted speech**. This uses the
existing startup short-episode boundary, excluding retained answered-empty
context: a prior answered clip cannot make a new blip eligible. Pause POSTs
keep sentence anchoring; an empty managed idle answer also keeps its anchor,
PCM and exact replay so a mid-utterance decode can recover with more context.
The first-text rescue remains 12 seconds from the episode's first speech;
there is no new forced-POST timer or POST-relative deadline extension.

Short fragments below that boundary bypass the ordinary pause/idle
paths and wait for **5 seconds of trailing capture silence** before their
stranded flush. This exceeds ordinary 1.5–4 second pauses and leaves seven
seconds of the startup budget for pacing and the POST. If speech resumes
before selection, it stays in the same sentence-anchored context. Direct
socket callers retain their explicit finalize, idle and close behavior.
An ordinary utterance that remains unresolved after those earlier POSTs can
still use the existing long-silence accounting path; restoring cadence does
not remove its answered-empty replay retention.

A stranded clip shorter than 1.5 seconds receives zero padding for its POST;
timestamp validation, embeddings and replay still use its original duration
and PCM. A successful **empty** answer advances only pending-speech accounting,
not the POST or emitted-text anchor. Its PCM remains in TDT context for later
speech, and its capture audio remains in fallback replay until the normal
90-second capture age expires it. Answered-empty TDT context expires
conservatively 90 capture seconds after the answer, preventing repeated noisy
blips from growing the PCM buffer indefinitely. A short pause does not authorize
any of these transitions. No unposted speech floor is discarded.

Replay retention and pending capacity have separate sample boundaries, both
mapped through the provider epoch's accepted-send spans. Answered history can
age out while new speech is pending, but no unresolved sample can be evicted
to make room. Ring-pressure cuts use the pending span, excluding retained
answered history. A stalled POST still fails through the existing replay path,
and a late answer from the dead leg emits nothing. The 12-second deadline and
four-POST empty-streak limits still rescue real speech, even after an empty
stranded answer. Only a fully answered, quiet episode of **less than one second
of VAD-admitted provider audio** retires its startup timer and empty streak.
This one-second bound is conservative relative to the observed 280ms blip:
pre-roll counts as admitted audio, and no unresolved or in-flight fragment is
exempted regardless of size. The cancellation allowance is additionally bounded
by **three seconds of
unique VAD-admitted speech answered empty since the last emitted text**. Empty
POSTs with overlapping context count each admitted sample once. Neither a
cancelled timer, a new episode, long silence nor context aging resets this
budget. At or above three seconds, keep the current episode's deadline and
empty streak; subsequent short episodes cannot renew it. Only actual emitted
text resets the budget; parsed text held for sentence anchoring does not.
Three seconds permits isolated 280ms admissions but rescues several short
real utterances: eleven such blips (3.08s), four 760ms episodes (3.04s), or
five 600ms episodes (exactly 3s). No PCM, POST anchor or replay boundary changes
in this transition. Speech resuming while a POST is in flight remains protected.

On later speech, a new deadline starts immediately on admission rather than
waiting to cross a floor. The existing first-text histogram continues to
measure from the **session's first VAD speech**, including prior answered
blips and quiet intervals, so its bake baseline retains the original semantics.
`first_text_deadline` fallback logs carry `vad_admitted_seconds` (lifetime),
`posts`, `empty_posts`, `answered_empty_stranded_flushes`,
`seconds_since_first_speech` (original admission), `episode_admitted_seconds`,
`seconds_since_deadline_speech` (active budget), and
`answered_empty_admitted_seconds` (the cumulative cancellation allowance).
`posts` counts starts since the current anchor, including an in-flight call;
`empty_posts` counts completed empty answers. These are not lifetime POST counts.
The legacy `first_text_deadline` reason also covers armed progress episodes,
so `seconds_since_first_speech` can exceed the current 12-second budget.
The immutable snapshot is
taken before pump cancellation and carried through the existing replay hop.
Seconds are bounded to 86,400 and counts to 1,000,000; non-finite seconds use
`-1`. All values are log fields only, never customer content or metric labels.

A stranded flush is one-shot for each silence period, re-armed only by new VAD
speech. Thus the additional flush rate is bounded by one per blip plus at least
five seconds of capture silence, as well as the existing wall POST pacing.
`omi_stt_window_stranded_flushes_total{outcome}` counts `performed`,
`answered_empty`, and `answered_text`; answers describe parsed server output,
not necessarily emitted text. `settled_unplaced` is additive, not a fourth
exclusive result: it also counts an `answered_text` flush whose text was only
unplaceable, so do not sum it with the answer outcomes. These fixed values have no user/session
labels. A failed/cancelled attempt has no answer increment. Retained empty
history and its context-expiry endpoints remain bounded by the capture horizon.

Replay-cut diagnostics count coalesced requests
(`omi_stt_window_replay_cut_requests_total`), forced tails actually emitted with
replay-anchor progress (`omi_stt_window_replay_cut_performed_total`), and skipped
or deferred attempts (`omi_stt_window_replay_cut_skipped_total{reason}`). The
fixed reasons are `post_in_flight`, `post_pacing`, `no_text_yet`, `no_held_tail`,
and `other` (for example, unusable timestamps). A request can be deferred and
subsequently performed; these counters are not mutually exclusive outcomes.
An already pending request is not counted again for each capture chunk. A
natural sentence/idle emission is `no_held_tail`, rather than a pressure cut.

Before `replay_ring_overflow` cancels the pump, listen snapshots numeric state and
carries it onto the existing recovered fallback event: `un_emitted_capture_seconds`
(projected protected capture span including the unsent overflow chunk),
`vad_admitted_seconds` (accepted VAD output in the existing ring, including
hangover, excluding gated gaps and the unsent chunk), `seconds_since_text`
(monotonic wall time, `-1` before any text), `posts_since_anchor`,
`empty_posts_since_anchor`, `post_in_flight`, `empty_streak`, `cut_pending`, and
`pacing_wait`. POST counts include head-recovery requests and reset only when
the emitted replay anchor advances, not when an empty result slides the POST
anchor. Empty streak continues diagnostically after first text, while its
failover limit remains startup-only. Log seconds are capped at 86,400 and
counts at 1,000,000; these values never become metric labels. No transcript,
audio, user or session identifier is recorded by these diagnostics.

`has_untranscribed_speech()` checks startup speech or VAD spans remaining after
the current POST anchor; it does not mean the audio has never been posted, nor
is it a ledger of every capture sample retained behind an empty-result slide.
An answered-empty POST is not proof that admitted audio contains no words:
TDT can return empty on a mid-utterance start. A long-silence stranded answer
therefore settles capacity without eagerly discarding its context or replay
copy. A stranded answer whose text lies only past the fragment's real duration
(inside the added silence envelope) settles the same way, counted as
`omi_stt_window_stranded_flushes_total{outcome="settled_unplaced"}`; otherwise
its anchor would wait for a repost no quiet span selects and overflow the
ring (`PARAKEET_WINDOW_STRANDED_DRIFT_SETTLE_ENABLED`, default on, is the kill
switch). Other empty context-cap slides retain their existing pending-speech
protection. Retaining replay gives the replacement leg an opportunity to recover
words that Parakeet never emitted.

A non-window replacement leg (Soniox, Modulate) tracks the same obligation by
VAD speech end versus the capture end of its placed text. When the ring would
overflow, capture older than the ring horizon settles like an answered-empty
window, instead of failing over, only if the leg is serving, the provider owes
no output (`has_pending_provider_output()`: no Soniox non-final or unflushed
token, no buffered Modulate partial), and the last speech or replayed send
before the horizon is at least 15 s old. Speech inside the horizon stays pending.
Kill switch `LISTEN_NONWINDOW_REPLAY_SETTLE_ENABLED` (default on); counter
`omi_stt_nonwindow_replay_settles_total{provider}`. On a Soniox leg, final
text also accounts every tracked speech send older than that 15 s grace,
whether or not the text was placed on the capture axis, so a provider that is
actively transcribing does not overflow the ring
(`LISTEN_NONWINDOW_EMITTED_TEXT_ACCOUNTING_ENABLED`, default on). A provider
that left the session only for `replay_ring_overflow` is excluded from that
one replacement selection and re-admitted once a successor is adopted
(`LISTEN_SESSION_LOCAL_EXCLUSION_RELEASE_ENABLED`, default on; counter
`omi_stt_session_local_exclusion_releases_total{provider}`). A selection hop
whose origin route was never dialed names its skip as the fallback `reason`
(`session_excluded|recovery_budget|circuit_open|capacity_full|policy|unconfigured|last_resort`)
instead of `connection_lost`, and an exhausted chain logs
`live_stt_chain_exhausted origin= reason= skips=family:cause,...`. Its overflow diagnostics add
`leg=nonwindow speech_unemitted_seconds text_segments placed_text_segments
provider_output_pending`. A `connection_lost` fallback log line from a Soniox or
Modulate socket also carries a bounded transport `cause`
(`remote_close_normal|remote_close_error|keepalive_timeout|abnormal_close|clean_eof|reset|timeout|tls|dns|other`),
log-only, including selection hops whose rejected leg died untyped. Ownership of recent
capture ranges is retained as coalesced same-conversation *runs* for 120 s of
capture time (a hard run cap is a pathological bound, not the working limit),
so a provider final trailing its audio by tens of seconds still resolves its
owner; a sample older than the oldest retained run fails closed (retention
may have trimmed the run and every boundary that contradicts the surviving
conversation), and the single-conversation fail-open applies only between
retained runs inside that horizon. A late batch whose owning conversation is
still `in_progress` is
persisted to that row (persist-only: no client delivery, realtime
integrations, onboarding or translation — the session's current conversation
owns the live socket, and the late row's finalization owns its
post-processing); a terminal or processing owner is fenced out and counted.
Diarization accounting (`Diarization Completed`) covers both persistence
modes. Deepgram's SDK delivers transcripts on its own thread; the receiver's
callbacks hop onto the listen event loop before touching timeline or send-map
state (`_run_on_listen_loop`), so all capture-clock mutation stays
single-threaded. The deferred callback runs on its own copy of the segment
list; a failure inside it is counted in `omi_audio_timeline_segments_total`
as `rejected` (with one bounded log line — exception type and segment count
only) instead of dying as a bare asyncio callback error.

Wire. The listen→pusher opt-in is the bounded `audio_timeline=2` WebSocket
query parameter on `/v1/trigger/listen`; a capable pusher answers with the
pusher→listen acknowledgment opcode **202** (`{"type":"audio_timeline_ack",
"version":2}`) before any v2 audio. An old pusher ignores the unknown query
key and stays silent: the bounded 4 s ack timeout then leaves the negotiated
socket *uncertain* — it accepted the query but cannot prove span framing. A
new session discards it: the uncertain socket is closed (a close failure
leaves the session disconnected rather than downgrading on it), a replacement
connects without the `audio_timeline` query, and only that plain v1 socket
receives the buffered runs — so fallback storage is spanless by construction,
and the replacement rebinds the conversation before its first audio. If no
replacement can be established the session stays disconnected and the buffer
is retained for a later attempt. The ack is required again on every
reconnect; if it is missing mid-recording after v2 already ran active, the
recording continues, transcripts and
finalization keep flowing, but audio is withheld (a coverage gap) and
audio-linked features are withheld for the gap — the recording is never
terminated and never silently downgraded. The suspended session keeps
reading that same socket: a late ACK that passes the identical wire
validation on the still-installed socket lifts the suspension and flushes
the retained runs with their pinned positions, while a malformed,
unsupported-version, or foreign-socket ACK is ignored. Opcode 101 keeps its
12-byte header
(`opcode | float64 timestamp | PCM`): the timestamp is the projected start of
the run's first sample, retained per buffered run (with its conversation
binding) from acceptance through replays and reconnects. Buffered runs are
flushed as one 101 frame per contiguous same-conversation group; a projected
gap larger than 1 ms between runs (a client stall that minted a capture
anchor, or withheld-then-resumed audio) splits the group so the stored bytes
never erase the gap while the header claims the first run's position. Opcode
103 is emitted ahead of each conversation boundary so the pusher flushes
rather than concatenating across rollovers. The announcement is socket-local:
every newly installed socket — including each replacement after a reconnect —
rebinds the current conversation before its first 101, so audio buffered
across a same-conversation reconnect keeps its binding instead of waiting for
a new conversation boundary.

The dev qualification probe sends the same 17-word release fixture eight
times (136 expected words) at the fixture's 100 ms PCM cadence, then
near-silence while finalization completes. The paced send takes about 39 s;
the terminal readback allows 240 s within the five-minute probe token lifetime.
The base probe checks that the completed client conversation contains the
fixture phrase and has at least four passes' words (68), while bounding that one
conversation to at most 120% of all eight sends. Late STT flushes can land in
a rollover generation; the observed client conversation held about six passes
in run 35583992730, leaving two passes of headroom at this lower bound. The
136 words remain a diagnostic total sent. Its receipt and CI status line
report the observed and expected counts and the failure stage without text.
Candidate-pod attribution is checked after terminal readback even if the
durable fixture phrase is missing, so a transcript mismatch still reports
whether the candidate Pusher handled the finalization handoff. Passing still
requires both candidate attribution and the durable transcript checks.
Its separate opt-in alignment scenario sends the fixture twice (34 expected
words), with delivered silence and an inter-arrival gap between sends. The
shadow pass uses the first stored chunk as its time origin; its result records
the scalar difference between that origin and `conversation.started_at` so a
text-estimated remap shift can be checked against the capture clock. The two
offsets should have opposite signs when the live and stored audio clocks
refer to the same samples; the result also exposes the v2 marker verdict.
The shadow annotation remap verifies each target's text against its live source,
or an exact sequential text partition, before carrying speaker receipts and
summary references. Sequential filler is unresolved even when its time overlaps.

Storage. v2 audio runs compare against the last accepted run's end with 1 ms
tolerance: a positive discontinuity flushes the partial 60 s chunk and closes
the pending per-conversation batch (never concatenating across a gap or
inside a batch), exact replays are ignored, partial overlaps are trimmed
after verifying the retained bytes, and conflicting bytes for an accepted
range fail closed. An overlap reaching past the live buffer is verified
against a bounded digest ledger of uploaded runs (`(start, end, sha256)` per
contiguous batch, recorded only after the batch's GCS upload succeeds — a
chunk evicted by the bounded queue or a batch dropped after exhausting its
retries leaves no entry); a range that can be neither byte-compared nor
digest-matched is a conflict — counted in
`omi_audio_timeline_replay_conflicts_total`, the unverified overlap is never
stored, and the frame's bytes past the accepted end continue the run from
that end so no new tail is lost. A failed upload retries on a later
process-interval tick (never in the same loop turn), keeping its batch
order in the ready lane; during shutdown the retry gate is skipped so the
drain stays bounded. Chunk
queues carry the authoritative PCM sample count; uploads stamp span metadata
(`v2_start`, `v2_samples`, `v2_sample_rate`) on the blob and refuse to
overwrite a colliding 3-decimal filename: identity is a SHA-256 of the
plaintext payload compared against the existing blob (decrypted first for
enhanced protection, whose ciphertext length can never prove or disprove a
retry), so an identical retry is an idempotent no-op and equal-size
conflicting content — or an existence probe or download that errors — fails
closed. Listing rehydrates spans; grouping splits
at actual uncovered ends or overlaps; `AudioFile.chunk_spans` exposes
validated contiguous coverage (absent on legacy files) and joins the artifact
fingerprint.

Ambiguous sends are reconciled before replay only on a negotiated
audio-timeline socket. A run's identity fields are fixed into an envelope —
resolved conversation, exact opcode-101 header timestamp, PCM and projected
start — before its first send attempt; the only mutation it ever undergoes
is trimming a verified committed prefix, it is not a literally frozen value.
On a socket whose pusher acknowledged the timeline, a send that raises
(including cancellation) marks only that envelope uncertain; it is replayed
verbatim, in order, and is never recombined with newer audio or retimed, so
the legacy header arithmetic stays identical for unambiguous sends. On a
legacy socket the same failure discards only that attempted envelope — its
bytes are counted once in
`omi_listen_pusher_audio_discarded_bytes_total{reason="legacy_uncertain_send"}`
and it is never retained or replayed; envelopes never attempted (a failed
conversation announcement or a later 101 in the same flush) stay retained
normally. Legacy spanless storage carries zero replay inference:
`storage.reconcile_audio_chunk_prefix` returns no proof and performs no
listing, existence, or download I/O when `require_spans=False`, so a
legacy retry behaves like the literal main uploader and streams its payload
verbatim — including an overwrite at the same 3-decimal filename key.
Before a spans resend, the producer verifies how many leading
bytes are already committed through `storage.reconcile_audio_chunk_prefix`
(a bounded plaintext compare that decrypts enhanced-protection objects
first): it walks adjacent committed spans across rebatching while every
overlapping PCM byte is compared. Verified bytes are
skipped and the retained tail keeps its
position shifted by exactly the trimmed samples; on the negotiated span
path, unverifiable or raced evidence resends the whole envelope verbatim —
zero proof is never permission to discard, so a concurrent commit landing
after a zero-proof span query can still double-store. The uploader runs the
same reconciliation independently for span-bearing uploads, so a rebatch or
a replayed `A+B` resend stores only the genuinely new tail; span objects
are written create-only
(`if_generation_match=0`) with precondition races re-reconciled within
bounded attempts and refuse existence/content collisions, while legacy
writes are not atomic and never probe. The storage helper itself takes no
span or upload argument: it performs no listing, existence, or download I/O
when `require_spans=False`, so spanless calls return zero proof
unconditionally. Only on the negotiated span path does the stable timestamp
plus verified payload act as bounded occurrence identity, not a universal
producer id: a resend whose only plausible covering span evidence is
unreadable, unpinned, or ambiguous cannot be proven and can still
double-store; spanless legacy payloads carry no such identity and stream
verbatim, overwriting at the same key like the literal main uploader.

Consumers. `segment_wall_window` / `covered_window` / `coverage_outcome`
(`utils/audio_timeline.py`) are the one coordinate conversion and the
metadata-backed coverage check with the outcome vocabulary
`covered|missing|pending_upload|no_audio|unsupported` (counted in
`omi_audio_timeline_*` counters at bounded reconciliation points; labels
never carry UID, conversation id or content). Clips, speaker-tag prompt
selection and speaker-sample extraction serve v2 conversations only from
validated span coverage; a v1-only chunk list is a candidate, never proof.
Playback parts stay one contiguous span per part (grouping splits at every
real gap), preserving the released clients' strict-seek arithmetic.

#### Span-bearing storage decoupled from v2 text

Span-bearing private-cloud storage is always admitted for eligible sessions —
single-channel server-STT — **without** adopting v2 text projection. The former
storage flag graduated on 2026-10-20, including dev. The
listen side sends the existing `audio_timeline=2` capability and honors
projected `101` starts only after the pusher acknowledges; before an ack the
session keeps legacy byte semantics and never claims spans it cannot prove.
Ack loss mid-recording uses the same suspend/withhold/resume lane as v2: the
buffered run keeps its projected position until a capable socket returns, and
text delivery is unaffected. On the pusher the negotiated protocol is the only
signal — an unnegotiated legacy socket never acquires spans — so a spans session's chunks carry `v2_start`/`v2_samples`/
`v2_sample_rate` blob metadata and `AudioFile.chunk_spans` exactly as v2
chunks do; `omi_audio_timeline_chunks_written_total{reason="with_spans"|
"without_spans"}` counts each successful upload completion — a completion
denominator, not a unique-object count, since an idempotent retry can
complete the same stored object more than once. Provider
text keeps the clock-only path end to end: provider-native `start`/`end`,
the private `audio_capture_start`/`audio_capture_end` window, and no
`audio_timeline` marker or `started_at` pin. v2 and spans are independent
admissions; `AUDIO_TIMELINE_V2` on implies nothing about the spans flag and
vice versa. For a storage-only rollout `AUDIO_TIMELINE_V2` must stay false:
only then does the text path keep legacy provider-native semantics. The
admission mode a session took is pinned for that recording's life, so
mid-recording flag flips never retcon stored or projected audio.

#### Trusted capture-span placement and live speaker resolution

Speaker span resolution is unconditional per DEC-PRD-004 (2026-10-20),
independent of the storage flag. `audio_placement.locate(..., capture_spans=True)` is a
pure function that returns the trusted reason `capture_span` only when every
link holds: the contributor is not sync-scoped, the text window is union-
covered by mapped segments, `audio_capture_start`/`audio_capture_end` are
complete, finite and ordered, the implied capture window agrees with the
segments' own offsets/durations within the strict 1 ms coverage tolerance,
and the stored span manifest proves the whole capture interval. Manifest
caveat: the entire `audio_files` manifest must pass the v2 validator — every
chunk needs a finite span paired with its timestamp — before any capture
window is trusted, and the window itself must be fully span-covered. A mixed
manifest where some objects carry spans and some do not, a spanless legacy
object, a coverage hiatus, or a capture window straddling an uncovered gap all
refuse with `untrusted_clock`; nothing is ever synthesized from arrival
timestamps. This deliberately leaves some real mixed recordings unavailable.
Sync scopes keep their `sync` reason and the v2 marker still wins wherever it
exists, so span-bearing mixed live+sync conversations resolve.

Within the per-window speaker cohort, `SPEAKER_SYNC_STORE_ENABLED` and
`SPEAKER_BATCH_STORE_ENABLED` default on. For overlapping-store `untrusted_clock`
refusals, `sync:` unit windows use only sync objects. A `final:batch:` unit scope
alone cannot identify a clock: record-origin WAL uploads also use that prefix.
CPU admission records optional `WorkItem.timing_store` (`sync` for built-in WAL
decoding, `batch` for homogeneous `.batch.enc` / `.batch.bin` custody references).
Projection copies it into storage-only `provider_speaker.timing_store`, alongside
the original unit scope/id/provider. Both survive conversation re-scoping.
Stamped batch windows use only the named store; unknown sources and unstamped
history stay refused. Generic staged `audio_uri` values do not prove a store,
so no historical reads or backfill are added. Public JSON excludes the marker.
Each switch accepts false/0/off/no: the sync switch controls native `sync:`
windows, and the batch switch controls `final:batch:` windows on either store.
Proof, decoded coverage and embedding clip assembly all use the selected store;
an uncovered window never borrows the other store's audio.

A span overlap is not union coverage. When two separate `chunk_spans` entries
intersect — nested, identical, or chained across more than two — their
intersection names audio that could have come from either stored object, and
choosing one silently could crop the wrong PCM. `prepare_audio_coverage`
indexes each manifest once into validated merged coverage plus merged
ambiguity intervals, and `locate` refuses any requested window touching an
ambiguity interval — `uncovered_audio` on the v2 path, `untrusted_clock` on
the capture-span or saved-sync path — while windows fully outside it still
place. There is no source-equivalence exception: every cross-entry overlap is
treated conservatively, including byte-identical ranges, and adjacent
half-open runs keep the ordinary 1 ms coverage tolerance. Because the refusal
lives in the shared gate it protects speaker resolution and clip extraction
alike.

Sync provenance is stamped, never inferred. When resolution rewrites a
`sync:`-scoped segment onto its own `conversation:` scope it first records a
private `audio_source` marker — `{'type':'sync','start','end'}` with absolute
endpoints — which persists like the capture fields: absent from JSON dumps,
generated client schemas, client projections and integration redaction. A
later run trusts that marker exactly like a `sync:` scope only while its
endpoints still equal the segment's position on the conversation origin
within the 1 ms tolerance: a merged donor re-based onto the survivor clock
keeps its absolute endpoints and still validates, while retimed, malformed or
non-sync markers — and live capture fields alone — carry no weight. Ordinary
text merges keep the marker only when both sides hold valid sync sources on
the same clock offset whose endpoints match each segment's own duration,
with contiguous or overlapping absolute windows; a one-sided, inconsistent
or gapped merge clears it rather than lending one side's proof to the other.
The marker's reach is strictly additive: it is only ever stamped while a live
`sync:` scope is visible, so rows resolved before it existed carry none —
nothing back-fills or re-infers them. After cache loss a resolved segment
that also carries live capture fields may rebuild its embedding under the
verified sync placement only while the marker validates against the current
origin and the segment stays placed, finite and ordered — retimed, malformed,
non-sync and genuinely capture-derived histories still refuse. Nor does the
marker prove
the bytes there belong to one upload: a manifest whose spans overlap the
saved window still refuses.

Conversation speaker resolution embeds every
non-Omi embeddable segment only from a `locate()` window — sync, v2, or
trusted capture span — and refuses before the first diarizer call if any
required segment is unplaceable. Placement cost is paid once per
conversation, not per segment: the stage builds one `PreparedAudioCoverage`
index (validated union coverage plus the ambiguity intervals above) and each
`locate` call probes it with bisect instead of rescanning the manifest.
The manifest is counted before serialization: one entry per file plus the
larger of its `chunk_spans`/`chunk_timestamps` lengths. A manifest above
`MAX_PLACEMENT_SPANS` (10 000) remains unvalidated. Coverage preparation
checks the stage deadline per file, per span, and around sorting and sweeping;
any exceeded bound yields an unvalidated index, never a partial one.
Preparation and per-segment placement share the stage
deadline, so an unfinished preparation or placement fails closed as
unavailable before any provider call rather than trusting a partial
placement. Capture-derived embeddings are cached under
keys prefixed `capture-span:` while sync, v2 and legacy-compatible entries
keep the bare segment id; the cache holds at most one selected key per
segment because stale keys are pruned against the current selection, so a
segment never carries a legacy key and a capture key simultaneously. The v1
cache format stays readable, existing bare-id entries on own/legacy scopes
are reused without re-embedding, and a shifted capture endpoint re-embeds
only the affected entry. One nuance: when an own- or legacy-scope segment is
newly placed on the capture clock but already holds a duration-matching bare
entry — output this stage itself wrote under an earlier resolution — that
entry is reused as cached compatibility rather than treated as a capture-
sourced embed; live scopes never get that reuse.
Before the first diarizer call the consumer takes one bounded actual blob
inventory — after placement, before any embedding or cache upload — and
proves it end to end: every listed object must carry a positive generation
and correspond to a manifest timestamp/span pair in strict whole-manifest
correspondence (including objects outside the requested windows — a
conservative refusal that accepts an availability cost). The reader then proves
each pending trusted window separately. Only objects whose declared extent could
intersect that window are downloaded, sharing the existing 32-download, 64 MiB,
30-second budget. Unknown Opus durations remain unbounded until decoded; the next
filename is never treated as proof of an object's end. Downloads pin the listed
generation. Declared spans must agree with decoded duration, while coverage uses
the actual sample extent. Missing bytes, decode failure, overlapping extents or a
coverage hole abstain that window. Other independently proven windows remain usable,
including cached PCM proven before a later window exhausts the I/O budget. Refused
windows cannot borrow a neighbouring vector or identity. If none is proven, the
read refuses as `unverified_inventory`/`unaligned_audio` before embedding/cache upload.
Malformed inventory/manifest entries, missing generation and whole-manifest
count/pair contradictions still refuse globally. A generation change fails the
pinned fetch rather than substituting replacement PCM.
`omi_audio_placement_total{reason=...}` counts each `locate` per attempt, and
`omi_conversation_speaker_resolution_reasons_total{outcome,reason}` breaks
each stage outcome down by `capture_span|sync|v2|mixed|cached|none`
or the first refusal reason.

With the consumer ON, clip selection is strictly additive: compute the exact
legacy midpoint-chunk clip first from the invocation's generation-pinned decoded
cache. If it contains at least one second of verified PCM, embed those same bytes
with the existing cuts, duration and cache key. A cache miss cannot replace that
evidence with a longer clip. Only otherwise try adjacent-chunk assembly from the
same cache. Recovery cuts inward on each half-open sample grid, snaps only
floating arithmetic roundoff, and caps all pieces together at 240,000 samples
(15 seconds at 16 kHz). Only a leading or trailing missing edge of at most the
existing 1 ms coverage tolerance may be trimmed; at least one second of PCM
must remain. Assembly refuses internal gaps beyond 1 microsecond wall-axis
roundoff, without padding or interpolation. A gap outside an embeddable base
subclip does not withdraw that subclip. Live, sync and v2 placements share this
policy after inventory admission.
Existing embedding/cache formats, keys and download/time/embedding caps stay intact.

Batch projection retains provider timestamp precision through word grouping and
clips the validator's permitted EOF overrun to the actual admitted PCM duration.
Every validated word is retained. Zero-duration words, including words wholly
inside the permitted EOF overrun, remain isolated anonymous point segments;
grouping cannot lend them a neighbouring voice or fabricate positive duration.
It does not round these sample-backed clocks to legacy centiseconds: that rounding
can put a segment 5 ms beyond EOF while coverage tolerates only 1 ms. The sync
playback uploader stamps exact input sample count/rate/start on every new Opus
rendition, independently of archive routing admission. The existing Opus header
retains original PCM length, so partial final frames do not claim padded audio.
Bucket routing, retention, sync consent and archive rollout remain under their
existing controls. This is forward processing; it schedules no historical reprocess.

For `outcome="no_embeddings"`, `reason` is exactly one of `all_short`, `no_eligible`,
`chunk_boundary`, `clip_too_short`, `embed_failed`, `budget`, `max_embeddings`,
`invalid_vector`, `missing_vector`, or `no_clip`. Primary precedence is no eligible
IDs/speakers, all short eligible speech, invalid vectors, budget/cap, embedding
failures, chunk boundary, short clip, missing keyed vector, then no clip. The existing
one-per-run anonymous log includes `reason`, `stop`, `embeddable`, `pending`,
`cache_hits`, `new_embeddings`, `valid_vectors`, `clip_skips`, `embed_failures`, and
numeric eligible/short/speech/ID/speaker/attempt/vector/stale counts for mixed causes.
No transcript, path, cache key, provider error body or user identifier is logged.
Reason labels measure processing outcomes, not unique conversations or voice accuracy.
Invalid cached vectors are counted but retain the existing cache policy.

The consumer flag and legacy arithmetic have been removed. Rollback requires
reverting DEC-PRD-004. The independent switches still apply:
`CONVERSATION_SPEAKER_RESOLUTION_ENABLED=false` disables the stage entirely,
`LIVE_SPEAKER_CAPTURE_CLOCK=false` stops new capture windows being written.
Eligible new sessions always negotiate span storage; rollback requires reverting
the graduation and redeploying listen.

Eligible listen/pusher sessions always negotiate span storage; processing
hosts use trusted placement unconditionally, including dev. Watch
`omi_audio_placement_total` for capture placements and refusal reasons.

#### Live speaker ID runs on the capture clock for every server-STT session

The clock itself is **not** flag-gated. Every single-channel server-STT
listen session runs the capture sample cursor, the per-provider-epoch
translators (rebuilt by `_rebuild_stt_socket_locked` on every mid-session
failover, including streams whose timestamps restart at zero) and the
capture-positioned `AudioRingBuffer`; `state.capture_timeline_v2` alone
admits the v2 persistence described above. With the flag off the translator
runs in clock-only mode: the non-passthrough callback still applies the
active VAD gate's `remap_segments` to provider timestamps exactly as
`make_stream_callback` did on main — the epoch translation only *attaches*
the private capture window without rewriting `start`/`end` — so
provider-native segment times, conversation ownership and the pusher wire
stay unchanged. Known windows also persist as private `audio_capture_start` and
`audio_capture_end` (absolute Unix seconds); unknown windows add no fields.
These fields are absent from generated client schemas and live/pusher frames.
Text absorption unions only overlapping or touching windows; gaps, missing windows
or partial sentence redistribution clear them without changing text or public times. With
the flag on, the send-map translation replaces the gate mapper; both never
apply. Introduction detection ("My name is …") runs on the merged segments in
clock-only mode exactly as without windows; only the duplicate embedding
enqueue is re-homed to the provider's raw segments, each carrying its capture
window — the live merge relabels merged turns with the absorbing segment id,
and the matcher's covered-audio subtraction already dedupes overlapping
re-sends. The capture-positioned `AudioRingBuffer` walks its per-write span
ledger on `extract`, so a clip window crossing a client stall returns the
audio on both sides of the gap, never the gap itself as audio. Multi-channel
and custom-STT sessions keep no capture clock. The counter `omi_live_audio_capture_windows_total{outcome="persisted|unavailable",reason="known_window|missing_window|merge_unavailable"}` observes committed legacy segment versions after text merging, not distinct segments or provider tokens; identity-only history rewrites are excluded. Existing provider-reject metrics explain missing mappings. Capture-window presence does not prove durable legacy chunk alignment: burst arrival and wall-clock jumps can still disagree with arrival-stamped chunks. Consumers must validate placement/coverage; no buffer-retention or v2 rollout change is part of this additive write.

`LIVE_SPEAKER_CAPTURE_CLOCK` (default on, read at the call boundary in
`config/audio_timeline.py`) is the runtime kill switch for this always-on
speaker path: a falsy value reverts both halves of the pair together — the
ring buffer returns to arrival-timestamped writes and clock-only segments
attach no capture window, disabling new private-window writes as well as capture-based matching,
without a deploy; already-stored windows remain. The v2 persistence and wire stay unchanged.
It only applies to legacy (clock-only)
sessions: while a session's v2 persistence is on, its speaker queries and
persisted offsets project capture samples onto the wall axis, so the ring
buffer stays capture-positioned even with the switch off (arrival spans under
capture-clock queries would mismatch every speaker window for the whole
recording, not just one buffer length). Flipping it mid-session can mismatch
the retained ring-buffer spans for up to the buffer's duration; it is an
emergency lever, not a toggle.

Live matching records bounded exits in `omi_speaker_id_match_exits_total` and evidence/decision logs.
Live query admission additionally records the following closed-label counters:

| Counter | Meaning and reading |
| --- | --- |
| `omi_speaker_id_budget_exits_total{cap="voice\|socket\|both"}` | One increment per denied reservation, classified exclusively at the same refill snapshot. Sum the three caps to recover `omi_speaker_id_match_exits_total{reason="embedding_budget"}`. `voice` means only the current voice allowance (12 initially, up to 18 after bounded recovery) blocked; `socket` means only the shared bucket blocked; `both` means both blocked. |
| `omi_speaker_id_embedding_attempts_total{outcome="reserved\|succeeded\|failed"}` | `reserved` counts synchronously spent voice attempts/socket tokens. `succeeded` means query extraction returned, even if matching subsequently rejects, loses authority, or becomes stale. `failed` means encoding/extraction raised or the caller was cancelled; a cancelled executor request may still finish remotely. Neither completion refunds budget. Completions can lag reservations. |
| `omi_speaker_id_budget_voices_total{cap="voice\|socket\|both"}` | First denial per admitted numeric voice per matcher generation, classified by its first cap. Provider scope changes of the same numeric voice do not reset the admission cap or incidence marker. Rollovers reset this marker, including for carried voices whose attempts remain spent. |
| `omi_speaker_id_budget_sockets_total{cap="voice\|socket\|both"}` | First denial per socket lifetime, classified by the first cap, including a voice-only denial. It counts sockets experiencing any budget denial, not exclusively sockets exhausting tokens; rollovers do not reset it. |
| `omi_speaker_id_rejector_demotions_total{action="deferred\|coalesced"}` | `deferred` counts newly created or converted proven-rejector pending entries placed behind ordinary work; `coalesced` counts provider updates absorbed into an existing pending rejector entry. Repeated queue inspection does not recount either. These measure scheduling opportunities, not comparisons or saved GPU calls. |
| `omi_speaker_id_rejector_tail_denials_total{reason="reserved_tail"}` | One otherwise-admissible reservation denied because a proven rejector would spend the last two socket tokens. No token or voice attempt is spent. Actual voice/socket exhaustion still uses the existing exclusive cap counters instead. |

Compare exit rates by cap to locate pressure. Compare summed exits with summed
voice/socket incidence over a long window to distinguish repeated blocked updates
from affected voices/sockets; these are incidence cohorts, not active gauges or
distinct-user counts. Each of the four original budget/extraction counters has exactly three preinitialized label values:
12 counter series per target, plus 12 Prometheus `_created` series. No UID, socket,
recording, conversation, generation, speaker, or provider scope is a metric label.

The first denied reservation for each voice/generation writes exactly one
`speaker_id_budget_first_block` metadata line with `uid`, `socket`, `recording`,
`conversation`, `generation`, numeric `speaker`, provider `scope`, spent `attempts`,
refilled `tokens`, successful `evidence_seconds`, available `pending_seconds`, and
exclusive `cap`. Later denials, including cap transitions, do not repeat the line.
UIDs occur only in this log; there is no transcript, PCM, or embedding payload.
The old per-update `speaker_id_exit reason=embedding_budget` log is suppressed;
its legacy metric continues to increment alongside the exclusive counter.

The live matcher queue holds at most 100 pending entries. Ordinary provider
updates remain separate and in exact FIFO arrival order; there is no untried,
near-owner, duration, or age-based priority. Queued work carries timing/identity metadata
and the enqueue-time matcher generation, never PCM or transcript text. The
existing per-voice lock serializes tasks, and at most 16 matcher tasks run.

Only a proven rejector is deferred behind all ordinary work, and its pending
updates coalesce with merged audio intervals and the latest segment ID. Three
completed comparison rounds in the current matcher generation must all clearly
reject every enrolled owner/person candidate. Each round requires the existing
five-second evidence floor; attempts, extraction failures, duplicate audio,
pending evidence and roster re-evaluations do not count as completed rounds.
Any non-clear completed result permanently prevents proof in that generation:
accepts, margin ambiguity, contention, invalid/empty comparisons and the whole
calibrated owner near band remain protected. Known manual authority also
prevents demotion. Current distances are rechecked, so profile re-evaluation
cannot leave a newly close voice in the rejector tail. Proof resets on rollover.
Coalescing never crosses generation, conversation or provider-scope fences;
each entry retains at most 128 disjoint intervals. Other voices use identical
per-update clip selection and initial-evidence cadence.
Deferred entries retain their earliest enqueue position. If current proof is
revoked by manual authority or profile re-evaluation, the pending entry returns
to that position among ordinary work; later arrivals cannot keep overtaking it.
The entry drops its pooled audio ranges and restores the latest provider update's
original start, end and duration, so ordinary clip selection uses only that latest
interval rather than the former rejector pool.

After the existing monotonic socket refill and actual cap checks, a proven
rejector cannot reserve with two or fewer tokens remaining. Those tokens remain
available to any ordinary voice, including a tried voice still building initial
evidence. This records `rejector_tail_reserved` in the bounded exit/diagnostic
reason vocabulary, separately from actual `embedding_budget` exhaustion. It
does not add tokens, refund failures, or create retries.
The approved cutoff applies to the fractional balance literally: a balance of
2.1 can spend one token and leave 1.1. It does not reserve two whole request
opportunities at every fractional balance; that would require a different cutoff.

Each dequeued update contributes its own audio interval to the existing pending
minimum-evidence accumulation. Successful queries subtract already-embedded
ranges, select at most ten seconds using the existing centered/chronological
policy, and clear pending metadata. Unselected leftovers do not create another
queue entry: only an ordinary provider update can drive another query. Duplicate
or overlapping updates cannot double-count successful evidence. Failures and
budget denials retain pending metadata, but introduce no autonomous retry.

This retains the restored scheduling/query cadence for all ordinary voices,
while preserving #21181 budget telemetry and all authority/stale-generation guards. The telemetry
names, labels, first-block semantics, and exclusive-cap/legacy-count equality
above remain compatible with owner-recognition diagnostics. The initial 12-attempt
voice allowance (with targeted recovery below), shared 16-token burst/refill of 240 per hour, acceptance thresholds,
margins, manual veto, and contention remain unchanged. Actual calls and latency
can differ for proven rejectors inside the same request ceiling. The new
counters add exactly three `_total` series (plus three `_created` series) using
closed labels and no UID, socket, conversation, scope or speaker labels.

Owner diagnostics keep their query/comparison, budget, progress/refusal and
stop hooks with this FIFO scheduler. Stop/checkpoint `pending_queue` samples
`queue.qsize()`: it counts pending entries, including separate ordinary updates
for the same voice and a collapsed entry per proven rejector/fence. Closed generation summaries stay frozen when stale queued
work is examined after a rollover.

The old `too_short` exit is three reasons: `segment_shorter_than_minimum`, `no_fresh_audio`, and
`window_shorter_than_minimum`. An attempt that spent an embedding but cannot publish because final
authority is unavailable records exactly one `authority_unavailable` exit, after applying known
receiving rejections/retractions. It does not fabricate an acoustic decision; short probes also retain
their separate reconnect-rejection accounting. A finished transcript records one `owner_recognition_outcome` log and
`omi_owner_recognition_conversations_total{surface,source,outcome}` from `process_conversation` after
every successful persist, including the free-tier terminal stores. Sync intake's completed status is
not a prior observation: the first enrichment counts, and a later pass counts only when that row had
not already been enriched or terminally stored. Reprocessing an already enriched conversation does not
increment again. Live accepts, rejects, ambiguous owner claims, and still-accumulating evidence increment
`omi_speaker_id_live_decisions_total{target,decision}`, and the `speaker_id_decision` line carries
`session` and `conversation`. A same-stream rollover counts mapped speakers on
`omi_live_speaker_rollover_total{carried,target}` before the matcher clears them; automatic mappings
are `carried=none` because only manual receipt decisions are copied.
Owner learning records `omi_speaker_tag_prompt_voice_samples_total`, including `stale_assignment`.
Automatic non-owner naming (voiceprints and introductions) requires `named_speaker_prompts_allowed`.
Live checks once per conversation (upgrade/downgrade observed at rotation/reconnect); sync/shadow
reuse one batch snapshot, even with zero prints. Processing/history check once per request.
Free users load only the owner print. Owner recognition, manual edits, rejection-only card answers,
same-stream receipt carry, and teaching from free manual tags remain available on every plan.
Owner teaching requires current receipt consent; a card grants teaching only to its exact generation.
Corrections retract intersecting owner contributions and rebuild from the base and remaining sources;
legacy provenance retracts at conversation granularity. Retries retain one contribution per conversation.
Owner and person publication fence source existence and generation; person publication rechecks consent.
Owner clip coordination uses `sync_executor`; history competes against all usable prints, including owner.

Provider segment IDs are normalized once at `TranscriptProcessor.enqueue`
admission: a raw segment arriving with a missing or empty `id` is minted a
uuid before the batch splits across the segment buffer, the capture-window
map, and the raw speaker-detection queue — shared raw identity is
established before the typed/raw fanout, so event construction can never
see a null `segment_id` (the live merge may still relabel a merged turn
with the absorbing segment's id, as described above). Matcher failures stay
privacy-safe: a `ValidationError` raised while building the wire event logs
only the model title plus the first structural error's `loc` and `type`
(`validation_model`/`validation_loc`/`validation_type`) — never input
values, field contents, or transcript text.
