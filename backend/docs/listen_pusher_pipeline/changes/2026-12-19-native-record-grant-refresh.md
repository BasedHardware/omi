# Await the current external Record grant

At both [native Record caller checks](../batch-pipeline.md#protected-record-custody),
the async drain joins the shared rollout read before it evaluates the current
external bucket. A cold or expired cache previously started that read and
immediately reported a [caller skip](2026-12-19-batch-intake-attribution.md).
The wait is bounded at 1.25 seconds per check. It leaves the 30-second expiry
and all route and transaction rechecks in place. Missing, failed or expired
grants stay closed. Protected owners need no external read.

The default-on ops kill switch `GO_BATCH_NATIVE_RECORD_WARM_RAMP_ENABLED`
restores the immediate check when set to false. Existing claims still settle.
No server-batch marker, language, funding or privacy rule changes.
[Native Record tests](../../../tests/unit/test_go_native_record.py) exercise
the async cache, a sealed handoff and denial before audio I/O.
