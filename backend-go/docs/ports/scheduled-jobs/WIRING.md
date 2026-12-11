# Wiring `messaging_cleanup`: what this lane did not touch

This lane built the kind, its adapter and the one-shot that hosts it. It did not edit `cmd/workerd`, `deploy/`, `docs/port-map.yaml`, `internal/platform/docstore` or any Python. This file lists what each owner would add to make the Go cleanup the one that runs. Nothing here is live: Python's `messaging-maintenance-job` is still the only cleanup.

## 1. What runs it: `maintd messaging-cleanup`

`cmd/maintd` is complete for this job. One execution admits the job of the current UTC hour, works it to an outcome, logs counts only and exits (0 success; 1 failed, with a closed `reason` in the log; 2 unknown subcommand).

Environment the Cloud Run job needs (`maintd` with no arguments prints this list):

| Variable | Value in prod | Note |
| --- | --- | --- |
| `DATABASE_URL` | the queue's Postgres | **new**: the Python job has no Postgres. Needs the same connector and secret `workerd` uses |
| `FIRESTORE_PROJECT` | `based-hardware` | Python reads `GOOGLE_CLOUD_PROJECT` |
| `FIRESTORE_DATABASE_ID` | `omi-uc1` | same value as today; `maintd` refuses the production project without it |
| `OMI_MESSAGING_RETENTION_DAYS` | `30` | same key as Python; below 7, empty or not a number exits 2 before any store is opened |
| `MAINTD_MESSAGING_LIMIT` | unset (100) | removals per pass per run |
| `MAINTD_MESSAGING_EXAMINE` | unset (10 x limit) | rows examined per pass per run |
| `MAINTD_TIMEOUT_SECONDS` | unset (540) | keep below the job's task timeout (600s today) |

Not needed: `ENCRYPTION_SECRET`. The Python job binds it only because importing `database.messaging` requires it (`backend/deploy/messaging/maintenance-job.json:47-54`); the cleanup decrypts nothing. Dropping the binding removes a secret from a deletion job.

For the deploy owner (this lane adds no deploy file):
- a Cloud Run job for the Go image with command `maintd`, args `messaging-cleanup`, `maxRetries: 1`, `parallelism: 1`, `taskCount: 1`, as today;
- the existing trigger `messaging-maintenance-hourly` (`backend/deploy/scheduler/jobs.yaml:127-145`) pointed at it, schedule unchanged;
- the runtime service account needs Firestore read and delete on the four collections (it has them today) and the queue's Postgres role.

`maintd` never migrates the queue: it calls `queue.Store.Ready` and exits with reason `queue_migrations_required` when the schema is behind. `workerd migrate` stays the only migrator.

## 2. The queue: who declares the kind

`maintd` opens the queue with only its own kind and works only that kind. `workerd` does not need to know the kind for this to work. Two optional additions for `workerd`'s owner, each one file plus one line:

- **So `workerd`'s metrics and stats cover the kind** (recommended): a new file `cmd/workerd/kind_messagingmaint.go`

  ```go
  func messagingCleanupKind() queue.Kind {
      return messagingmaint.Declaration(messagingstore.Causes()...)
  }
  ```

  and in `workerdKinds()` (`cmd/workerd/finalization_runtime.go:32-39`) `return []queue.Kind{kind, messagingCleanupKind()}`. Without a handler `workerd` declares the kind and never claims its jobs.

- **To drop the Cloud Run job later** (not recommended yet): add `messagingmaint.Kind: service` to `workerdHandlers` and a ticker that calls `service.Admit(ctx, messagingmaint.TickAt(clock.Now()))` once an hour. The job key is the tick, so several `workerd` replicas admitting the same hour create one job. Until then the Scheduler trigger is the only admitter, which keeps "did it run this hour" answerable from Scheduler as it is today.

The job's tenant is `system:messaging-maintenance`: the cleanup spans accounts, so it is nobody's job. Account erasure (`queue.EraseTenant`) never needs to wait on it; each delete it makes for an account is fenced on that account's marker in the document store.

## 3. `docstore`: the unowned writes

`cmd/maintd/messaging_cleanup.go` wires `messagingstore.NotYet{}` for writes under `channel_identities`. With it, the proofs pass runs, then the identities pass fails closed with `messaging_cleanup_rejected` as soon as it meets an identity it should purge, the job retries per policy and ends `failed`, and the inbox and waitlist passes of that tick do not run. **This binary must not replace the Python job until [requests/docstore-unowned-writes.md](requests/docstore-unowned-writes.md) lands.** When it does:

```go
// cmd/maintd/messaging_cleanup.go
adapter := messagingstore.Store{Docs: docs, Unowned: unowned{docs}}

type unowned struct{ docs *docstore.Store }

func (u unowned) InTree(ctx context.Context, root docstore.Ref, fn func(messagingstore.Tree) error) error {
    return u.docs.InTree(ctx, root, func(t *docstore.Tree) error { return fn(t) })
}
```

and `NotYet`, its test and the `CLEANUP-NOTE`s are deleted. The captain's answer (`docs/ports/integration/answers/scheduled-jobs-docstore-unowned-writes.md` on `go-port/integration`, read at `518c37903b4`) accepts the request in shape, not yet built, and says the method will take no `live` argument, which is what the snippet above assumes.

## 4. Observability at cutover

- The log metric `omi_messaging_maintenance_failures` (`backend/deploy/messaging/log-metrics.json:46-48`) matches Python's text `Messaging maintenance outcome=failed`. `maintd` logs JSON to stderr. A run that reached an outcome logs `messaging cleanup` with `tick`, `outcome`, `step`, `attempts`, `retention_days`, per-pass `<pass>_removed` and `<pass>_examined`, and `cause` when the job failed. Every failed run also logs `maintenance job failed` with `job` and `reason`. The filter becomes `jsonPayload.message="maintenance job failed" AND jsonPayload.job="messaging-cleanup"`, label `reason` from `jsonPayload.reason`. Reasons are a closed set: `configuration`, `store_unavailable`, `queue_migrations_required`, `timeout`, `job_failed`.
- The execution-failure alert (`backend/deploy/messaging/alert-policies.json:254`) keys on the job name and keeps working if the job keeps its name.
- New evidence Python does not have: the job row. `queue.Store.Get(key)` for `messaging_cleanup:<YYYY-MM-DDTHH>Z` returns the receipt (per pass: examined, removed, kept by reason, oldest kept, exhausted). An hour with no row did not run.

## 5. Order of a cutover (for the release owner; not done here)

1. Land the `docstore` request; switch `maintd` off `NotYet`; re-run this lane's tests (`ORACLE.md`).
2. Run `maintd messaging-cleanup` in dev against the dev database with `MAINTD_MESSAGING_LIMIT=1` and read the receipt.
3. In prod, pause the Python trigger and run the Go job from the same trigger. Never run both in the same hour: Python has no lease, and its purge does not check the mark Go relies on (DESIGN.md, MM-D3).
4. Compare a day of receipts with the Python log counts of the previous day (DESIGN.md, "The production number that would prove it").
5. Rollback: point the trigger back at the Python job. Both read the same Firestore rows and neither keeps private state there, so there is nothing to migrate back.
