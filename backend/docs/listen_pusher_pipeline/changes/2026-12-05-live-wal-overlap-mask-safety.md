# Keep live/WAL overlap masks safe

Live/WAL overlap proofs now suppress samples only when the opposite batch job has a well-formed durable result and retained input. A job still queued, retrying, leased, held or quarantined cannot own samples that the new job skips. A masked completed job can still prove a later overlap, using only its unmasked sample ranges.

Candidate hints use a bounded per-bucket index instead of four hashed slots that could overwrite one another. Readers continue to check legacy slots during the two-day hint window. At the index cap, existing hints remain intact and a new hint is omitted, so the fallback can repeat transcription but never discard its only copy.

Index entries keep their conversation IDs visible to the existing conversation purge. The feature flag remains default-off; serve the updated readers before enabling intake writers. See the `BATCH_IOS_LIVE_RECEIPT_OVERLAP_ENABLED` entry in the feature-flag registry and PR #27454 for rollout details.

The local worker fixture covers both admission orders with a completed first result, an incomplete owner that must not mask, a state change between proof and admission, overlap through a masked job's unique tail, and multiple candidates in one bucket. It also checks that conversation purge recognizes the bucketed metadata.
