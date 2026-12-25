# Preserve-live GPU worker releases

Use the canonical `Deploy Diarizer to GKE` workflow's opt-in
`preserve_live_worker=true` mode when a release admits an image move while
requiring the live runtime configuration to remain intact. The default remains
the existing Helm deployment. This mode targets only
`prod-omi-backend/prod-omi-batch-pipeline-worker`, container `worker`, with a
strategy that never surges a GPU: `Recreate`, or `RollingUpdate` with an
explicit `maxSurge: 0` (the chart's strategy since SCA-3274; any other strategy
refuses). It never renders chart values, touches Helm Secrets, modifies
repair policy, or rolls sibling consumers.

This mode does not grant release or activation authority. Keep the existing
merged-source, immutable-image/tree, index-readiness, eligibility, hold,
prod-train lock, environment approval and own-run approval controls. The workflow
retains its existing environment and concurrency controls; external Release
admission/approval controls remain external. Do not dispatch while held or
approve your own run. SCA-2149 repairs the preservation mechanism; SCA-1841
separately owns lever activation. No lever map is installed by this mode.

## Check the private audio bucket first

An image-only release changes the image, never the env. This holds for the primary worker, for
`worker-t4-repin` and for `record-seal-image-only`. Worker and record-seal images that require
`BUCKET_PRIVATE_CLOUD_SYNC` refuse to start without it, so every target must show it live before
the image moves. Each line must end in a bucket name:

```bash
kubectl -n prod-omi-backend get deploy,cronjob -o json | jq -r '.items[]
  | select(.metadata.name | test("batch-pipeline-worker|record-seal-(worker|repair|sweeper)"))
  | .metadata.name + " " + ([(.spec.template // .spec.jobTemplate.spec.template).spec.containers[].env[]?
      | select(.name == "BUCKET_PRIVATE_CLOUD_SYNC").value] | join(","))'
```

If a name is missing, stop. Only a chart release adds the variable. Do not take it out of the chart
or the runtime env again while images that require it are live.

## Prepare the existing release packet

After the tooling PR is independently reviewed at its final head, passes CI and
is merged, use the helper **from that merged workflow revision**, with existing
read-only production access and the correct GKE context:

```bash
python3 .github/scripts/worker_image_only.py inventory > worker-baseline.json
```

The inventory emits only target UID/image/spec hash and shared-image consumer
bindings, never environment values or a private Deployment snapshot. It reads
Deployments, StatefulSets, DaemonSets, Jobs, CronJobs and HorizontalPodAutoscalers in the named namespace,
including init containers and suspended record-seal jobs. No new permissions
are installed: unavailable reads fail closed. Review the inventory against the
release packet, including `record-seal-worker`, repair/sweeper CronJobs and any
T4/Spot/borrowed-pool siblings that exist. Record-seal image/config/source and
repair-flags verification remain part of the existing consumer gates; retaining
a sibling binding is not proof that the sibling runs the new source.

All discovered sibling templates must remain on their admitted identities,
images and spec hashes. The worker alone moves. An active T4 fallback or required
companion must already have the candidate image or this mode refuses before the
write; a release requiring a joint roll needs a separately admitted carrier.
A config change (other than the tolerated autoscaling and CronJob history below) invalidates the packet;
refresh and re-admit it instead of retrying blindly. The namespace inventory is
not a claim about consumers in other namespaces or systems: reconcile those in
the existing shared-artifact release gate before dispatch.

The baseline hashes the whole Deployment spec except replicas, so any live spec
change, including the SCA-3274 strategy patch (Recreate -> RollingUpdate with
`maxSurge: 0`), invalidates a baseline captured before it. Re-run `inventory`
after such a patch and before the next preserve-live dispatch; an old baseline
refuses with target drift.

For a qualified, already-built worker digest, Release dispatches once:

```bash
gh workflow run gcp_diarizer.yml --ref main \
  -f environment=prod -f service=batch-pipeline-worker \
  -f branch="$MERGED_SOURCE_SHA" -f image_digest="$QUALIFIED_WORKER_DIGEST" \
  -F preserve_live_worker=true \
  -f worker_live_baseline="$(cat worker-baseline.json)"
```

The full source SHA must be merged on main. A digest promotion still checks the
image's source tree against that source. Omitting `image_digest` uses the existing
build/smoke/push path for that exact source. The preservation helper itself is
checked out at `github.workflow_sha`, so the product source may predate this mode.

The helper compares the admitted baseline, prints the safe image patch and
rollback identity, checks the server dry-run for admission changes, rechecks sibling bindings, and submits one JSON Patch with
UID, resourceVersion and prior-image tests. A concurrent target write fails
atomically. Only the worker container image is replaced; all other spec fields,
including env/valueFrom, replicas, strategy, volumes, resources and scheduling,
remain intact. API admission that changes the expected spec fails verification;
the workflow never attempts an automatic corrective write or second restart.
Sibling reads and the target patch are not a multi-object transaction: existing
prod-train serialization remains necessary, and post-roll verification also
refuses sibling drift. The workflow waits for the existing rollout/status gates,
then compares the target spec hash and all sibling bindings again.

