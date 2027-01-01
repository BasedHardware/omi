# Observe recording state without changing Home

SCA-11601 adds a [recording shadow](../conversation-lifecycle.md#recording-shadow)
to compare durable checkpoints with Home. Chunk settlement retains its existing SQL.

PR #31497 initially pinned `GO_RECORDING_SHADOW=false` in deployment configuration until manual
migration 028, the ACTIVE seven-day Firestore `recording_facts.expires_at` TTL on `omi-uc1`, and
the `workerd` reader (`#31644`) were live. Production enables the reader first and then prod
producers while dev/default stays `false`; rollback sets prod producers to `false` first, leaving
erasure enabled. The code defaults on when the setting is absent. After the initial producer roll
(`#31664`) was reverted (`#31677`) due to un-deduplicated streaming commits outpacing serial drain,
`#31678` deduplicated `recording_facts.project()` on `(state, completed)` via `observed.get(cid)`
and added shuffled 6-worker per-tenant concurrency to `recordingfacts.Drain`; producers re-enable
only after `recording_facts` drained to `0` and `#31678` deployed to `workerd` and producers.
Production activation enables `GO_RECORDING_STATE_READS`, `GO_OWNER_RETRY`, and `GO_RECORD_SEAL` (with `workerd`'s namespace `pods list` Role) once `029_owner_retry.sql` is installed and the remaining shadow producers pass a one-hour Watch 2 and 500-row replay/parity check; rollback resets all three prod pins to `false`.

From 2026-12-31 prod `backend-listen` alone is pinned `false` while `prod-jobs` is short of memory
(SCA-10741). Every other producer stays on. Remove the pin once the instance resize has settled.

This image creates no `session-held/` copies. It adds reads, DSAR export and gated
erasure for that prefix first. Purge works with the shadow off and before migration
028. A future writer must wait until this image is the rollback fallback. Earlier
images may leave held objects behind.
