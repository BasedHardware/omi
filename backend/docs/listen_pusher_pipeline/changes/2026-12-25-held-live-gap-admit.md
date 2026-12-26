# 2026-12-25: a held file the live lane never stored becomes its own recording

- A held file whose closed live conversation lacks its minutes (`missing`) is now admitted as its own recording, on Go
  only. Before, a release passed it over and nobody transcribed it: [release gate](../../stt-cap-dispatch.md).
- Partly covered files, open, deleted, merged or held recordings and accounts on legal hold are still passed over.
- Minutes the live lane has are cut out before the upload. `HELD_LIVE_GAP_ADMIT=off` stops new admissions.
