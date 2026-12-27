When a piece finishes beside a [parked piece](../batch-pipeline.md), projection waits for any recoverable sibling before settling partial usage.
A matching partial avoids repeat settlement on ready rows. Discovery remembers an explicitly deleted destination locally for up to an hour
while the held count stays unchanged. Targeted retries still recheck it. The phone keeps unresolved audio and recovery bills only remaining
speech. See `tests/unit/test_batch_pipeline_parked_completion.py`.
