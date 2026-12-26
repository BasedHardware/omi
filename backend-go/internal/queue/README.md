# queue

A durable, fenced job queue on Postgres. It knows no job kind: a kind supplies a handler and its
own causes, and the queue supplies everything about when and whether work runs.

## What a kind gets

| Need | API |
| --- | --- |
| Declare the kind: name, formats, steps, causes | `Kind`, passed to `Open` |
| Enqueue once per key | `Store.Enqueue`, or `Scope.Enqueue` inside `Store.Tenant` when admission must do more under the erasure barrier |
| Bind a job to its subject before it can run | `NewJob.Initializing`, then `Scope.Activate` or `Scope.CancelInitialization`; `Scope.Subject` serializes admissions for one subject, and `Scope.TrySubject` returns `ErrDeferred` instead of waiting |
| Run work with bounded concurrency | `Start` with a `Handler` per kind; `Workers.Drain` for bounded shutdown, `Workers.Stop` for immediate cancellation |
| Lease and settle work held by an external process | `Store.LeaseExternal`, `Store.RenewExternal`, `Store.SettleExternal` |
| Limit an external pull to jobs within an audio duration ceiling | `Store.LeaseExternalWithOptions` |
| Report what happened in `Work` | one of the sealed outcomes: `Done`, `DoneWith`, `DoneAt`, `Retry`, `Fail`, `Yield`, `Hold`, `Fence`, `Activate`, `BlockForSecret`, `Abort` |
| Report what had already happened in `Exhausted` | one of the sealed resolutions: `Resolved`, `ResolvedWith`, `Fenced`, `Park`, `Later`, `Dropped` |
| Turn an error into an outcome | `FromError`, `LaterOnError`; adapters wrap with `Classify` |
| Save progress under the lease | `Run.Save`, `Run.SetStep` |
| Call anything outside the database | `Run.Guard`, which hands the call a `Guarded` |
| Give an external operation a stable identity | `Guarded.Operation` |
| Order work per key | `NewJob.OrderKey`, `OrderAt`, `SortKey` |
| Delay work | `NewJob.RunAt`, `Yield` with a delay |
| Hold new platform-funded units pending an owner entitlement change | `Kind.PaidProcessing`, `HoldCondition`, `Release`, `CheckEntitlements` |
| Keep a whole tenant off the schedule | `Hold` |
| Run only when a caller presents a secret | `NewJob.Gated`, `Workers.Resume` |
| Inspect and redrive | `Store.Get`, `Store.Parked`, `Store.Redrive`, `Store.Stats`, `Store.Stranded` |
| Erase a tenant | `Store.Erase` |
| Test a handler on real workers | `queuetest.Open`, `Harness.Start`, `Harness.Settled` |

## Rules and the test for each

Scheduling decisions are pure functions in `rules`, tested as tables. Everything else is tested
against Postgres, each test in its own database (`internal/platform/pgtest`).

