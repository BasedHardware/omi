# Delayed provider recovery wakes

When dispatch took longer than the ten-minute retry interval, each repair invalidated the previous
task before the consumer could claim it. Both sweeps now give repeated repairs distinct Cloud Tasks
names while keeping one claim token across queue retries. A claim still requires the current token, privacy
clearance, a due row and no live lease. If the regular sweep just dispatched a retry, the running
scan marks that wake for reuse without another dispatch. Deferral or an expired lease rotates the token.
The paid intent stays separate.

[Recovery contract and rollback](../batch-pipeline.md#provider-stt-recovery-wakes). The change defaults
on with no migration. After rollout check claims, jobs still running six hours after enqueue and the
fresh oldest-age census. Wake counts alone cannot verify settlement.

The [Firestore emulator tests](../../../tests/integration/test_provider_stt_outbox_emulator.py) delay
delivery across both sweeps and check saved and missing results, duplicate delivery, failed creation,
live custody and rollback.
