# Messaging maintenance Job

The v2 template targets the existing `messaging-maintenance-job`. Replace
`ADMITTED_WORKERD_IMAGE` with the admitted workerd image at its immutable digest.
The binary in that image is `/maintd`. Its `messaging-cleanup-dry-run` command
validates configuration and exits before opening either store. Both addresses
are deliberately unusable. Success says nothing about data access or cleanup.
There is no live mode switch in this template.

## Admission and inverse

This is an offline contract for the deployer. Applying it to the existing Job
would interrupt Python maintenance and requires separate release approval.

1. Verify the exact Job and single Scheduler target in `contract.json`. The
   [existing schedule](../../../backend/deploy/scheduler/jobs.yaml) is enabled.
   Require a coordinated pause including reconciliation, no alternate triggers,
   the GKE CronJob disabled, and no running executions. Refuse unknown state.
   Task count and parallelism alone cannot prevent overlapping executions.
2. Read the Job and its etag before writing. Require exactly one container.
   Save all four fields in `replaceAndRestore` including absent fields, complete
   arrays and secret references. Keep that snapshot private. Never reconstruct
   it from the Python template or resolve secret payloads.
3. With the etag precondition, replace only those four container fields as one
   operation. Preserve every other live field. Verify the resulting Job and
   record its etag. Never execute the Job or resume Scheduler automatically.
4. To undo, recheck the same pause and execution conditions and the post-write
   etag. Restore all four fields from the saved snapshot, removing fields that
   were absent. Verify exact equality before any separately approved resume.
   On drift or an incomplete snapshot, leave scheduling paused and escalate.

The template grants no deletion authority. A change to the live cleanup command
or its scheduling needs explicit approval.