| Rule | Where it is decided | Test |
| --- | --- | --- |
| Held paid admissions have no due time or active lane slot. One owner check covers both routes. A release settles expired units and rejoins the rest in capture order. | `Scope.enqueuePaid`, `Scope.ObserveEntitlement`, `Store.CheckEntitlements` | `TestEntitlementOwnerReplay`, `TestGrantRacesPaidIntakeAndExpiry`, `TestEraseWhileEntitlementHeld` |
| Drain stops intake while running handlers can renew and save | `Workers.Drain` | `TestDrainLetsRunningHandlerSaveAndFinish` |
| At the deadline, drain refunds each still-owned claim once, preserving its checkpoint, terminal intent, and secret requirement | `Store.releaseClaims` | `TestDrainDeadlineRefundsWorkAndReconciliationForAnotherReplica`, `TestDrainRefundsAnUnsupersededClaimWhoseLeaseLapsed` |
| Enqueue is idempotent on the key; the first enqueue fixes the input | `Scope.Enqueue` | `TestEnqueueIdempotencyProperty` |
| Caller rows and queue rows commit together under a tenant barrier with ordinary admission, funding, dedupe, and lane order. | `Store.EnqueueBatchTx` | `TestEnqueueBatchTxAtomic`, `TestEnqueueBatchTxRequiresTenantLock`, `TestEnqueueBatchTxValidatesBeforeInsert`, `TestEnqueueBatchTxPreservesFunding`, `TestEnqueueBatchTxRespectsLaneOrder` |
| A kind, format or step nobody declared is refused at enqueue and at save | `Scope.admissible`, `Run.Save` | `TestUndeclaredKindFormatAndStepAreRejected` |
| Invalid policy or declarations fail at `Open`, before any connection | `Config.Validate`, `newRegistry` | `TestOpenRejectsInvalidPolicyAndDeclarations` |
| A replica claims only the kinds it has a handler for and the formats it declares; the rest stays untouched for a replica that can run it, and is reported | `candidate` in `claim.go`, `Store.Stranded` | `TestReplicaClaimsOnlyKindsAndFormatsItDeclares`, `TestWorkersLeaveKindsTheyHaveNoHandlerFor`, `TestStartRejectsWhatIsNotDeclared` |
| An external claim selects only named kinds, charges the attempt at lease, and reclaims expiry on the next claim with a new token | `Store.LeaseExternal` | `TestExternalClaimsExcludeFinalization`, `TestExternalClaimChargesAndReclaims` |
| A lost commit reply refunds the unlaunched claim even with an audio ceiling | `Store.claim` | `TestClaimLostCommitReplyRefundsAttempt`, `TestFilteredClaimLostCommitReplyRefundsAttempt` |
| An external audio ceiling is inclusive and requires a positive recorded duration. It filters before spending an attempt, preserves ordered lane heads, and uses the caller's kind allowlist for priority classes | `Store.LeaseExternalWithOptions` | `TestExternalAudioCeilingPreservesAttempts`, `TestExternalAudioCeilingKeepsOrderedLaneHead`, `TestExternalAudioCeilingLeavesOtherKindsForTheirWorkers` |
| The current external token can renew or settle after its deadline. Superseded, completed and erased tokens cannot | `Store.RenewExternal`, `Store.SettleExternal` | `TestExternalClaimChargesAndReclaims`, `TestExternalEraseRefusesSettlement` |
| External takeovers expose terminal intent for recovery. Exhaustion with no local handler parks or spends the one allowed budget requeue | `Leased.ReconcileCause`, `externalHandler.Exhausted` | `TestExternalExhaustionParks` |
| One lease holder at a time; a takeover gets a larger token; a stale holder can neither save nor call out | `Store.lease`, `Run.transition`, `Run.Guard` | `TestSingleLeaseProperty`, `TestGuardReadsLeaseAfterWaitingForErase`, `TestALapsedLeaseStillBelongsToItsUnsupersededClaim` |
| The heartbeat keeps a long handler's lease while it saves progress | `Run.execute`, `Store.renewUntilDone` | `TestWorkersRenewTheLeaseWhileTheHandlerSavesProgress`, `TestALapsedLeaseStillBelongsToItsUnsupersededClaim` |
| A claim is charged when it is issued, so a worker that dies has spent it; a yield refunds it | `Store.lease`, `Run.wait` | `TestAttemptAccountingProperty` |
| What follows a transient or deterministic failure | `rules.AfterRetry`, `rules.AfterFail` | `TestAfterRetry`, `TestAfterFail` |
| Backoff doubles from the base and caps at 30 times | `rules.Backoff` | `TestBackoffDoublesFromBaseAndCapsAtThirtyTimes`, `TestBackoffNeverDecreasesAsAttemptsGrow` |
| One automatic requeue per job lifetime, never for a gated job or a deterministic cause | `rules.WillRequeue`, `Run.park` | `TestWillRequeueNeedsEveryCondition`, `TestAttemptAccountingProperty` |
| What a claim does: work, reconcile, or return a gated job to waiting | `rules.OnClaim` | `TestOnClaim` |
| A gated job past initialization reaches `Work` only with its secret | `rules.OnClaim`, `Store.reblock` | `TestOnClaimNeverWorksAGatedJobWithoutItsSecret`, `TestGatedJobNeverWorksWithoutItsSecret`, `TestResumeRunsAGatedJobWithItsSecret` |
| A resume cannot win after the gate's timeout; the database clock decides | `direct` in `claim.go` | `TestResumeAfterTheGateTimedOutIsRefused`, `TestResumeDeadlineWhileWaitingForRow` |
| Reconciliation has its own budget; when it is spent the job parks with its intent and checkpoint kept, releases its lane, and a redrive resumes the reconciliation | `rules.AfterLater`, `Run.repair`, `Store.Redrive` | `TestAfterLaterBoundsReconciliation`, `TestReconciliationIsBoundedAndRepairKeepsTheIntent` |
| A lane runs one job at a time in `(OrderAt, SortKey, Key)` order; a retrying head holds its successors; parking releases them | `candidate` in `claim.go` | `TestOrderedLaneProperty`, `TestFairnessAndOrderedHold` |
| A lane belongs to one tenant | `candidate`, index `queue_jobs_head` | `TestLanesOfTwoTenantsDoNotShareAHead` |
| A gated job cannot be in an ordered lane | `Scope.admissible`, `Run.block`, a `CHECK` | `TestGatedJobCannotJoinAnOrderedLane` |
| A tenant with a long backlog does not starve others | `candidate` (tenant turn) | `TestFairnessAndOrderedHold` |
| `Hold` refunds the attempt and keeps every job of the tenant off the schedule | `Run.hold` | `TestHoldKeepsTheWholeTenantOffTheSchedule`, `TestHoldPausesTenantBeforeReleasingJob`, `TestHoldAfterLeaseDeadline`, `TestHoldRacingTakeoverCannotPauseTenant` |
| After an erase returns, no row of the tenant remains, nothing for it is admitted, and no guarded call for it starts | `Store.Erase`, `Store.Tenant`, `Run.Guard` | `TestEraseBarrier`, `TestGuardReadsLeaseAfterWaitingForErase` |
| A `Guarded` is valid only inside its guard, and an operation's identity survives a takeover | `Run.Guard`, `Guarded.Operation` | `TestGuardedStopsBeingValidWhenTheGuardReturns` |
| A handler panic or a missing outcome is retried and reported; the replica keeps running; locks are released | `Run.step`, `Run.Guard` | `TestHandlerPanicIsRetriedAndTheReplicaKeepsRunning`, `TestPanicInsideGuardReleasesItsLocks` |
| A resume after `Stop` reports `ErrStopped` and leaves the job untouched | `Workers.take`, `Run.unclaim` | `TestResumeAfterStopReportsStopped`, `TestScheduledResumeHandsBackClaimWhenStopWinsLaunch` |
| The watcher sleeps until the next timer, and backs off on work it cannot claim | `rules.IdleWait`, `Workers.idle` | `TestIdleWaitSleepsUntilDueWithinBounds` |
| A cause no kind declared is recorded as `unknown` | `registry.known` | `TestUndeclaredCauseIsRecordedAsUnknown` |
| Admission acquires its barrier and checks for erasure in one client statement, reading the tombstone after the lock | `Store.Tenant`, `queue_acquire_tenant` | `TestAdmissionSeesEraseCommittedWhileWaitingForLock`, `TestTenantScopeTakesTwoClientStatements` |
| Queue-only erase waits for guards, purges tenant queue rows, and records the tombstone while preserving the remote-cleanup completion bit | `Store.EraseQueue` | `TestEraseQueueWaitsForGuardAndCascades`, `TestEraseQueueIncludesAdmissionThatCommitsWhileItWaits`, `TestQueueOnlyErasePreservesRemoteCompletion` |
| Every job field is scanned from its matching column | `columns`, `scan` | `TestJobScanMatchesItsProjection` |
| A database whose applied migration differs from the embedded file is refused | `Store.Migrate`, `Store.Ready` | `TestMigrateRefusesAnEditedMigration` |

