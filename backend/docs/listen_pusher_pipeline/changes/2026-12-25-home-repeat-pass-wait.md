# Home times a repeated notes pass from when it began

`begin_processing` stores `v3_process_started_at` in the patch that claims a pass. Home's wait
(`processing_anchor`, in Python and Go) starts at the latest of the capture end, `arrival_at` and that time, so
late speech or a retry on an old conversation no longer shows as failed at once.

- A claim that repeats on the same content keeps the first time. A stuck row still shows as failed after
  `HOME_PROCESSING_MAX_AGE_SECONDS`, also when each pass gives its attempt back.
- New content, a user's retry, or a claim after the row settled or failed gets a new time. Settling and failing
  clear the field. A parked backfill attempt restores the row, so it leaves no time behind.
- The field is not in the `Conversation` model, so merges, reprocessing and the wire never carry it.
- A row from an older server has no field, and its wait is unchanged until a new server claims it.
- Between the grouping pass that adds the speech and the claim, the old times still decide.

No flag. Rollback is a revert.