### Autoscaling and CronJob history (2026-11-19)

Identity hashes exclude `.spec.replicas` only on the two HPA-scaled Deployments (the worker and
record-seal-worker); the operator-scaled T4 and every other workload keep it bound. The inventory
omits Jobs whose controller is a CronJob in the same namespace read and whose worker images equal
that CronJob's jobTemplate (CronJob run history). The CronJob itself stays bound, so
a jobTemplate or image change still refuses. Everything else still fails closed: any image or
digest change, a changed object UID, any other spec field, a standalone Job or a Job whose
controller CronJob is absent. An activated T4 fallback (containers and init containers) is checked
directly on the early read, the final pre-write read and at verify. The admission dry-run and the CAS write still compare the whole spec, replicas
included, because they act on the object just read. Receipts written before this change hash the
full spec and no longer match; take a fresh inventory and forward receipt. A pre-change receipt
cannot drive the rollback path: to return to its recorded prior digest, dispatch that digest with
its merged source SHA as a forward preserve-live roll from a fresh inventory (no rollback receipt);
the image-tree check, source floor and all other gates still apply. The replica exclusion also
requires exactly one live HPA (minReplicas >= 1) targeting each of the two Deployments in the
same read; those HPAs are bound by UID and spec hash, so removing or retargeting one refuses.

### Dry-run mode (SCA-2944, David 2026-11-19)

`worker_dry_run=true` runs the preserve-live path to its server dry-run and stops:
- It takes the same concurrency group as a real worker deploy (`deploy-gke-batch-pipeline-worker-prod` since the 2026-12-02 per-surface prod locks, `prod-train` before); break-glass is refused.
- It promotes an existing `image_digest`, so there is no build or push. The image-tree check still runs.
- The step sets `WORKER_IMAGE_ONLY_DRY_RUN=1`. While that variable is set to any value, the helper refuses `deploy` outright and refuses any API call other than a read or a patch with exactly one dry-run option, `--dry-run=server`. The check runs in the API wrapper and again in `kubectl()`, the helper's only process boundary.
- The Helm, preserve-live writer, rollout and post-roll verify steps all exclude the mode in their `if:`.
- The deployment summary and Telegram notification carry `DRY-RUN (no write)` as the release version.

The helper's `dry-run` command runs every writer gate: admitted baseline, required companion, T4 fallback (early and final reads) and sibling bindings. Then:

- **Before a forward roll** (no receipt):
  - if `image_digest` differs from live, it server-dry-runs the forward patch, builds the inverse patch from the server's admitted post-roll object, and checks that applying it restores the live identity;
  - it always server-dry-runs the live (prior) image against fresh live state. That is a **no-op patch**: it proves admission of the prior spec and the UID/resourceVersion tests, not the rollback CAS.
  - **Rollback admission is not verified before the forward roll.** The receipt says so in `inverse_admission`. Only the post-forward rehearsal below verifies it.
- **After a forward roll** (`worker_rollback_receipt` set, with the rollback input rules): it applies the rollback writer's exact preflight and server-dry-runs the real inverse patch, whose image test is on the forward digest, against post-forward live state. This is the receipt-bound inverse rehearsal.

It writes `worker-dry-run-receipt.json` (identities, hashes and patches only) and prints it to the step summary. Prior-image proof before the forward roll:

```bash
python3 .github/scripts/worker_image_only.py inventory > worker-baseline.json
gh workflow run gcp_diarizer.yml --ref main \
  -f environment=prod -f service=batch-pipeline-worker \
  -f branch="$PRIOR_MERGED_SOURCE_SHA" -f image_digest="$PRIOR_DIGEST" \
  -F preserve_live_worker=true -F worker_dry_run=true \
  -f worker_live_baseline="$(cat worker-baseline.json)"
```

To rehearse the real inverse after the forward roll, add `-f worker_rollback_receipt="$(cat worker-image-receipt.json)"` and use a fresh post-roll inventory. Both runs still need the prod environment approval; neither changes the cluster.

## Verification and rollback custody

The workflow logs and step summary contain the safe JSON image diff and rollback
receipt. Retain the `rollback` object as `worker-image-receipt.json` in the
existing release packet, even if rollout fails. This contains only images, UIDs
and hashes; do not export full runtime snapshots. A successful mechanical roll
does not clear canary gates. Release still performs the previously approved
`repair-flags-apply.sh` reapply and drain/record-seal/source/consumer verification
in the existing order. This mode supplies no new repair flags or policy.

A rollback uses the **same canonical workflow and writer** as a forward release.
After Release admits rollback under the existing hold/eligibility/approval rules,
capture a fresh inventory and dispatch the recorded prior digest with its full
merged source SHA and the saved receipt:

