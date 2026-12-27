When a piece finishes beside a [parked piece](../batch-pipeline.md), projection attempts the existing partial settlement before marking
the finished row ready. A retry reuses the ledger charge. Recovery can still finish the upload and bill only the remaining speech.
The phone keeps the unresolved audio. No new switch or scan. See `tests/unit/test_batch_pipeline_parked_completion.py`.
