# Protected Go Batch record admission and handback

SCA-4373, SCA-8742 and SCA-8778. A protected owner can upload ordinary Go
sessions during both `to_go` and `go`. A sealed recording already reserved by
the live lane can finish on Python when native routing is off or declines it.
A listed, eligible recording can instead use Go during either pin. Both native
switches remain off by default. See [batch custody](../batch-pipeline.md#protected-record-custody).

For the [Step 0 operator](2026-12-12-protected-step0-operator.md), exit 2 with
`status=draining engine=to_python epoch=N` means workerd acknowledged the
seal but still has work, including any ten-minute summary idle wait. Retry
handback after drain. Exit 1 means check readiness or custody. Only exit 0
with `engine=python` confirms handback. Keep existing Go claims observable
until they settle, including during rollback.

The Firestore emulator tests in `test_batch_go_engine_emulator.py` and
`test_batch_pipeline_live_firestore.py` cover the routing matrix, competing
claims, projection replay and accounting. The workerd transport is simulated.
