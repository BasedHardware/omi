# Controlled recording erasure

Leave `CONVERSATIONS_V3_AUDIO_PURGE_PAUSED` on. Setting it false also releases other cleanup.
`CONVERSATIONS_V3_AUDIO_PURGE_CONTROLLED_RESUME` defaults on. Set it false to disable lookup.
An unarmed sweep reads only the control and cannot admit work. Older workers stay paused. Owner requests and account erasure retain
their independent authority.

## Before activation

Margin owns the emergency switch. Release and privacy must review the exact revision, scheduler targets, retry consumers,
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
* `reconcile` checks a stopped batch against the exact remaining versions and Firestore history of attempted entries.
  Unstarted receipts become abandoned. For a missing receipt, supply a private JSON array
  of owner keys via `--wiped-owners`. The epoch commitment, completed wipe marker and
  absence of both user and receipt must agree. Run at stop and after the one-hour and day-later
  writer windows. A late file is a contradiction. Never sweep it by prefix.
  A proven unclaimed expired reservation can be released. An incomplete
  batch stays incomplete. Missing receipts, partial mutations and unknown RPCs
  require incident review. Keep the gate and outstanding obligations intact.

* `settle` inspects a stopped, expired reservation after a lost response. It never
  sends a delete. It can confirm the final version only with unchanged evidence
  and no remaining target versions. Otherwise the lease stays quarantined.
  A definite storage rejection releases the owner gate and stops the epoch.

Both planning commands require `--mode pilot|daily`, `--revision`, `--cutoff` (UTC ISO time),
`--limit`, `--scan-budget` (pending rows including the final probe), `--proof-budget`
(maximum candidates to inspect), `--half-hour`, `--daily`, `--seconds`,
`--exclusions` and `--approval-file`. The exclusion file is a nonempty JSON array of
exact `users/{owner}/conversations/{recording}` paths or `gs://{bucket}/{object}` URLs.
Object exclusions cover every generation. Missing or malformed input blocks planning.
Budget additional reads for each proof, including reverse listings and open upload links.
The approval file contains only a digest. Review aggregate counts and unmatched exclusions privately.
Backlog counts and oldest age are observations outside the approval digest. Never copy inputs or object paths into tickets or logs.

The pilot has a lifetime ceiling of 50 starts and expires within one hour. Daily mode
requires separate review, a fresh digest and explicit arming. It expires within a day.
Every attempt spends allowance before work, including retries. UTC windows do not
reset the pilot counter or daily failure history. Execution is serial. No lost
acknowledgement grants another slot. One pilot failure, two consecutive daily
failures, or at least five percent failures among the last hundred daily outcomes
after twenty outcomes stops execution. Only a confirmed read-only failure can retry.

## Scope and alerts

The sweep checkpoints whole-batch proof progress and stops starting work after
35 seconds per tick. A tick can continue only that epoch. A large recording or
slow RPC can still exceed the remaining phase budget. Measure capacity before use.

Only simple releases qualify. Bound Go sessions, fan-out, redirects, unfinished
intakes and canonical rewrites stay excluded. A configured Go worker must close
the unbound root after reservation and before claim. A wait spends the attempt
and leaves the recording owed. Only settlement arms the root notice.

Direct prefixes are recording-scoped. Both upload families share a ceiling of
4096 versions per account inventory. Each manifest permits up to 512 target
versions. A batch must also fit the atomic publication budget. Conditional deletes
use both version checks without transport retries. No delayed check grants
erasure authority. Plan for two proof fences per version. Each proof checks up
to nine subjects and six intake rows per namespace per subject. Exceeding the
bounded evidence window prevents admission. Budget all planning and rechecks.

On a safety stop, excess deletion, allowance breach or missing pilot readback, page
Release and privacy. Operations investigates stale observations, stuck reservations,
failure rate and rising stock. Compare current status with the reviewed limits and
the last complete snapshot. Missing measurements are unknown. Leave the control stopped
until every required observation and reconciliation is available. Confirm an initial
heartbeat independently. The absence alert needs an observed armed epoch.
A rise of ten pending rows between snapshots triggers operational review.
