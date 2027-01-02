# Finishing a recording before the first archive commit

[Finalization jobs](../../listen_finalization_jobs.mdx) keep the first archive wait timestamp across deliveries.
An open archive gets a budget-free retry every ten seconds for ten minutes, then every minute up to minute 15.
A terminating pod can end the wait early when its last registered writer settles after storage I/O. The receipt
must still match the writer revision. An unconfirmed crash uses the time limit.

At expiry the worker lists the recording's chunks and raw originals once. A failed or ambiguous lookup keeps
the recording for a retry. Stored spans go to batch transcription. Saved words can finish without audio.
Only a still-empty shell can be deleted in the transaction recording `audio_never_committed`. Other custody,
including phone uploads, stays independent. No storage object is deleted.

Release the Python listener and finalization worker together. No flag changes are required. Monitor the oldest
queued or leased job. Compare `live_archive_expiry` and `live_archive_late_commit` by recording hash to
detect a late stamp after closure. Rollback restores the previous worker and listener. Existing terminal
receipts stay terminal. The route and transaction cases live in `test_user_finish_first_archive_window.py`
and `test_go_late_audio_finalization.py`.
