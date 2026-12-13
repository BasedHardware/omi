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

## Single scheduler owner

Exactly one scheduler may run messaging maintenance, Python or Go. Production's
owner is Cloud Scheduler `messaging-maintenance-hourly`; the Go swap changes the
container it runs and adds no scheduler. The GKE alternative
(`backend/charts/messaging-maintenance`) declares `schedulerOwner`; its template
refuses `enabled=true` unless the owner is `gke-cronjob`, and the reverse.
`cutover.py` holds the deployer's offline checks, each tested in
`test_contract.py`:

- `scheduler_refusals`: the chart must keep `cloud-run-scheduler` with the
  CronJob disabled, no CronJob may exist, exactly the one Scheduler job may
  target the Job and it must be paused, and no execution may be running.
- `template_refusals`: the template must be `/maintd messaging-cleanup-dry-run`
  with exactly the unusable dry-run environment and no secret references; the
  contract must grant no automatic deletion, resume or alternate CronJob.
- `snapshot`, `stage`, `restore`: the four-field inverse. The snapshot records
  absent fields; `restore(stage(live))` equals the live Job, and an incomplete
  snapshot is refused.

Any refusal leaves scheduling paused and goes to the release owner.

The template grants no deletion authority. A change to the live cleanup command
or its scheduling needs explicit approval.
