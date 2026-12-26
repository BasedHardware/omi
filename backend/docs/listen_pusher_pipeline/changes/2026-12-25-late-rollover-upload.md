# Late audio of a recording that silence has split

The phone keeps the first `recording_session_id` for a whole recording. When silence splits it, later files name the
new conversation but still carry the first session. Over an hour after the audio, `live_upload.py` answers 409
(`session_mismatch`), and the phone sends the same file again every day.

With the switch `late_rollover_upload` on for an account in Go custody (`to_go` or `go`),
`utils/batch_pipeline/late_rollover.py` answers instead:

1. The conversation must be the later part of the same recording (`external_data.recording_origin_id` is the sent
   session; same user, source and device), closed, with cloud sync on, and not deleted, locked, discarded or merged.
   No file may lie over 12 h (the longest recording) before its start or after its end: with a clock that wrong while
   it recorded, the time of a deletion would say nothing about the files.
2. The files' time is compared with the sound of every conversation that overlaps it and with what Go holds
   (`POST /internal/batch/session-pieces`). Another conversation counts only from the same iPhone.
3. Every original file is stored under the conversation, read back, and compared by size and hash.
4. If nothing is missing, only silence is, or at most 10 s are and in each file no more than what is there of it, the
   answer is completed. Nothing is transcribed.
5. Otherwise only the missing speech goes through the ordinary Go admission, as a conversation of its own, under the
   usual allowance.

An upload that Go took before gets the status of its first receipt (`repeated`), but only after every original was read
back and the deletion markers were checked again. A deleted link wins over an unrelated nearby marker. Missing
originals go through the ordinary checks before any new storage. A deletion that blocks storage still returns 409.

After storing, and before any accepting answer, everything is compared again: ownership, deletion, privacy, the switch
and what is there.

## What counts as there

Only sound. A finished unit also spans holes of up to 30 s in which the server got nothing, and its row does not show
them. The list of its sources does (`recording_coverage.sound_spans`), so that list is read once for each unit that
touches the files. A unit without such a list, or with sources from before chunks were cut at their holes, refuses the
upload (`unit_holes`). So does a unit whose words are held back (`recovery_state`, `unfinished`).

A piece that Go has heard can hide a hole of an ordinary upload in the same way, so it refuses the upload
(`go_unclear`), unless the stored original says that this path sent the piece. This path cuts at every hole between
files.

A hole under 2 s is too short to send. Those holes are added up, together with longer ones that are not sent: at most
10 s of an accepted upload, and in each file never more than what is there of it, have no words though they may be
speech. If the speech in the short holes alone is more than that, the upload is refused (`unit_holes`), also when a
longer hole could be sent. `covered` can therefore come with a few `leftover` seconds.

Each file counts for itself, also when files follow each other without a hole: one that is there says nothing about the
next. So a file of which the server has nothing is sent, or refused when it is under 2 s and has speech.

`omi_record_wal_handoff_refused_speech*` uses the same comparison. Its "covered" hours drop from this change on, and
recordings with old sources move to "unclear". Do not compare it with earlier days.

## Deletion

For an existing receipt with every original present, the retry checks the same marker boundaries for each file.
It does not repeat the full conversation scan. A directly linked deletion still returns 409 (`deleted`).
An unlinked marker that could overlap returns 409 (`receipt_near_deletion`) and leaves the originals in place.
The phone keeps its copy. If a later check excludes overlap, it gets the existing receipt without a new admission.

The phone's clock may have been up to 12 h wrong while it recorded and be right again at the upload. So an upload is
refused (`deleted`) when anything was deleted that may have been recorded within 12 h of the files, on either side: a
conversation that began between 24 h before a file (12 h more, because a marker has no end) and 12 h after it, deleted
at any time since 12 h before the file. Of 1,346 files of 120 people that would otherwise be accepted, this refuses 65.

Nothing runs at all unless workerd says that its own deletions erase the audio (`deletions_erase_audio` of
`GET /internal/batch/session-native-ready`). With `WORKER_QUIET_RECOVERY_ENABLED` or `WORKER_MERGE_RETRACTION_ENABLED`
it marks conversations as deleted and leaves their audio. A repeat would then take an accepted upload for a deleted one
and erase its original. A yes counts for a minute in each process. Any other answer, or none, refuses the upload
(`go_deletions`) before any conversation is read or anything erased. A workerd that starts with one of the settings also
writes a stop first (`ops_kill_switches/late_rollover_upload`). It refuses every upload (`stopped`) until a person clears
it, also when the setting is off again. See `docs/runbooks/late-rollover-upload.md`.

The stored files are linked to every conversation that has sound of this time, however little: the recordings, Go
conversations and Go sessions that touch it. If speech goes to Go, they are also linked to every conversation that may
be given it: those within 120 s, the sessions Go may join it to, which have no conversation yet, its own new session,
and the session after each of them. A session is named after its first piece, so the row of pieces up to 120 s apart
is followed for two hours. If the row goes on beyond that, or a piece in it is unfinished at this time, the upload is
refused (`go_unfinished`). Deleting any of these conversations erases the files. Deleting one that only stands near
leaves them.

