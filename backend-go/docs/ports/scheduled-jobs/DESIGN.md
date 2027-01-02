DESIGN: port the hourly messaging retention cleanup to a Go job kind (`messaging_cleanup`) that a one-shot binary (`maintd messaging-cleanup`) admits once per tick and works to a terminal state, deleting the same four classes of content-free rows as Python, with every tenant write fenced and a durable per-run receipt.

Unit `scheduled-jobs`, lane `gp-18-scheduledjobs`. Risk class: **deletion**.
Python read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551` (the brief was drafted at `325ade58b06`; every `path:line` below is at `e9e08bd04a0`).
The inventory of every other scheduled job, Cloud Run job and startup loop is [INVENTORY.md](INVENTORY.md); this note covers the one job this lane ports.

## Python behaviour being replaced

Entry point `backend/utils/messaging/maintenance.py` (50 lines), run as `python -m utils.messaging.maintenance` by the Cloud Run job `messaging-maintenance-job` (`backend/deploy/messaging/maintenance-job.json:7-22`: one task, `timeout` 600s, `maxRetries` 1, 1 CPU, 512Mi), triggered by Cloud Scheduler `messaging-maintenance-hourly` at `17 * * * *` UTC (`backend/deploy/scheduler/jobs.yaml:127-145`).

1. `--prepare-launch` runs `MessagingStore.prepare_launch()` and returns (`maintenance.py:20-23`).
2. Otherwise it reads `OMI_MESSAGING_RETENTION_DAYS` (default `30`), refuses a value below 7 (`maintenance.py:24-26`), and calls `MessagingStore().cleanup(retention_days=days)` (`maintenance.py:27`).
3. Any exception is logged as `Messaging maintenance outcome=failed reason=<permission|timeout|index|configuration|storage> error_type=<class>` and the process exits 1 (`maintenance.py:31-46`). Success logs `Messaging maintenance counts={...}` (`maintenance.py:28`). The log-based metric `omi_messaging_maintenance_failures` matches the failure text (`backend/deploy/messaging/log-metrics.json:46-48`).

The store is **Firestore** (`backend/database/messaging.py:24,78-80`, database `omi-uc1` in prod per `maintenance-job.json:39-40`). `cleanup` (`messaging.py:842-892`) takes `now` (wall clock), `limit=100`, `retention_days`, computes `cutoff = now - retention_days` days, and runs four passes in this order, each over at most `limit` query results:

| Pass | Query (`messaging.py`) | Per row |
| --- | --- | --- |
| proofs | `channel_link_proofs` where `expires_at <= now`, limit 100 (`:847`) | one batch deleting `channel_link_proofs/{id}` and `users/{row.uid}/channel_link_proofs/{id}` (`:848-853`) |
| identities | `channel_identities` where `active == false` and `last_inbound_at <= cutoff`, limit 100 (`:854-860`) | a transaction re-reads the identity and returns without change when it is active, has a `uid`, has `last_inbound_at > cutoff` (a missing value counts as now), or has any `inbox` child with `status == running` (`:862-871`); otherwise it sets `cleanup_pending: true` (`:872`); then `recursive_delete` removes the identity and every descendant (`:875-877`) |
| inbox | collection group `inbox` where `status == done` and `done_at <= cutoff`, limit 100 (`:878-884`) | rows whose path does not start with `channel_identities/` are skipped (`:885-886`); the rest are deleted (`:887`) |
| waitlist | collection group `channel_waitlist` where `expires_at <= now`, limit 100 (`:889`) | deleted (`:890`) |

It returns the four counts (`:892`). None of the four queries has an `order_by`.

Writers the cleanup interleaves with, all in `messaging.py`: `mint` creates the proof pair with `expires_at = now + 10 min` (`:35,88-105`); `consume` deletes the pair and refuses an identity with `cleanup_pending` (`:183-184,230-231`); `enqueue` creates the identity and inbox row in a transaction that reads the identity, refuses `cleanup_pending` and sets `last_inbound_at` (`:317-373`); `complete` and `claim_expired` write `status: done, done_at` and remove the payload (`:466-470,711-714`); `waitlist` writes `expires_at = now + 30 days` (`:122-126`); `unlink` deactivates then recursively deletes an identity (`:265-304`); `delete_account` unlinks every link and deletes the owner's waitlist, line placements and proof pairs (`:306-315`), called by the account wipe at `backend/services/users/account_deletion.py:500`.

Prod configuration that decides behaviour: retention 30 days (`maintenance-job.json:43-44`); Scheduler `state: ENABLED`, no retry (`jobs.yaml:131,139-143`); the GKE CronJob chart is off (`backend/charts/messaging-maintenance/values.yaml:4`). Required indexes exist for the identities, inbox and waitlist queries (`firestore.indexes.json:3590-3625,6406-6416`).

Could not read (no production access in this lane): the live job's actual env and image, execution history and counts, and how many rows each pass sees per hour.

## Reads

| Store | Path | Why |
| --- | --- | --- |
| Firestore | `channel_link_proofs` (root query, `expires_at <= now`, ordered `expires_at, __name__`, fields `uid, expires_at`) | proof candidates |
| Firestore | `channel_identities` (root query, `active == false`, `last_inbound_at <= cutoff`, ordered `last_inbound_at, __name__`, fields `active, uid, last_inbound_at, cleanup_pending`) | identity candidates |
| Firestore | `channel_identities/{id}` and one `inbox` child with `status == running` (in the purge transaction) | re-validate before marking |
| Firestore | `channel_identities/{id}/{inbox,inbound_chat_heads}` child pages (in the purge transactions) | enumerate the subtree to delete |
| Firestore | collection group `inbox` (`status == done`, `done_at <= cutoff`, ordered `done_at, __name__`, fields `status, done_at`) | inbox candidates |
| Firestore | collection group `channel_waitlist` (`expires_at <= now`, ordered `expires_at, __name__`, field `expires_at`) | waitlist candidates |
| Firestore | `account_deletions/{uid}` (inside every fenced write) | the deletion fence |
| Postgres | `queue_jobs` and the queue's own tables | claim, lease, checkpoint |

No Redis, no bucket, no external call, no encrypted field: every field read is content-free metadata, so the job needs no `ENCRYPTION_SECRET` (Python binds it only because importing `database.messaging` imports `utils.encryption`).

## Writes

| Store | Path | Write |
| --- | --- | --- |
| Firestore | `channel_link_proofs/{id}` + `users/{uid}/channel_link_proofs/{id}` | deleted together in one `docstore.Fenced(uid)` transaction |
| Firestore | `users/{uid}/channel_waitlist/{channel}` | deleted in `docstore.Fenced(uid)` |
| Firestore | `channel_identities/{id}` | `cleanup_pending: true`, then deleted after its descendants |
| Firestore | `channel_identities/{id}/inbox/*`, `.../inbound_chat_heads/*` | deleted (subtree of a purged identity; single `done` rows past retention) |
| Postgres | `queue_jobs` row `messaging_cleanup:<tick>` | step, checkpoint (the receipt), outcome |

Nothing is created in Firestore. No stored shape changes: both runtimes can run against the same collections.

## Cost per unit

One unit is one hourly run. `P, I, B, W` are the rows each pass removes (each at most 100), `S` the descendants of purged identities.

| | Python today | Go |
| --- | --- | --- |
| Firestore reads | `max(1,P) + max(1,I) + 2I + S + max(1,B) + max(1,W)` (query rows, one identity read and one running-row read per identity, the recursive-delete listing) | the same, plus `P + W` deletion-marker reads (one per fenced write), plus one proof or waitlist re-read per fenced candidate, identity and running checks per purge page, and two point reads per inbox delete. Rows kept after transactional revalidation incur the same checks. |
| Firestore deletes | `2P + I + S + B + W` | the same |
| Firestore writes | `I` (the mark) | `I` |
| Postgres | none | one job row per tick, an initial window save and 4 pass checkpoints, lease heartbeats |
| Paid calls | none | none |

At 100 removals per pass with no kept rows, proofs and waitlist add up to 200 fence reads and 200 candidate re-reads. Kept rows and transaction retries can increase these counts. The Go scans page past kept rows up to `10 x limit` examined per pass (see Departure MM-D4), so an uninterrupted default pass reads at most 1,000 candidates where Python stops at 100.

## The production number that would prove it

- Equal work: per pass, Go's receipt `removed` summed per day equals the sum of Python's `Messaging maintenance counts={...}` log values for the same days (log lines of `resource.labels.job_name="messaging-maintenance-job"`), within the rows Go keeps by design (`kept_owner_deleting`, `kept_malformed`).
- Ran: one `queue_jobs` row per tick with `outcome = success` (24 a day); Cloud Run `run.googleapis.com/job/completed_execution_count{job_name, result="succeeded"}` stays 24 a day and `omi_messaging_maintenance_failures` stays 0.
- No backlog: the receipt's `oldest_kept` age per pass stays under `retention + 2h`, and `exhausted` is true on most runs.

## Implicit state

| Implicit in Python | Why it is safe, or what makes it explicit in Go |
| --- | --- |
| **Retention default 30 and floor 7 read from env at run time** (`maintenance.py:24-26`); `cleanup` itself accepts any value (`messaging.py:842`), so only the entry point holds the floor. | `rules.NewRetention(days)` is the only constructor of a `Retention`; it refuses a value below `rules.Floor` (7). The service takes a `Retention`, so no caller can reach a cutoff with an unchecked number. `maintd` parses the env once in `config.go` (D10) and exits before admitting a job when it is invalid. The receipt records the days used. |
| **`now` is the job container's wall clock; row timestamps were written by other processes' wall clocks** (`datetime.now` at `messaging.py:89,335,469`). | The handler saves the first clock reading before writes. Retries use that same window and the remaining checkpointed budget. Identities and inbox rows use the retention cutoff. Waitlist entries and proofs depend directly on wall-clock expiry, so positive skew can expire either early. For proofs, `consume` applies its own clock (`messaging.py:172`). The boundary is inclusive (`<=`) in both runtimes and is pinned by vectors. |
| **Query order.** No `order_by`; Firestore returns rows in index order, which for an inequality on one field is that field ascending, then document name. "Oldest first" is a property of the planner. | Every scan states `OrderBy(<retention field>), OrderBy(__name__)` and resumes from an explicit cursor. Oldest-first is in the code and in the receipt (`oldest_kept`). |
| **Batch size 100 per pass** is a default argument (`messaging.py:842`) the entry point never overrides. A kept row at the head of the order uses a slot on every run. | `Config.Limit` (removals per pass, default 100) and `Config.Examine` (rows examined per pass, default `10 x Limit`) are typed config, validated at start-up, recorded in the receipt. See MM-D4. |
| **Pass order** proofs, identities, inbox, waitlist is statement order; an exception in one pass skips the later ones until the next run. | The passes are the kind's declared steps. The checkpoint saves after each pass; a retry resumes at the failed pass, so one failing pass does not starve the others within the attempt budget, and the receipt shows which pass a run stopped at. |
| **`--prepare-launch` mode** shares the entry point and guards itself with `channel_enabled`, read from the job container's own env (`messaging.py:813-816`), which `maintenance-job.json` does not set. | Not ported (Subtract list). `maintd messaging-cleanup` has one mode. |
| **Exclusion between runs is a runbook sentence** ("operators must not start overlapping manual executions", `backend/docs/runbooks/messaging-channels.md:684-685`) plus Cloud Run `parallelism: 1` within one execution. | One job row per tick and an ordered lane (`OrderKey`) per kind: the queue runs one `messaging_cleanup` job at a time, under a fencing token. |
| **Purge is two steps with process-local memory between them**: the transaction's `True` return is the only record that this process should now delete the subtree (`messaging.py:875-876`). | The durable record is `cleanup_pending: true` on the identity. Every delete page re-reads the identity in its transaction and stops unless that field is still true, so a resumed or superseded worker acts on the stored fact, not on memory. |
| **Proof documents never change after creation** (created by `mint`, deleted by `consume`); the cleanup deletes on the query snapshot without re-reading. | The fence transaction reads the current proof and verifies its owner and expiry before deleting the pair. A missing proof counts as gone. |
| **Failure reason is derived from the exception class name** (`maintenance.py:35-44`). | Closed causes declared by the kind (`messaging_cleanup_*`), mapped from typed `docstore` errors with `errors.Is`/`errors.As`. |
| Process-local caches, globals, background threads | None in either runtime: one synchronous pass, no thread outlives it. |

## Crash and race table

"Durable" is what is on disk when the step is interrupted. The job row is `queue_jobs[messaging_cleanup:<tick>]`.

| Step where the process dies, or actors interleave | Durable at that point | Who finishes | What a retry sees | What a concurrent account deletion sees |
| --- | --- | --- | --- | --- |
| **The job dies mid-cleanup**, between two row deletes of any pass | Rows already deleted are gone; the rest are untouched; the job row is leased with the last saved step | The Cloud Run retry (`maxRetries` 1) or the next tick: the lease lapses, the next `maintd` claims the same row and re-enters `Work` at the saved step | The same queries over what remains. Eligibility is a function of stored fields and `now`, so the next run is correct with no memory of the dead one. A hard stop between Firestore commit and Postgres save can undercount deletes and leave extra budget on retry. Deleted rows no longer match. Only checkpointed counts carry over. | Unaffected: each fenced delete is its own transaction |
| Dies after `cleanup_pending: true` commits, before the subtree is deleted | The identity is marked; `enqueue` and `consume` refuse it (`messaging.py:183,344`) | The next attempt: the identity still matches the candidate query (inactive, old `last_inbound_at`), the purge re-validates and continues deleting | A marked identity is purged like an unmarked one (vector `mm-16`). Until then inbound messages for that sender are refused, as in Python. | The identity has no `uid` (that is what makes it eligible), so no account owns it |
| Dies mid-subtree: some children deleted, the identity document still there | Marked identity, partial children | Same as above | Remaining children, then the document. The document is deleted last, in a transaction that requires `cleanup_pending` and no remaining children, so there is never a live identity with a half-deleted inbox. | none |
| **Two runs overlap** (Scheduler retry, Cloud Run retry racing a slow first attempt, a manual execution) | One job row per tick; a second tick's row sits behind the first in the kind's lane | The queue: one lease holder at a time; a takeover issues a larger token | The second `maintd` finds the row leased or done and waits for its outcome; it does not run a second sweep | n/a |
| A superseded lease holder keeps running after a takeover (its database session died) | Its `Run.Guard` and `Save` are refused (`queue.ErrLease`), but a delete already in flight can land | Nobody needs to: every delete is of a row that is eligible by stored fields at the time of its own transaction, and the purge pages re-check `cleanup_pending` | The same rows gone | Fenced deletes re-read the marker in their own transaction |
| **A row is written while its conversation is being cleaned**: `enqueue` for an identity the purge is examining | Firestore serializes the two transactions on the identity document | If `enqueue` commits first, `last_inbound_at` is now and the purge transaction keeps the identity (`kept_recent`). If the mark commits first, `enqueue` raises and the provider redelivers after the purge. | n/a | n/a |
| The identity is deleted, then the sender writes again, while a stale deleter is still paging | A fresh identity without `cleanup_pending`, with a pending inbox row | The stale deleter stops: its page transaction reads the identity and finds no mark. Python has no such check: its `recursive_delete` holds no precondition (`messaging.py:876`). | n/a | n/a |
| A `done` inbox row is deleted while its identity is being unlinked or purged | Both are deletes | Either | The row is gone | The wipe's `unlink` removes the subtree anyway |
| **Retention configured below the floor** | Nothing: `maintd` exits non-zero in `config.go` before it opens a store | An operator fixes the env | The same refusal (exit 1, reason `configuration` in the log line); no job row is created, so the missing tick is visible | n/a |
| **Clock skew between the job and row timestamps** | n/a | n/a | See Implicit state: bounded by the floor for three classes; for proofs it moves only the removal time of a proof that is expiring anyway | n/a |
| **Account deletion running for the same owner** while a proof pair or waitlist entry is examined | The owner's `account_deletions/{uid}` marker | The account wipe (`delete_account`, `messaging.py:306-315`) deletes these rows itself | `docstore.Fenced` returns `ErrOwnerDeleting`; the row is kept and counted `kept_owner_deleting`; the scan pages past it. If the marker is later cancelled the next run deletes the row. | Its own deletes, with no interference from this job. A marker that is written after the fenced transaction read it aborts that transaction (Firestore contention), and the retry sees the marker. |
| Proof pair: dies between the two deletes | Cannot happen: both deletes are one transaction (Python: one batch) | n/a | n/a | n/a |
| The job row is parked (attempts exhausted) | The checkpoint with the receipt so far, cause of the last failure | The next tick is a new row; the parked row stays for an operator (`Store.Redrive`) and blocks nothing: parking releases the lane | n/a | n/a |
| The queue database is unreachable | Nothing new | `maintd` exits non-zero; Cloud Run retries; the next tick admits a fresh row | n/a | n/a |

Custody: this job holds nothing for another producer, so there is no hand-back. The one place it treats another actor's absence as meaningful is the `running` inbox check, and there it fails closed in the same direction as Python: any `running` row keeps the identity, however old.

## Departures from Python

| Id | Python does | Go does | Why it is healthier | Asserted by |
| --- | --- | --- | --- | --- |
| MM-D1 fence-every-write | Deletes the tenant mirror `users/{uid}/channel_link_proofs/{id}` and `users/{uid}/channel_waitlist/{channel}` with plain deletes (`messaging.py:849-852,890`) whatever the owner's deletion state | Deletes them inside `docstore.Fenced(uid)`; for an owner whose marker blocks, nothing is written and the row is counted `kept_owner_deleting` | Contract D1: one way to write tenant data, refused by the store itself. The account wipe owns those rows and deletes them (`messaging.py:306-315`); two deleters of one owner's subtree is the pattern the wipe's own checkpoints have to reason about. | vectors `mm-d1-proof-owner-deleting`, `mm-d1-waitlist-owner-deleting`; Go test `TestProofAndWaitlistOfADeletingOwnerAreKeptAndCounted` |
| MM-D2 malformed-row-is-counted | A proof document with no `uid` raises `KeyError` at `messaging.py:851`; the run exits 1 before the other three passes, and the same row is first in order on every later run | The row is counted `kept_malformed`, the scan continues, the job succeeds | One unreadable row cannot stop all four passes indefinitely; the count makes it visible instead of a generic `storage` failure | vector `mm-d2-proof-without-uid`; rules test `TestProofVerdict` |
| MM-D3 purge-acts-on-the-mark | `recursive_delete` runs on the process's memory of a successful transaction, with no precondition (`messaging.py:875-876`) | Every subtree page and the final document delete run in a transaction that requires `cleanup_pending == true`; the document is deleted last and only when no child remains | A resumed, superseded or overlapping deleter cannot remove a sender's freshly re-created identity or its pending message | Go test `TestPurgeStopsWhenTheIdentityWasRecreated`; vector `mm-16-identity-already-marked` (parity half) |
| MM-D4 scan-past-kept-rows | Each pass looks at the first 100 query rows; rows it keeps (a linked inactive identity, an identity with a running row, an `inbox` document outside `channel_identities/`) hold those slots on every run | Pages in explicit order until `Limit` rows are removed, the scan ends, or `Examine` rows were looked at; the receipt carries `exhausted` and `oldest_kept`. A pass that stops early saves its position (a time and the number of rows kept at it) in the receipt; a retry, or the next tick within 24 hours, continues there, and the walk starts over after reaching the end | 100 permanently kept rows at the head of an index can no longer stop a pass forever; the fence in MM-D1 adds a kept class, which makes this necessary | Go tests `TestKeptRowsAtTheHeadDoNotStarveThePass`, `TestAKeptPrefixPastTheExamineBudgetDoesNotStarveLaterTicks`; rules test `TestBudget` |
| MM-D5 receipt | Counts go to a log line only (`maintenance.py:28`); "ran and deleted nothing" and "did not run" are told apart by reading logs | The job row's checkpoint is the receipt: per pass `examined`, `removed`, `kept` by reason, `oldest_kept`, `exhausted`, plus `retention_days`, `limit`, `now`. One row per tick: a tick with no row did not run. | A deletion job's evidence is durable and queryable | Go tests `TestAnEmptyStoreLeavesAReceiptOfZeros`, `TestReceiptAddsUpAcrossARetryThatResumesAtTheFailedPass` |
| MM-D6 one-run-per-tick | Overlap is excluded by a runbook instruction | Queue lease, fencing token and an ordered lane | Structural, tested with two runners | Go test `TestTwoRunnersOneTickSweepOnce` |
| MM-D7 failure-causes-are-closed | Reason is chosen by exception class name; anything else is `storage` (`maintenance.py:35-44`) | Declared causes: `messaging_cleanup_input_unreadable`, `messaging_cleanup_step_failed` (the family), `messaging_cleanup_rejected` (permission, missing index, invalid request) and `messaging_cleanup_unavailable` (timeout, contention) (the adapter). A bad configuration never becomes a job: `maintd` exits with reason `configuration` | Contract D3 | Go test `TestStoreFailuresMapToDeclaredCauses` |
| MM-D8 waitlist-entry-must-sit-under-a-user | Deletes every collection-group match named `channel_waitlist`, wherever it sits (`messaging.py:889-890`) | Removes only `users/{uid}/channel_waitlist/{channel}`, fenced on that uid; any other path is counted `kept_foreign`. The inbox pass applies the same exactness: only `channel_identities/{id}/inbox/{row}` (Python checks the prefix, `messaging.py:884`) | A delete is made for an owner or not at all (MM-D1 needs an owner to fence on); a collection of the same name elsewhere is not this job's to delete | vector `mm-d8-waitlist-entry-outside-a-user-document`; Go test `TestAnInboxRowIsDeletedAloneAndOnlyUnderAnIdentity` |
| D8 (shared) push-handlers-become-jobs | A Cloud Run job process | A job kind with queue outcomes | contracts §11 | the `queuetest` tests above |

Where Go and Python agree, the vectors record Python and Go must match them exactly: inclusive boundaries, the floor, the identity keep-rules, the `channel_identities/` path guard, counts.

## Subtract list (not ported)

| Python | Evidence | Disposition |
| --- | --- | --- |
| `--prepare-launch` / `MessagingStore.prepare_launch` (`maintenance.py:18-23`, `messaging.py:811-840`) | A one-time backfill for enabling a numeric iMessage seat cap; the runbook says the approved launch "does not require `--prepare-launch`" and "Never run `--prepare-launch` for this no-cap cohort" (`backend/docs/runbooks/messaging-channels.md:326,927`). Not referenced by `maintenance-job.json` args or any Scheduler entry. | Not ported. If a capped launch is ever planned it is a separate, reviewed `maintd` subcommand. |
| GKE CronJob chart `backend/charts/messaging-maintenance` | `enabled: false` (`values.yaml:4`), "production uses deploy/messaging/maintenance-job.json + Scheduler. Never enable both"; `runtime_images.json:101` says the chart is disabled | Nothing to port: a second scheduler for the same job |
| Failure-reason-by-class-name table (`maintenance.py:35-44`) and the text log format the log metric matches (`maintenance.py:9-11`) | Superseded by declared causes and the receipt (MM-D5, MM-D7) | Replaced. `WIRING.md` names the log-metric filter that changes at cutover. |
| `ENCRYPTION_SECRET` binding on the job (`maintenance-job.json:47-54`) | No cleanup pass reads an encrypted field | Not needed by `maintd` |

## Decision

Two shapes were sketched.

**Shape A (chosen): a job kind, hosted by a one-shot binary.** `internal/messagingmaint` is an ordinary family: `unit.go` declares kind `messaging_cleanup` (steps `proofs`, `identities`, `inbox`, `waitlist`, `swept`; closed causes), the tick key, the receipt and the config; `ports.go` declares one port, `Store`, whose two methods take `queue.Guarded`; `service.go` is admission (`Admit`: one job per tick, tenant `system:messaging-maintenance`, ordered lane) and the handler (`Work`: for each remaining step, page candidates, ask `rules`, remove, save the checkpoint). `rules/` holds the decisions: `NewRetention` (floor), `Cutoff`, the four verdict functions, `Budget`. `internal/adapters/messagingstore` implements `Store` on `docstore`. `cmd/maintd` is `main.go` (dispatch by subcommand), `config.go`, and `messaging_cleanup.go`: open the queue and Firestore, `Admit` this tick, run workers for this one kind until the row is terminal, exit 0 on `success` and non-zero otherwise. A later job adds one file.

**Shape B (rejected): a queue-less one-shot** with its lease and receipt in a Firestore `maintenance/{id}` document (the `finalizationdocs.SummaryScan` precedent). It needs no Postgres, but it re-implements lease, takeover, retry budget and receipt by hand for each job, and its service cannot live in a family: archcheck requires a family port that takes a context to take a queue capability (`tools/archcheck/ports.go`), so the orchestration would sit in an adapter or in `cmd/`, outside the pattern every other kind follows and outside `queuetest`.

Why A: every row of the crash table above is a property the queue already has and has tests for; the same family is what `cmd/workerd` would register later (`WIRING.md`), at which point `maintd messaging-cleanup` shrinks to `Admit` or goes away; and it needs no archcheck change. Its cost is that the Cloud Run job needs the queue database; that is deploy configuration and is stated in `WIRING.md`.

Types (domain types carry no tags; the checkpoint has its own `stored` struct):

```go
// rules
type Retention struct{ days int }                 // only NewRetention makes one
func NewRetention(days int) (Retention, error)    // ErrBelowFloor under 7
func ParseRetention(raw string, set bool) (Retention, error) // unset -> 30
func (r Retention) Cutoff(now time.Time) time.Time
type Verdict string                               // remove | keep_recent | keep_active | keep_linked | keep_running | keep_malformed | keep_foreign | gone
func Proof(f ProofFacts, now time.Time) Verdict
func Identity(f IdentityFacts, cutoff time.Time) Verdict
func Inbox(f InboxFacts, cutoff time.Time) Verdict
func Waitlist(f WaitlistFacts, now time.Time) (Verdict, string) // the owner is the uid in the path
func (b Budget) Next(removed, examined int) int   // size of the next page; 0 stops the pass

// messagingmaint
type Pass string                                  // proofs | identities | inbox | waitlist
type Candidate struct{ Pass Pass; Path, Owner, Status string; At time.Time; Active, Linked bool }
type Disposition string                           // removed | kept_recent | kept_active | kept_linked | kept_running | kept_malformed | kept_foreign | kept_owner_deleting | gone
type Store interface {
    Candidates(ctx context.Context, g queue.Guarded, q Query) ([]Candidate, error)
    Remove(ctx context.Context, g queue.Guarded, c Candidate, cut Cut) (Disposition, error)
}
```

Round 10's H7 `docstore.InTree` scopes writes to one `channel_identities/{id}`. The
identities pass re-reads eligibility and the running-inbox check before marking, deletes
up to 200 descendants per marked transaction, and deletes the root only after finding an
empty subtree. The inbox pass deletes a single expired `done` row at the exact inbox path.
Proofs and waitlist use `docstore.Fenced`. All four passes run through the real
`maintd messaging-cleanup` command on the Firestore emulator with a Postgres queue
([ORACLE.md](ORACLE.md)).

Oracle (named by the brief; details in `ORACLE.md`): table tests for `rules`; store-level vector parity (`internal/adapters/messagingstore/testdata/cleanup_vectors.json`, at least 12 scenarios, `then` recorded only by running Python's `MessagingStore.cleanup` on the Firestore emulator with a fixed clock, replayed by a Go test on the emulator); a two-runner test on real workers; one recorded mutation run (drop the floor).

## Retry and transaction review at `origin/main` b02d9b1cba

The scheduler invokes only the maintenance command. The router reads availability and
hands inbound events to the gateway. The two Python sources in the manifest and
`backend/routers/messaging.py` are unchanged since the recorded oracle.

- Python overwrites waitlist entries at a stable path. The Go fence transaction validates
  the path owner and reads the current expiry before deleting.
- Python `_claim` can change a pending row to running after the mark. Every purge page
  checks eligibility and the one-row running query again. A blocked purge retains its
  mark and evidence for a later sweep.
- Python `enqueue` writes the identity in the transaction creating a replacement inbox
  row. The inbox delete reads that root in `InTree` before a strongly consistent
  `ReadGlobal` of the exact child. The child read is outside the transaction snapshot.
  Safety relies on completed rows being immutable and replacement writers updating the
  root. A future writer bypassing that protocol requires a transactional child read.
- Missing, inconsistent or policy-mismatched resume data stops the job. Row paths never
  enter the checkpoint. A retry starts the failed pass at its head, so kept rows can
  consume examination budget again. Remaining rows stay eligible for subsequent ticks.
- Candidate pages are bounded by 500, purge pages by 200 existing documents, and running
  probes by one. The shared tree walker lists collection IDs outside the transaction
  and can visit missing parents. Its metadata work and total pages per tree have no
  fixed per-tick cap. See [platform request](requests/tree-reads.md).
- Retention above 106751 days fails configuration because a larger whole-day duration
  would overflow. Python supports a wider range of dates.
