# Controlled recording erasure

Leave `CONVERSATIONS_V3_AUDIO_PURGE_PAUSED` on. Setting it false also releases other cleanup.
`CONVERSATIONS_V3_AUDIO_PURGE_CONTROLLED_RESUME` defaults off. It permits an upgraded sweep
to consult the control. Older workers stay paused. Owner requests and account erasure retain
their independent authority.

## Before activation

Release owns the deployment switch. Release and privacy must review the exact revision, scheduler targets, retry consumers,
account gate, storage conditions and private exclusions. Verify the receipt collection-group
index is ready. Exercise conditional deletion against isolated storage and verify the
alert route before granting an epoch. Deploy the paused revision first. Match its
`K_REVISION`, storage configuration, Firestore database and stage in the planning environment.
No client can write approvals. Keep write access to the operator tool restricted through
existing administrative IAM. Do not add a public endpoint.

Use `python -m scripts.recording_purge` from the backend directory. Keep all input files
private. Commands below assume the operator has selected the correct project and identity.

* `status` shows aggregates, epoch, clocks and whether a reservation is outstanding.
* `stop` immediately advances the epoch and latches stop. Use it first during an incident,
  including on a telemetry gap. A request already sent may complete. Stopping cannot
  restore deleted bytes. Roll back only to a paused revision.
* `plan` scans a bounded snapshot from the beginning and writes only a new private
  approval digest file. An interrupted scan must start over. A complete plan requires
  the requested number of independent owners and proof of the end of the query.
* `arm` repeats planning with identical arguments and requires the reviewed digest.
  A change in selection, exclusions, proof, scope or epoch invalidates approval. The
  transaction publishes the frozen slots and private owner receipts together.
* `reconcile` checks a stopped batch against the exact remaining versions, neighboring
  storage and Firestore history. Run at stop and after the one-hour and day-later
  writer windows. A late file is a contradiction. Never sweep it by prefix.
  Only a proven unclaimed expired reservation can be released. An incomplete
  batch stays incomplete. Missing receipts, partial mutations and unknown RPCs
  require incident review. Keep the gate and outstanding obligations intact.

Both planning commands require `--mode pilot|daily`, `--revision`, `--cutoff` (UTC ISO time),
`--limit`, `--scan-budget` (pending rows including the final probe), `--proof-budget`
(maximum candidates to inspect), `--half-hour`, `--daily`, `--seconds`,
`--exclusions` and `--approval-file`. The exclusion file is a nonempty JSON array of
exact `users/{owner}/conversations/{recording}` paths or `gs://{bucket}/{object}` URLs.
Object exclusions cover every generation. Missing or malformed input blocks planning.
Budget additional reads for each proof, including reverse listings and open upload links.
The approval file contains only a digest. Review aggregate counts and the private
selection before using it. Never copy inputs or object paths into tickets or logs.

The pilot has a lifetime ceiling of 50 starts and expires within one hour. Daily mode
requires separate review, a fresh digest and explicit arming. It expires within a day.
Every attempt spends allowance before work, including retries. UTC windows do not
reset the pilot counter or daily failure history. Execution is serial. No lost
acknowledgement grants another slot. One pilot failure, two consecutive daily
failures, or at least five percent failures among the last hundred daily outcomes
after twenty outcomes stops execution. Only a confirmed read-only failure can retry.

## Scope and alerts

Only simple releases with complete deleted interval evidence qualify. Unresolved
history, holds, live references, existing delegated work, retained custody, raw routes,
Go notice dispatch and canonical pack rewrites stay excluded. If the deployment
requires a Go notice or a canonical deletion marker, leave it paused. Inventory
covers up to 256 account versions and 32 target versions. Each destructive call
uses both version conditions and no transport retry. A lost response pins the gate
for review. The delayed checks grant no new erasure authority.

On a safety stop, excess deletion, allowance breach or missing pilot readback, page
Release and privacy. Operations investigates stale observations, stuck reservations,
failure rate and rising stock. Compare current status with the reviewed limits and
the last complete snapshot. Missing measurements are unknown. Keep the switch off
until every required observation and reconciliation is available.
