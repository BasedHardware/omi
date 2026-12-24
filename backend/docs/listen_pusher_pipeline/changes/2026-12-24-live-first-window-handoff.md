# Keep live audio visible when Go words arrive first

SCA-10894. An upload session can open before the first live window commits.
Its revision says nothing about which audio the phone sent. A recording with
words now waits for live bounds before paying for notes or registering batch
work. Custom speech owes no batch registration.

The [reconnect contract](../record-seal-and-scheduling.md#mobile-server-batch-reconnect-grace)
describes the stamp and timeout race. Ten minutes allows ten nominal one-minute
windows before a lost session would stall notes. Each timeout
counts in `omi_record_live_audio_missing_total` and logs
`event=server_batch_finalization outcome=missing_first_window`. Reconcile
closed rows with received audio and missing bounds against retained chunks.
The timeout neither deletes audio nor schedules repair. A successful first
stamp preserves the original finish time. If retained chunks end before that
finish, the existing [tail check](../../../utils/batch_pipeline/record_barrier.py)
keeps the batch obligation pending.

No new switch. Roll out the listen writer with the finalizer. Reverting the
writer restores the old refusal for unstamped windows. Historical repair is
separate. [Synthetic tests](../../../tests/unit/test_go_late_audio_finalization.py)
cover both race orders, replay, silent backfill, timeout and refusal fences.
