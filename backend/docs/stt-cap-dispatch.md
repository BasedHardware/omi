# Transcription cap at provider dispatch

`STT_CAP_DISPATCH_ENFORCEMENT` is a default-off backend rollout switch. Its
approved activation is a small cohort and live only. The shared cohort/lane
scope below also applies when only ladder budget execution is enabled. Outside
that scope live behavior stays unchanged. Sync/batch allowance refusal instead
ships on by default under the kill switch described next.

## Offline allowance enforcement (default on)

`STT_CAP_OFFLINE_ENFORCEMENT` is a kill switch, default **true**. Sync v1/v2,
ordinary sync segments, language probes, confirmation retries and multilingual
recovery check the existing funded allowance before cloud spend. A denial uses
the existing encrypted cap-hold path, preserves raw intake and excludes held audio
from usage. A late multilingual denial is a custody outcome, not a provider error.
No allowance, pricing, entitlement or paid-through rule changes.

Batch vendor STT explicitly uses `lane=batch`, including its recheck after audio
inspection. GPU queue admission and every worker ASR microbatch/recovery require
backend allowance authorization even when the legacy batch readiness fence is
closed or batch is absent from the legacy lane/cohort selection. A refusal leaves
the lease/intent retryable without a provider-failure attempt. Immutable
admission-time `policy.provider_reason=byok` / provider-route BYOK snapshots remain
exempt from keyless rechecks; a request key never exempts an Omi-funded alternative.
Reviewers and valid paid-through accounts retain the existing resolver decision.
Offline admission uses non-provisioning subscription and desktop-trial lookups:
an allowance check must not create a default subscription or restore a missing
user root. Existing usage-publication erasure fences remain authoritative.

This audio-only predicate does **not** widen live listen, generic LLM/generated
processing or held-backlog consent. Existing holds outside the recovery cohort stay
in custody until their recovery scope is enabled.

Sync-origin (and pre-origin) holds created by this boundary recover under the same
boundary: while `STT_CAP_OFFLINE_ENFORCEMENT` is on, `recovery_admission_enabled`
admits lane `sync` for a cap-cohort owner even when `STT_CAP_DISPATCH_LANES` omits
`sync`. Before this, the live-only lane list stranded every sync hold, including
after the owner bought credits. Only recovery widens: intake, consent and
`execution_admission_enabled` still read the lane list, and recovery still needs
explicit owner consent, current allowance on the original lane and shared pacing.
A malformed lane list still denies this recovery, as it denies every lane; `sync`
itself need not be listed.

Held audio recovers only for an owner on an active paid plan (David, 2026-11-01).
`funded_processing.paid_owner` reads `get_user_valid_subscription(provision=False)`
on every decision and applies `is_paid_plan`; an unreadable entitlement fails
closed. It gates the recovery predicate (`cap_hold_recovery._scope`, so
`_selected_lane`, `recover_selected` and the worker's per-item scope check on every
lane), `processing_backlog.choose`, the worker `run` and the redrive sweep (which
visits only paid owners). A Free owner's holds stay held, untouched, on every lane;
a lapsed or downgraded owner parks at the next decision with choice and holds
intact. `snapshot` reports `capped` for a Free owner with waiting work, so
`POST /v1/users/processing-backlog/process` returns its existing 402 and clients
show Upgrade, while `budget_exhausted` still says whether the monthly limit was
actually reached. A Free skip counts as
`omi_held_content_recovery_skipped_total{outcome="not_paid"}` and a Free tap as
`omi_processing_backlog_choice_total{outcome="not_paid"}`; the recovery gate
excludes `not_paid`, which is intended.

Rollback for this recovery is `STT_CAP_RECOVERY_COHORT=pct:0` on every API/sync
recovery executor: it stops every recovery path (consent, worker, redrive,
selected manifests, provider dispatch) and leaves holds and consent in custody,
while the offline allowance cap keeps holding new sync audio. Do **not** use
`STT_CAP_OFFLINE_ENFORCEMENT=false` to roll this back: it also removes the
allowance cap on new sync audio from this boundary (sync admission selected by the
legacy lane list stays governed by that list).
PTT voice-message allowance enforcement is a separate follow-up.

Release owner: subscription session merges; deployment lead deploys. Offline
refusal ships at 100% on the first approved release, independently of the existing
`rollout_cohorts/stt-cap-dispatch` ramp. No new default-off cohort is introduced.
Keep live cohort/lane configuration unchanged. Deploy the same switch value to
sync/API policy hosts and GPU workers so both queued and per-microbatch checks agree.

Rollback: set `STT_CAP_OFFLINE_ENFORCEMENT=false` on those hosts and drain the
previous revision. This restores the prior lane/cohort behavior; legacy-selected
admission remains enforced. Preserve all holds/receipts and keep custody cleanup
running. Accepted in-flight work may finish. This is a configuration plan, not a
production change made by the implementation PR.

Watch `omi_stt_cap_dispatch_decisions_total{path,outcome,reason}`. The closed paths
are `sync_v1`, `sync_v2`, `sync_segment`, `sync_language_probe`, `sync_empty_retry`,
`sync_multilingual`, `batch_gpu`, `batch_intake`, `batch_provider`,
`batch_speech_redrive`, and `batch_quarantine`. Outcomes are `allowed|held`;
reasons are `scope_disabled`, `consent_denied`, `allowance_exhausted`, `budget_exhausted`,
`allowance_unavailable`, `access_denied`, `server_text_off`, `entitled`, and `byok`. These count
boundary decisions, not unique uploads, saved dollars or additional usage.
No owner, session, content or raw error labels are accepted.

At the first release, the lead checks a complete 15-minute post-revision window:
held decisions should be visible per exercised path; a capped synthetic canary
must make zero provider calls; entitled/BYOK canaries must still complete.
Watch the held/decision ratio, existing `omi_stt_cap_provider_audio_seconds_total`,
sync/provider errors and queue age against the preceding comparable window.
Unexpected entitlement denials, lost custody, a stuck funded backlog or elevated
errors trigger rollback and investigation before the release is accepted.

## Owners without server text

The `no-server-text` cohort names owners whose sound no recogniser may get: neither our own models nor another
company's, live, from an upload, on a retry or from the queue. It defaults to empty and is independent of the
enforcement switches, the plan, minutes and own keys. `utils/stt/server_text.py` reads the whole list about once a
minute per process and keeps the last good answer; the Go queue reads the owner's membership with each claim. The
sound itself is kept:

