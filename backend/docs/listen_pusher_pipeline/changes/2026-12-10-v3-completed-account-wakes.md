# Retire v3 builder wakes after account deletion

A builder task queued before a wipe completed could encounter the deletion fence and schedule another
task for the end of its backoff. That task could repeat the cycle even after the wipe removed every
pending recording. The builder now checks the current marker when it encounters the fence. A completed
wipe ends the pass without recording another park or scheduling a successor. Pending wipes still park
so a restored account can resume its work.

The failed wipe tracked in SCA-8343 is on an explicit recovery hold owned by M1 Studio Codex (Sol).
An unresolved Pinecone upsert blocks verification that all vector copies were erased. Recovery
requires authoritative proof that the original upsert was rejected or applied and indexed, plus
reconciliation evidence for the affected scope. The failed wipe remains subject to the existing
builder backoff while its deletion marker is `failed`.

See the [recording-derived conversations contract](../conversations-v3.md#recording-derived-conversations-v3).
