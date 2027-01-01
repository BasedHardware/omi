# Observe recording state without changing Home

SCA-11601 adds a [recording shadow](../conversation-lifecycle.md#recording-shadow)
to compare durable checkpoints with Home. Chunk settlement retains its existing SQL.

PR #31497 pins `GO_RECORDING_SHADOW=false` in deployment configuration until manual
migration 028, the seven-day Firestore TTL and the workerd reader are live. The code
defaults on when the setting is absent.

From 2026-12-31 prod `backend-listen` alone is pinned `false` while `prod-jobs` is short of memory
(SCA-10741). Every other producer stays on. Remove the pin once the instance resize has settled.

This image creates no `session-held/` copies. It adds reads, DSAR export and gated
erasure for that prefix first. Purge works with the shadow off and before migration
028. A future writer must wait until this image is the rollback fallback. Earlier
images may leave held objects behind.
