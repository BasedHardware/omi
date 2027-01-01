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

* For an interrupted delete, run `settle` after stop and lease expiry, then
  `reconcile`. Neither command sends a delete. A definite HTTP error releases
  the owner gate immediately. For a lost response, the gate can be released
  once the exact in-flight generation is proven absent. If that version still
  exists and the request is unresolved, retain the gate and lease.
  Check the returned remaining count and unresolved flag. Only an unchanged
  proof and an empty target inventory can confirm completion. An exact partial
  remainder with no outstanding request is recorded as quarantined. The root
  stays pending, the owner receipt preserves progress and no notice is armed.
  Reconciliation counts it as incomplete and allows a separately approved
  batch after the required readbacks. It cannot retry that prior claim.
  A changed remainder or proof blocks reconciliation. Escalate for review.

## Recover an interrupted claim or storage request

1. Run `python -m scripts.recording_purge stop` if still armed. Check `status`
   for a stopped epoch and an outstanding reservation. Wait for worker exit,
   the full 55-second reservation and the 10-second client delete timeout
   measured from the last send. Neither timeout proves server completion.
   A lost acknowledgement of the in-flight mark pins the owner gate until recovery, even if no delete was sent.
2. Run `python -m scripts.recording_purge settle`. A claim interrupted before
   gate binding can be quarantined only with zero recorded removals, an
   intact manifest, matching claimed history and no active account operation.
   For a reservation never claimed, use `reconcile` directly.
3. If `unresolved` remains true, keep the epoch stopped. A present target
   generation can still be deleted by the original request. The legal-hold
   gate blocks takeover while a remote request is in flight, even beyond
   the stale interval. Do not clear it by hand, replay a delete, roll the
   token or use a generic cleanup worker. Escalate to storage and privacy
   operations for an authoritative request outcome. There is no time-based
   override for a version that remains present.
4. If the original request completes late, rerun `settle`. It checks the
   exact generation, claims only the corresponding stuck operation and
   releases its gate on proven absence. Verify `unresolved` is false. Run
   `python -m scripts.recording_purge reconcile` and check `status`.
   Preserve any quarantined debt and complete delayed readbacks before
   reviewing a new batch. If the version stays present, leave the incident
   open pending independent resolution.

## Planning limits

Both planning commands require `--mode pilot|daily`, `--revision`, `--cutoff` (UTC ISO time),
`--limit`, `--scan-budget` (pending rows including the final probe), `--proof-budget`
(maximum candidates to inspect), `--half-hour`, `--daily`, `--seconds`,
`--exclusions` and `--approval-file`. The exclusion file is a nonempty JSON array of
exact `users/{owner}/conversations/{recording}` paths or `gs://{bucket}/{object}` URLs.
Object exclusions cover every generation. Missing or malformed input blocks planning.
Each scan follows redirects and erasure links from excluded rows and deletion marks.
Allow at most 512 distinct exclusions and 32 reached paths per origin, with 1024
distinct conversation paths overall (up to 2048 point reads). Incomplete coverage
blocks planning.
Budget additional reads for each proof, including reverse listings and open upload links.
The approval file contains only a digest. Review aggregate counts and unmatched exclusions privately.
Backlog counts and oldest age are observations outside the approval digest. Never copy inputs or object paths into tickets or logs.

The pilot has a lifetime ceiling of 50 starts and expires within one hour. Daily mode
requires separate review, a fresh digest and explicit arming. It expires within a day.
The daily ceiling is 100 attempts. Each start requires 60 seconds remaining
for a full 55-second lease and a five-second margin.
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

Inventory mirrors the recording eraser. Seven direct families in each private
and derived bucket, three in a distinct regional bucket and two account-wide
private upload prefixes give at most 19 distinct prefixes. Read-only listings
can overlap. Both upload families share a ceiling of 4096 versions. Ignore only
certain, readable links disjoint from the protected recording and its history.
Each manifest permits up to 128 target versions and the batch must fit atomic
publication limits. Check the full inventory before and after the delete loop.
Fence each version and condition every delete on generation and metageneration
without transport retries. No delayed check grants erasure authority.

Independent reads can overlap within a proof. Only read-only screening can
overlap across owners, at most four at a time. The claim transaction, the
pre-delete proof under the owner gate and settlement each check the entire
history. Between deletes the successful path uses six Firestore RPCs. Begin
a transaction, read the hold and owner gate, commit the in-flight mark, read
the rollout control, then commit progress and release the exact mark together.
That is three document reads per object. A changed gate version rejects the
acknowledgement. Recovery must inspect the outstanding request.

Loopback tests added 10 ms per Firestore RPC and 25 ms per storage listing.
The 128-version case also added 25 ms per delete and finished within 25 seconds.
The 50-owner case used one version each, two half-hour ticks and local deletes.
These simulations do not establish production throughput.

The four collection estimates allow 80 checks per attempt plus one control
read per version. Each intake namespace allows nine subjects and six rows
per subject per proof. A sixth completed intake excludes the recording. At
100 attempts, including another 48,000 reads per collection for planning and
idle ticks, this budgets 1,084,800 reads per day. Budget hold and gate reads,
pending scans, exclusions and other proof reads separately. Measure retries
and actual wall time before sizing a daily batch.

While `delayed` is positive, `status` shows the earliest outstanding 24-hour
check in `delayed_readback_due`. Reconcile again at that time and repeat until
`delayed` reaches zero. An early readback leaves the deadline active.

On a safety stop, excess deletion, allowance breach or missing readback, page
Release and privacy. Operations investigates stale observations, stuck reservations,
failure rate and rising stock. Compare current status with the reviewed limits and
the last complete snapshot. Missing measurements are unknown. Leave the control stopped
until every required observation and reconciliation is available. Confirm an initial
heartbeat independently. The absence alert needs an observed armed epoch.
A rise of ten pending rows between snapshots triggers operational review.
