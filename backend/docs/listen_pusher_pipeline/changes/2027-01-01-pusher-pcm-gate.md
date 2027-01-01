# Pusher retries a temporary PCM storage refusal

For [opcode 101](../record-admission.md#server-batch-only-capture-by-platform), Pusher keeps the same admitted PCM window and retries only a running destructive operation on a linked conversation. Delays are 0.5, 1, 2 and 4 seconds. The storage executor is free during each delay. The immutable route, media and manifest checks run again before any ACK. Account deletion, tombstones, cancellation and unknown storage failures do not start a retry.

On rollout, count one `event=pusher_pcm_gate` per affected window and sum `refusals` for attempts. Only `outcome=stored` confirms a receipt. An unresolved window remains unacknowledged and fenced. A later replay may recover it. Do not add the existing unresolved disposition a second time. The default-on `PUSHER_PCM_GATE_RETRY_ENABLED` switch controls retries. Set it to false to fail closed on the first refusal. No wire change.

See `backend/tests/unit/test_audio_durable_outbox.py` for refusals before media and manifest storage, exhaustion and account deletion.