A conversation that was deleted before is never linked: Go puts nothing into it any more (410), and the clean-up below
would take the file. The one after it is linked. Right before accepting, the links of the stored files are read once
more. If one leads to a deleted conversation (the deletion ended before the files were stored, or an earlier try left
them), the answer is `deleted`, the copy is erased, and the next try stores it without that link. If a file is gone or
is not what arrived, the answer is `not_stored`.

If a deletion happens while the files are being stored, the copies this upload made are erased again. That can fail: the
deletion still holds the account's write gate, storage does not answer, or the request ends. No later deletion looks for
such a copy, so the next try of the same files erases it when it is refused as `deleted` or `many_conversations`, or
because the named conversation was deleted (`erase_deleted_originals`). It takes only an object that is linked to a
deleted conversation, by the rule of the deletion itself, and that nobody has linked again since it was stored
(`metageneration`): then a kept conversation may need it. Under a legal hold nothing is erased.

After the last check an upload erases nothing it stored: from then on a deletion finds the files by their links, and Go
may have the speech even if its answer is lost.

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

Nor where a v3 card shows this time that the person discarded or merged by hand (`restricted`), because its recordings
do not say so. A card that the server discarded, or whose text the person corrected, does not stop an upload: the
speech becomes a conversation of its own and changes no text.

Anything else keeps the 409 too: units that have expired (45 days), a phone clock more than 1 s off, another
conversation that cannot be compared, or an earlier upload that Go gave up on (`go_failed`).

## Limits

One late upload at a time for each account (`account_busy`), two for each process (`process_busy`), and 60 s from the
start to the last check (`slow`), which is also made before each file is stored. Over a limit the answer is the 409.
The claim on the account ends with the request, or by itself after 120 s; the claim on the files after 180 s.

The phone's clock is its send time against the arrival, so a connection that takes over a second to open looks like a
slow clock and is refused. The phone sends the file again the next day, or at once: a wrong clock claims no files.
`clock` counts the uploads with a clock 1 s to 2 min off for which the comparison found no other reason. That is at
most what a limit of 2 min would let in, and part of its speech may be there already under other times (see the
runbook). `clock_far` is up to 10 min off, and `clock_unknown` further, or without a usable send time.

## Known limits

- **A left copy that stays.** The phone never sends the file again, or the copy was linked once more after it was
  stored: by another upload, by a second try with a new neighbour, or because the route had stored the file first
  (`audio_omimobilebatch…`). It then goes with the next deletion of another linked conversation or of the account. If
  the phone does send the file again, every try is refused (`deleted`), and the phone keeps it.
- **A clock that was wrong while the phone recorded** and is right at the upload. A deletion within 12 h stops the
  upload, but a kept conversation does not: if the server has the same sound under its right time, the words come twice,
  as a second conversation up to 12 h away. Deleting one of the two leaves the other.
- **A neighbour that only touches the files.** Another recording of the same iPhone that has a second of them, or ends
  in the second they begin, is compared and linked like any other. Deleting it erases the originals of this upload;
  the words stay. If its last unit has unknown holes, is unfinished or has live sound without a time, the upload is
  refused, and the phone keeps the files.
- **A file under 4 s next to such a recording** can lose up to 2 s of words: what is missing is no more than what is
  there, so it is `covered`. The original is stored.
- **A fast phone clock on an equally slow connection** passes the 1 s limit. The speech is then sent as much too late
  as the clock is ahead: a little at one end gets no words, a little at the other gets them twice.
- **Too many links.** All files of one upload get the same links, and links are never taken back when a later try has
  nothing to send. Deleting a neighbour can then erase the original of a conversation that is kept. Its words and its
  live sound stay.
- **An original stored again by a repeat** does not list its pieces. The same audio in another bundle is then refused
  (`go_unclear`) every time, and the phone keeps the file.
- **Storing that takes longer than the claims last**, with a deletion at the same moment: a second request can be
  answered as completed while the first one erases the copy.
- **A linked neighbour that the person deletes, or merges into another conversation, after the answer.** The ordinary
  clean-up then erases the original, as it does for every upload.
- **A setting of Go's that is switched on while late uploads are still accepted.** While workerd is rolled out, a copy
  without the setting can still say yes for some minutes, and a repeat could erase an original in that time.

## Metrics and rollout

`omi_record_wal_handoff_late_rollover_uploads_total{outcome}` and
`omi_record_wal_handoff_late_rollover_seconds_total{kind}`.

`omi_record_wal_handoff_phone_clock_seconds{arrival}` measures how far phone and server time are apart, for every
upload that keeps the `session_mismatch` refusal, whether the switch is on or not. `after`: it arrived later than the
phone says it was sent (a slow connection, or a clock that is behind). `before`: earlier, so the clock is ahead. It
shows how many uploads the 1 s limit costs.

Test accounts, then a list of people whose oldest refused file is closest to day 60, then 1%, then by the numbers.
Deactivating the rule brings the 409 back and touches nothing already accepted.
