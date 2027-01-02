# Empty-row cleanup keeps a row that Go is still transcribing

Go binds an uploaded file to a live conversation (`sync_batch_session_id`) before the first words land.
Empty-row cleanup did not look at that field. A bound row that was still empty could be deleted, and Go
then treated the missing row as a deleted conversation and dropped the audio.

`tombstone_and_delete_empty_conversation` now refuses a bound row inside its transaction. What happens next:

- **Words arrive:** the row has content and takes the ordinary finalization path. It owes no Record
  registration when Go holds the only audio: its reconnect producer can commit nothing after the row leaves
  `in_progress`, none was received, and no upload was accepted or is open, failed, partial or held. Until 2026-12-24 that
  registration was refused and the job was dead-lettered with its words saved.
- **Only silence, or every piece failed:** Go clears the binding, and the next cleanup deletes the empty row.
- **Listen** leaves the row `in_progress` for stale recovery at the owner's next connection.
- **The quiet check** stays armed and looks again a minute later, instead of handing the row to orphan repair.
- **A finalization job** yields its lease as a missing-audio wait (`live_archive_uncommitted`), spends no
  attempt, and is rechecked on that wait's schedule.

A person's delete is unchanged: it removes a bound row and still owes Go the purge notice.
No flag. Lifecycle contract: [conversation lifecycle](../conversation-lifecycle.md).

[Cleanup tests](../../../tests/unit/test_go_bound_empty_delete.py),
[finalization tests](../../../tests/unit/test_go_late_audio_finalization.py)