## The erasure contract, and its limit

`Run.Guard` holds the tenant's shared lock and the job's lock on one database session while the
external call runs. `Store.Erase` takes the tenant's exclusive lock, so it waits for calls in
flight and nothing starts after it.

Those locks live on a database session. If the session dies while the call is still talking to
the remote system, the locks are gone and an erase can finish before the remote write commits.
An idempotency key does not help: it deduplicates a repeat, it does not reject the first late
write. So a remote system that keeps tenant data must refuse the write itself, atomically with
the write. `internal/platform/docstore` does that for Firestore, and
`TestAWriteThatOutlivesItsGuardIsRefusedByFirestoreAfterAnErase` in `internal/adapters/batchdocs`
kills the session mid-call to prove it. A sink that cannot do this gets the weaker guarantee, and
its adapter's README must say so.

### Queue-only account erasure

Workerd can call `Store.EraseQueue(ctx, tenant)` after authenticating the deletion executor
and validating its armed wipe generation. The equivalent SQL is
`SELECT queue_erase_tenant($1::text)` in the queue schema. Both paths wait for shared
guards, delete the tenant and its dependent rows, and record the salted tombstone even if
the tenant never had jobs. Repeating the call after a lost response is safe.

Use a bounded READ COMMITTED transaction. The exclusive transaction lock lasts through commit.
The Go method uses autocommit. An explicit SQL transaction must commit successfully before the
caller acknowledges the wipe generation. The returned boolean is the existing remote-cleanup
completion bit. Both values mean that the SQL operation succeeded. Only `Store.Erase` runs
remote cleanup and marks it complete, under its exclusive session lock.

