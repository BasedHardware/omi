# 2026-12-25: a held-audio release passes over a hold the live lane owns

- Intake refuses a held file whose conversation belongs to the live lane: `go_record_target` on Go,
  `record_capture_pending` off Go. The release treated both as temporary and retried that file on every sweep, so
  nothing behind it was transcribed.
- The lane never gives such a conversation back, so the release now passes the hold over, like `go_missing_target`:
  [release gate](../../stt-cap-dispatch.md). Its hours are given back and its audio stays held.
- No flag. The log line is `event=cap_hold_admission outcome=deferred code=record_target`.
- This does not transcribe the passed-over file, and it does not restart a release that already ended.
