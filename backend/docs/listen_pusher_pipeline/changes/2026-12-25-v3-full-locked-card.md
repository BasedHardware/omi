# Full finished cards and late speech

A failed append used to retry a document larger than Firestore allows, stalling the account's Home feed.
The [builder](../conversations-v3.md#full-finished-cards) now holds that case before the write unless
the account has explicit restart approval. The switch ships empty. No runtime binding changes.

After approval, late text that the original card cannot store goes to bounded continuations.
Keeping text-only turns separate preserves the other turns' playback in owner detail.
The original and the two kinds of continuations have distinct IDs even when all three start together.
The original still owns its audio. A deleted continuation's tombstone still rejects attempts to recreate it.

See the [runbook](../../runbooks/conversations-v3.md) for rollback and monitoring.
The full-card tests in `tests/unit/test_conversations_v3_live_passes.py` cover readback, retries,
deletion, a waiting neighbour and the default hold. Opening another card can recover its outline.
Neither a successful open nor a conflicting one releases the builder hold or resets its backoff.
