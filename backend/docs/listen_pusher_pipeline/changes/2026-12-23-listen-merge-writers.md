# Wait for Listen writers before copying merge sources

A refused reservation can leave no route at all. A private bucket reservation has no regional
pending marker. Both can outlive session completion. The [manual merge contract](../conversation-lifecycle.md#manual-merge-and-live-audio)
now covers each socket, including reconnects. If registration fails, Listen rolls over to a
fresh generation with a writer in the create. An ambiguous registration stays blocking.

On ordinary rollover or transcript decode failure, Listen redirects late frames to the
successor and flushes only the old recording. Its writer retires after the last held pack
settles and all storage calls return, even if the socket stays open. Shutdown drains held
packs first, then waits for writer settlements before background cancellation and client
closure. Settlements share the remaining drain budget with a two-second minimum. A timeout
leaves unresolved writers protected.

## Rollout and rollback

1. Drain old manual merge workers and outstanding jobs before switching versions. In particular,
   jobs already in source cleanup lack the revision snapshot. Keep manual admission paused
   during the switch. Deploy the guarded API and workers with the legacy guard on.
2. Roll out registration to all Listen instances. Verify that every process able to accept
   unregistered originals has stopped, including draining instances. Reconcile outstanding
   uploads from those processes. Verify every serving writer path participates before disabling
   the legacy guard. A quiet interval, a session end or a Pusher pod list cannot establish this.
3. Set `LISTEN_MERGE_LEGACY_GUARD_ENABLED=false` on merge workers and then the API.
   Monitor `event=conversation_merge_audio_wait` and `event=listen_audio_writer`.
   The merge retries every 30 seconds. Exhaustion releases the source claims and preserves
   the originals. The wait budget never authorizes deletion.
4. To roll back, restore the legacy guard on the API and workers before reverting Listen
   or disabling the durable outbox. Keep the
   guarded merge path in place while writers or uploads are outstanding. Pause manual merges
   entirely before reverting that guard. Preserve tokens, pending routes and original objects.
   Reverify coverage before enabling merges again.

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
