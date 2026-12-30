# Observe recording state without changing Home

SCA-11601 adds a [recording shadow](../conversation-lifecycle.md#recording-shadow)
to compare durable checkpoints with Home. Chunk settlement retains its existing SQL.

PR #31497 initially pinned `GO_RECORDING_SHADOW=false` in deployment configuration until manual
migration 028, the ACTIVE seven-day Firestore `recording_facts.expires_at` TTL on `omi-uc1`, and
the `workerd` reader (`#31644`) were live. Production enables the reader first and then prod
producers while dev/default stays `false`; rollback sets prod producers to `false` first, leaving
erasure enabled. The code defaults on when the setting is absent.

This image creates no `session-held/` copies. It adds reads, DSAR export and gated
erasure for that prefix first. Purge works with the shadow off and before migration
028. A future writer must wait until this image is the rollback fallback. Earlier
images may leave held objects behind.
