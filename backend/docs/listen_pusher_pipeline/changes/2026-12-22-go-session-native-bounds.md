# Keep new Sync uploads within closed native recording bounds

During [Sync assignment](../sync-and-recovery.md#sync-overlap-visibility-and-revision-fenced-finalization),
a Go external upload could extend a closed native recording past its audio.
At initialization, a named or device match to a closed recording must now
contain the full capture interval. Overflow gets a standalone conversation
with its full span and the original lock and protection safeguards.

A lost initialization reply can leave SQL without a conversation ID.
Purging the named recording retires every matching untouched placeholder
before removing the session rows. Cleanup detaches edited documents and
retries unconfirmed writes. A notice, a Firestore deletion tombstone or a
bound document marked deleted can confirm deletion. A missing binding
alone leaves speech and the attempt marker pending. Recovery reads again
without creating another conversation. A migration or protection refusal
before commit permits a fresh attempt only after a single callback.

A pending account deletion defers external publication. Cancellation
allows the same session to resume. Only a refusal before any initialization
callback clears the attempt marker for this fence.

Named initialization checks the tombstone even for a missing target.
A device match saves its conversation ID with the binding in one owner-fenced
transaction. A confirmed deletion purges by session ID even after the native
purge finishes. First flush, empty discard or purge removes the lookup.

After a standalone purge, exact replay checks the initiating ID and
owner-scoped digests for subsequent chunks. New named keys remain eligible.
Targetless uploads retain the capture-gap fence. A lost reply followed by a
hard delete without a notice or tombstone can stall publication and epoch
drain indefinitely. The same ambiguity applies to an unavailable request
that never reached Firestore.

Keep external Go intake off. Closure during recognition and later growth of
a bound session can still extend the native finish. A named upload keeps
its original admission key, so later native Record admission can still
return HTTP 422 (`bind_kind`). No historical repair, migration or traffic
change. Reverting restores overlap-only selection and removes this cleanup.

[Assignment tests](../../../../backend-go/internal/adapters/batchconv/session_bounds_test.go)

[Deletion and replay tests](../../../../backend-go/cmd/workerd/session_initial_purge_test.go)
