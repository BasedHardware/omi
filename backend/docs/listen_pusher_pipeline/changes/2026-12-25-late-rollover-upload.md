# Late audio of a recording that silence has split

The phone keeps the first `recording_session_id` for a whole recording. When silence splits it, later files name the
new conversation but still carry the first session. Over an hour after the audio, `live_upload.py` answers 409
(`session_mismatch`), and the phone sends the same file again every day.

With the switch `late_rollover_upload` on for an account in Go custody (`to_go` or `go`),
`utils/batch_pipeline/late_rollover.py` answers instead:

1. The conversation must be the later part of the same recording (`external_data.recording_origin_id` is the sent
   session; same user, source and device), closed, with cloud sync on, and not deleted, locked, discarded or merged.
2. The files' time is compared with the sound of every conversation that overlaps it and with what Go holds
   (`POST /internal/batch/session-pieces`). Another conversation counts only from the same iPhone.
3. Every original file is stored under the conversation, read back, and compared by size and hash.
4. If nothing is missing, only silence is, or at most 10 s are, the answer is completed. Nothing is transcribed.
5. Otherwise only the missing speech goes through the ordinary Go admission, as a conversation of its own, under the
   usual allowance.

After storing, and before any accepting answer, everything is compared again: ownership, deletion, privacy, the switch
and what is there.

## What counts as there

Only sound. A finished unit also spans holes of up to 30 s in which the server got nothing, and its row does not show
them. The list of its sources does (`recording_coverage.sound_spans`), so that list is read once for each unit that
touches the files. A unit without such a list, or with sources from before chunks were cut at their holes, refuses the
upload (`unit_holes`). So does a unit whose words are held back (`recovery_state`, `unfinished`).

A piece that Go has heard can hide a hole of an ordinary upload in the same way, so it refuses the upload
(`go_unclear`), unless the stored original says that this path sent the piece. This path cuts at every hole between
files. A hole under 2 s still counts as there: file names have whole seconds.

`omi_record_wal_handoff_refused_speech*` uses the same comparison. Its "covered" hours drop from this change on, and
recordings with old sources move to "unclear". Do not compare it with earlier days.

## Deletion

The stored files are linked to every conversation that has, or may be given, sound of this time: the recordings and
Go conversations that touch it, and the sessions Go may join the speech to, which have no conversation yet. A session
is named after its first piece, so the row of pieces up to 120 s apart is followed for two hours. If the row goes on
beyond that, or a piece in it is unfinished at this time, the upload is refused (`go_unfinished`). Deleting any of
these conversations erases the files. If a deletion happens while the files are being stored, the copies this upload
made are erased again.

## Where speech is not sent

Where a recording could already have it without a finished unit: where it has words (`has_words`), or where live sound
is stored under `raw-live/` (`live_sound`). Words heard live stay in a recording wherever no unit replaced them
(`live_projection.replace_record`), so a missing unit does not prove missing words. Also inside a closed recording of
the same phone (`inside_recording`), which includes the holes above, and next to a session that belongs to a live
recording (`go_recording`), because Go would add the speech to that recording.

New conversations are quiet by age. Under a day they are ordinary. Over three days Go marks a v3 recording
`historical`, so it gets no push, webhook, app run or task. Between the two, for accounts without v3 cards, and within
120 s of a Go conversation that is not v3, the 409 stays (`wait_for_quiet`, `not_v3`). For audio over a day old,
admission itself refuses when its own v3 check says no.

Anything else keeps the 409 too: units that have expired (45 days), a phone clock more than 5 s off, another
conversation that cannot be compared, or an earlier upload that Go gave up on (`go_failed`).

## Limits

One late upload at a time for each account (`account_busy`), two for each process (`process_busy`), and 60 s from the
start to the last check (`slow`). Over a limit the answer is the 409. The claim on the account ends with the request,
or by itself after 120 s; the claim on the files after 180 s.

## Metrics and rollout

`omi_record_wal_handoff_late_rollover_uploads_total{outcome}` and
`omi_record_wal_handoff_late_rollover_seconds_total{kind}`.

Test accounts, then a list of people whose oldest refused file is closest to day 60, then 1%, then by the numbers.
Deactivating the rule brings the 409 back and touches nothing already accepted.