| Sound | What happens |
|---|---|
| Upload | `POST /v2/sync-local-files` answers the capacity pause (429, `backfill_capacity`, `Retry-After: 86400`, or 60 while the list is unread) before it stores anything. The phone keeps the file. It tries again after a day, and after each start of the app, because the pause lives in the app's memory: that try sends up to five minutes of sound, which the server throws away. The part of an iPhone that uploads while the phone is locked does not know the pause and tries each new file up to nine times. No try is counted against a file. Once the owner comes off the list, a file recorded more than `SYNC_BACKFILL_MAX_AGE_SECONDS` (60 days) ago is refused for good unless the owner is in the `no-upload-age-limit` cohort. |
| Live session | Nothing is sent to a recogniser. The sound goes to the held store, as past a spent allowance, and no release sends it on while the owner is listed. An open session that is not checked at each packet (its sound goes to the queue, or no spending check applied when it started) is closed with 1013 within ten seconds and reconnects into the held store. |
| Piece already in the Python queue | Waits with `server_text_off`; its attempt is given back. |
| Piece already in the Go queue | Goes back to `pending` for an hour with its attempt. Its copy in `session-staging/` is still deleted 14 days after the upload, so decide before then. |
| Voice message, dictation, live words, realtime voice | The request is refused (503, WebSocket close 1008, or 403 for live words that ask to connect), and an open socket is closed at the next sound. A realtime voice session that a computer has already opened with its token goes straight to the provider and ends by itself. |
| Sound or video in a Gemini request of the desktop app | The request is refused (503), also with the owner's own key. So are a link to a file and a file that does not say it is a picture, a text, a PDF or JSON. So is a request that names a key twice, because two readers can take it differently. Other requests pass. The type is what the app says; the bytes are not checked. |
| Anything but text and pictures in the desktop chat | `POST /v2/chat/completions` refuses it (422) before a question is counted, whoever's turn it is in, also with the owner's own key. A picture must be in the request: a link to one is refused, because what it leads to is not there to look at. The app sends pictures only this way. A turn or a part with a key that the app does not send is refused too, and so is a text field that holds something else. Not checked: the bytes of a picture, the marks for the cache, and `reasoning_details`, `tools` and `tool_calls`, where a model looks for no sound. |
| Video attached to a chat | The upload succeeds without the words of the clip, now and later, and the app does not say so. The clip's sound is not kept here. While the list is unread the clip is not taken: 503, or in a messaging channel a reply that asks to send it again. |

