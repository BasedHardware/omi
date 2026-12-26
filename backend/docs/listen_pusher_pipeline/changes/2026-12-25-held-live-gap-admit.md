# 2026-12-25: a held file the live lane never stored becomes its own recording

- A held file whose closed live conversation lacks its minutes (`missing`) is now admitted as its own recording, on Go
  only. Before, a release passed it over and nobody transcribed it: [release gate](../../stt-cap-dispatch.md).
- Only for owners on the v3 builder and not in its holdout. Otherwise, or if that cannot be read, the file stays held.
- Partly covered files, open, deleted, merged or held recordings and accounts on legal hold are still passed over.
- If the person deleted one conversation cut from the recording, none of its held files come in.
- The answer is checked again right before the upload, and the minutes are noted on the live conversation
  (`held_minutes_taken`), so a second held copy of them stays out.
- Other audio of the same minutes that may be the same sound (`copy`) keeps a file held.
- Each live recording's files go in under a device name of their own, so they never join another upload.
- Minutes the live lane has are cut out before the upload. `HELD_LIVE_GAP_ADMIT=off` stops new admissions.
