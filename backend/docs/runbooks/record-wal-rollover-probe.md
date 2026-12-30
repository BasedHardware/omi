# Session refusal coverage experiment

Closed on 2026-12-27. The early refusal path requires Go custody. The experiment required Python custody to read
the recording, so it could not compare those uploads while ownership stayed the same. The fraction of all refusals
eligible for comparison could not be established.

The temporary sampler and its counters have been removed. No configuration is required. A session mismatch still
returns HTTP 409. The device keeps the original. Only the existing [custody and receipt checks](../listen_pusher_pipeline/record-seal-and-scheduling.md#native-record-wal-custody-handoff-phase-1)
can establish whether an upload is already stored.