A process in production that has not read the list yet does not know who is listed and holds every owner's sound. So a
serving process waits for its first good read before it takes requests, for ten seconds at most (`server_text.warm`). After
that it serves everything else and keeps reading every five seconds. Requests with sound then get the answers above with
503 or close 1013, "Try again in a moment", instead of "off for this account". Each one adds to
`omi_server_text_list_reads_total{outcome="unread"}`: more than a few after a start means the list cannot be read.
Right before each request with sound, the sender checks the owner once more; an open session on our own live model has
the ten-second check instead. `omi_server_text_unnamed_total` counts
requests that name no owner, and `omi_server_text_list_reads_total{outcome="unbound"}` checks made in a process that
never bound the list, where nobody is stopped. Both must stay 0 before anyone is listed. Steps: [rollout cohorts](runbooks/rollout-cohorts.md#no-server-text).
What changed where: [change note](listen_pusher_pipeline/changes/2026-12-26-no-server-text.md).

## Cohort and lane rollout (David 2026-10-18)

Legacy live/recovery execution admission requires **both** an admission switch and a selected owner /
original lane. `STT_CAP_DISPATCH_ENFORCEMENT` remains default false.
`LADDER_V1_BUDGET_ENFORCEMENT_ENABLED` alone uses the same scope; it cannot widen
STT execution to the fleet. `STT_CAP_DISPATCH_COHORT` unset or empty admits nobody.
Use `uid:<COORDINATOR_TEST_UID>` (replace the placeholder before deployment),
comma-separated UID tokens, `pct:1`, or a union such as `uid:<UID>,pct:5`.
`all` is the explicit universal cohort. The token grammar and stable
`sha256("free-tier-cohort:" + uid)[:8] % 100` bucket come from the retired free-tier
parser, now shared in pure `config/rollout_cohorts.py`. The runtime token
document below replaces the env cohort when present; no per-user membership
read is added for this rollout. Malformed tokens invalidate the whole cohort.

`STT_CAP_DISPATCH_LANES` accepts comma-separated `live,sync,batch`. Unset, empty
or whitespace-only values select **live only**. Unknown tokens or empty tokens
inside a list (for example `live,` or `live,,sync`) disable the whole selection.
Unknown call-site lanes are never mapped to a permitted lane.

Legacy batch rollout selection is additionally fenced off by the code-owned `_BATCH_LANE_READY = False`,
for both admission switches and every cohort, even with explicit `batch` and
`all`. Before that constant can change, lane8 must write `provider_reason=byok`
into `binding.policy` at batch admission. This is a source readiness condition,
not an environment flag. The default-on offline spend boundary above bypasses
this selection fence to refuse exhausted allowance, retaining the recorded BYOK
funding exception. A valid lane list containing batch emits one static
warning per process; it does not prevent explicit live/sync selection. Thus
`live,batch` selects only live and `batch` selects nothing while the fence is
closed. No UID or configuration data is included in the warning.
Live receiver and provider constructors pass the authenticated UID and `live`;
v1 intake, v2 coordinator and ordinary segment retries pass `sync`; queued GPU
jobs, quarantine/speech retries and generated/text processing pass `batch`.
Every GPU microbatch checks each owner separately. Generic generated work belongs
to `batch`, so a live-only rollout does not enable its budget denial paths.
Owner-facing summaries, consent and worker entrypoints require membership in at
least one selected lane, then each paid audio dispatch checks the original lane.

Listen checks the raw admission switches and custom-STT bypass before reading
request identity. Active non-custom admission still requires the authenticated
UID and live-lane scope; there is no missing-UID fallback.

Managed compute uses the same batch selection before treating shared admission
as a completed ladder budget check. An excluded UID, empty cohort or live-only
scope falls through the existing paid-plan/free-feature policy without reading
budget snapshots or allowance. Independent Pro feature gates still apply.

### Original held-audio provenance

Encrypted hold metadata owns `origin`. New sync intake and late-segment holds
write `origin=sync`; the live writer already writes `origin=live`. Recovery reads
that value before audio download/claim and propagates it as `cap_dispatch_lane`
through the shared segment processor, per-call allowance and empty-result retry.
It never replaces origin with the execution method (`batch`), device `source`, or
sync freshness (`sync_lane=fresh|backfill`). Legacy metadata **without** `origin`
is sync: all pre-origin hold producers were sync; every live custody version
already supplied `origin=live`: the first live writer in `f6a358902db1` (#21488)
wrote that marker, and the durability rewrite preserved it. An explicit
unknown/null origin pauses recovery
and retains the manifest/audio. No historical rewrite or new index is needed.
Excluded backlog items spend no chosen allowance. The worker scans past disabled
lanes for selected work and rewinds its cursors before stopping, retaining the
choice for widening. A reserved excluded item can yield to later selected work
only when a transaction proves it never started: the active choice token/lease,
current month and exact debit must match; an audio manifest must still match the
decrypted provenance and have `state=held`, zero lease, `next_attempt_at=0`,
and no `lease_token` or `piece_plan` key at all. Key presence records claim/plan
history even when its value is empty or null; the real release writer leaves an
empty token and retry timestamp. Missing/nonzero retry timestamps also retain
the reservation. There must be no dispatch receipts, ingest proofs or completion
markers. Text must have no claim history. The same
transaction refunds the chosen estimate once (preserving unlimited remaining),
clears the reservation and records `scope_skipped`. It does not refund metered
usage or remove the source; cursor rewind keeps excluded work discoverable.
Any intent/receipt (including ambiguous dispatch), audio lease/token, text claim
(even expired), missing legacy lease proof, unknown origin or failed read retains
the reservation. Such ambiguous reservations conservatively block that choice
until their lane is restored and normal recovery resolves them. A lost refund
response leaves the choice active for a fresh read, never a second refund.
At page completion the store refuses any actual reservation first, then consumes
an already-authorized current-month pending trial grant into a fresh token, allowance
and cutoff. Excluded rows do not block that grant. Without an eligible grant,
skipped scope keeps the choice processing and atomically rewinds its cursors;
it never finishes to waiting-choice solely because excluded rows remain.
Custody sealing/cleanup stays active during rollback because it is
owed persistence, not permission to dispatch STT.

### Shared recovery pacing

Every new provider intent in `utils/sync/cap_hold_recovery.py` spends a shared
audio-second token budget and an intent token, including the second persisted
application attempt. Cached provider results and settlement spend no tokens.
`held_single_attempt` continues to suppress adapter-local retries on recovery.
The intent ceiling conservatively counts pieces/retries, so a multi-piece hold
spends more than one token. Denials create no provider receipt or metered charge;
the worker retains its existing chosen-allowance reservation for the same item.

Plain env config, read per intent (no new rollout flag):

| Setting | Default | Meaning |
| --- | --- | --- |
| `CAP_HOLD_RECOVERY_AUDIO_HOURS_PER_HOUR` | `60` | 60 audio seconds per wall second |
| `CAP_HOLD_RECOVERY_HOLDS_PER_HOUR` | `12000` | Maximum sustained provider intents/hour |

Both must be finite and positive. Invalid/zero config refuses new work. Apply
identical values and the same `REDIS_DB_*` endpoint to every API/sync recovery
host before activation; different settings sharing a bucket are unsupported.
No deployment/activation is performed by this change.

The repo already uses Redis Lua for cross-pod rate limiting (`redis_db`), rather
than a hot Firestore counter. Recovery uses one atomic script/key
`rl:cap-hold-recovery:v1:global` and a dedicated lazy client with two-second
connect/read timeouts, with no fail-open fallback. Redis's clock owns refill.
Both dimensions must fit before either is spent. Capacity is one minute of
refill (default 3,600 audio seconds and 200 intents); a token bucket bounds
traffic over interval T by rate*T plus that burst, rather than enforcing a
calendar-hour window. Missing/evicted state starts **empty**. The fixed key has
no TTL and cannot grow with users. Ambiguous Redis replies or failed intent
writes may waste tokens; never refund uncertain capacity.

On capacity denial, the fenced hold checkpoint writes `next_attempt_at` from
the larger deficit/refill interval and retains `pacing_deferred_since`. Redis
unavailability, invalid config/cost or a piece exceeding the burst envelope
refuses and defers for 60 seconds. Release preserves the deadline; claim will
not take the hold early. Normal VAD pieces cap at 300 seconds by default.
Oversized legacy frozen pieces need operator diagnosis/replanning; they stay
held, without silently overriding the rate or issuing a paid call.

The sweep's existing persisted owner cursor advances before awaited work,
including past blocked owners. Five selected owners now take one newest-first
candidate each per round, up to 100 candidates/owner and 900 seconds total,
instead of letting a fast owner consume 100 before peers get another turn.
Deferred owners stop for that sweep; other owners proceed. A hold's pieces
remain one fenced application unit, so rotation is by candidate, not equal
audio shares. Request-triggered wakes keep their existing UID leases/cooldown.
Sealing and cleanup run before recovery and never acquire pacing tokens.

Metrics use only `outcome=granted|deferred|refused`:
`omi_held_recovery_pacing_intents_total` counts decisions and
`omi_held_recovery_pacing_audio_seconds_total` counts requested audio tokens by
decision. Only `granted` represents spent tokens. The histogram
`omi_held_recovery_pacing_deferred_age_seconds` samples time since the first
durable pacing deferral on each subsequent deferral. It measures observed
deferred backlog age, not a fleet maximum or an unvisited population; use it
with the existing authoritative fleet pending/oldest-age gauges. No user,
hold, provider or free-form reason labels are emitted.

Pacing is shipped on whenever recovery admission is active. Rollback is the
existing execution-admission kill switch/cohort rollback; do not bypass this
limiter to recover throughput. Deployment acceptance still requires API/sync
activation, explicit-consent/restart and unsupported-language checks, and
measured recovery throughput under ordinary peak live load before widening
the STT cap to 100%.

### Controlled expansion and rollback

Both dev and prod runtime manifests bind enforcement `false`, cohort `''`, lanes
`live`. These are inert configuration declarations, not activation. The first
cohort requires the same env defaults on listen and the CPU recovery/sync hosts:

```text
STT_CAP_DISPATCH_ENFORCEMENT=true
STT_CAP_DISPATCH_COHORT=uid:<COORDINATOR_TEST_UID>
STT_CAP_DISPATCH_LANES=live
```

No authorized coordinator-test UID was identified in local project docs; the
placeholder is intentionally unresolved and must never be deployed literally.
Keep the ladder switch at its separately approved value; setting it true still
cannot bypass these cohort/lane controls. Apply the scope consistently to all
serving hosts/readers before enrolling any UID. The dedicated GPU chart exposes
`worker.capDispatchEnforcement`, `capDispatchCohort`, `capDispatchLanes` and
`ladderBudgetEnforcement` with the same dark/live-only defaults; future approved
batch widening must configure it and the CPU policy host together.

Ramp owner **dazheng**: coordinator test accounts -> `pct:1` -> `pct:5` held for
**3 hours** -> `pct:25` -> `all` (100%). At each expansion, record held-audio count,
backlog stalls, live STT error rate and client 5xx against the pre-ramp baseline;
advance only with no unexplained regression and a synthetic consented live hold
recovering across instance replacement. Dazheng owns each expansion and the
**2026-10-27** completion checkpoint (runtime ramp brief, 2026-10-20); a missed checkpoint or an incomplete
three-hour soak is a blocker to report, never authority to skip a stage. Keep
`STT_CAP_DISPATCH_LANES=live` throughout. The original sync/batch rollout required the separate
batch-authorize-outside-GPU-lock change (blocked by Nemotron **#22352**) and explicit
approved widening. Batch also requires the lane8 binding-policy readiness change
above before its code-owned fence can open; configuration alone cannot enable
it. This change does not relocate that authorization.

Rollback: set **both** admission switches false (or clear the cohort to stop only
this execution rollout), preserving audio, processing choice and receipts. Keep
the current reader and custody redrive running to seal/clean owed fragments;
excluded recovery dispatch stays paused until scope is restored. Existing live
sessions use their admitted state until reconnect/revision drain; roll the same
configuration to all hosts and drain old sessions when changing scope. No new
Scheduler jobs or Firestore indexes are introduced here; the existing durability
job/index prerequisites below remain independently owned.

### Runtime cohort (no restart)

Once this code rides the next listen deploy (Nemotron owns listen deployment),
**dazheng** owns runtime ramp writes through the **prod-operator** tier with
Firestore write permission. No deployment or production write is performed by
this PR. All serving hosts must run the resolver before expanding the doc.

The existing independent ladder-only activation is preserved: setting
`STT_CAP_DISPATCH_ENFORCEMENT=false` blocks legacy cap admission but does not
turn off `LADDER_V1_BUDGET_ENFORCEMENT_ENABLED=true`. Both use this same cohort.
This is a deliberate deviation from making the legacy switch a new master kill
switch, which would disable the separately ratified ladder-only path. To stop
both immediately for new admissions, use an empty runtime cohort; the deploy
rollback still sets both admission switches false.

The data-plane Firestore document is
`projects/based-hardware/databases/(default)/documents/rollout_cohorts/stt-cap-dispatch`:

```json
{"environment": "prod", "tokens": "pct:1"}
```

`environment` is required and must exactly match `OMI_ENV_STAGE` (`prod`, `dev`,
`local`, or `offline`). This is a control document, separate from the existing
`rollout_cohorts/{uid}` membership schema. Do not write it with the per-user
`rollout_cohort.py` command. A mismatched environment is a denial, never an
activation. Dev experiments should use the dev data project so they cannot
replace this prod control document. No query or new index is needed.

A present valid document overrides `STT_CAP_DISPATCH_COHORT`. A missing document
uses the env tokens, retaining the private-secret test cohort. An empty token
string explicitly denies. Missing/wrong-type fields, malformed tokens, or an
environment mismatch explicitly deny and log once per invalid episode. They do
**not** fall back to env: doing so could undo an intentional runtime rollback.
Read/scheduling errors retain the last snapshot (including denial); without a
snapshot they retain today's env behavior. A successful deletion restores env,
so **do not delete the doc as a rollback** unless that fallback is intended.

The process cache uses a 60-second TTL and one in-flight read, with a one-second
Firestore deadline and SDK retries disabled, on the bounded rollout executor.
Listen and pusher poll in startup-owned background tasks; other configured hosts
refresh lazily on scope checks. Cold and expired checks return env/last snapshot
immediately while the read runs. The existing auth warm path schedules the same
refresh without an extra await. There is no Firestore IO at session admission or
per audio frame. Read errors also back off for 60 seconds. Expect roughly one
read per active process per minute (40 single-worker pods: ~57,600 reads/day;
multiple processes multiply that), independent of users and frame rate. Idle
lazy hosts refresh at their next scope check. Existing live sessions retain
their admitted state until reconnect; this does not force a reconnect or drain.

Run from the repository root, after owner approval of the ramp step:

```sh
source ~/.local/bin/gcp-agent-env.sh prod-operator
backend/.venv/bin/python backend/scripts/stt_cap_cohort.py \
  --project based-hardware --environment prod --pct 5 --apply
```

Omit `--apply` for a hermetic validation-only dry run. Use `--pct 1`, then
`--pct 5` for **3 hours**, then `--pct 25`, then `--all` by **2026-10-27**, with
all earlier health/consent gates. Keep lanes `live`. Tokens use the unchanged
stable UID hash, so percentage membership is identical between doc and env.
For a private test cohort use `--tokens-file /private/path/to/tokens`; the file
contains token grammar, never commit it or include its content in a PR/command.
The writer prints neither tokens nor SDK exceptions.

Runtime rollback uses the same command with `--deny` (empty tokens), or
`--tokens-file` containing only the private test cohort. Do not roll forward if
any pod's refresh-failure counter is rising: stale pods retain their previous
cohort, so a Firestore outage can delay rollback. The existing deployment kill
switches remain the emergency path; setting env enforcement false requires a
deploy. Retain the existing custody/redrive processes during rollback.

Verify per-pod `omi_stt_cap_cohort_source{source="doc|env|none"}` (one hot),
`omi_stt_cap_cohort_percent` (0 for explicit-UID-only or denied cohorts, 100 for
`all`), and `omi_stt_cap_cohort_refresh_failures_total{reason="read|schedule"}`.
Source `doc` with pct 0 can be an intentional or invalid denial. Source `none`
means no valid env cohort or no admission switch enabled. Changes emit
`event=stt_cap_cohort_changed source=... pct=...`; invalid documents emit
`event=stt_cap_cohort_invalid outcome=denied`. No tokens, UIDs, hashes or raw SDK
errors are logged. The shared fallback metric also records refresh failures.

## Boundaries

Live receiver creation installs one funded admission state for the session.
Actual Deepgram, Soniox, Modulate, Parakeet and window-provider constructors use
that state, including direct registry endpoints and fallback/recovery legs.
The state debits accepted PCM seconds across channels, replay and successors.
The existing 60-second usage flush refreshes legacy funded allowance; ladder
units use the bounded cadence below.
Root counters retain their received-audio semantics, except for held audio. The
receiver records the wall-clock receipt span of every frame it denies at receipt
(merged, so channels and bursts count arrival time once). The usage flush
subtracts the overlap of those spans with its billable window from
`transcription_seconds`, and so from the shadow units derived from it. Held audio
is metered once, when recovery transcribes it. Provider-pump suppression of audio
the receiver already admitted is not subtracted: its receipt window may already be
billed, so that bounded race bills as before rather than undercounting a later
window. Sessions without an admission, or that never hold, meter unchanged. Timestamp adapters suppress
before recording accepted-provider spans. Denial is a policy pause, not provider
death: receiving, pusher audio and existing private-cloud/raw archive paths
continue. Accepted provider queues drain. When dispatch enforcement pauses managed live audio, the server retains that
suppressed PCM for recovery independently of the optional private-cloud archive. Custom/on-device STT bypasses the
new state. The existing Plus threshold event still uses its existing wire shape.

Deepgram cloud with a request key is customer funded. Every other provider,
including self-hosted Deepgram and an Omi-funded fallback from BYOK, uses the
ordinary allowance with both BYOK quota and desktop-paywall exemptions disabled.
No key or identity is a metric label.

Known non-ladder accounts keep their monthly credit state and 900-second
membership refresh when only ladder enforcement is enabled; subscription
invalidation still refreshes immediately.

Sync v1 intake and v2 execution hold decoded WAVs before VAD when denied. V2
applies ordinary source-frame and safety-WAL coverage first, so already committed
audio is not enrolled as new recoverable work. Source maps, recording identity
and geolocation travel with the encrypted hold.
The shared segment processor rechecks immediately before each STT invocation,
including its empty-result retry. Late exhaustion holds the remaining segment.
No denied segment reaches cloud STT. Initial holds coordinate database and storage
leaves asynchronously; GCS work does not occupy the sync pipeline pool.
Transient admission/configuration holds do not claim credits are exhausted. A successfully persisted hold is acknowledged
without creating a locked transcript. Hold failures fail the upload/job; callers
must retain/retry their source audio. V1 adds `held_audio` and `held_files` to the
exhausted acknowledgment; v2 adds `held_audio` to its durable result.

Batch compute authorization checks current funded allowance. The worker calls
that authority again after decode/VAD, before each ASR microbatch and immediately
before the full-capture empty-ASR recovery dispatch. With
`worker.dispatchOverlapEnabled=true` in the worker chart (`BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED=true`) and
`BATCH_ADMISSION_PARALLEL_CALLS=true`, a recheck spanning multiple capped
calls can check independent owners together on the shared admission executor.
A worker with multiple pump lanes and serial VAD can use a pending dispatch
check to run voice detection for one already-admitted waiting unit. The unit
must have a ready decode within the existing memory budget, be at most 30
seconds long and still own its prepared attempt. The same model thread runs
the VAD and synchronizes CUDA. The waiting flight reuses only its own VAD
spans and still undergoes its own fresh dispatch check before ASR. Workers
using packed segmentation skip the VAD overlap.

The current microbatch waits for the actual decision. If any grant arrived
during the borrowed VAD, a new policy request checks those leases after CUDA
synchronizes. An earlier denial remains held. Each request uses the existing
lease and segment reservation. Refreshes share the original dispatch deadline.
Timeout holds the unapproved work and suppresses
new dispatch requests until any expired in-flight wave drains. Observe the
`dispatch_vad`, `dispatch_refresh` and `dispatch_admission` worker stages
alongside completions per pod-minute, policy service latency and request rate,
and allowance holds. The chart value defaults to false. Restoring it to false
returns dispatch checks to their original serial behavior. With enforcement on,
oversized recovery returns held work without spending a provider-failure attempt;
the unflagged path retains main's empty-result/failure behavior. Oversized recovery
does not reauthorize or record audio it never submits; accepted recovery counts actual
synthetic padding. Missing
worker policy authority holds work. Held work uses the scheduler's existing
`defer`, preserving raw artifacts and refunding the provider-failure attempt.
Quarantine recovery rechecks both before fetching audio and before claiming its
sole provider attempt; a denied prepared intent remains recoverable.

## Durable sync recovery

Encrypted source audio lives under the existing private-cloud bucket's
`chunks/{uid}/cap-held/` owner prefix; encrypted metadata and progress live under
`users/{uid}/stt_cap_holds`. The checkpoint has no application TTL. Account
deletion retains the manifest and this chunk prefix through its default 14-day
grace window, then the existing recursive wipe removes both; `erase_now=true`
and the grace kill switch preserve immediate erasure.
A failed object upload cannot publish a successful manifest or acknowledgment.
Concurrent identical uploads cannot overwrite a recovery checkpoint.

WAV hashing, encryption, upload, download and decryption use bounded chunks;
large decoded recordings are never materialized as whole-file byte buffers.
Large source-map metadata uses an encrypted sidecar under the same owner prefix.
Late per-segment denials are aggregated into the v1/v2 held result and excluded
from post-STT subscription/DG quantities until recovered. Root meter writers and
all flag-off call semantics remain unchanged.

V2 transfers the fenced content ledger into `held`, without a TTL or a completed
transcription proof. Duplicate intake can acknowledge custody without dispatching
another provider. A preparing/failed source job still owns its retry; its holds
cannot race it into STT. Only settlement of every referenced hold completes the
content ledger. Holds that were never acknowledged await the source job's retry.

Monthly reset and ordinary auth no longer start funded backlog work. Subscription
reads resume only an already chosen, current-month run. The authenticated
`POST /v1/users/processing-backlog/process` endpoint requires `Idempotency-Key`;
a durable receipt prevents duplicate consent even after the original job finishes.
A choice captures its month, cutoff and estimated remaining allowance. Renewable
job and hold leases fence concurrent workers. Renewals never start recovery.
A Stripe trial's start (`customer.subscription.created` in status `trialing`; a later
update, such as a plan change while trialing, never grants) does:
`processing_backlog_worker.trial_started_async` chooses newest first with a budget
of `TRIAL_RECOVERY_GRANT_HOURS` (25, `config/stt_cap_dispatch.py`) of held audio,
or less when a finite allowance has less. The job's `remaining` is that budget.
The request key is `trial-grant:<subscription id>`, so its durable receipt makes a
retry or restart a no-op, `trial_granted_at` on the summary refuses a second trial on
the account, and the trial's own `trial_start` dates the intent: a first delivery in
a later month is recorded as `stale_intent` and declined. Recordings made during the
trial are not held (Unlimited) and never debit the grant; anything held after the
grant's cutoff is outside it. A trial's conversion, a purchase or an allowance
increase starts a release (source `conversion`) newest first within the plan's
remaining allowance, all of it at idle, but only once the Stripe subscription is
`active`: a trialing subscription is covered by its grant and converts on
trialing->active, and an unknown status waits. A paid subscription created `active`
(a purchase) releases from `customer.subscription.created`, whose payload carries
the status, so a checkout whose status lookup failed is still released; creation
happens once per subscription, never at renewal. A hold whose legacy recovery
already spent can only finish on the legacy route, so an automatic release passes
over it (`legacy_started`) and it stays held for a manual choice.

Every automatic release passes `utils/backlog_release.decide` per recording; a manual
tap does not. A refusal leaves the recording held and the cursor unmoved, and the
next sweep asks again:

| Check | Limit | Where |
| --- | --- | --- |
| Kill switch | `BACKLOG_RELEASE_ENABLED`, on unless set off; stops running releases at their next recording. Audio already admitted finishes; nothing is deleted | `config/backlog_release.py` |
| Owner | 5h per UTC day, summaries included | `release_day_units` on the summary |
| Batch route | Audio only: the owner is out of legacy sync (`legacy_dark.current_mode` is not `on`). While legacy serves the owner a hold would recover on the live Parakeet pool or a vendor, which the idle gate cannot see, so nothing is released (`legacy_route`) | `backlog_release.batch_serves` |
| Normal priority | First 2.5h of a trial grant (RECENT) | `release_priority_units` |
| Idle (other audio, DEEP) | Claimable fresh + recent ready under 64 and deep ready under 32, below the 128 units that would add a replica at the 4-replica floor. Fast-paths on capped raw `ready_for_capacity` counts; when raw counts exceed the limit, probes the 64 active scheduler rings in a bounded read-only snapshot so queues parked behind privacy- or duration-refused heads (#27923) never hold the gate shut regardless of due age. No sample or probe failure reads as not idle | `IdleGate` |
| Fleet | 20 audio-h/h and 400 audio-h per UTC day, Redis, fails closed | `database/backlog_release_budget.py` |

DEEP-only flights time as `worker_flight_deep`, so the HPA's `worker_flight` chain
metric does not size on them. Held audio never takes the cheaper-vendor table
(`vendor_table=False`); a language Parakeet cannot serve still uses its provider
route, and those hours count against the same fleet budget. A deferred summary (text)
uses no GPU: it skips the route and idle checks and still spends the owner day and
the fleet budget. Each released recording carries `release` (`trial` or `conversion`)
on its intake record and every batch job row, so hard-3 and the 2h alarm can count
released backfill apart from fresh audio. Metric:
`omi_held_content_backlog_release_total{decision}`.

A release, manual or automatic, waits while intake refuses all of the owner's held files
(`python_intake_refused`). The worker asks `cap_hold_admission.intake_closed` before it reserves a hold, so a wait
spends no pacing, owner or fleet budget, and asks again after 10 minutes, doubling to 6 hours
(`intake_wait` on the summary). If admission still refuses, the worker gives back the hours it had
reserved and keeps that hold as its next one. Deferred summaries still run. The first accepted hold or a
tap clears the pause. An upgrade accepted during a wait takes effect at once and keeps the pause.

A visit that fails because a Firestore transaction expired or lost to another writer leaves the release running for
the next sweep. Any other failure ends a release that has no hold reserved.

A waiting release reads `waiting_choice` in `processing_backlog.snapshot`, so apps list the recordings and offer
Process. A tap starts a new manual choice and asks intake again at the next sweep. On a trial grant, or with
a reservation open, it only clears the pause. A finite plan's release still ends with its month, waiting or not.

`go_missing_target`, `go_unsupported_target` and `python_prior_content` concern one hold, so the release
passes it over: waiting for it would block every other hold. A hold whose conversation the live lane owns
(`go_record_target`, or `record_capture_pending` off Go) is passed over for the same reason. Its hours are
given back and its audio stays held.

Nobody transcribes such a hold later, so its words exist only if the live lane stored the same minutes.
`utils/batch_pipeline/held_live_gap.py` compares the file with the lane's `chunk_spans` and counts the answer in
`omi_held_content_live_gap_files_total{outcome}` and `omi_held_content_live_gap_seconds_total{outcome,part}`:

| `outcome` | Meaning |
|---|---|
| `missing` | closed for an hour, and the lane has under 20% of the file |
| `partly` | the lane has 20% to under 80% |
| `covered` | the lane has 80% or more |
| `not_closed` | still recording, uploading or just finished |
| `gone` | deleted or merged into another conversation |
| `on_hold` | locked, deferred, retained, or the account is on legal hold |
| `unproven` | partial or discarded recording, no stored spans, or a failed read |

The count changes nothing for the file: it is passed over either way. `part="lost"` is the seconds the lane lacks.

Nothing erases a passed-over hold by age. It is judged again when the owner's next choice starts: a tap, an upgrade,
or the month's roll of a release that is still running. A release that ended does not start again by itself.

A paid owner's tap expires at the monthly rollover only when recovery spends a
finite allowance (Plus keeps the monthly tap, so prior consent never spends a new
month). When the owner's current capacity is unlimited, the worker rolls an
earlier month's unleased manual choice or upgrade release (`processing_backlog.rolls`,
`database.processing_backlog.roll`) into the current month with a new token,
period and cutoff, carrying any reservation to finish under its source's claim and
receipts. This resumes choices parked by an earlier rollover without a new tap. A
trial grant also rolls, whatever the capacity, keeping its remaining hours, cutoff
and cursors, since the daily limit can carry it past the month's end. An upgrade
release rolls only on an unlimited plan and stays automatic (throttled); the Mac app
has no Process button to resume it. The roll transaction re-checks the row against
the caller's plan read, a rolled choice stops (back to the Process button) if the
owner later moves to a finite plan (a reservation carried by the roll finishes first, once,
under its source's idempotent claim), `BACKLOG_RELEASE_ENABLED=false` stops a release
before it rolls and shows the Process button, and
`BACKLOG_UPGRADE_RELEASE_ROLLS_ENABLED=false` stops new rolls of upgrade releases (holds
stay held; one already rolled into this month keeps going unless the release kill switch is off).
Rows rolled before `rolled_into` existed carry no marker, so a manual tap rolled on Dec 1, 2026
keeps the old behaviour on a finite plan until the next roll. New recordings after reset process normally; older held audio
and deferred text stay waiting. For every explicitly chosen provider request, current
funded allowance and the existing hard abuse restrictions must pass again before
every new recovered provider request. Already persisted receipts can settle at
the cap without another provider call. Recovery
replays WAL coverage and lineage planning, loads speaker embeddings, and reuses
VAD, segment intake, enrichment and optional playback finalization. Token-fenced
piece receipts persist a `dispatched` intent with funding, provider, model,
`dispatched_at` and `attempt=1` **before** STT or ingestion, under the lease fence.
Provider selection is pinned. Before dispatch, recovery freezes encrypted VAD
piece bytes and their lineage context under the existing owner prefix. A later
coverage/VAD decision cannot redefine a piece or suppress a sibling checkpoint.
The original full audio remains retained throughout.

`process_segment` explicitly reports `provider_called`, set immediately before
`prerecorded`, never inferred from an error class. A known non-call atomically
removes its intent (or reverts an unspent second attempt). The next claim retries
normally. A reply the provider completed with **no words** is fenced into the
receipt as `provider_empty` with `provider_completed_at`; recovery settles that
piece as `transcribed` with no content, zero seconds and no usage charge
(`settled_empty`), whether the same pass observes the checkpoint or a later pass
resumes a `dispatched` receipt that carries it. It is never re-dispatched. A hold
whose pieces all settle empty finalizes, settles its content ledger and purges
like any fully successful recovery. Only a validated success-shaped reply earns
that checkpoint: the prerecorded adapters raise on a 2xx body that is not the
provider's success shape (Parakeet without both `text` and `segments`; Modulate
without an `utterances` list, or with an empty one and neither `text` as a
string nor `duration_ms` as a number beside it), so a JSON error envelope or
partial payload is a provider failure with no completion checkpoint, and the
dispatch stays ambiguous.
If a call may have happened but no completion
checkpoint exists, the piece waits 30 minutes. Then:

1. A proof written in the **same transaction as conversation ingestion** identifies
   the hold, piece and deterministic conversation lineage. Recovery marks that
   piece transcribed, settles its existing idempotent usage key and finalizes it
   without another provider call.
2. Without a proof, current allowance/abuse admission permits **one** additional
   application dispatch, persisted as `attempt=2`. Recovery owns retries; the
   ordinary segment's local empty-result retry is disabled for these checkpointed
   recovery attempts. Nested URL/provider retries are disabled for held recovery. Nonempty provider
   results are encrypted and fenced before ingest, so a restart reuses them; the
   vendor-acceptance-to-checkpoint crash window remains irreducible. See the
   [durability runbook](runbooks/cap-hold-durability.md) for bounds and rollout.
3. A second ambiguous attempt gets the same cooldown/proof check, then becomes
   `failed_reconciliation`. Its audio and manifest remain retained. Successful
   siblings still settle usage and finalize independently; their paths checkpoint
   finalization progress. A failed piece never publishes an all-success content
   ledger result.

A reconciled ingest also retains raw audio, since playback storage may not have
finished before the interrupted processor returned. Terminal retained manifests
sort after actionable work and cannot dispatch. Successful ledger settlement is
retryable before that terminal transition. Neither retained form has an
application TTL or is silently erased. Ordinary fully successful recovery deletes
source and frozen pieces only after content/usage settlement.

`omi_stt_cap_recovery_reconciliation_total{outcome}` counts `cleared_noncall`,
`reconciled_ingested`, `redispatched`, `failed`, and `settled_empty`. Structured
`event=stt_cap_recovery_reconciliation` logs include hold id and piece name, never
content. Metric labels contain no uid, hold id or piece name. New recovery and
its signals are inert when both dispatch and ladder enforcement are off. WS-only and inactive
accounts can also resume through the existing durable-redrive sweep after an explicit processing choice.
Turning both admission switches off pauses recovery, preserving its audio.

## Launch configuration and measurement

With enforcement off, launch-date handling is unchanged. With it on, missing or
invalid `SUBSCRIPTION_LAUNCH_DATE` logs `event=stt_cap_launch_config` and increments
`omi_stt_cap_launch_config_errors_total{reason="missing|invalid"}`. Finite-plan
allowance fails conservatively instead of inventing zero usage. A valid explicit
future date continues to mean intentionally unlaunched.

`omi_stt_cap_provider_audio_seconds_total` is additive provenance:

- `path`: `live` or `sync`;
- `outcome`: `accepted`, `suppressed` (live), or `held` (sync);
- `provider`: a bounded serving family or `unknown`;
- `allowance`: `exhausted` or `other`, at the admission/acceptance observation; `other`
  includes available allowance and untrusted lookups, without claiming availability.

Accepted live quantities count PCM accepted by a provider adapter, including
replay; failed sends do not count. Suppressed quantities count input PCM, before
VAD. Sync successful provider calls count WAV duration, including retries;
quarantine recovery counts its accepted request duration. The GPU worker counts
actual padded microbatch audio and persists additive `cap_dispatch` provenance
with `omi_funded_accepted_provider_audio_seconds` and its compute admission origin.
Held sync quantities count durably retained audio; queue denials count attempted
held quantities and can repeat across policy retries. They are not a distinct
captured-content counter. Provider-internal retries/uncertain failures are not an
exact vendor invoice ledger. Existing root counters and unit projections do not
change, and no new provenance is emitted with both admission switches off.

Admission checks are not distributed quota reservations. Concurrent already
admitted work can drain across the cap; legacy live refresh uses its existing
flush cadence; ladder refresh and local depletion are described below. Do not interpret a zero violation metric as proof against every
cross-process admission race.

## What users see when the flag is on

- **Mobile, on-device overflow flag off:** capture continues as main permits, but
  exhausted managed sessions stop producing new cloud transcripts. Existing Plus
  threshold handling remains. Uploaded offline audio waits durably. The held-audio
  card, rows, live banner and settings row stay hidden.
- **Mobile, on-device overflow flag on:** the conversations list shows held uploads
  with Upgrade and, when this phone can run the on-device engine, Transcribe on
  this phone. That action switches new recordings to the existing on-device mode.
  It does not download or transcribe audio the server already holds. A successful
  upload marks the local WAL synced, but the phone can keep that copy: new installs
  auto-remove synced copies after 30 days, and existing installs keep the setting
  off unless the user opts in. The on-device runner does not transcribe those
  synced copies. Transcribing the waiting backlog on the phone is a follow-up.
  At cap the UI says processing is paused. After reset the server returns a
  waiting choice with estimated allowance hours/percent. Activity offers Process waiting
  recordings only for this state. The action requires explicit confirmation, and
  Not now leaves the recordings waiting and keeps the action available. A
  refresh with the same estimate preserves confirmation. A changed estimate
  opens a fresh confirmation. When the estimate exceeds remaining allowance,
  the worker processes newest-first up to what fits
  and leaves the rest waiting. Reset remains 00:00 UTC on the 1st, including legacy Plus. Live capture
  keeps recording while cloud transcription pauses. The first suppressed live
  packet emits a session-scoped `stt_cap_live_held` UI receipt. Its `session_id`,
  `paused` and `held_seconds` fields report only durably published live seconds.
  Periodic receipts update the count; a funded resume flushes the tail and sends
  `paused=false`. Reconnects clear the client's receipt state. No WAL offsets,
  sync marks or client retention policies change. Settings usage
  adds the waiting row beside the existing meter, the existing paid on-phone
  toggle when this phone can run the engine, and See plans. The held total is one
  summary document, not a scan of every hold. The newest 20 rows are listed, with
  a count of the rest.
- **macOS:** the existing threshold handler can stop capture, as it does today.
  The backend also refuses new funded sends if the client continues; accepted work
  drains. There is no new macOS on-device overflow flow in this PR.
- **Web:** no new on-device offer is added. Exhausted funded live transcription
  pauses; supported sync uploads wait for recovery. Existing content stays as it
  was, and current clients do not gain a new waiting-audio view from these additive
  backend fields.

These visible gaps and the change from locked transcripts to held audio are the
activation decision for David; default-off deployment preserves today's policy.

## Ladder-v1 admission in #21488

Within the selected cohort/lanes, `LADDER_V1_BUDGET_ENFORCEMENT_ENABLED` installs the live provider
suppression and sync hold/recovery paths. Ladder allowance comes from units;
legacy accounts bypass provider dispatch when only the ladder switch is enabled. Both
switches default off. Upload intake never raises the ladder budget 402: v1 holds
the decoded capture before VAD; v2 archives/queues it and holds in the coordinator.
Explicit-choice or trial-grant recovery rechecks the current ladder budget before dispatch.

Live sessions carry numeric remaining units, debited from accepted provider PCM
at the pinned provider speech rate (silence is conservatively included). Shared
channels, replacements and replay share this estimate. A packet exceeding the local estimate is suppressed; there is no packet-level I/O.
Full snapshots refresh at session start, every 900 seconds, and on subscription
invalidation. Near cap (>=90% used or <=120 seconds at the maximum managed
speech rate), each 60-second refresh reads only the current hour, today's gateway
day and today's API day. The session retains a closed-bucket sum, never monthly
document lists. Hour/day rollover reads the closing buckets once before freezing
them. Backdated writes reconcile at the next full scan. The subscription already
read by the flush is reused; near-cap external spending is detected within one
flush plus persistence latency. Far-away concurrent spending can remain unseen
for 900 seconds; this is not a distributed reservation.

A full ledger scan reads H hourly documents + 2D elapsed-day documents; future
days are never read. With the unchanged one subscription read per minute, the
steady ladder-only document cost is:

| Budget used | Ordinary minute | 15-minute amortized cost |
| --- | ---: | ---: |
| 0% / 50% | 1 (full scan at 900 s) | 1 + (H+2D)/15 |
| 95% | 4 | 1 + (H+2D+14*3)/15 |

At H=408 / D=17, the averages are 30.47 / 30.47 / 33.27 reads/minute,
versus 30.53 / 30.53 / 444 before this follow-up. The 900-second scan
is a 443-read minute (442 ledger + 1 subscription); cold admission also resolves
its subscription once. Hour rollover costs one additional read; day rollover adds
two more, each once per boundary. Batch RPCs reduce latency, not billed reads.
Redis invalidation/fair-use operations are outside these Firestore totals.

An unavailable snapshot retries after 60, 120, 240, 480 and then at most once
per 900 seconds. No ledger read occurs on intervening flushes. Invalidation
bypasses backoff; a successful read resets it. Even a failure after all full-scan
reads is bounded to 30.47 reads/minute in steady state at this ledger size, rather
than 444; earlier failures cost less. Warm retries use the three open buckets
until the full scan is due. A read failure still pauses funded STT and retains
capture; historical coverage ambiguity alone never causes that denial.

Hourly/day writers atomically record unpriced seconds/events separately from
status counts. Only zero-unit missing quantities receive residual proxies;
nonzero missing annotations are already charged. Newly attributed quantities and
units remain separate from history. Each ambiguous historical leaf contributes
`max(historical priced units, unknown-provider quantity proxy)` once, plus any
separately attributed new units. A gateway proxy uses the standard-chat estimate.
Ambiguity does not return 503 or deny an account until reset. Coverage histograms
and the shared degraded/fallback metric remain visible; no history is rewritten.


## Server custody of suppressed live audio (round 4 cost cut)

The receive boundary retains decoded mono PCM only for denied, unique capture
spans. Paid prefixes and replay spans never become holds; the capture observer
and client WAL behavior are unchanged. Owner, rate, channel, UTC capture month
and real clock-gap boundaries remain separate. Source timestamps and conversation
ownership follow the existing recovery/ingestion path. Funded resume publishes
the final tail before forwarding new audio, then the periodic server sweep re-drives existing processing consent. Close and cancellation use supervised, shielded publication.

The default writer now stages at-most-15-second encrypted Opus fragments and
seals/composes them into **one immutable retained source per contiguous minute**.
The sample-duration memory bound is 15 seconds; SIGKILL can still lose its current
unpublished fragment. Expired writer staging is independently sealed by the
periodic server sweep, including when no processing consent exists. Publication
and capacity replies are reconciled before consuming slots or refunding capacity;
privacy/deletion and immutable published-source authority remain unchanged.

The existing 8 GiB monthly quota reserves 64 source slots plus one overlap slot
per writer block and settles each block at the bytes really stored. New collection-group indexes and Scheduler reconciliation are
deployment prerequisites. The [durability runbook](runbooks/cap-hold-durability.md)
owns exact retry/shutdown behavior, kill switches, unavoidable vendor-spend window,
measured operation counts and costs. Current 64-minute emulator custody counts are
1221 reads / 514 writes / 256 fragment PUTs / 64 composes, leaving 64 retained
sources. This replaces v4's one-PUT/two-write economics: the explicit modeled
custody increase is roughly $0.00183/capped hour for the smaller volatile window.
The original 60-second path remains available via the fragment kill switch.

Summary v2 lazily rebuilds older/missing totals under a short initializer lease
in transactions of at most 400 rows. Each page fences the cursor and listing
backfill; only the last page publishes v2. Concurrent publishers wait for that
publication, and an expired initializer resumes at the last committed cursor.
The loopback Firestore emulator exercises 805 legacy rows with concurrent
rebuild/publish and deletion/retry fences. Afterwards transactional piece-level
deltas maintain the total. It counts pending frozen-piece seconds, removes successful
or silent receipts immediately, and retains failed-reconciliation seconds.
Subscription HTTP serialization omits only an absent `held_audio`, preserving all
other null fields. `held_audio` remains an additive compatibility view. The
`processing_backlog` state is the authority for new clients: capped, waiting_choice,
processing or none. A funded account with pending holds is waiting_choice until
explicit consent, or a fitting checkout/plan-change intent, creates a run.

Local migration verification (loopback Firestore only):

```sh
firebase emulators:exec --only firestore --project demo-held-audio \
  'backend/.venv/bin/python backend/scripts/held_audio_summary_emulator_test.py'
```


## Recovery-only probe narrowing

`STT_CAP_RECOVERY_COHORT` optionally intersects **effective** dispatch membership
(including the runtime `rollout_cohorts/stt-cap-dispatch` resolver), enforcement
and original execution lane. It uses the same `uid:`, `pct:N`, and sole `all`
token grammar. It cannot admit an owner outside dispatch scope. **Absent** means
no extra restriction; empty, whitespace or malformed values deny all recovery,
with one process-local warning that contains neither tokens nor owner identity.
Listen-side hold admission and backlog display stay unchanged.

The intersection gates manual/trial-grant consent creation, the backlog process API,
redrive owner visits, worker entry, direct recovery wakes, selected manifests and
each new provider dispatch (including sync pipeline retries). Excluded owners'
persisted consent and holds are preserved. Staging seal/cleanup and fleet metrics
continue independently of recovery membership. The one-hot gauge
`omi_stt_cap_recovery_cohort_narrowed{state="unset|set|malformed"}` reports only
configuration state; it does not prove which private owner is configured.

For qualification, the deploy lead sets `uid:<test>` through the **private-values
path** (on backend-listen: the Secret Manager document `LISTEN_PRIVATE_ENV`,
see `docs/runbooks/listen-private-env.md`), never a committed manifest, on every
API/sync recovery executor. Verify
all serving revisions and scheduler targets carry the restriction **before**
activating recovery. Staging is data-isolated (`FIRESTORE_DATABASE_ID=staging`
in `based-hardware-dev`, in-cluster Redis, and the data-plane fence in
`database/_client.py`), so on staging the restriction is defence in depth; in
prod it is the guard that keeps other consented owners asleep. Keep the
shared dispatch document and listen configuration unchanged, and verify the
test account is already in the effective dispatch cohort. First qualify staging
(`backend-staging`, `backend-sync-staging`), then one separately authorized prod
receipt. Record running release SHA, fresh `state="set"` metric, held-to-published
receipt, exactly-once usage/replay, source cleanup and normal-load error/backlog
metrics. Use only the agent-owned test account; no other owners' data reads or
consent changes. A stale qualification driver that insists the shared dispatch
cohort itself is probe-only must be updated to attest this intersection before
execution; do not alter the shared document to satisfy it.

Owner: dazheng / subscription rollout lead. Ramp: staging probe, single prod
receipt, then **remove the variable** to reach the full existing dispatch cohort
by **2026-10-23**, after clean capture-integrity/reconciliation, no backlog stalls
or sync 5xx regression, and reviewed receipts. Emptying it is a fail-closed stop,
not widening. A missed deadline is a blocker; no automatic expansion. Widening
can resume other owners' already-consented holds. To stop new recovery, set the narrowing to `pct:0` on every API/sync executor
while keeping custody redrive on and listen admission unchanged; accepted provider
calls can still finish.
