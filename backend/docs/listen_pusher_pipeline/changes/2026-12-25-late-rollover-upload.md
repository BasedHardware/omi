# Late audio of a recording that silence has split

The phone keeps the first `recording_session_id` for a whole recording. When silence splits it, later files name the
new conversation but still carry the first session. Over an hour after the audio, `live_upload.py` answers 409
(`session_mismatch`), and the phone sends the same file again every day.

With the switch `late_rollover_upload` on for an account in Go custody (`to_go` or `go`),
`utils/batch_pipeline/late_rollover.py` answers instead:

1. The conversation must be the later part of the same recording (`external_data.recording_origin_id` is the sent
   session; same user, source and device), closed, with cloud sync on, and not deleted, locked, discarded or merged.
2. The files' time is compared with the finished units of every conversation that overlaps it and with what Go holds
   (`POST /internal/batch/session-pieces`). Another conversation counts only from the same iPhone.
3. Every original file is stored under the conversation, read back, and compared by size and hash.
4. If nothing is missing, only silence is, or at most 10 s are, the answer is completed. Nothing is transcribed.
5. Otherwise only the missing speech goes through the ordinary Go admission, as a conversation of its own, under the
   usual allowance. Ownership, deletion, privacy and the switch are checked again right before it is sent.

Speech is also not sent where a recording could already have it without a finished unit: where it has words
(`has_words`), or where live sound is stored under `raw-live/` (`live_sound`). Words heard live stay in a recording
wherever no unit replaced them (`live_projection.replace_record`), so a missing unit does not prove missing words.

Anything else keeps the 409: units that have expired (45 days), an unfinished or failed Go piece, a phone clock more
than 5 s off, speech inside a closed recording of the same phone, or another conversation that cannot be compared.

New conversations are quiet by age. Under a day they are ordinary. Over three days Go marks a v3 recording
`historical`, so it gets no push, webhook, app run or task. Between the two, and for accounts without v3 cards, the
409 stays (`wait_for_quiet`, `not_v3`).

Metrics: `omi_record_wal_handoff_late_rollover_uploads_total{outcome}` and
`omi_record_wal_handoff_late_rollover_seconds_total{kind}`.

Rollout: test accounts, then a list of people whose oldest refused file is closest to day 60, then 1%, then by the
numbers. Deactivating the rule brings the 409 back and touches nothing already accepted.
