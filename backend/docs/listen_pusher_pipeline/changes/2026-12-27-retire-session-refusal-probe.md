# Retire the session refusal experiment

Removed the [temporary comparison](../../runbooks/record-wal-rollover-probe.md) and its sampling switch from backend-sync.
The [WAL handoff](../record-seal-and-scheduling.md#native-record-wal-custody-handoff-phase-1) still checks ownership and
privacy before issuing a receipt. The early and full upload routes keep the same refusal response.
