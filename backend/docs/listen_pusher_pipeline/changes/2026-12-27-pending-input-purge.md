When only a [batch destination](../batch-pipeline.md#batch-final-pass-binding) is deleted, cleanup keeps unprocessed input owned by a separate live conversation. A resumed purge checks earlier selections again. Owner cancellation still checks for a completed or partial result first.

This change only updates readers. It writes no new job state and changes no flag. See `tests/integration/test_pending_input_purge.py` and `tests/unit/test_sync_owner_cancel.py`.
