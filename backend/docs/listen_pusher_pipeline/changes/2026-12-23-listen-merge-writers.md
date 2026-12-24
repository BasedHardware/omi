# Wait for Listen writers before copying merge sources

A refused reservation can leave no route at all. A private bucket reservation has no regional
pending marker. Both can outlive session completion. The [manual merge contract](../conversation-lifecycle.md#manual-merge-and-live-audio)
now covers each socket, including reconnects. If registration fails, Listen rolls over to a
fresh generation with a writer in the create. An ambiguous registration retains its token.

Each durable Listen socket that can store originals registers before intake. The source maps
opaque writer tokens to process incarnations in `listen_audio_writers`. Registration increments
`listen_audio_revision`. Reconnects cannot join a claimed source. Only the owning process
clears its token after intake ends, held packs settle and storage calls return.

After Release verifies drainage, admission snapshots `listen_audio_revisions` on the job
while claiming the sources. The snapshot persists across retries and rollback. Copy, transfer
and source cleanup require unchanged revisions and no writers.

On ordinary rollover or transcript decode failure, Listen redirects late frames to the
successor and flushes only the old recording. Its writer retires after the last held pack
settles and all storage calls return, even if the socket stays open. Shutdown drains held
packs and waits for settlements. The hold registry owns the settlements so generic task
cancellation cannot cancel a waiter for a storage thread. Shutdown gives outstanding
settlements a final two seconds before closing clients. A timeout or process exit with
unresolved storage leaves the token in place.

## Stage 1 · Register writers

Ship the empty `backend/config/listen_merge_drain.json` (`{}`) across Listen, the API and
merge workers. Keep the durable outbox enabled. Existing manual merges continue, including
those for recordings made before registration. This stage still has the original merge race.
Neither a recording timestamp nor the 300-second disconnected hold bounds a connected hold
or an already submitted storage request. There is no age exemption.

### Pending regional uploads

Python, Go Listen and Go Pusher set `pending_for` to the source ID when they reserve a
regional route. Publication clears it in the same transaction that sets `published_for`
and the receipt. This metadata follows the route across a cohort change. Writers always
record it, independently of receipt recovery. Private routes never publish, so they never
receive this marker. Python Listen uses its socket token for private or refused writes.

Only the verified admission stage enables the merge wait. It queries both fields before
listing any source. A writer or pending upload on any source, including a v3 source, blocks the first listing.
If regional discovery is disabled with routes outstanding, a verified job keeps waiting.
A pending marker does not expire. Investigate a stranded reservation before clearing it.

## Release verification

For one Firestore database, prepare a JSON receipt from independent fleet, termination and
storage evidence. Use opaque process incarnation IDs and internal audit references only.
Keep private records, object names and account or conversation IDs out of the repository.

1. Set `database` to the full Firestore resource name. Record the immutable evidence
   references in `inventory_ref`, `termination_ref` and `uploads_ref`. Cover the entire
   replacement window and all ingress paths sharing this database, including old slots,
   draining pods, Cloud Run revisions, alternate deployments and any restart.
2. List every legacy process in `legacy`. Independently list the processes with confirmed
   exit in `terminated`. Match container incarnation and worker PID, close old traffic
   and prevent old revisions restarting. Zero traffic alone cannot establish exit.
   Compare `serving` with `registered` for the new fleet. Confirm each serving path uses
   durable registration before intake and observe a canary registration and settlement.
   Verify the regional marker on Python, Go Listen and Go Pusher. Verify separate producer
   fences for any path without socket tokens, including private uploads. If an untracked
   writer can still append to a mergeable source, keep enforcement disabled.
   Correlate `listen_audio_writer_started` with each serving incarnation.
3. After exit, reconcile every legacy storage attempt, including retries, refused reservations,
   holds with no route and calls that outlived cancellation. Match each submitted call to
   its terminal outcome at storage and check publication or a definitive failure with no
   retry outstanding. For both `private` and `regional`, provide a map keyed by every
   legacy incarnation, each with integer `submitted` and `terminal` counts. Include explicit
   zeroes only with complete coverage. Check pending reservations and receipts separately.
   Require `unknown_writers`, `open_holds` and `unresolved_uploads` to be integer zero.
4. From `backend/`, validate the candidate with the same checks admission uses.

```sh
python -m config.listen_merge_drain receipt.json --database 'projects/PROJECT/databases/DATABASE'
```

The [synthetic fixture](../../../tests/unit/fixtures/listen_merge_drain.py) shows the schema.
The checker compares inventories and totals offline. Release must validate the original records
and their completeness. Missing audit coverage, unmatched calls, an unverified writer path or
any other uncertainty means **stay in stage 1**. Neither a quiet interval nor an empty route
query proves that private uploads settled.

## Stage 2 · Enforce at admission

After verification, review the receipt in a separate change to the empty JSON file. Ensure all
merge workers understand the revision snapshot before deploying the verified API. Drain older
jobs through cleanup and confirm that every API replica has switched before declaring coverage.
An absent, malformed or mismatched receipt leaves new admissions in stage 1. The verified
image caches the receipt per process. No deployment binding changes in this PR.

For a new job with a snapshot, check writers and regional reservations before listing any
source for copy. Retry every 30 seconds for up to 360 seconds. Exhaustion releases the claims
and preserves the originals. Monitor `event=conversation_merge_audio_wait` and
`event=listen_audio_writer`. Settlement remains mandatory even after the wait expires.

## Rollback

Restore the registration-only API image with the empty receipt. New admissions resume
stage 1 behavior. Keep compatible merge workers, registration and the durable outbox running
until every job with a snapshot finishes or releases its claims. A retry retains its original
checks through cleanup. Preserve tokens and pending routes. Before reintroducing any legacy
writer, retire the verified image and invalidate its evidence. Reconcile the new fleet and all
outstanding uploads again before a future activation.

## Uncertain writer

There is no automatic expiry or crash override. For an authorized repair, match the token's
process value to the `listen_audio_writer_started` event and the exact container incarnation
and PID. Require proof of that process's termination. Reconcile storage requests through
completion, checking both private and regional destinations, outstanding reservations and
published receipts. If proof is incomplete, retain the token and both originals.

Only after both checks, use a reviewed transaction to reread the source and deletion fences,
verify the same binding, revision, token and process, and remove just that token. Abort on
a merge claim, deletion or any changed evidence. Never recreate a source or override a pending
upload. Existing hold limits, privacy fences and retention remain in force.

The synthetic cases in `backend/tests/unit/test_listen_merge_writers.py` exercise both buckets,
refusal, cancellation, process replacement, rollout and successful retry. Queue exhaustion and
lost delivery are in `backend/tests/unit/test_conversation_merge_audio_wait.py`.