```bash
python3 .github/scripts/worker_image_only.py inventory > worker-rollback-baseline.json
gh workflow run gcp_diarizer.yml --ref main \
  -f environment=prod -f service=batch-pipeline-worker \
  -f branch="$PRIOR_MERGED_SOURCE_SHA" -f image_digest="$RECORDED_PRIOR_DIGEST" \
  -F preserve_live_worker=true \
  -f worker_live_baseline="$(cat worker-rollback-baseline.json)" \
  -f worker_rollback_receipt="$(cat worker-image-receipt.json)"
```

Both directions mechanically require source ancestry at or above
`f3902ec5435809d95ac7c15f6be7e9f056564d3d`. Rollback also requires an explicit
digest and full merged source SHA, and the existing image-tree check binds that
digest to the admitted source. It enters the same prod environment approval,
prod-train concurrency group, index gate, server dry-run, consumer checks,
CAS writer and rollout verifier. Rollback rejects `break_glass_lock=true`.
The prior digest must equal the saved receipt, the current baseline must equal
its `after` identity, and the resulting spec
must equal its `before` identity. The standalone reverse-patch command has been
removed; there is no documented direct `kubectl patch` write path.

The writer uses a freshly read resourceVersion so ordinary rollout status
updates do not invalidate the receipt. If runtime config has changed,
stop for owner reconciliation; do not overwrite it with an old full snapshot.
There is no automatic rollback, bypass or rollback below the release's source
floor. Helm history is unchanged; future chart deployments still require their
own config-diff admission and must not accidentally restore chart defaults.

## Repin a dormant T4 fallback

Use the canonical workflow with `mode=worker-t4-repin` to update just the
fallback Deployment's `worker` image to the primary's existing qualified
digest. This path is production-only on the merged `main` workflow and
shares `deploy-gke-batch-pipeline-worker-prod` with primary worker deploys
and depth changes. The Release and environment approvals still apply.
It requires a merged runtime source SHA containing the v2
provider backlog gate from #25469 and verifies that digest's source tree.
It refuses if T4 has autoscaling, nonzero desired or observed replicas, or
any matching Pods, including terminating ones. Both worker Deployments must
use Recreate or a rolling update with explicit `maxSurge: 0`.

A dormant T4 would show a missing `BUCKET_PRIVATE_CLOUD_SYNC` only when it is scaled up during a
stockout. Run the read in [the private audio bucket check](#check-the-private-audio-bucket-first)
before any repin.

Before dispatch, keep the provider release gate closed. Record the primary
digest and source and review the complete committer inventory, including
fallbacks and in-flight GPU work, as required by the
[provider backlog runbook](../listen_pusher_pipeline/changes/2026-11-14-backlog-release-meter.md).
Then use the merged workflow helper to refresh the namespace baseline:

```bash
python3 .github/scripts/worker_image_only.py inventory > worker-baseline.json
gh workflow run gcp_diarizer.yml --ref main \
  -f environment=prod -f service=batch-pipeline-worker -f mode=worker-t4-repin \
  -f branch="$PRIMARY_MERGED_SOURCE_SHA" -f image_digest="$PRIMARY_WORKER_DIGEST" \
  -f t4_operation=plan -f worker_live_baseline="$(cat worker-baseline.json)"
```

If `t4_operation` is omitted, the workflow rehearses server admission without
changing the Deployment. After an approved, successful rehearsal, refresh and
review the baseline and dispatch with `t4_operation=apply`. An apply dispatch
rejects `worker_dry_run=true`. The workflow checks
server admission again, patches only the T4 image with UID/resourceVersion
and prior-image tests, waits for its rollout to be observed, and verifies that
T4 is still dormant, the primary and siblings are unchanged, and the worker
health report passes. Keep the printed image receipt in the release packet.
There is no T4 rollback below the v2 floor in this mode. A rollout-status
timeout can occur after the image patch. The apply step does not scale T4.
If verification fails, leave T4 dormant and keep the gate closed until
Release confirms the live image, observed generation, and replica counts.
Reverify all eligible committers and their effective gate settings before a
separately approved provider release activation.

Offline verification:

```bash
python3 .github/scripts/test_worker_image_only.py
actionlint .github/workflows/gcp_diarizer.yml
make preflight
```

The fake Kubernetes API exercises real JSON Patch preconditions, preservation,
consumer refusal and exact reverse-image behavior. Workflow tests exercise input
scope validation and assert success-only ordering/control bindings. They do not
simulate GitHub environment approvals, external holds or paid runtime behavior.

### T4 integration with producer-proof admission

The T4 mode uses the same immutable deploy-input validator as ordinary image releases.
It skips image build and provenance-publication jobs and admits the exact requested digest
through the current producer-proof contract before either rehearsal or apply. A failed
proof prevents the T4 writer; the shared production lock and default `plan` operation
remain in force. Main's independent Helm/preserve-live/depth/env modes stay separate.
