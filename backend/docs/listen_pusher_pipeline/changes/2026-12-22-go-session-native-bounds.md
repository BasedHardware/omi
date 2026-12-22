# Keep new Sync uploads within closed native recording bounds

During [Sync assignment](../sync-and-recovery.md#sync-overlap-visibility-and-revision-fenced-finalization),
a Go external upload could extend a closed native recording past its audio.
At initialization, a named or device match to a closed recording must now
contain the full capture interval. Overflow gets a standalone conversation
with its full span and the original lock and protection safeguards.

A lost initialization reply can leave SQL without a conversation ID.
Purging the named recording retires every matching untouched placeholder
before removing the session rows. Cleanup detaches edited documents and
retries unconfirmed writes. If the standalone disappears before recovery,
the worker requests verification of the generated ID only. Exact replay of
the initiating chunk checks that ID before staging.

Keep external Go intake off. Closure during recognition and later growth of
a bound session can still extend the native finish. A named upload keeps
its original admission key, so later native Record admission can still
return HTTP 422 (`bind_kind`). No historical repair, migration or traffic
change. Reverting restores overlap-only selection and removes this cleanup.

[Assignment tests](../../../../backend-go/internal/adapters/batchconv/session_bounds_test.go)

[Deletion and replay tests](../../../../backend-go/cmd/workerd/session_initial_purge_test.go)
