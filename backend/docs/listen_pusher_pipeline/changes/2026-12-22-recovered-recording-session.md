# Complete the recording session after a disconnected mobile capture

A phone can disconnect before Listen emits its [terminal envelope](../sync-and-recovery.md).
For a drained server-batch recording finalized by server recovery, Python now advances the
bound session to `completed` in the transaction that publishes its first successful
whole-record speech result. Capture close alone cannot establish that all units landed.

The transaction checks the producer, session lease, finalization job and current audio seal.
An earlier socket completion wins unchanged. Partial, silent, held and redirected outputs
leave the session alone. This requires no new flag or client change. It does not revisit
completed ledgers or change WAL admission.

[Projection regression tests](../../../tests/unit/test_batch_pipeline_projection.py)
