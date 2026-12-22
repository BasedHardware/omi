# Session privacy checks: measurement and shadow rollout

Owner: infracost. Initiative: Security & trust.

The new enforcement levers are absent/off by default. This change does not
alter production configuration. Ship writer tokens everywhere before enabling
shadow, and qualify shadow before any enforcement. The rollout lead merges and
deploys; this lane does neither.

## Safety contract

Every privacy authority write on the SDK Commit/BatchWrite surfaces carries an
opaque `memo_token` plus `memo_schema` in the same atomic Commit. The document
is `batch_pipeline_privacy/{sha256(owner)}`, outside the recursively erased
user subtree. This token is independent of the admission/erasure `generation`.
Source CAS preconditions and result positions are preserved. A failed source
write cannot commit its token. Nonatomic bulk authority writes become individual
atomic source/token Commits; unrelated bulk writes keep their original shape.
Labeled authority BatchWrite requests are rejected before writing because Commit
cannot preserve those labels.
Deleting the privacy authority itself is rejected before any RPC, including
mixed bulk requests: it must survive wipes with its generation/block/purge state.
Token invalidation must never recreate that authority with only memo fields.
Authority replacements must supply typed generation, blocked and purging fields.
Masked writes may update those fields with explicit typed values, but cannot
delete them, make them nested/malformed, or transform them. Epoch advancement
and purge completion use the existing transactional authority writers.

Covered authorities: account deletion markers (including grace transitions),
legal holds and deletion gates, protection/migration fields, speaker consent
version, conversation existence/ownership/privacy/redirect fields, conversation
tombstones, and privacy epoch/purge state. This includes dynamic payloads,
field transforms and deletes. Metadata-only updates with an exists precondition
are excluded when they cannot change the decision. Full-row `snapshots=`
consumers (`database.batch_pipeline_projection_session`, intake, retention,
custody) read live unless the owner memo serves the decision; see the owner-memo
section for the partial export that can produce.

Each cached decision re-reads the durable token and checks its server revision,
including nanoseconds. Missing or malformed tokens/revisions cause live reads.
Opaque-token replay cannot revive a previous decision after a new commit.
Unknown schemas and `blocked`, `purging` or `memo_blocked` also disable reuse.
Token read failures propagate on enforcement; shadow failures are counted and
leave the original live result/exception intact.

