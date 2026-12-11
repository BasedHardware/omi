# Batch allowance parking (SCA-2195)

Current `held / allowance_exhausted` GPU jobs enter `allowance_held` with
`merge_pending=false`. Every recording, immutable identity, attempt history,
policy snapshot and obligation remains when the job enters the hold. Unclaimed
free-tier staged audio still parked after rollover has 60-day server retention,
measured from staging. At day 59 the backstop moves the held job to
`dead/input_expiring` ahead of the day-60 GCS staging lifecycle deletion.
David Zhang authorized that 60-day server retention on 2026-12-08
(`event:ev-b0911b15627430e5ea3f`, SCA-6157 comment
`01a2571b-6843-7416-bbdf-ac6c5b921941`). Mobile UI copy is SCA-7497.
See [held-staging-inputs.md](held-staging-inputs.md#allowance-holds-day-59-is-a-backstop).
A previous sticky hold without a current decision never qualifies. Provider-STT,
fair-use, budget-only denials, allowed/decisionless retries and worker failures
keep their existing recovery.

## Readers, writers and sweeps

Sync upload intake can establish a monthly allowance refusal after it has
selected the Omi-funded GPU route. The bounded probe uses the same batch-funded
resolver with an already verified monthly usage total. An unavailable total,
budget denial or ambiguous decision leaves the upload on the ordinary worker
path. Sync upload enforces the independent Unlimited V2 backfill day cap. The
admission transaction rechecks the release cursor and usage period before
inserting the job and owner's held count together.
New holds have no ready-queue link, so workers predating SCA-2195 cannot lease
them. Observe committed uploads with
`omi_stt_cap_dispatch_decisions_total{path="batch_intake",outcome="held",reason="allowance_exhausted"}`.
The `batch_allowance_intake` log also records the number of parked units per
commit.

`Scheduler.defer` (GPU worker and backend) parks new refusals transactionally;
`Scheduler.recover` (both services) parks old-worker retry decisions. The
operator migration and scheduler use the same CAS helper in
`database/batch_pipeline_allowance_hold.py`; the backend controller depends on
that persistence layer and the scheduler, with no reverse import or cycle. `allowance_holds` stores one
owner-keyed generation, active count, claim and release cursor. The backend
maintenance leader checks at most 20 owners per 30 seconds; each owner is due
no more often than five minutes when caught up. Under a large owner population,
the bounded due queue adds latency (about 55 minutes for 2,202 continuously
held owners with one leader at this rate). There is no per-recording poll.

The generation reads both the commercial subscription and
`referral_campaign_grant`. It hashes commercial authority/validity, campaign
enablement, the grant fields admission consumes, the shared effective plan
projection, and the UTC usage month. Grant claims/extensions and starts, expiry
or paid-coverage time boundaries therefore change discovery even without a
commercial write. Other usage counters and profile fields do not. This uses
`effective_subscription_payload`, the same promotion composition as admission;
it does not introduce an entitlement rule or require writers to send a wake. Funded allowance is evaluated once per changed generation, with
unavailability and invalid usage retried rather than recorded as a denial. A successful change
releases existing rows in `(capture_at, segment_id)` order in pages of 100;
each transaction appends through the existing scheduler and still requires
ordinary admission before compute. A new refusal during the pass stays parked
until the next generation. The durable cursor and claim survive restart and
prevent overlapping controllers from releasing twice. Empty owners retire;
conversation purges decrement the held count in the same transaction as job
deletion and refresh the shadow. A repeated purge cannot decrement it again.

Changed query membership:

- Generic retry recovery: new holds no longer match `state=retry`; recovery
  recognizes current holds written by an older worker before requeueing them.
- All pending predecessor, fresh selection and queue-age queries: parked jobs
  leave `merge_pending=true`, so even old readers cannot walk them or block a
  later entitled result. Result-log and projection predecessor fences remain.
- Retry-age samples: parking moves any historical `retry_started_at` out of
  the live index, preserving it as `allowance_retry_started_at` for restoration.
- Timeliness active/uncommitted state lists exclude `allowance_held`. Its
  separate `omi_batch_allowance_held_units` gauge uses an hourly leader-only
  COUNT, never per-row or per-scrape queries. Cloud Run GMP and both dev/prod
  Prometheus bridge allowlists export the gauge; the release must carry that
  monitoring wiring as well as the application image. The census registry declares this
  as held stock without a late-work alarm.
- Privacy revocation accepts parked jobs if release encounters a fence. Account
  erasure includes the new owner index and the Postgres shadow copy.

Deliberately unchanged: projection assignment/finish/follow-up and privacy
projection walks query **result receipts**, which an allowance-held job has
never produced; no held job enters those indexes. Quarantine/dead-letter,
provider/vendor, record-pending, and artifact-cleanup sweeps retain their own
state predicates. Staging-input source-age monitoring (`timeliness_sample`),
pre-expiry operator recovery (`redrive_staging_inputs.py --scope allowance`), and
day-59 terminal disposition (`input_expiring` with `input_expiring_leg=allowance`,
decrementing `allowance_holds.held_count`) cover both `allowance_held` and
exhausted-allowance `retry` staging inputs so source expiry is detected before
day-60 bucket deletion while preserving privacy and entitlement fences. Explicit
privacy erasure still visits all an owner's recordings, including policy holds;
parking never hides data from deletion requested by the user. No fresh-picker or
metered-provider-release branch is changed.

## Migration and mixed versions

The release owner creates the registered Firestore indexes as step 0 and
verifies READY. Obtain rollout go before the first default-on deployment: new recovery
already parks old retries incrementally. Deploy the backend release controller
first, then every GPU
worker that writes refusals. Old workers still write retry and new recovery
parks them. Old stores/readers ignore the new state and see
`merge_pending=false`; they cannot accidentally lease, publish or expire it.
A new worker with an old backend retains the held recording until the backend
controller is upgraded. Do not revert all controllers while parked stock
exists. The new table is mirrored and included in owner purge; Postgres doc
mode adds the indexes in migration 0008; the merged owner cursor owns 0007.

Dry-run (ro-prod; all output is counts, no document scan or checkpoint write):

```sh
python backend/scripts/batch_pipeline_allowance_migration.py --stage prod --dry-run
```

`allowance_retry` is a candidate count: migration additionally refuses rows
with a live token/lease, existing result or provider route. After independent
review and the rollout lead's explicit go, the **release owner** applies with
prod-operator:

```sh
python backend/scripts/batch_pipeline_allowance_migration.py --stage prod --apply \
  --confirm-reviewed-rollout-go --max-pages 10000 \
  --concurrency 32 --max-rows-per-second 50
```

Run **one driver process only**, after stopping/waiting for any earlier driver.
`--concurrency` defaults to 1 (the original sequential path), accepts 1..32, and
limits concurrent owner groups. Within each page, rows sharing `owner_key` run
in document-ID order, including commit; different owners can finish out of order.
The shared DB executor can impose a lower worker ceiling if configured below 32.
`--max-rows-per-second` defaults to unlimited; a positive finite value sets a
single process-wide token bucket shared across pages and workers. Every row
transaction **attempt**, including SDK/contention retries and fenced/no-op rows,
takes a token before BeginTransaction, so low rates never wait with a transaction
open. Capacity is one token: at 50/s it spaces permits
by at least 20 ms and does not accumulate an idle/page burst. Already permitted
in-flight attempts can finish together; checkpoint transactions and individual
document reads are not row attempts and are outside this rate. Never multiply
the limit by running another driver. Stop on any unexpected error; in-flight
transactions drain, no new rows start, and the failed page is not checkpointed.
The stop line is `{"errors": N, "error_type": ..., "retryable": ...}`, plus
`cause_types` for the explicit cause chain (`__cause__`, and `RetryError.cause`) and `sibling_types` when other
concurrent owner groups also failed on that page. It names only exception
classes, never a message, which can name documents. `retryable: true` means
every failure on the page, through its whole cause chain, is a transient
Firestore/RPC class (Aborted, DeadlineExceeded, InternalServerError,
ResourceExhausted, ServiceUnavailable, an expired transaction), exhausted
transaction contention, or `MigrationOwnerChanged` (a discovery hint went stale
before that row was parked), and no link in any chain is a fatal RPC status such as PermissionDenied or NotFound. Because the failed page is replayed idempotently,
the release owner may relaunch such a stop from the retained checkpoint under
the standing recovery disposition on SCA-2198. Any other stop stays stopped for
the tool owner.

Each page discovers at most 100 candidate rows, rechecks every row transactionally,
and CAS-advances `<namespace>_migrations/allowance_parking_v1`. A crash can replay
one page; state-CAS prevents duplicate holds or counter increments. A failed
page does not advance progress. Re-run to resume. Completion resets the cursor,
allowing a subsequent pass to catch old-worker writes behind it. No user data,
audio, queues or entitlement authority is read by dry-run or printed by apply.
The concurrent discovery projection includes only `owner_key`; the candidate
filters, document-ID ordering, cursor and 100-row bound are unchanged. This key
is a scheduling hint, verified against the job inside every transaction attempt.
An owner mismatch fails the page before parking that row. The progress document
is written only after **every** row has finished; the CAS detects a competing
driver but is not permission to operate multiple drivers.

### Migration latency and completion planning

Release-owner production canary, started **2026-11-17T04:37Z**: approximately
400 rows in six minutes, reported **1.16 rows/s**, zero fenced and zero errors.
This is the supplied production baseline, not a new measurement of this change.
The supplied candidate stock was 1,264,556 rows; refresh count-only aggregates
before applying. At 1.16 rows/s that stock needs about **12.6 days**.

For an eligible row with no conversation and uncached live privacy checks:

| Operation | Sequential RPCs | Concurrent RPCs |
| --- | ---: | ---: |
| BeginTransaction | 1 | 1 |
| Read job and allowance-owner bookkeeping | 2 | 1 BatchGet (same two documents) |
| Privacy: account deletion, user, privacy generation | 3 | 3 |
| Commit job + allowance-owner writes atomically | 1 | 1 |
| Total per successful attempt | 7 | 6 |

Each distinct conversation/redirect hop adds its existing tombstone and
conversation reads. Cache/shadow levers, retries, SDK read retries and competing
controllers can change these counts. Page discovery adds one billed read per
candidate; page progress read, query and transactional checkpoint add about five
amortized RPCs per page. BatchGet removes one network round trip, **not** a billed
document read. The privacy decision is still checked at each row's commit fence;
never reuse a per-owner decision across transactions. The owner hold document's
`revision` and `held_count` writes make within-owner concurrency counterproductive.

The 0.862 s/row baseline does not contain an RPC latency trace. Assuming all seven
RPCs have equal latency, batching predicts 0.739 s/row. With 100-row page barriers,
distinct owners, no retries, and five page RPCs at the same assumed latency:

| Concurrency | Row-only ceiling (rows/s) | Including modeled page RPCs (rows/s) |
| --- | ---: | ---: |
| 8 | 10.4 | 9.8 |
| 16 | 19.3 | 17.3 |
| 32 | 33.8 | 28.0 |

These are planning estimates, **not sustained production results**. Faster page
RPCs could reach 30..34/s at 32 owners; the supplied baseline alone cannot establish
the 30/s target. Measure a bounded canary at 8, 16, then 32, with the rate ceiling
kept at 50 throughout. Owner skew, longer privacy chains, transaction retries,
client-to-database latency and page barriers can reduce throughput. If the
32-owner canary stays below 30/s, use a release-owner-approved runner nearer the
database or return measured RPC timings to the rollout lead; do not raise the
concurrency/rate bounds or weaken fences. The one-owner bound is still roughly
one row's latency per commit.

At measured sustained 30/s, 1,264,556 rows take **11 h 43 m**; at 50/s, **7 h 2 m**.
The existing `--max-pages 10000` cap covers at most one million candidates per
invocation. Run the command above, then resume with the same command if its last
report has `complete: false`; the stock needs approximately 12,646 pages in total,
so normally two sequential invocations. Never overlap them. Printouts remain only
examined/parked/fenced/complete counts. Runtime rollback: stop the driver, wait
for it to exit, and resume with `--concurrency 1` and the same rate ceiling. Keep
the durable progress document; do not undo safely parked rows to roll back speed.
No saving is claimed by this tool change or its synthetic/emulator tests.

## Rollback and production acceptance

Set `BATCH_ALLOWANCE_INTAKE_PARK_ENABLED=off` on upload-serving roles to stop
new intake holds. Existing holds still release and newly refused jobs still
park through the worker and recovery paths. For rollback past the original
parking protocol, turn intake parking off before disabling the controller
and worker parking below. Keep the parking-aware controller until held stock
drains.

Kill switch: `BATCH_ALLOWANCE_PARK_ENABLED=off` on **backend-integration and
every GPU worker**, read live per transition; unset/on keeps parking enabled.
The controller returns existing holds to their former `retry` path in bounded
100-row ticks, restoring `merge_pending` and the saved retry clock. This is a
deliberate gradual rollback (at most 12,000 rows/hour with 30-second ticks), not
an instant million-row requeue. Keep a new controller deployed until the
`allowance_held` count reaches zero, then old code is safe. Partial fleet rollback
can repark refusals on hosts still on; verify the switch on all writers.

Never enable `BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED`. No GPU capacity,
allowance amounts or funding rules change. No production migration has been
authorized by the command's existence.

The release owner records merged SHA, indexes, serving revisions on both planes,
migration counts and automatic release of an entitled test owner's holds. The
Firestore cost owner records matched full-day before/after reads per completed
audio-hour, over-SLA counts and requeues on SCA-2173. Compare the new held gauge
and census separately from lateness; a lower late-work count alone is not
evidence of processing. `job:batch_allowance_hold:tick` attributes controller
reads. SCA-2015 owns the residual fresh-selection defects.

## Read planning envelope (round-1 correction)

The prior 606-read release-page / <7M-day declaration understated queue-tail
and privacy reads. It is withdrawn. Tests exercise the actual
`FirestoreTransaction`, scheduler and flush on the strict document fixture:

| Path | No conversation | One conversation | Two redirects |
| --- | ---: | ---: | ---: |
| Release into an existing queue (distinct held/tail conversations) | 9 | 16 | 24 |
| Migration parking | 6 | 8 | 12 |

Counts include one discovery read per row. Release reads owner, job, control,
queue and tail, then privacy for **each distinct job identity**, not just the
released job. Conversation tombstones and redirect targets add reads. These
are synthetic source-derived measurements, not production billing evidence.

The revised planning reserve is **64 reads per released or migrated row**:
up to two attempts (one retry), short redirects (up to two per source in the
tested profiles) and shadow refresh. A release page of 100 plans 6,406 reads,
including controller metadata overhead. A 1M-row generation burst plus at most
691,200 owner metadata reads across prod/dev plans **<65M reads/day**. A separate
1M-row migration pass plans **64M reads**. If both occur together, disclose the
combined **<129M-read** planning envelope before go. Unchanged owners incur
only metadata polls; held recordings are not walked.

This is planning headroom, **not an enforced maximum**: the privacy fence can
follow up to 256 documents, and SDK/contention retries, shadow settings, repeated
passes or repeated generation bursts can cost more. The rollout lead must
accept the revised envelope alongside latency and rollback pacing before the
first default-on deployment or migration. Longer redirect chains, more than
two attempts or extra passes require remeasurement and budget revision; do not
use the earlier <7M declaration as release approval. Measure actual attributed
reads on SCA-2173 and retain count-only output. These reserves cover the new
parking/release state transactions; the existing funded-allowance usage-ledger
read once per changed generation and subsequent normal admission/projection
work remain separate measured workloads, not zero-cost operations.

## Month rollover does not release held audio (SCA-6157)

David, 2026-12-01: over-allowance audio stays parked until the owner chooses
to process it. `BATCH_ALLOWANCE_ROLLOVER_HOLD_ENABLED` (on unless `off`,
backend controller) makes a generation change whose period-free `authority`
digest is unchanged, i.e. only the UTC usage month rolled over, an
acknowledgement without a release pass. Plan, grant, paid-coverage and
support-credit changes alter `authority` and still release. The generation
digest itself is unchanged, so deploying this causes no re-offer wave.

An owner row acknowledged before `authority` was stored is matched by its
generation instead. If the stored generation equals the generation that
today's authority produced in one of the previous three UTC months
(`ROLLOVER_LOOKBACK_MONTHS`), only the month changed and the hold stands.

A miss is ambiguous. It is decided by the owner's current record, not by how
old the row is:

- **Plain free** (`plain_free`): the stored plan is `basic` or `free`, and
  there is no grant or support-credit field at all. The owner stays held and
  is counted as `legacy_free_held`. For such an owner, a changed generation can
  only fund the monthly free allowance, which the 2026-12-01 policy does not
  spend on held audio.
- **Anything else** (a paid plan, or any grant or credit field, even an expired
  or disabled one): the owner keeps the legacy release and is counted as
  `legacy_generation_unmatched`. Paid, grant and credit releases are never
  withheld.

Rows with no stored generation at all (an owner parked for the first time) are
a `first_check` and behave as before. Every visit, with the switch on or off,
stores `authority`. That clears the legacy condition for the next rollover.
Free held stock therefore does not depend on how many active rows still lack
`authority`. That number can stay above zero: a capped owner batch, a draining
owner, a lost claim or a failed entitlement read all skip a visit.

Coordinated B+D activation is unchanged. It still requires all reader roles
serving, Pipeline's custody-recovery and DEEP-throughput sign-off, and the
SCA-2173 cost record. Once this change serves on every reader role, free held
stock no longer depends on the counts-only missing-`authority` sweep. Pipeline
decides whether that sweep remains an activation gate.

Pre-activation evidence (switch `off`, from GMP):

Verify the serving Integration revision has the [GMP keep rule](../listen_pusher_pipeline/changes/2026-12-11-gmp-allowance-and-diagnostics.md)
for the generation counter. An absent series cannot establish zero releases.

- Every reader role serves a revision containing this change.
- `sum by (outcome)(increase(omi_batch_allowance_generation_changes_total[24h]))`
  is non-empty. This shows the controller is visiting owners. With the switch
  off, a rollover would show as `rollover_reoffered`.

Post-activation readback, for the first rollover after the switch is on:

- `sum by (outcome)(increase(omi_batch_allowance_generation_changes_total[6h]))`
  after 00:00Z on the 1st:
  - `rollover_held` should roughly equal the active owner count.
  - `rollover_reoffered` must be 0.
  - `legacy_free_held` counts plain free legacy rows held.
  - `legacy_generation_unmatched` counts paid, grant or credit legacy rows
    released; it should be small.
  - `first_check` counts owners whose first acknowledged check fell after
    00:00Z. These keep the existing release rule, because a first check
    legitimately releases same-month work, for example after a transient
    allowance failure. Its count is the remaining free exposure.
- `omi_batch_allowance_held_units` sampled at 1-minute resolution from 23:30Z
  to 02:00Z. Compare the minimum after 00:00Z with the value at 23:55Z. A
  maximum over the window can hide a drop. Expect no ready-unit surge.

Allow about 55 minutes for one leader to recheck 2,202 continuously held owners
at 20 owners per 30 seconds, with extra time for retries and existing drains.

Rollback sets the switch `off` on backend-integration. The next rollover then
re-offers as before.

David Zhang authorized 60-day server retention on 2026-12-08 for unclaimed
free-tier `allowance_held` audio still parked after rollover
(`event:ev-b0911b15627430e5ea3f`, SCA-6157 comment
`01a2571b-6843-7416-bbdf-ac6c5b921941`). A plain usage-month rollover does not
release the hold. An authority change (plan, grant, paid coverage, or support
credit) still does. At day 59 the job enters `dead/input_expiring`. Under David
Zhang's 2026-12-09 ruling (`event:ev-aaef4ec48f9f24cb584b`), the prod GCS
staging bucket replaces the whole-bucket day-60 Delete with day-60
`SetStorageClass: COLDLINE` (`STANDARD`/`REGIONAL`, `sizeAboveBytes: 131072`,
`soft_delete: 0` intact) so held `#27639` speech and legal holds never silently
auto-delete while explicit privacy erasure remains immediate. The phone retains
its local copy through #26970. Once #27016 is serving and enabled, idle workers
drain closed-month held audio when spare capacity exists. Mobile UI copy that
states this retention is SCA-7497, tracked separately so this backend change
is not held for UI approval. The staged-input age warning at 51 days and the
day-59 terminal backstop shipped in #26512. The production retention contract
names this cohort as the `allowance_held` hold: 53 days plus the 7-day margin
matches the 60-day Coldline boundary (and would still floor any future Delete).
Watch `omi_batch_allowance_held_units` between rollovers.

## Idle processing of closed capture months

Install the priority-3 control and staging-age indexes before rolling the
backend. The backend owns admission, projection, first-open policy and the
release leader. Roll workers after the backend, with the rollover hold, idle
backlog and idle promotion switches set to `off`. Release coordinates
activation after Pipeline design approval and the Firestore cost owner's
authorization for the rollover stock.

After ten minutes of UTC rollover skew protection, the leader can move 25 held units per owner to BACKLOG when fresh plus recent demand is below 64, deep demand is below 32 and BACKLOG depth is below 5,000. A pull with spare capacity can start at most eight idle leases after the ordinary queues have been checked. A flight of BACKLOG leases uses the deep-flight timer.

The usage ledger preserves a sealed legacy billing month and otherwise
attributes idle speech to its closed capture month. The previous closed UTC
month is the fallback when both capture and staging clocks are invalid. The
retention promotion counter records that case with reason `invalid_clocks`. An
invalid staging clock with a valid current-month capture stays held and is
counted. The independent day-45 retention guard checks every ten minutes.

The default LLM mode is `title_emoji_full_on_open`. Change `BATCH_IDLE_BACKLOG_LLM_MODE` to `deterministic`, `title_emoji`, or `full` for newly created projections. Existing projections retain their mode. Set `BATCH_IDLE_BACKLOG_OPEN_EXEMPT=off` to restore the ordinary funding check at first open.

Set `BATCH_ALLOWANCE_IDLE_BACKLOG_ENABLED=off` on backend and workers to stop release and idle pulls. Promotion continues unless `BATCH_ALLOWANCE_IDLE_PROMOTE_ENABLED=off`. Before reverting the code, disable both switches, allow outstanding leases to settle and run `python scripts/batch_idle_backlog_repark.py --stage prod` from the backend. For the pre-deploy day-45 count, use `--day45-census held` and `--day45-census backlog`. Give both legs the same private `--checkpoint PATH`. Each invocation reads at most 100 projected metadata documents and outputs cumulative counts for that leg. Stop each leg at `done`, or stop both at `day_limit` or a failed page. Each checkpoint limits the whole run to 20,000 pages per UTC day. Age is relative to census start; the changing membership describes the scan window. The default prints a bounded ready-page count and the pre-December held count. With operator approval, repeat with `--apply` until the ring is empty.

## Legacy (pre-December) stock (SCA-6157, December 2026)

At 2026-12-01T00:00Z the month rollover changed every owner's generation and the
controller released about 1.9M held units (about 19k audio-hours of November
over-allowance audio). Admission then charged that audio to December's
allowance, which used up owners' December minutes and refused their new live and
sync audio. Released rows that met the exhausted allowance were re-parked.

Decision (David, 2026-12-01): pre-December stock is processed at low priority and
billed to its capture month. That month is over and already exhausted, so the
audio never spends the current month's allowance. The app had told these owners
their audio would process when their minutes renewed.

**Legacy unit:** a batch job whose `enqueued_at` is before
`LEGACY_ENQUEUED_BEFORE` (2026-12-01T00:00Z) and not before the 2026-01-01
plausibility floor (`database/batch_pipeline_legacy_period.py`). `enqueued_at`
is written once and is stable across park, release and retry. Its billing month
is the UTC month of `capture_at`, never later than the enqueue month.

**Kill switch:** `BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED`, on unless `off`
(`false`/`0`/`no` keep it on and log a warning). Off restores the current-month
allowance check for every unit. It is read per decision on these roles:

- backend-sync: the GPU admission RPC (`/v2/batch-pipeline/authorize-compute`, the workers' `BATCH_PIPELINE_API_URL`).
- backend-integration: provider STT (`PROVIDER_STT_TASKS_HANDLER_URL`), quarantine recovery, the allowance-hold release and projection.

backend and backend-sync-backfill mount the same routers. The GPU workers, record-seal jobs and listen never call a reader. Operator scripts (speech redrive, projection repair, held disposition, terminal-empty, the release below) read their own process env.

**Dark until activation:** the merge declares `off` on backend, backend-sync, backend-sync-backfill and backend-integration in `backend/deploy/runtime_env/_base.yaml`. Activation is one runtime-env change on those four roles, made by Release after the ramp plan in #26997, never by hand on one role. While dark, export `BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED=off` in an operator shell before running any of the scripts above.

| Allowance check site | Legacy handling |
| --- | --- |
| GPU compute admission, `admission.batch_admission` (the per-lease dispatch re-check) | Allowed with reason `legacy_period`. The seal records `legacy_usage_period` on the job, and the shadow lease reservation uses that month |
| Worker `Scheduler.defer(held_reason='allowance_exhausted')` | Unchanged. The worker parks only on a refusal from admission, which a legacy unit no longer gets |
| Provider-STT route, `ProviderSttStage._prepare` (both checks) | Skipped with `legacy_period`. The intent mint records `legacy_usage_period`, and the reservation uses that month |
| Quarantine recovery (Modulate redrive, second provider) and speech redrive (preflight, guarded take-over) | Skipped with `legacy_period`, counted once per pass. Every paid recovery intent records `legacy_usage_period` in its own transaction |
| Allowance release, `Scheduler.release_allowance_in_transaction` (controller and the script below) | A legacy row rejoins at DEEP at most, so it never outranks new or incident-window work |
| Fair use (`get_hard_restriction_status`, daily ceiling), the backfill speech reservation, privacy | Unchanged |
| Intake parking, intake language probe, sync upload admission | Not legacy units (enqueued now); unchanged |

**Billing:** projection bills each bound unit to its own month: its recorded
`legacy_usage_period`, else, while the switch is on, its own legacy month (this
covers units sealed before this build), else the intake's `usage_period` or the
current hour. A binding whose units fall in several months has its charge split
across them in proportion to each month's projected speech (largest remainder,
so the parts sum to the charge), with one hourly doc and one monthly-total
increment per month in the completion transaction. `usage_stamp` backdates each
month's write to its last second, as for cap-hold units. A recorded stamp is kept after a switch flip, so
admitted audio never moves onto the current month. Audio already projected
between the rollover and this deploy stays billed to December. Correcting it
would be a separate usage repair.

**Deploy order:** the code ships dark with the next backend deploy, with no ordering constraint, because
every reading role is pinned `off`. Activation then flips the four roles in one runtime-env change.
Recorded stamps bill on any build that has this code, whatever the switch reads.

### One-time release of re-parked legacy rows

Rows re-parked before the deploy stay in `allowance_held` with
`allowance_held_at` after the acknowledged generation's cutoff. The controller
would not offer them again until the owner's entitlement changes.
`scripts/batch_pipeline_allowance_legacy_release.py` returns them to `ready`.
Run it only after activation serves on backend-sync and backend-integration;
before that, admission would re-park every released row.

It walks `allowance_holds` owners in document order (pages of 20, projection
`active`/`held_count`, inactive owners skipped). For each owner it walks the
`allowance_held` rows by `(capture_at, segment_id)` on the existing
`{stage}_batch_allowance_owner` index, reading a field projection only. Each
candidate (`enqueued_at` before the cutoff) is re-read and fenced in its own
transaction, exactly as the controller's release:
`Scheduler.release_allowance_in_transaction` relinks it with
`compute_decision=unattempted`, and the owner's `held_count` decreases in the
same transaction. Rows refused this month stay held. Privacy-blocked rows are
counted as `fenced` and left for the controller's revoke path.

Dry-run (default; counts only; ro-prod or prod-operator):

```sh
python backend/scripts/batch_pipeline_allowance_legacy_release.py --stage prod --dry-run --max-owner-pages 1000
```

Apply (prod-operator, release owner, after the approval is on SCA-6157):

```sh
python backend/scripts/batch_pipeline_allowance_legacy_release.py --stage prod --apply --confirm-approved-release \
  --max-owner-pages 1000 --concurrency 8 --max-rows-per-second 50   # rate required, <= 100
```

Run one driver process only. The checkpoint
(`<namespace>_migrations/allowance_legacy_release_v1`) advances only after a
whole owner page succeeds. A failed page is not checkpointed, and a rerun
resumes at that page; replay is a no-op. Stop on any error line, or when a pass
releases more than the dry-run candidate count plus 10%. Done when a second pass
releases 0 rows.

Planning: at about 200k held rows (`omi_batch_allowance_held_units` about 196k on
2026-12-01, not all legacy), 50 rows/s is about 70 minutes per pass, and about
35 minutes at the 100 rows/s ceiling. The reserve is 64 reads per released row
plus one projected read per scanned row: under 13M reads per pass.
Released rows go back through normal admission and the GPU lanes at DEEP at
most; a row admitted as FRESH or RECENT keeps that as `admitted_priority`. Watch `omi_stt_cap_dispatch_decisions{reason="legacy_period"}`,
`omi_batch_allowance_held_units`, and live-open `allowance_exhausted`.

**Next rollover:** the cutoff is a fixed constant. Units enqueued in December and
parked on an exhausted December allowance are not legacy, so the 2027-01-01
rollover releases them as before, unless the rollover hold (#26951) or a rolling
cutoff ships first.
