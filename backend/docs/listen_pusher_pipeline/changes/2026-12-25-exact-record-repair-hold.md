# Exact-membership record repair hold

The record-seal repair, no-job backfill, partial-finish and partial-continuation
writers can now refuse a conversation only when its full path appears in a
revision-pinned secret manifest. Checks run at commit boundaries, including
partial continuation admission, so a plan made before the hold cannot commit a
seal or reactivation afterward.

The manifest is an operator-supplied Secret value. No recording paths or hold
markers are stored in source, logs or conversation documents. A missing or
stale manifest fails closed when the hold is enabled. The chart default stays
off; this change does not activate a production hold. The phone late-upload
acceptance route remains available, and the hold has no automatic expiry.

Activation requires the authorized operator's exact membership, independent
custody review, and confirmation that guard-aware repair writers are serving
with no older in-flight repair process. Release only the recordings cleared for each pilot stage
under the record-seal contract.

## Activation and validation

Only after independent approval, use private Secret Manager version N of
`record-repair-hold` with manifest revision string N. Mirror identical bytes
to immutable Kubernetes Secret `record-repair-hold-N` under key
`RECORD_REPAIR_HOLD_MANIFEST_JSON`. Set all four production Cloud Run
`RECORD_REPAIR_HOLD_REVISION` values to N in the overlay; compose binds the
pinned secret, including on backend-integration. Set `recordRepairHold` enabled
with revision N and that Kubernetes secret name in production values for
batch-pipeline-worker, backend-listen, pusher, pushd serve and workerd
(`backend-go/deploy/workerd/values-prod.yaml`). Run
`python3 backend/deploy/compose_runtime_env.py` and repeat with `--check`;
overrides outside versioned values evade this check. Verify actual rendered
bindings for the repair CronJob, sweeper, seal worker, workerd and all producers. Supply
the same pair to any manual apply process. Never mount the manifest on the
general batch worker.

Validate the manifest privately before rollout: a broken pin can block
unrelated transitions or prevent pushd startup. Verify matching revisions and
no old replicas, in-flight jobs or unguarded manual writers before relying on
any change; a matching stale pair passes local validation. Restore prior
membership and repeat these checks to undo a release.

See the [record-seal contract](../record-seal-and-scheduling.md#exact-membership-repair-hold).
