# Finish Go uploads when the live session never closes

SCA-10932 extends the [first-window wait](2026-12-24-live-first-window-handoff.md)
to recordings with saved words and a Go upload but no live-session record.
It also handles an [expired producer](../record-seal-and-scheduling.md#mobile-server-batch-reconnect-grace)
that never wrote the recording close. The job yields without spending an attempt
or paying for notes. A normal close with a producer still ends the wait early.

After ten minutes the leased job rechecks the Go binding, live window and
upload evidence in the close transaction. A live producer lease, a new first
frame or a concurrent commit sends the job back for another read. If the
timeout wins, only `server_batch_audio_closed` is written. A late first frame
cannot reopen that window. The job counts `omi_record_live_audio_missing_total`
and proceeds with the saved words. No audio is deleted or acknowledged.

Roll out to pusher, backend-sync and backend after #30206. No new switch.
Reverting restores registration failures on unresolved recordings.
[Synthetic tests](../../../tests/unit/test_go_late_audio_finalization.py) cover
both missing marks, lease changes, concurrent writes and redelivery.
