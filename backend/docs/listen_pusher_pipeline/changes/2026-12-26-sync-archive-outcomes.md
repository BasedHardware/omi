# Report archived upload outcomes and wait reasons

The [archive result](../sync-and-recovery.md#archive-result-metadata) worker reported pending rows only by state.
It now also reports how uploads finish and why the rest wait.

- **Repeat uploads:** registering the same upload again keeps the earlier due time. Previously each repeat moved
  it 60 seconds later, so frequent repeats could postpone delivery. If a row is picked up before its new file is
  stored, the missing file raises `NotFound` and the row retries for the first 10 minutes.
- **Outcomes:** `omi_sync_archive_outcomes_total{outcome,within_3h}` counts uploads, not files, when the row is
  retired. That can be later than the first linked file. The clock starts when the row first becomes ready.
  `within_3h="unknown"` means no start time was recorded.
- **Waiting:** `omi_sync_archive_waiting_uploads`, `_files` and `_oldest_seconds` are split by `reason`. The reason
  is written after the upload answer, on a best-effort basis, and cannot change that answer.
- **Missing reports:** a failed scan, or more than 5,000 waiting rows, clears these gauges and logs
  `reason_report_failed` or `reason_report_overflow`. A missing value is not zero.

There is no new flag. Reporting is on wherever the existing `SYNC_ARCHIVE_FOLLOWUP_ENABLED` switch is on. The scan
runs every 10 minutes and reads at most about 720,000 rows a day. Each answered upload with a stored file, repeats
included, adds one read.

[Outcome tests](../../../tests/unit/test_sync_archive_outcomes.py) cover the multipart endpoint, repeat
registration, retirement and report failure.
