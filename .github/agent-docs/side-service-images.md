# Image-only production dispatches

Both modes start disabled. Before enabling either lane, verify the existing production deployer has
registry read access and the resource-specific access below. Keep the caller's service switch off
until the relevant Actions mode has landed on main. Never fall back to a local writer.

| Target | Existing workflow and required inputs | Production variable | Required resource access |
| --- | --- | --- | --- |
| Record seal | `gcp_diarizer.yml`, `mode=record-seal-image-only`, `service=batch-pipeline-worker`, `branch=<target_sha>` | `RECORD_SEAL_IMAGE_ENABLED` | Read the primary and seal Deployments, pods and HPAs, watch rollout and patch only the seal Deployment |
| Messaging maintenance | `gcp_backend.yml`, `mode=messaging-image-only`, `requested_by=deployer`, `release_sha=<target_sha>` | `MESSAGING_IMAGE_ENABLED` | Get and update the existing Job, validate both documents, read the operation and act as its runtime identity |

Use `ref=main`, `environment=prod`, and the workflow defaults for all other inputs except
`release_version`. Its exact value is
`<prior_sha>,<prior_digest>,<target_digest>,<prior_generation>,<forward_run_id>`.
Use lowercase full commit IDs, `sha256:` plus 64 lowercase hex digits for each digest and the live
positive decimal Deployment or Job generation. A lane requires its variable to equal `true`.

Before a record-seal roll, run the
[private audio bucket check](../../backend/docs/runbooks/worker-image-only-release.md#check-the-private-audio-bucket-first):
the image refuses to start without `BUCKET_PRIVATE_CLOUD_SYNC`, and this mode never adds it.

1. Check holds, quarantine, the service lease and the source range. Wait for batch drain and successful
   batch verification before dispatching seal. Keep batch idle until seal verification finishes.
2. For a forward roll, use `0` as the last field. Record the entire dispatch and the Actions run ID.
   Check that the specific job succeeded. A skipped job gives no serving proof.
3. Read back seal readiness and pod image IDs. For messaging, verify a subsequent scheduled execution
   completed successfully on the target digest. The workflow updates the Job without starting an execution.
4. On a trip, stop new forward rolls at the caller. Check the live image before restoring. If the target
   is live, submit a fresh dispatch with the original inputs, replacing only the last field with the
   completed forward run ID. The retained `side-service-inverse` artifact binds the original resource,
   pins and configuration. Both directions recheck release and qualification evidence. A stale receipt,
   missing evidence, disabled lane, changed configuration or ambiguous outcome requires Release review.
   Never resubmit a write after an unknown result without readback.