Migration 003 installs a SECURITY DEFINER function owned by the queue migrator. It binds
the table names to the installation schema and revokes PUBLIC execution. The workerd
runtime needs schema usage and EXECUTE as described in its deployment contract. Check those
privileges before deploying a separately owned runtime. The dedicated recovery role and
its grants require David's approval. The [recovery access migration](access/erase_recovery.sql)
is separate from automatic queue migrations and expects an approved, pre-existing role.
The executor owns rollout, generation checks, and acknowledgement persistence.

## Schema

[`migrations/001_queue.sql`](migrations/001_queue.sql). An applied file is never edited; a change
is a new numbered file. `queue_schema` records each file's checksum and `Migrate` and `Ready`
refuse a mismatch.

| Object | Contents and invariants |
| --- | --- |
| `queue_jobs` | One row per key: tenant, kind, format, subject, input reference, checkpoint, state, step, counters, timers and the lease. `CHECK` constraints close `state` and `outcome` and tie them together: a terminal row has an outcome and no timer. |
| `queue_tenants` | One row per tenant with its dispatch turn and hold time. Erasing it cascades to jobs and lanes. |
| `queue_lanes` | One row per tenant, kind and order key, for indexed lane lookup. |
| `queue_lease_token` | The fencing sequence. Gaps are fine; it only grows. |
| `queue_settings`, `queue_erasure` | The deployment's erasure salt, and one salted hash per erased tenant. |
| `queue_acquire_tenant` | `Store.Tenant` takes the shared tenant barrier, then reads the erasure tombstone with a fresh snapshot. |
| `queue_erase_tenant` | Exclusive transaction barrier, cascading queue purge and salted tombstone. Preserves the remote-cleanup completion bit. |
| `queue_acquire_guard` | The function `Run.Guard` calls: both locks, then a fresh read of the claim's token. |

## How a claim works

One transaction, and nothing in it leaves the database: pick the tenant served longest ago and
its earliest due job among the kinds and formats this replica runs (`SKIP LOCKED`, so replicas do
not wait on each other); take the tenant and job advisory locks without waiting; decide with
`rules.OnClaim`; issue a new token, count the attempt and advance the tenant's turn in one
statement. Renewals use a separate small pool so a busy work pool cannot starve them.

## Known limits

- A replica learns of work enqueued on another replica when its idle wait ends (at most two
  seconds), not immediately. `LISTEN`/`NOTIFY` would remove that delay.
- The fence is the token, not the clock. After its deadline a claim still writes to its job,
  extends its lease, guards an external call and is refunded by a drain: only another replica
  taking the job over changes the token, and from that point the old holder can neither write,
  guard nor renew. The deadline decides when the job becomes claimable again, not whether the
  holder still holds it.
- Call `Workers.Drain(ctx)` before cancelling the context passed to `Start`. At the deadline
  it cancels handlers and gives fenced lease cleanup up to three additional seconds. A gated
  job still needs a fresh secret unless it is already reconciling. A guarded call that ignores
  cancellation holds its advisory locks until the call returns or the session closes.
- `Workers.Stop` waits for handlers. A handler that ignores its context delays shutdown, so every
  adapter call needs a deadline.
- A resume scheduled for later keeps its secret in memory until then, on one replica. A restart
  or five busy-lock deferrals drop it and the job waits for the next caller.

## Fair selection with idle tenants

Both candidate queries still walk (last_claim, uid) and check the job, lane,
check_after, supported formats and any audio ceiling. Only a definite false in
queue_tenants.scheduled skips an owner. An unfinished job, even a funding hold,
keeps its owner eligible for the walk. The flag gives no permission to run.

