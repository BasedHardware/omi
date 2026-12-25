# Late uploads of a split recording (`late_rollover_upload`)

What it does: `docs/listen_pusher_pipeline/changes/2026-12-25-late-rollover-upload.md`.

## Hard conditions

While the switch is on for anyone, all of these must hold.

1. **`WORKER_QUIET_RECOVERY_ENABLED` is off in workerd.**
2. **`WORKER_MERGE_RETRACTION_ENABLED` is off in workerd.** Both mark conversations as deleted and leave their audio. A
   repeated upload would then erase the stored original of a recording that nobody deleted.
3. **The phone's clock is at most 1 s off** (`CLOCK_LIMIT_SECONDS`). Speech is stored under the phone's own times. Do not
   raise the limit without the numbers of the first week (`clock`, below) and a decision of the owner.
4. **Markers in `deleted_conversations` never expire.** No TTL rule on this collection: they are what keeps deleted
   speech from coming back.

## What stops by itself

Conditions 1 and 2: workerd tells the backend whether its deletions erase audio, and each process asks once a minute. If
one of the two settings is on, or workerd does not say, every late upload keeps its 409, nothing is read or erased, and
`omi_record_wal_handoff_late_rollover_uploads_total{outcome="go_deletions"}` counts it. The phones keep their files.

This is a safety net, not the procedure. While workerd is rolled out, a copy without the new setting can still say yes.

## To switch on one of the two settings of Go

1. Deactivate `late_rollover_upload` and wait 10 minutes: the switch is cached, and a running upload may take some time.
2. Check that no outcome of the counter rises any more.
3. Only then roll out workerd.

Late uploads would start again by themselves when the setting goes off. Do not let them: what Go marked as deleted in
the meantime still has its audio, and a repeat erases the originals linked to it. Leave the switch deactivated until
someone has looked at the conversations that Go marked.

## Numbers

| Outcome | Meaning |
|---|---|
| `go_deletions` | Stopped by itself, see above. Expected to be 0 |
| `deleted` | Something was deleted within 12 h of the files, or the recording itself was |
| `clock` | Only a clock 1 s to 2 min off keeps the upload away. Its speech is `late_rollover_seconds_total{kind="clock"}` |
| `clock_far`, `clock_unknown` | More than 2 min off, or no usable send time |
| `failed`, `not_stored`, `changed` | Expected to stay near zero |

To stop everything: deactivate `late_rollover_upload`. The 409 comes back, and nothing accepted before is touched.
