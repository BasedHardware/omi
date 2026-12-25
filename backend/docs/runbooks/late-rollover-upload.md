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

Conditions 1 and 2, in two ways. Each keeps every late upload at its 409: no conversation is read, nothing is erased,
and the phones keep their files.

| `omi_record_wal_handoff_late_rollover_uploads_total` | What happened | Who starts it again |
|---|---|---|
| `stopped` | A workerd started with one of the two settings. Before it could mark anything it wrote `disabled: true` to `ops_kill_switches/late_rollover_upload` (Firestore, database `omi-uc1`) | **Only a person, see below.** It stays when the setting is off again and when workerd is rolled back |
| `go_deletions` | workerd says that one of the settings is on, or does not say at all (it does not answer, or is too old to know the question) | Goes on by itself, unless `stopped` is set too |

If the stop cannot be written, workerd does not start. If the backend cannot read it, the upload is refused (`failed`).
Each backend process reads both again every minute, so an upload may still run for up to two minutes after the stop. A
workerd from before this change writes no stop: never roll back to one with a setting on.

## To switch on one of the two settings of Go

The stop is a safety net, not the procedure:

1. Deactivate `late_rollover_upload` and wait 10 minutes: the switch is cached, and a running upload may take some time.
2. Check that no outcome of the counter rises any more.
3. Only then roll out workerd.

## To start again after a stop

Always by hand, never by a script or an agent on a timer, and only with the yes of the owner. What Go marked as deleted
in the meantime still has its audio, and a repeated upload would erase the originals that are linked to it.

1. Both settings are off, and every running copy of workerd was started without them (`kubectl get pods`, then the
   environment of each).
2. Deactivate `late_rollover_upload`.
3. For each account the switch admits, list `users/{uid}/deleted_conversations` with `deleted_at` at or after
   `disabled_at` of the stop. Go's marks look like a person's, so check each one against the person's own deletions.
4. A conversation that the person did not delete: take the account out of the switch until its mark is repaired.
5. In `ops_kill_switches/late_rollover_upload` set `disabled` to `false`, and add who and when (`cleared_by`,
   `cleared_at`).
6. Activate `late_rollover_upload` for the test account first and send one file twice. The second answer must be
   `repeated`, and the stored original must still be there.

## Numbers

| Outcome | Meaning |
|---|---|
| `stopped` | Stopped until a person clears it, see above. Anything over 0 needs someone to look |
| `go_deletions` | See above. Near 0: a question to Go that fails counts too. If it stays up, a setting is on or an old workerd runs |
| `deleted` | Something was deleted within 12 h of the files, or the recording itself was |
| `clock` | A clock 1 s to 2 min off keeps the upload away, and nothing else was found up to there. Its speech is `late_rollover_seconds_total{kind="clock"}` |
| `clock_far` | 2 to 10 min off |
| `clock_unknown` | Over 10 min off, or no usable send time |
| `failed`, `not_stored`, `changed` | Expected to stay near zero |

`clock` is **at most** what a limit of 2 min would let in, for uploads and for seconds:

- The last checks (stored, compared again, admitted by Go) come later and can still refuse.
- The times are compared as the phone gave them. With a clock 60 s off, up to 60 s look missing though the server has
  them, and a higher limit would send them **twice**.
- A file counts again each time the phone sends it, about once a day.

To stop everything: deactivate `late_rollover_upload`. The 409 comes back, and nothing accepted before is touched.
