# GCS deletes during conversation audio purges

The [recoverable prefix sweep](../conversation-lifecycle.md#abandoned-conversation-audio-purges)
emits one `event=audio_purge_gcs_delete` line and increments
`omi_audio_purge_gcs_delete_attempts_total` per attempted generation delete. The reason is
`conversation_purge` for the initial sweep and its retries or `recovery` for a reconciler replay.
These describe the execution path. They cannot identify who requested the purge.

Count only `outcome=deleted` as confirmed. A timeout followed by a 404 records `unknown` then
`not_found`. Neither proves which request removed the generation. A failed precondition records
`precondition_failed` and another definitive refusal records `rejected`. Each line has `objects=1`
and the listed target size in `bytes`. Missing sizes, including on replay, are `unknown`.
Sum known bytes only for confirmed deletes and report missing sizes separately.

This is best-effort telemetry. Process loss can skip an event. Account wipes and unmarked deletes
are outside this signal. No new reads, flags or changes to the erasure protocol.
[Gate tests](../../../tests/unit/test_audio_purge_gate.py) exercise retries and recovery.
