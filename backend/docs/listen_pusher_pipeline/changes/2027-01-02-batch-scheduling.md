# Retire four inactive batch scheduling experiments

Python follow-up uses the durable cursor, owner walks, commit wakes and closing retries.
The maintenance leader no longer has a separate recent-commit scan. A duplicate waiting
for its source relies on the existing sweep without scheduling a source or owner push.

GPU results still wait behind ordinary held provider heads. The dead-head bypass
and queued recording checks remain in [ordered merge](../../batch-pipeline-serving.md).
[Sync tail classification](../batch-pipeline.md#sync-upload-tail-gpu-priority)
continues to measure candidates without promoting them. Existing jobs retain their
recorded priority. No rollout, backfill or client change is required.

The serving, held-head and tail admission tests cover the periodic pass, sibling order,
mixed queues, repeat admission and failure recovery.
