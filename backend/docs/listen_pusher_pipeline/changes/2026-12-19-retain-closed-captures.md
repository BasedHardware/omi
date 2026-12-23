# Retain closed audio without processing

SCA-9909 implements the SCA-5943 tag-only decision. Presence of
`retained_without_transcription_at` on a conversation fences Python recovery
(including queued quiet checks, empty cleanup and orphan registration) and
excludes it from all capture stock buckets. The marker alone leaves status,
Home receipts, audio and UI unchanged. A missing marker remains visible at
any age. No change to the recording requirement or Go admission.

The [operator runbook](../../runbooks/retain-closed-captures.md) covers the
index prerequisites, one-time opt-in migration, rollback and readback. Ship
the guards first. Keep SCA-9808 on hold through readback.
