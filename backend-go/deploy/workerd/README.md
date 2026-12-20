# Workerd deployment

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

Purge processing targets completion within one hour. In Managed Prometheus,
alert when the oldest pending purge reaches 24 hours:

```promql
max(omi_session_privacy_oldest_pending_purge_age_seconds) >= 86400
```

In `GO_BATCH_SESSION_BUCKET`, set a GCS lifecycle **Delete** rule with
**Age = 7 days** and
`matchesPrefix = ["batch-pipeline/<GO_BATCH_SESSION_NAMESPACE>/session-staging/"]`.
This prefix contains only session audio and results. Apply the rule to all
object versions. Verify bucket soft delete and retention settings with the
storage owner so they do not extend the staging deletion deadline. Check the
effective lifecycle configuration before enabling intake. This rule is the hard
stop for staged objects, including results written by a late external worker.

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
Job. It rechecks checksums under both advisory locks and applies ordinary indexes and
nullable built-in columns in one transaction. A failed plan, Job or runtime preflight
blocks the roll. Rolling back the image leaves committed additive schema in place.

For bootstrap, privacy SQL (no ledger), or unsupported statements, use the separately
approved `migrate-only:<rendered_sha256>` dispatch. Add the exact filename to
`manualOnly` in `cmd/workerd/install_schema.go` for a reviewed exception to the Go lint.
That entry always blocks automatic application while pending.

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

### Pinning intake during mixed worker revisions

**Keep the pin off.** The protected prod variable `WORKERD_INTAKE_APPROVED_DIGEST`
defaults to empty. Its proposed value is the reviewed workerd image digest
(`sha256:` and 64 lowercase hex digits), bound to `intake.approvedDigest` in
the release identity. This affects **all** traffic on the shared intake Service, including
privacy, session and compute traffic. Erase has its own Service. The pin adds
the remaining 24 digits to the existing 40-digit pod revision and selects both.
An earlier unlabelled pod cannot match. If no matching pod is ready, clients
can see a connection failure or timeout. Never retry on an unpinned endpoint.

Keep Record admission and new claims closed during cutover. Matching the
Service selector governs new connections only. Release must verify ready
endpoints, drain existing connections and reconcile pending, reserved and
in-flight work before allowing Record. Install 015 and manual 018 first and
retain both through rollback. Do not infer a drain from zero reservations.

The workflow checks the selector before install and refuses a rollback or
failed-install restore to an unpinned or differently pinned listener while
the variable is set. The rollback checks currently compare stored values only.
An older chart can store those values without rendering a selector. A failed
latest Helm revision also blocks ordinary forward install. A replacement
image alone cannot recover the release.

#### Recovery design for workflow-owner and GKE review (SCA-9678)

These are proposed activation prerequisites. They are not implemented by the
digest pin. Keep Record off until the following controls pass together.

1. **Separate compute from privacy.** Release and GKE should keep the existing
   session and privacy listener available independently of the compute selector.
   Provide a dedicated compute origin, TLS identity and audience, and reject
   compute calls on the old listener after clients migrate. Both listeners must
   share durable owner refusals. Verify a deletion is acknowledged and enforced
   while compute has zero endpoints. Keep a failed refusal pending for retry.
2. **Drain existing connections.** Block new Record admission and claims, pause
   retry consumers, and wait for in-flight calls to settle or expire. Close Go
   idle transports and Python httpx pools after active requests finish. Retire
   legacy backends and wait for connection drain. Recreate clients exclusively
   on the compute origin. Verify EndpointSlice ready pod UIDs and image IDs,
   then probe pull, authorization, first and recovery rechecks on pooled and
   fresh connections. No fallback to the shared origin. Pending rows, including
   deferred retries, must remain durable and inaccessible to old consumers.
3. **Prepare recovery before each change.** Keep a known-good serving pool
   ready until its replacement passes. Bind the approved source, chart,
   namespace, revision, manifest hash and image to the change and its specific
   recovery target. Parse the actual stored Helm manifest for rollback and
   restore. Require one expected Service and Deployment, exact selectors and
   matching pod labels and image. Verify again immediately before mutation.
   Refuse missing, duplicate or mismatched resources even with matching values.
4. **Handle a failed latest revision explicitly.** Under the existing release
   lock, a separate reviewed recovery action should require the exact failed
   revision and last deployed receipt, then recheck history and live resource
   identities. For failed first pin, leave compute closed and restore only
   the verified privacy/session baseline with legacy compute access barred.
   For failed A-to-B rotation, restore the preapproved guarded A after proving
   its ready endpoints. Do not require A to equal B or relax normal install
   checks. Stop on drift. Keep migrations 015 and 018. Require a deployed Helm
   revision, live selector checks, a deletion acknowledgement and a marked
   retry refusal before considering any resumption.

Exercise both failures with interrupted restore and a second recovery attempt.
Require one current worker per retried call, no new dispatch after retention
and no lost work. A successful Deployment readiness probe alone cannot prove
these properties.
