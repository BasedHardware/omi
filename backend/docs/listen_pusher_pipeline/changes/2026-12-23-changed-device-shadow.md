# Count what the server holds from uploads refused for a changed device id (SCA-9435)

A phone's device id could change after a re-sign or an OS update. Recordings made under the old id then get
409 `record_capture_conflict`, branch `owner_context_mismatch`, on every retry. This measures those files. It
accepts none of them.

`RECORD_WAL_DEVICE_SHADOW_ENABLED` (`ops_kill`, default on) runs `record_wal_device_shadow` on uploads over
1 hour old when the device id is the only mismatch: same account, target conversation, source and platform,
the conversation's stored `recording_origin_id` equal to the id the phone sent, a session binding under this
account, the shared `record_wal_rollover.lifecycle_blocked` guard, current privacy authority, and a closed
record whose units are all committed.

It compares packet hashes with the record's admitted live packets. It never uses timestamps alone or sound
likeness. **Even a full match keeps the 409 and the phone copy**: Android phones on one OS build shared an
id, so a shared platform cannot prove one phone. Nothing is archived, appended, filled, settled or retried.

## Reading it

- `omi_record_wal_handoff_device_shadow_total{result,session}`. `full`, `partial` and `none` are answers.
  `no_live_packets`, `unsupported` and `not_attested` mean there was nothing exact to compare. `skip_*` names
  the check that stopped it. `authority_refused`, `over_limit`, `timed_out`, `check_failed` and `skipped_busy`
  are errors.
- `session="rollover"` means the phone's id is bound to an earlier conversation of the same recording. Those
  files also need the [rollover identity rule](https://github.com/BasedHardware/omi/pull/29719).
- `omi_record_wal_handoff_device_shadow_audio_seconds_total{outcome}`: `unmatched` is audio not proven to be
  on the server. It is an upper bound on missing audio.
- `skip_not_ready` means the record was still transcribing or open. It and the errors count every attempt, because
  the next retry checks again.
- Other counts are comparisons, not people. A file is compared again after the coverage memo expires (6 hours by
  default). The `record` hash prefix in the log line groups files by recording.

Recordings held by Go never reach this path. `omi_record_wal_handoff_go_mismatch_total{cause="device"}` counts them.

## Bounds

One comparison per process with its own slot, so it cannot make a real upload's packet proof busy. At most
5 seconds, 48 MiB and 600 objects, plus about 25 Firestore reads and two per unit. The refusal waits for it, and
the 5 seconds include time queued for a worker or on Redis.

The [save step](2026-12-23-changed-device-save.md) keeps a copy of what it finds missing. Set the switch to `false` to stop it. Tests: `tests/unit/test_record_wal_device_shadow.py`.
