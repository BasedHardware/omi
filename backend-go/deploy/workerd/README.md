# Workerd deployment

## Turn a default-on switch off

Add its name to `switchedOff` in `values-prod.yaml` and run `workerd-install`:

```yaml
switchedOff: [PIPELINE_LEDGER]
```

The chart writes the off word that switch's reader accepts and refuses a name it does not know. The names are in
`$offWords` in `templates/deployment.yaml`. `backend/scripts/go_runtime_contract.py` fails when workerd reads a kill
switch that neither the chart nor the install preflight lets through.

## Record repair hold

Workerd also seals recordings. For an approved [repair hold](../../../backend/docs/listen_pusher_pipeline/changes/2026-12-25-exact-record-repair-hold.md#activation-and-validation),
enable `recordRepairHold` in `values-prod.yaml` with the same revision N and Secret `record-repair-hold-N`
as backend-listen, pusher, pushd serve and batch-pipeline-worker. Run
`python3 backend/deploy/compose_runtime_env.py --check` from the repository root to verify all five charts
against the Cloud Run revision.

## Session log privacy and staging retention

The Python privacy writers send one best-effort HTTPS notice after commit.
Set `GO_BATCH_WORKERD_URL` to the private workerd origin and
`GO_BATCH_WORKERD_AUDIENCE` to the same audience as workerd's
`GO_BATCH_COMPUTE_AUDIENCE`. Set `GO_BATCH_PRIVACY_SUBJECT` to the numeric
Google service-account subject of the Python privacy writer. Keep the compute
worker's subject separate because the privacy endpoint can queue deletions.
`BATCH_GO_PRIVACY_PUSH_ENABLED=false` disables the notices. Workerd still
refreshes owners with active or unpublished chunks every 10 minutes, using one
hashed `batch_pipeline_privacy` document per owner. Keep the
`go_owner_key` single-field index enabled. Run the workerd migration before
turning on the session listener.

Purge processing targets completion within one hour. The alert
`omi-go-session-staging-erase-overdue` opens a ticket when a staged copy has been
due for longer than that for 15 minutes, and
`omi-go-session-staging-erase-unmeasured` when workerd cannot read that age or
exports none. In Managed Prometheus,
alert when the oldest pending purge reaches 24 hours:

```promql
max(omi_session_privacy_oldest_pending_purge_age_seconds) >= 86400
```

A legal hold or an account deletion that can still be cancelled is a correct
wait and does not raise this age. `omi_session_privacy_waiting_rows` counts it.
Workerd reads the hold from Firestore `legal_holds` and does not erase if that
read fails.

In `GO_BATCH_SESSION_BUCKET`, set a GCS lifecycle **Delete** rule with
**Age = 7 days** and
`matchesPrefix = ["batch-pipeline/<GO_BATCH_SESSION_NAMESPACE>/session-staging/"]`.
This prefix contains only session audio and results. Apply the rule to all
object versions. Verify bucket soft delete and retention settings with the
storage owner so they do not extend the staging deletion deadline. Check the
effective lifecycle configuration before enabling intake. This rule is the hard
stop for staged objects, including results written by a late external worker.

For [#29267](https://github.com/BasedHardware/omi/issues/29267), apid upload
startup and workerd preflight also accept a 14-day or 21-day Delete rule from December 22,
2026 through January 26, 2027 UTC. It must cover only
`batch-pipeline/batch_pipeline_prod/session-staging/` in
`based-hardware-batch-pipeline-staging` with no other condition. This covers
all staged generations under the prefix, including results. Deploy compatible
binaries before replacing the rule. Verify the effective policy separately,
including the absence of a shorter overlapping Delete. The rule does not
change SQL deadlines, entitlements or explicit erasure.

Restore seven days only through SCA-10711, no earlier than January 11 at 18:00 UTC.
First verify lasting copies of Go audio and check for dependent inputs older than
seven days. Seven days remains valid throughout. The exception ends January 27
at 00:00 UTC, when apid upload startup and workerd preflight accept only seven days.
It does not itself modify GCS.
`expiredFence` in `sessionstore/cover.go` returns to the seven-day limit by itself at
January 11, 14:00 UTC. The restore is planned for January 11, 18:00 UTC to January 12,
00:00 UTC, so the playback saver can still read 14-day copies while it catches up.
If that window moves, move this date too. Restoring seven days earlier
deletes expired audio a paying owner could still get back, so deploy the earlier date in
`expiredFence` first.
`TestStagingIncidentWindow` covers both boundaries and early rollback.

**Do not restore seven days until the Go audio backfill has finished.** Until
Python saves a recording under `chunks/`, which has no delete rule, the staged
copy is the only one. The backfill must also finish before the first kept copy
is 14 days old. Finished means both of these:

1. `max(omi_go_batch_session_audio_unsaved)` is near 0: it counts the sessions
   that owe a save now.
2. This query returns no row for `not saved` that has not been explained:

```sql
SELECT COALESCE(c.audio_state, 'not saved') AS state, count(*) AS pieces, count(DISTINCT s.session_id) AS recordings,
       min(c.received_at) + interval '14 days' AS first_expiry
FROM sessions s JOIN session_chunks c USING (uid, session_id)
WHERE s.kind='external_upload' AND s.deleted_at IS NULL AND s.conversation_id IS NOT NULL
  AND c.state='complete' AND c.result IS NOT NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked', false)
GROUP BY 1;
```

`conflict` (other audio has every name within 50 ms of the piece's start), `no_retained_text` (its text
is not in the conversation), `row_sync_off` (the conversation's row has cloud
sync off) and `unlisted_card` (a merged v3 card, which would not list the audio)
also have no saved copy. Keep the staged files of
those pieces: exclude them from any earlier deletion by `audio_state`.

Dry-run `backend/scripts/backfill_go_session_audio.py` first. With `--apply` it
starts 25 sessions a minute and stops once 100 of them ended owed or in error.
Start it only after every Python service that can hold the conversation purge
lease (`backend`, `backend-sync`, `backend-listen`) serves the `session_audio`
task kind and all `omi-go-session-audio-*` alerts are live.

If the backfill cannot finish in time, extend the 14-day exception in code and
in the bucket first. Startup refuses a 14-day rule after the exception ends.

## Development

The chart follows the backend GKE Helm pattern with a digest-pinned image, pod probes
and Managed Prometheus `PodMonitoring`. It creates the Deployment only in
`dev-omi-backend`. Run the following steps from the repository root against an explicitly
selected dev GKE context.

1. Provision a dedicated Postgres 16 queue database in dev Cloud SQL. The GKE cluster must
   have VPC reachability to the instance's private IP. Use a direct TLS Postgres URL, following
   the private-IP route of `backend/database/jobstore/connection.py`. This worker uses database
   credentials from a dedicated Secret, whereas the Python staging jobstore mints IAM tokens
   per connection. Provision a database/schema owner for migrations and a runtime login with
   schema usage, queue DML, sequence usage, and function execution. Give the runtime role
   `SELECT` on `queue_schema` and set default privileges for future migrations.
2. In `dev-omi-backend`, provision `dev-omi-workerd-migrator` with its `DATABASE_URL` and
   `dev-omi-workerd-runtime` with its own `DATABASE_URL` and dev-only `ENCRYPTION_SECRET`.
   Use the dev secret provisioning process. The chart pins `FIRESTORE_PROJECT` to
   `based-hardware-dev` and the initial worker requires no Google API credentials.
3. The normal image path is the `Build and publish workerd development image` job in
   `.github/workflows/gcp_backend_auto_dev.yml`. When a successful Release Eligibility run for
   a main SHA includes `backend-go/` changes, source admission resolves the newest eligible
   main SHA and the job builds from that exact admitted SHA. It pushes
   `gcr.io/based-hardware-dev/workerd:<short-sha>` with the development Workload Identity, and
   prints the immutable digest in the job summary. A workerd-only change runs GitHub
   source admission and the dev registry publish. The serving Firestore check and backend
   deploy require their own backend scope. Use the reported digest as `WORKERD_DIGEST`.

   Until the workflow job is available, the following local build and push is an interim path
   only: use the authorized dev registry identity to run
   `make -C backend-go image IMAGE=gcr.io/based-hardware-dev/workerd:<short-sha>`, then
   `docker push` and resolve the digest. Set `DEV_GKE_CONTEXT` to the verified dev Kubernetes
   context and confirm Managed Prometheus is installed.
4. Create the one-shot migration Job, wait for completion, then install the Deployment
   with the same image digest.

   ```sh
   helm template dev-omi-workerd backend-go/deploy/workerd \
     --namespace dev-omi-backend --set-string image.digest="$WORKERD_DIGEST" \
     --set migration.enabled=true --show-only templates/migration.yaml |
     kubectl --context "$DEV_GKE_CONTEXT" -n dev-omi-backend create -f -
   kubectl --context "$DEV_GKE_CONTEXT" -n dev-omi-backend wait \
     --for=condition=complete job/dev-omi-workerd-migrate --timeout=2m
   helm --kube-context "$DEV_GKE_CONTEXT" --namespace dev-omi-backend upgrade --install \
     dev-omi-workerd backend-go/deploy/workerd --set-string image.digest="$WORKERD_DIGEST"
   kubectl --context "$DEV_GKE_CONTEXT" -n dev-omi-backend rollout status \
     deployment/dev-omi-workerd --timeout=3m
   ```

   If migration fails, inspect its dev Job status before retrying. Delete a completed Job
   before manually rerunning it if its TTL has yet to expire.
5. Port-forward the dev Deployment's health and metrics ports to localhost. Verify
   `/health` and `/ready` on 8080, and `/metrics` on 9090. Check that both stranded gauges
   are scraped. With an empty smoke database, both are zero.

## Production release

Release owns the install and activation. First run the dev procedure above with this chart and
record the image digest, rollout status, `/ready` response and both Managed Prometheus stranded
gauges. Leave optional maintenance and serving settings unset. Python owns ordinary finalization.

### Publish and prepare

- After the lead authorizes the workflow change at the reviewed PR head and it merges,
  dispatch `.github/workflows/gcp_backend.yml` from main with
  `mode=workerd-image-only`, `environment=prod`, `requested_by`, and the exact eligible
  main `release_sha`. Keep the other inputs at their defaults. The normal admission and
  protected prod Environment apply. Record the source and `gcr.io/based-hardware/workerd@sha256:…`
  from the Actions summary. Use its digest as `WORKERD_DIGEST`.
- The job keys the image by the git tree of `backend-go/` (SCA-3883). The build context, this
  chart and `values-prod.yaml` all live in that tree. A later admitted SHA with the same tree reuses
  the published digest (`reused` in the summary) instead of rebuilding.
- Confirm the production GKE context and `prod-omi-backend` namespace. On the existing
  `prod-jobs` Postgres 16 instance, David provisions a dedicated queue database and
  migrator and runtime roles with the privileges described above. From GKE, the database
  must be reachable over its private IP using TLS. David supplies `prod-omi-workerd-migrator`
  with `DATABASE_URL`, and `prod-omi-workerd-runtime` with the runtime role's `DATABASE_URL` and
  `ENCRYPTION_SECRET`. The production overlay selects the prod registry and
  `FIRESTORE_PROJECT=based-hardware`.
- To store oversized transcripts in parts (SCA-10726), set `intake.multipartWrites: "on"` with either
  `multipartWriteCohort` or `multipartWriteCohortConfigMap`. The second names a ConfigMap whose
  `CONVERSATIONS_V3_MULTIPART_WRITE_COHORT` key holds the list (`uid:a,uid:b`); use it for users, because
  their IDs must not enter Git or the release values. In production that is `prod-omi-workerd-parts-list`.
  Release creates and changes it by hand from a private file, never on a command line; no install writes it.
  A missing ConfigMap and a missing, empty or malformed key all admit nobody. Pods read it when they start, so
  restart them after a change; `go_batch_transcript_parts` in the log then gives the number of users, never
  their IDs. **To stop, empty the key and restart** (`kubectl rollout restart`), then read `named_users=0` on
  both pods. Don't unset the two variables: the next install would render them again. A change made on the
  running Deployment before an install must equal the rendered entry, `optional: true` included, or the
  install refuses it as a conflict.

### Release identity and carry-forward

A workerd go-ahead names the object printed by:

```sh
backend-go/deploy/workerd/release-identity.sh --digest "$WORKERD_DIGEST" --ref <admitted SHA> \
  --verify-image gcr.io/based-hardware/workerd --check-worktree [-f <Release values file> ...]
```

The object is `{backend_go_tree, digest, helm_version, rendered_sha256}`. Pass exactly the `-f` files
that the matching `helm upgrade --install` passes after `values-prod.yaml`. The baseline install
uses no additional values. Each install
then has its own identity. `--verify-image` refuses a digest whose `omi.workerd.backend-go-tree`
label is not `backend_go_tree`. An image published before tree labels passes only when its revision
label is the exact `--ref` commit. `--check-worktree` refuses unless this checkout's `backend-go/`
equals the `--ref` tree, because the install commands below use the working-copy chart. Run the
install from a clean checkout of the admitted SHA.

The go-ahead stays valid while main moves, as long as rerunning the script at install time
prints the same object. `--ref` is the SHA being installed, and the run uses the same helm
version and values files. A merge that doesn't touch `backend-go/` keeps the tree, so the
go-ahead still holds. A change to the tree, the digest, the values or the helm version needs a
new go-ahead. The script exits nonzero if it can't resolve the ref, read a values file or the
image label, or render the chart. Treat that as a refusal, never as a match.
`test-render.sh` covers these cases, and the `workerd-chart-release-identity` check runs it.

### Migrate, install and verify

On an existing release, `workerd-install` checks the queue and sessionstore ledgers with
the runtime login after claim admission. Only a pending additive plan starts the migrator
Job. It rechecks checksums under both advisory locks and adds only nullable
built-in columns without defaults. Index creation requires manual approval
because a transactional index build blocks writes. A failed plan, Job or runtime preflight
blocks the roll. Rolling back the image leaves committed additive schema in place.

For bootstrap, privacy SQL (no ledger), or unsupported statements, use the separately
approved `migrate-only:<rendered_sha256>` dispatch. Add the exact filename to
`manualOnly` in `cmd/workerd/install_schema.go` for a reviewed exception to the Go lint.
That entry always blocks automatic application while pending.

The session privacy SQL has no ledger row. Its hash is a comment on `session_publication_targets`, and an
unchanged hash skips the replay. A build older than #31041 replays its own SQL without updating that comment.
After running `migrate` from such a build, clear the comment before migrating forward again:
`COMMENT ON FUNCTION session_publication_targets(timestamptz,integer) IS NULL;`

For manual rendering, run from the repository root with `PROD_GKE_CONTEXT` set to the verified prod context.
Render and run only the migration Job before installing or updating the Deployment.

```sh
set -eu
chart=backend-go/deploy/workerd
release=prod-omi-workerd
namespace=prod-omi-backend
helm template "$release" "$chart" -f "$chart/values-prod.yaml" \
  --namespace "$namespace" --set-string image.digest="$WORKERD_DIGEST" \
  --set migration.enabled=true --show-only templates/migration.yaml |
  kubectl --context "$PROD_GKE_CONTEXT" -n "$namespace" create -f -
kubectl --context "$PROD_GKE_CONTEXT" -n "$namespace" wait \
  --for=condition=complete "job/$release-migrate" --timeout=2m
helm upgrade --install "$release" "$chart" -f "$chart/values-prod.yaml" \
  --kube-context "$PROD_GKE_CONTEXT" --namespace "$namespace" \
  --set-string image.digest="$WORKERD_DIGEST" --atomic --timeout 5m
kubectl --context "$PROD_GKE_CONTEXT" -n "$namespace" rollout status \
  "deployment/$release" --timeout=3m
```

On migration failure, inspect the Job logs and reconcile migration state before retrying.
Kubernetes garbage-collects the Job after its 600-second TTL. Delete a completed Job
before rerunning the migration if the TTL has yet to expire. Verify both replicas run
the pinned digest. Port-forward the Deployment on 8080 and 9090 and check `/health`, `/ready`
and `/metrics`. Verify that the `PodMonitoring` targets are healthy and both
`omi_queue_stranded_jobs` and `omi_queue_stranded_oldest_due_seconds` are scraped.

### Firestore workload identity

If workerd needs Firestore, set `firestoreServiceAccount` to its provisioned Google service account. Move the existing identity from `intake.firestoreServiceAccount` to this value when upgrading from the private intake chart.

#### Flag snapshot access

The receipt callback uses `edgestore.Flags.WorkerSnapshot`. It reads
`omi_flags_meta/state` with BatchGetDocuments and scans `omi_flags` with RunQuery.
[Firestore permissions](https://docs.cloud.google.com/firestore/native/docs/security/iam)
for those calls are `datastore.entities.get` and `datastore.entities.list`. No
transaction or write is involved. The [database condition](https://docs.cloud.google.com/firestore/native/docs/manage-databases#configure_per-database_access_permissions)
covers **all documents in omi-flags**, including rules other than `receipt_long_poll`.

Before approval, check the worker's effective access, including inherited grants.
Stop if it already has access or the diagnosis is unresolved. Compare the live
role and binding with the commands below. Require exactly get and list, the
same title and equality expression, no description, and an absent worker member.
Record the current members for comparison. Leave the existing role and the
worker's separate `omi-uc1` grants alone.

```sh
gcloud iam roles describe apidFlagsRead --project=based-hardware --format=json
gcloud projects get-iam-policy based-hardware --format=json |
  jq '.bindings[] | select(.role=="projects/based-hardware/roles/apidFlagsRead")'
```

**Permission test.** From `backend-go`, run the local regression with
`TEST_FIRESTORE_REQUIRED=1 ./scripts/with-firestore.sh go test -count=1 ./internal/adapters/edgestore -run '^TestWorkerFlagPermissions$'`.
A proxy enforces the RPC and database limits before the emulator. Verify Cloud IAM
separately with an isolated, pre-provisioned fixture in `based-hardware-dev`:

- A fixture maintainer seeds `workerd-iam-flags` with `omi_flags_meta/state`
  (`version: 17`) and `omi_flags/receipt_long_poll` (`active: true`). Leave
  `omi_flags/write_probe` absent. Confirm `workerd-iam-other` also exists.
- Run with the fixture reader's application default credentials and no emulator.
  Verify this non-owner has only get and list conditioned on
  `resource.name=="projects/based-hardware-dev/databases/workerd-iam-flags"`
  for Firestore. Use `TEST_WORKERD_FLAGS_IAM=1 go test -count=1 -v ./internal/adapters/edgestore -run '^TestWorkerFlagCloudIAM$'`.
  Require a loaded snapshot and PermissionDenied for create and both unrelated
  database reads. A skip is inconclusive. If create succeeds, have the fixture
  maintainer remove the probe and investigate the excess permission.

**Manual grant only after the fixture passes, panel SHIP and joint approval
by Pipeline and Release.** Merging this runbook changes no access.

```sh
gcloud projects add-iam-policy-binding based-hardware \
  --member='serviceAccount:workerd-runtime@based-hardware.iam.gserviceaccount.com' \
  --role='projects/based-hardware/roles/apidFlagsRead' \
  --condition='expression=resource.name=="projects/based-hardware/databases/omi-flags",title=apid-omi-flags-read'
```

Repeat the policy read and verify the sole difference is the additional member.
Record the serving digest, first `loaded=true` per ready pod and zero refresh
failures for an hour after the last first load on the issue. If the reader
still fails, investigate the classified error before considering any other access.

**Rollback** only the membership added above. Repeat the policy read to verify
other members remain. Revocation stops future reads once propagated. Processes
retain their cached snapshots, so revocation does not immediately disable a rule.

```sh
gcloud projects remove-iam-policy-binding based-hardware \
  --member='serviceAccount:workerd-runtime@based-hardware.iam.gserviceaccount.com' \
  --role='projects/based-hardware/roles/apidFlagsRead' \
  --condition='expression=resource.name=="projects/based-hardware/databases/omi-flags",title=apid-omi-flags-read'
```

### First ordinary finalization cohort

Parallel full finalization can duplicate document writes, integrations and paid calls.
Go queue guards and keyed model operations deduplicate Go retries. Python has its own
finalization path. This release keeps Python as sole finalization owner.

A future first cohort is one explicitly allowlisted owner on the eligible ordinary sync
producer. It requires all serving ports, a shared per-conversation ownership fence across
producers and consumers, and a bounded drain plus fenced handback. To revert that cohort,
close Go admission, drain or reconcile in-flight work and paid effects, then atomically
return outstanding conversations to Python under the same fence. Python resumes those
conversations only after handback. Keep the remainder of traffic on Python throughout.

### Protected queue-erase listener

Keep finalization admission at zero during setup. Release provisions the reserved internal
IPv4 address and private DNS reachable from the Cloud Run VPC. The DNS name must match a
certificate trusted by the executor. Mount its `tls.crt` and `tls.key` from a TLS Secret in
`prod-omi-backend`. Set the protected GitHub Environment variables
`WORKERD_ERASE_INTERNAL_IP`, `WORKERD_ERASE_TLS_SECRET`, `WORKERD_ERASE_AUDIENCE`,
and `WORKERD_ERASE_CALLER_SUBJECT` (the executor service account's numeric subject). Enable
the listener for `workerd-install` with `WORKERD_ERASE_ENABLED=true`. Include this exact
mapping as the additional release values when computing the identity:

```yaml
erase:
  enabled: true
  loadBalancerIP: "<reserved internal IPv4>"
  tlsSecret: "<TLS Secret name>"
  audience: "<approved OIDC audience>"
  callerSubject: "<executor service-account numeric subject>"
```

The Service exposes TLS on port 443 through the internal load balancer. Verification must
read both `FIRESTORE_DATABASE_ID` and `ERASE_FIRESTORE_DATABASE` as `omi-uc1`. Confirm the
private HTTPS route and the authenticated synthetic erase before applying the separate Python
activation. The production overlay prepares recovery DSN secret version 2 with the erase flag
off. For activation, bind the reviewed endpoint `/internal/v1/tenant-erase`, audience,
recovery schema and queue fingerprint on the Python executor. Then set the environment-level
`go_queue_erase_required: true`, regenerate the runtime manifest, deploy and verify every
deletion runtime as described in [the account-deletion runbook](../../docs/account-deletion-erase.md).

For rollback after arming, close and drain Go admission and finish armed deletions before
deploying `go_queue_erase_required: false`. Verify the flag on all deletion runtimes and drain
in-flight work from their older revisions. Release can then clear `WORKERD_ERASE_ENABLED`
and set `WORKERD_ERASE_ROLLBACK_DISARMED=true` for the protected rollback to the recorded
pre-listener Helm revision. While the listener is enabled, install and rollback must
preserve its IP, TLS Secret, audience and caller subject. To change any of them, use
the same executor disarm and listener-off rollback, then install and verify the new
listener before arming the executor again. Clear the rollback variable after the
rollback. If no prior
revision exists, Release uses the reviewed first-install removal procedure after the same
disarm checks.

## Chart render tests

With Helm on PATH, run `bash backend-go/deploy/workerd/test-render.sh` from the repository root.