Migration 009 installs triggers so older binaries can still enqueue or redrive.
Opening work takes a key share lock before reading the flag. Closing work tries
FOR UPDATE SKIP LOCKED and checks for remaining work in a new READ COMMITTED
snapshot. A busy owner or a stronger isolation level can leave an extra candidate.
A concurrent opener either prevents the removal or sees the new flag and resets it.
Enqueue orders the tenant before either unique key, as batch admission already does.
The false conflict condition locks without updating on a duplicate.

### Existing queues

With deploy approval, run these separately in the installation schema before
manual migration. Use a short lock timeout and retry the metadata change if busy.

```sql
ALTER TABLE queue_tenants ADD COLUMN scheduled boolean;
CREATE INDEX CONCURRENTLY queue_tenants_scheduled ON queue_tenants (last_claim, uid)
    WHERE scheduled IS NOT FALSE;
```

Check the definition, indisvalid and indisready. Fresh installations default
to false. On upgrades the pre-added column stays nullable with a NULL default
so mixed versions retain the old admission behavior. Once all writers use
tenant-first admission, run the following ALTER separately. Then run the
backfill in short READ COMMITTED transactions, advancing by uid and revisiting
skipped rows. The second statement must use a fresh snapshot. Only pass IDs returned
by the first statement in that transaction.

```sql
ALTER TABLE queue_tenants ALTER COLUMN scheduled SET DEFAULT false;

SELECT uid FROM queue_tenants WHERE uid > $1 AND scheduled IS NULL
ORDER BY uid LIMIT 500 FOR UPDATE SKIP LOCKED;
UPDATE queue_tenants t SET scheduled=EXISTS
    (SELECT FROM queue_jobs j WHERE j.uid=t.uid AND j.outcome IS NULL)
WHERE t.uid=ANY($1::text[]) AND t.scheduled IS NULL;
```

Vacuum and analyze queue_tenants after backfill. Check index size and consider
REINDEX INDEX CONCURRENTLY after pruning a large inactive population. The old
turn index stays available for older workers. No new runtime grants are needed.

### PostgreSQL 16 measurements

Median of five alternating pairs of EXPLAIN (ANALYZE, BUFFERS, TIMING OFF)
runs, each with a local restart and file cache eviction request before the cold
read, then the same query warm. Both fixtures had a long prefix of idle owners.
The first was the 7% workerd fixture after dispatch. The second used unlogged
copies of the three queue tables with the same indexes, 600,000 tenants and
18 million jobs, 95% complete. Every eighth tenant had twelve timed jobs and
active tenants among the first 270,000 had already taken a turn. Three owners
had about 50,000 jobs each. Sizes are for the partial index alone, with the
larger size measured by replaying the same tenant inserts.

| Scale | Cold ms before → after | Warm ms before → after | Warm buffers | Index bytes |
| --- | ---: | ---: | ---: | ---: |
| 7% | 136.565 → 3.370 | 65.230 → 0.171 | 192552 → 41 | 1007616 |
| 30% | 318.648 → 3.536 | 261.784 → 0.164 | 714912 → 45 | 6397952 |

When the first tenant has runnable work the original plan was already cheap.
The 75-second 64-worker repeat on the 7% queue averaged 1.58 ms per selection
(1,600 calls, max 32.68 ms), down from 115.66 ms. It completed 7,437 admissions
and 14,815 status requests without errors or deadlocks. Eleven admission lock
waits reached 50 ms, the longest 130 ms. The run used preloaded jobs and rebuilt
chunk data. The paired plans isolate the selection change better than the two
worker runs. TestScheduledTurns compares 250 actual lease decisions to a seeded
model of tenant turns, pauses, lane heads and duration ceilings.

## Randomized recovery checks

`FuzzQueueModel` assigns one column of a byte stream to each of six tenants.
Each row drives a claim round across old and new replicas. Low bits select the
outcome, high bits select format, expiry, renewal and checkpoint writes.
The oracle counts attempts at handler entry, deducts refunds, and checks the
persisted state and stale tokens after each round. The final pass requires
every eligible tenant to get a turn before a second turn for any tenant.

Run the seed corpus with `./scripts/with-postgres.sh go test -v -run '^FuzzQueueModel$' ./internal/queue`.
For a longer run replace `-run` with `-parallel=2 -fuzztime=10m -fuzzminimizetime=20x -fuzz`.
Go logs the input in hex and minimizes failures into testdata/fuzz for replay.
