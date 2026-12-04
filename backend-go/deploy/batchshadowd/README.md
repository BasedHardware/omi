# Batch shadow Deployment

The chart defaults to disabled. When enabled it renders one replica, with a dedicated release
and KSA, and uses the published workerd image digest with the `/batchshadowd` command.
The production release is `prod-omi-batchshadow` in `prod-omi-backend`. The production
Workload Identity target is set in `values-prod.yaml` and requires the approved
read-only Firestore identity.

Provision the dedicated `batch_shadow` database with migrator and runtime roles. The migrator
owns the schema. The runtime needs usage and the queue and sink runtime privileges, plus
`SELECT`, `INSERT`, `UPDATE` and `DELETE` on `batch_shadow_read_budget`. Each of
`prod-omi-batchshadow-migrator` and `prod-omi-batchshadow-runtime` supplies only
`DATABASE_URL`. The `prod-omi-batchshadow-cohort` Secret supplies the `cohort` key as
a file with one UID per line. Confirm which Firestore database Python's batch store uses
before selecting `firestoreDatabaseId`.

For the Release owner, render with `migration.enabled=true` and the pinned image digest.
Apply `--show-only templates/migration-serviceaccount.yaml` first. It has no Workload
Identity annotation and the Job disables API token mounting. Then create the Job with
`--show-only templates/migration.yaml` and wait for the digest-named Job to complete
before installing with `enabled=true`. Migration marks the budget table in the dedicated
database. Startup requires this marker before erasing previous cohort owners.

Use a release values file for activation so `backend-go/deploy/workerd/release-identity.sh`
and the Helm install consume the same settings. Pass
`--chart backend-go/deploy/batchshadowd --release prod-omi-batchshadow` to the identity
script. Leave migration disabled in the steady-state release values.

Set `ingest: false` and restart the pod to stop Firestore activity while leaving the
runtime probes and retention active.

## Firestore read budget

The default 600-second poll runs 6 times an hour, or 144 times a day. With 25 UIDs, a
caught-up poll with no new work reads one shared deletion marker, one owner tail and two
empty ledger queries per owner. Firestore counts each empty query as one read. The baseline
is `25 × 6 × 4 = 600 reads/hour` and `25 × 144 × 4 = 14,400 reads/day`. That is 30% of
the default `BATCH_SHADOW_FIRESTORE_READS_PER_HOUR=2000` and 40% of
`BATCH_SHADOW_FIRESTORE_READS_PER_DAY=36000` (20% of the former 72,000 daily cap).
Startup refuses a poll interval whose per-poll deletion-marker reads for a full
25-owner cohort exceed half the daily cap: with 36,000/day the fastest allowed poll is
120 seconds.

The usage cursor advances across polls. Ingest keeps a ten-minute overlap for late rows,
then lets the overlap age out as it catches up. Daily 48-hour repair scans recover late
ledger commits and usage settlements beyond the overlap. Initial catch-up, repair pages,
new work, worker retries and deletion rechecks before evidence writes spend the remaining
budget. At either cap, Firestore reads pause until budget becomes available. A shorter poll
increases baseline reads in proportion to its frequency.

Run `bash deploy/batchshadowd/test-render.sh` from `backend-go` to verify default
disablement, credential isolation, image pinning, dedicated identity, migration and monitoring.
