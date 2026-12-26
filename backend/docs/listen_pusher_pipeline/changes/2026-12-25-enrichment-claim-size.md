# Oversized summary claims

When Firestore explicitly rejects the conversation document at the 1 MiB limit during a summary claim,
`/v2/enrichment/run` acknowledges that delivery with HTTP 200. The consumer records a discarded result
with reason `summary_claim_too_large`. The outbox keeps the obligation dormant without a summary receipt.
A fresh producer mark after repair reopens it. A concurrent newer version keeps its wake.

This change has no rollout flag. It leaves existing cards and the legacy handler unchanged.
The synthetic regression is `test_oversized_summary_claim` in `tests/unit/test_enrichment_route.py`.
