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
before installing with `enabled=true`.

Use a release values file for activation so `backend-go/deploy/workerd/release-identity.sh`
and the Helm install consume the same settings. Pass
`--chart backend-go/deploy/batchshadowd --release prod-omi-batchshadow` to the identity
script. Leave migration disabled in the steady-state release values.

Set `ingest: false` and restart the pod to stop Firestore activity while leaving the
runtime probes and retention active.

Run `bash deploy/batchshadowd/test-render.sh` from `backend-go` to verify default
disablement, credential isolation, image pinning, dedicated identity, migration and monitoring.