Batch memo entries belong to one sync/pump attempt, including inline sync, and
close on every exit. The pull worker opens its attempt before its first await,
including preflight/convergence/cleanup; the shared coordinator opens a nested
attempt for both Cloud Tasks and pull execution. The worker supervisor previously exposed privacy counter families (retired in Plan C C11 along with the legacy sync worker) at `/metrics` via Prometheus mmap files. The worker chart enables PodMonitoring
by default. Include that installed worker target in all-plane coverage before
satisfying the [evidence gate](#deploy-and-ramp); no 14-day window applies.
A missing scrape or denominator blocks qualification.
Transactions reusing a batch memo read the token in their
conflict set. Existing transactional legal-hold fences retain both live authority
reads and do not add a privacy-token read. Nontransactional
provider-STT checks remain live (the deferred admission-write fix in
`1219b0ed1b22` is retained). Nothing caches query/list tombstone results or
memory-plane tombstones.

**Lead ruling 93d4a1 (2026-11-02):** Redis writer invalidation is insufficient
when both invalidations fail. All new privacy caches validate the durable token
per decision. Zero-Firestore-read session reuse is excluded. A strict writer
fence that refuses source writes when Redis cannot fence them would be a
separate proposal; it would couple writes to Redis availability and requires
fault-injection evidence and measured savings before approval.

`legal_hold_fence_cache` stores only clear decisions for the marker plus gate.
Clear decisions from running gates (including stale/obsolete gates) stay live:
a backwards wall-clock adjustment can change their verdict without a writer.
Gate placement, acquisition (including stale takeover), and finish use
`cache_writer`. `tombstone_negative_cache` stores only per-ID negatives under a
per-owner generation; absence for one conversation never proves owner-wide
absence. `record_deletion` invalidates it. These hints remain bounded to 30
seconds and never authorize reuse without the durable token. No deletion TTL
cap is raised. Per-session memo entries on listen/pusher are bounded and closed
on teardown; late executor leaves cannot reuse a closed holder.
The older `fsr_read_cache` hints behind `tombstone_negative_cache` and
`legal_hold_fence_cache` use a fixed managed-deployment ceiling of 30 seconds;
their TTL environment names are not deployment tuning knobs. Optional local
overrides can only shorten that ceiling. This is separate from the WQ26
token-certified process-local negative LRU below, whose second bound is 60
seconds. Rollouts use each family's declared reader levers.

## Measurement

### Token-fenced negative lookups (omi-pipeline, owner lead2)

`privacy_negative_lookup_cache` uses the existing 0–100 percent cohorts. Zero
is the kill switch. `privacy_checks_shadow` selects shadow mode within that same
new-lever
cohort: every lookup stays live, and generation-memo hits are bypassed so the
walk supplies comparisons. With the new lever at 0, existing decision shadow
behavior remains unchanged. No second new lever is introduced. The new lever
replaces retired `batch_privacy_memoize` one-for-one (lead2 ruling 258db3 (03)).
Its class, caller plumbing, memo-only replay assertions and deployment literals
are removed. The shared env registry/flag-budget slot remains
`FIRESTORE_READ_LEVERS`; individual levers have no separate budget entry.
No cache cohort is enabled by this PR. Runtime config changes only remove the
retired key, including the worker's former 100% value.
This is independent of `privacy_ttl60` and its Firestore kill document; it never
touches Redis or seeds an older deletion-marker cache.

Only real NOT_FOUND reads of per-ID conversation tombstones and conversations
can seed the process-local 50,000-entry LRU. The live batch privacy walk and
every authorizing memo check read `account_deletions/{uid}` in their own
transaction because a legacy marker writer can commit without rotating the token.
Entries expire at 60 seconds, measured before the authoritative read, and
carry the client's plane, owner, exact document path and token/server revision.
Every reuse requires an uncached token read in the same authorizing transaction.
Malformed/missing/blocked tokens, nontransactional calls and full-row exports
stay live. The retired WQ12 snapshot memo cannot seed or certify these hints.
Metadata-only conversation creates/upserts rotate the token too; existing-only
updates may skip rotation only when they cannot change privacy authority.
Legal-hold writes rotate the token, but hold adjudication remains in the
existing legal-hold fence; the batch walk does not introduce a new hold policy.

`privacy_negative_lookup_total{collection,mode,result}` has bounded collection
labels (`account_deletions`, `deleted_conversations`, `conversations`, `other`),
mode `shadow|enforce`, result `hit|miss|mismatch`. A shadow hit is a compared
candidate NOT_FOUND; a live document is always a mismatch, even within TTL.
The denominator for qualification is shadow **hits**, not cold misses. Both
Cloud Run keep-lists retain it; GKE PodMonitoring retains application counters
without a name keep-list. The GPU worker registers the counter on its private
metrics registry, and its pod parent merges each child's series with a
`worker_process` label. Isolated sync workers fold the counter across exits.

### Automatic negative-lookup stop (SCA-3508)

A shadow hit that finds a document, or any decision disagreement (including
`stale_block`) on a role running the negative lever, latches local reuse off
before telemetry. A separate bounded write sets
`ops_kill_switches/privacy_negative_lookup_cache.disabled=true` on the same
Firestore plane. It survives rollback of a refused transaction. A lost
acknowledgement permits one idempotent retry. A failed publication stops the
detecting process only. Treat that as an emergency rollback, never as fleet
confirmation. A process fault also forces live reads.

Only explicit boolean `disabled=false` permits enforcement. The first would-be
hit in a walk reads this document in the authorizing transaction. A missing,
malformed or unreadable switch falls back to live reads. Further hits in that
walk share the read. A hint predating the switch revision cannot be used.
Off, shadow and cold walks pay no switch reads. Shadow always reads live.
Count the switch when measuring net savings. A walk skipping a single document
breaks even on reads. Hints cannot populate an owner or generation memo.

Both mismatch counters expose initial zeroes. Require real completed shadow
hits and complete scrape coverage separately. Stop on the first nonzero sample
or increment of `privacy_decision_mismatch_total` or
`privacy_negative_lookup_total{result="mismatch"}`. The latter counter also
exports `guard_trip` (published), `guard_unconfirmed` (publication failed),
`guard_fault` (local failure) and `guard_disabled` (permission absent or off).
The log includes the cause and rollback pair, never document identifiers.

Keep the Go account deletion adapter dark until admitted separately. Its
marker, gate and erasure-page transactions rotate the owner token and notify
the configured post-commit observer. Only completed wipes create one
`batch_privacy_late_sweeps` account intent in the marker commit. The existing
Python reconciler verifies the completed marker and absent user before erasure.

Release owns activation and recovery. Keep both levers at 0 and certificates
off until installed writers, sweep coverage, telemetry and automatic restoration
of a pinned ready 0/0 revision and durable config are verified. Start with
100/100 shadow (negative/checks) and require at least 10,000 compared hits,
all eligible collections covered, no gaps, errors or mismatches. Rehearse the
switch on the target plane before admitting enforcement. For the approved
10/10 then 100/10 stages, retain the sampled shadow and compare total billed
reads per completion, health and sweep outcomes with the cert-off baseline.
Use evidence gates under ruling R-20261215-01. This change enables no cohort.

On any trip or loss of telemetry restore both levers to 0/0, verify actual
traffic and rendered config and investigate the writer before requalification.
Never assume the previous revision is 0/0. After repair, replace processes to
clear local latches and explicitly re-arm the switch under Release control.
No automatic reset occurs.

All labels are closed enums with no owner, conversation, job or session IDs.
Point reads retain their historical SDK caller labels through a closed privacy
override, so adding the instrumentation does not move the baseline into a
generic helper bucket. Aggregate billed-read probes still include shadow work;
use the separate live/shadow counters when measuring the live decision path.

| Metric | Meaning |
| --- | --- |
| `privacy_check_calls_total{family,mode}` | Calls, including invalid inputs and nested fences |
| `privacy_checks_total{family,mode,reason,plan_group}` | Allow/block/error decisions |
| `privacy_check_reads_total{family,mode,result,plan_group}` | Issued point reads, hit/miss/error |
| `privacy_conversations_walked_total{mode}` | Distinct conversation nodes walked per check |
| `privacy_session_cycle_operations{plane,family,mode,kind}` | Completed 60-second intervals: listen after bootstrap; pusher from websocket entry, including bootstrap |
| `privacy_shadow_checks_total{family,result}` | Match/mismatch/error denominator |
| `privacy_memo_requests_total{family,result}` | Hit/miss/ineligible repeat-key denominator |
| `privacy_decision_mismatch_total{family,reason}` | Decision disagreement; never a read-count comparison |

Mismatch logs contain only fixed family and decision names and are sampled to
one line per family/minute. Shadow reads have their own `mode=shadow` label so
they do not inflate the live baseline. Qualification needs actual eligible memo
hits on each candidate family/plane and a match-plus-mismatch denominator;
ineligible live fallbacks or shadow errors do not prove cache correctness.
Unresolved shadow errors or missing candidate coverage block qualification.
Compare each plane against its own lifecycle baseline; pusher's first complete
interval includes setup checks, while listen resets its census after bootstrap.

## Current API owner-memo admission (2026-11-17)

The margin-40 lead's O2b stage-2 order recorded the source target only for
prod Cloud Run backend, backend-sync and backend-integration, following the
100% live-shadow qualification under David's 2026-11-04 evidence-based privacy
gate and Release's stage-1/native-5xx disposition. The later incident and current
hold described below require fresh admission; the gate itself is not waived.
The durable source for those three APIs is owner enforcement 100, shadow 0,
decision cache 0, negative cache 0 and TTL60 0; see the
[runtime-source contract](../../deploy/runtime_env/README.md#api-owner-memo-source-carry-o2b-2026-11-17).
Backfill remains owner enforcement 0/shadow 10/decision cache 0. Other role and
family admissions remain separate; no worker/GKE/global default expands here.

The margin lead records that David's 2026-11-04 gate was met from
2026-11-16T23:40Z through 2026-11-17T01:40Z: two hours of live shadow at
100 percent, zero mismatches, with the automatic kill armed. This is historical
qualification, not a waiver of the automatic-trip requirement. The owner memo
serves only when `privacy_checks_shadow` is 0; enforcement therefore emits no
mismatch comparison stream and the comparison guard cannot trip automatically
in that state. The safety mechanism on each served decision is the token
re-read in the caller's transaction, with the existing writer fences. A sampled
live comparison alongside enforcement is owed as a code follow-up commissioned
by the margin lead; this source carry does not implement or validate it.
Retain the authority-unavailable/audio/5xx stop conditions.

The subsequent 2026-11-17T04:56Z guard/receiving-vector incident supersedes the
earlier source admission. Release holds this carry until the margin lead
reconciles the current runtime/guard disposition and explicitly admits the
corrected source. The existing kill remains set; neither this historical
qualification nor the source literals authorize clearing it or reactivating
enforcement. Release's runtime inverse is enforcement 0 with shadow 10, or
the existing privacy kill document. Reconcile source before the next train
after an inverse. Source merge is not runtime acceptance, writer coverage or
measured savings.

### Historical owner-level decision memo packet (before the API admission above)

SCA-2190 re-land: candidates remain on (`bpp_owner_memo:100`), but serving an owner memo also requires the separate `bpp_owner_memo_enforce` admission lever (default 0). Old, missing or malformed config therefore cannot admit a new image to owner enforcement. This packet explicitly keeps admission at 0; only the cost lead may authorize a later reviewed config change after qualification. One entry per (client, uid) holds the
token version, generation, the conversation-id union a walk certified and the
user sync default. Every use re-reads the token in the caller's transaction and
requires token, server revision and generation to match; ids outside the
certified union are walked live in that transaction; BLOCK is never stored; the
kill switch `ops_kill_switches/privacy_decision_cache` is consulted before every
served decision. `privacy_ttl60` stays off and is not used here.

A served decision exports no rows for ids the entry has already certified.
Unseen ids are walked live and their rows ARE exported, so a `snapshots=`
caller can receive a partial export; the projection, intake, retention and
custody consumers read any row they still need themselves.

Shadow window to run before any owner-memo enforcement admission:

- Before interpreting any match count, read
  `ops_kill_switches/privacy_decision_cache` and require it to be clear. Require
  a present `privacy_ttl_cache_disabled = 0` series and
  `increase(privacy_ttl_cache_switch_reads_total{result="clear"}[window]) > 0`
  for **each serving service** over the same observation window, plus positive
  `candidate_source="owner_hit"` comparisons on each eligible shape. A set switch makes the owner comparison window vacuous even when
  fresh-read comparisons match. The old kill guard left this switch set from
  2026-11-04T22:50:25Z through 2026-11-16 (confirmed by David's ro-prod read);
  release cleared it at 2026-11-16T23:39Z after old revisions drained (reported
  by the release lead); owner hits then appeared on every shape and service
  with zero mismatches. Enforcement stays off. These observations do not replace
  the qualification gate.
- Keep `bpp_owner_memo:100` and `bpp_owner_memo_enforce:0`; set
  `privacy_checks_shadow:10`, `privacy_negative_lookup_cache:0`, and `privacy_ttl60:0`.
  This 10% stage is diagnostic; the current qualification policy below requires
  100% live shadow for two hours after synthetic/replay proof.
  Clearing shadow alone NEVER admits this memo: the enforcement gate stays off.
- For the sampled 10% of uids every transactional batch check serves the LIVE
  decision and then compares an owner-memo candidate. That covers all three
  previously unshadowed shapes: attempt-scoped calls, the store/retention
  `no_attempt` calls and the `snapshots=` callers (projection, intake). Gating
  shadow on an attempt, or skipping export callers, would leave those paths
  enforcing with no comparison and a zero `stale_allow` there would be
  structural, not evidence.
- The candidate receives a throwaway export dict, so a comparison can never
  publish rows or perturb the caller's export.
- Unsampled uids do not enforce either: while any `privacy_checks_shadow`
  percentage is set, the owner memo serves no one, so the unsampled cohort
  serves plain live decisions (baseline reads, no memo saving) until the
  lever clears. Nothing the comparison cohort has not validated serves a
  decision during the window. Nontransactional provider-STT preflight stays
  live and never enters the memo path (no transaction); it is live by
  construction in every stage, so no later lever or stage enforces the memo
  there. The already-shipped attempt-scoped id-set memo keeps its existing
  levers and behavior throughout; it is not part of this release's change.
- The negative lookup cache must stay off for the window: with it on,
  `negative_shadow` wins and the memo neither enforces nor compares.
- Gate: `privacy_decision_mismatch_total{family="batch",reason="stale_allow"}`
  is zero and `privacy_shadow_checks_total{family="batch",result="mismatch"}`
  is zero, with `candidate_source="owner_hit"` comparisons observed on every
  shape above. A zero comparison count is not evidence: it means the negative
  cache is still on or the window is not set.
- Read cost: the window saves nothing. Sampled uids roughly double their reads
  — a cold owner pays the live walk plus the candidate walk, a warm owner pays
  the live walk plus the candidate's token and deletion-marker reads, and every sampled check adds
  one observation token read. Snapshot callers add per-new-id reads on
  candidate misses. The unsampled cohort returns to baseline live reads. At
  10% sampling that is about +0.5 read per check across the fleet, plus the
  baseline (no-saving) reads for the unsampled 90% until the window ends.

### Diagnosing a missing owner-hit denominator

Read `ops_kill_switches/privacy_decision_cache` directly and check both
`privacy_ttl_cache_disabled = 0` and
`increase(privacy_ttl_cache_switch_reads_total{result="clear"}[window]) > 0`
on each serving service over the observation window (for example `[30m]`
during diagnosis or `[2h]` for live qualification). Both metrics must be
exported by that service's keep-list. The gauge initializes to zero at import;
its presence alone proves no switch read. The counter increments only on
actual polls, with closed outcomes `clear`, `disabled`, or `error`; cached
lookups do not increment it. Require positive clear reads together with the
zero gauge, the direct document read and owner-hit comparisons. A fleet
`max=0` from other planes is not proof that a Cloud Run worker read its switch.
A switch read failure is fail-closed (`1`), just like an explicit disable. Neither shadow candidates nor
enforcement may bypass it. An unreadable switch reproduces fresh-read
candidates on no-attempt/export paths and session hits on attempt paths with
no owner hits, even with all memo levers on.

Do not admit enforcement to diagnose a zero-hit window. The candidate already
sets `owner_candidate=True`, which bypasses enforcement admission and the
fleet-wide shadow gate, while retaining the transaction, owner lever, kill
switch and token eligibility checks. It stores successful live walks in the
same owner memo used by enforcement. Neither an attempt scope nor token mint
is required for an owner with a usable token. New conversation ids are checked
live on an owner hit and still report `candidate_source="owner_hit"`.

Inspect `privacy_memo_ineligible_total` by `reason,caller`: transactional export
calls reporting `reason="snapshots"` mean the owner path was off at its gate,
not that their throwaway export changed a cache key. `privacy_memo_requests_total`
with `result="no_token"` is not a count of all unusable tokens: it only increments
when minting is allowed by the caller and `_mintable` accepts the snapshot.
Missing server revisions, blocked tokens and non-integer generations can
prevent eligibility without incrementing that series. Unsupported schema
versions are mintable and do increment `no_token` when the caller permits
minting, even if `bpp_token_mint` is off and the scheduler therefore does nothing.

Candidate exceptions increment both the existing error denominator and
`privacy_owner_shadow_error_total{shape="attempt|no_attempt|snapshots",error_class="..."}`.
Error classes are a closed allowlist: `deadline_exceeded`, `aborted`,
`failed_precondition`, `permission_denied`, `resource_exhausted`,
`service_unavailable`, `invalid_argument`, `timeout`, `value_error`, `type_error`,
`artifact_read_limit`, `runtime_error`, or `other`. Custom class names and exception messages are never
exported. Compare errors by service and shape; a caught error has no effect on
the live result and does not qualify a candidate. For example:

```promql
sum by (service_name, shape, error_class) (
  increase(privacy_owner_shadow_error_total[30m])
)
```

## Deploy and ramp

**Correction 2026-11-17 — calendar soak requirements superseded.** David's
2026-11-04 ~17:10Z ruling replaced calendar soaks for **all Firestore read
levers**, including the 14-day privacy shadow: privacy/deletion levers require
**evidence, not time**. Require zero mismatches across at least approximately
1,000 synthetic plus replayed risky transitions, then **two hours of live
shadow at 100%**, with an automatic kill switch on the **first mismatch**.
The old 14-day clauses in steps 3–4 below are retained as superseded history;
they must not govern admission. Writer coverage, privacy contracts, mismatch
classification and baseline economics still apply. This correction does not
admit enforcement; the cost lead owns that separate decision.

1. Lead deploys writer code: **listen → pusher → Cloud Run** (backend,
   backend-sync, backend-sync-backfill, desktop-backend and other serving
   writers) **→ jobs/operator producers**. Verify the running artifact at
   every writer plane; no mixed old writer can remain before shadow qualification.
   Standalone scripts that bypass `database._client` must install the write
   fence before creating a client; the signup-platform backfill does so here.
   Staging/migration tools are not authority to enable production caching.
2. Record each slice's pre-ramp live read baseline. Enable
   `privacy_checks_shadow` for the sampled cohorts, then all planes. The memo
   candidate runs **after** live allow/block, never changes it and never writes
   to the caller's export (it gets a throwaway copy). Shadow wins if an
   enforcement lever is also present.
3. **Superseded calendar clause (see correction above):** Require **at least 14 days** of all-plane shadow and **zero unexplained
   `privacy_decision_mismatch_total`**, plus the emulator writer matrix and privacy contracts.
   Count/classify benign concurrent ordering rather than discarding it. Grade
   memo economics against the scope's 30% repeat-key hit-rate bar; a cache with
   insufficient repeat-key traffic has no demonstrated saving.
4. **Superseded calendar clause (see correction above):** Infracost owns expansion and the first enforcement decision is due **14 days
   after shadow reaches all planes**. Remove shadow for the qualified cohort,
   then ramp `bpp_generation_memo`, `legal_hold_fence_cache`, and
   `tombstone_negative_cache` separately to **5% → PASS on two ticks → 100%**,
   against their own pre-ramp baselines. `privacy_session_token` is a combined
   session lever: in listen/pusher it enables both external-fence and tombstone
   candidates even when the family levers are off. Ramp it separately with both
   families' baselines and coverage; rollback it for a mismatch or regression in
   either family. Keep `privacy_decision_mismatch_total` clean; any unexplained
   mismatch stops ramp.
5. Roll back by turning the new enforcement and shadow levers off. The reader
   path uses the same live Firestore reads in the same order as before; mandatory
   writer tokens remain. There is no data migration to reverse.

The reviewed scope's **$45–58/day** is an estimate, not a result of this PR.
Batch reuse is the main candidate saving. The safe external fence can reduce
two point reads to one on warm decisions. A tombstone check still needs one
token read (versus one original tombstone read), and cold candidates add reads;
do not book the original slice-3 savings. Report absolute readouts and vendor
spend against each baseline, without double-counting NOT_FOUND reads. Strict
Redis writer fencing could remove the warm token read, but has no approved
saving until measured and is not implemented here.
The always-on token adds writes and potential per-owner contention; include
`batch_pipeline_privacy` write volume from the existing write probe in the net
cost readout. The scope's dollar estimate does not measure that new write cost.

## Verification

Run unit files through `backend/test.sh` with `BACKEND_UNIT_TEST_FILE_LIST` and
the workspace `bin/omi-heavy run -- nice -n 19` wrapper. The batch writer
matrix in `tests/integration/test_bpp_generation_fence_emulator.py` requires an
explicit loopback Firestore emulator, has no cloud fallback, and tests actual
writer families, failed CAS, transaction retry, bulk writes and subtree erasure.
`test_privacy_shadow_and_session.py` includes deliberate missing-token-bump
mutations: shadow must report stale allow while returning the live block.
Run the hermetic listen/sync e2e harness and privacy-contract tests before push.

From the product worktree, create a scratch file listing these unit paths:
`tests/unit/test_bpp_generation_fence.py`, `tests/unit/test_bpp_generation_memo.py`,
`tests/unit/test_privacy_shadow_and_session.py`,
`tests/unit/test_batch_privacy_conversation_fence.py`,
`tests/unit/test_batch_pipeline_privacy.py`, `tests/unit/test_fsr_wq12_batch_privacy.py`,
`tests/unit/test_legal_holds.py`, `tests/unit/test_conversation_tombstones.py`,
and `tests/unit/test_fsr_s4_caches.py`. Run
`omi-heavy run -- nice -n 19 env BACKEND_UNIT_TEST_FILE_LIST=<scratch-list> BACKEND_PYTEST_WORKERS=1 bash backend/test.sh`.
Run the full hermetic harness with
`omi-heavy run -- nice -n 19 bash backend/testing/e2e/run.sh`; retain its default
timeout and do not supply cloud credentials.

For the writer matrix, `make setup` supplies the pinned Firebase CLI. Start its
Firestore emulator with a scratch Firebase config on loopback and a `demo-`
project, then invoke the same `backend/test.sh` contract with
`BACKEND_PYTEST_MARK_EXPR=integration`, `OMI_ENV_STAGE=local`, and a list containing
`tests/integration/test_bpp_generation_fence_emulator.py`. Use Firebase
`emulators:exec --only firestore --config <scratch-config> --project demo-privacy`
inside `omi-heavy run -- nice -n 19` so emulator shutdown is owned by the harness.
The test refuses missing/non-loopback `FIRESTORE_EMULATOR_HOST`; do not fall back
to a cloud project. Verify that the emulator listener has stopped afterward.
