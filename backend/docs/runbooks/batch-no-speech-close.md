# Old uploads without words

An upload stays `partial` while one of its pieces waits. Since 2026-11-24 a piece is closed when Modulate and Soniox both
answer with nothing. Pieces parked before that were heard by both as well, but nothing goes back to them: the upload
never ends on the server, and the phone keeps asking for it.

`scripts/batch_no_speech_close.py` finishes them. The rule is `database/batch_no_speech_close.py`.

**Which uploads:** every waiting piece is `quarantine_parked`, was heard as empty by both recognizers, and has less than
two seconds of speech in every measurement (held, worker, recognizers). With two seconds or more the phone keeps its own
copy, so such an upload is left alone. The same holds for a piece beside it that ended without words. All other pieces are on their card already or are silent. Server recordings,
joined uploads, an account with a legal hold, a deleted account or conversation and a changed privacy level are refused.

**What changes:**

| Record | Change |
|---|---|
| the upload (`sync_content_ledger`) | `partial` to `completed`; `no_speech_close` keeps the old values |
| the parked pieces | stay parked; `no_speech_close`, an end date for the row |
| the other pieces | `ready` to `completed`, an end date for the row |
| sound of the whole upload | deleted by the ordinary cleanup after 30 days instead of never |

Nothing is recognized, charged, projected or sent, so no card and no notification can appear. The phone reads `completed`
at its next question and may then remove its own copy, as after any finished upload. Deleting the account or a conversation
erases the sound at once, as before.

**Steps.** The output has counts only. `PIECES.json` is a list of the ids of the waiting pieces to look at. It and the plan
are private files (`chmod 600`).

```bash
export GOOGLE_CLOUD_PROJECT=<project>
python scripts/batch_no_speech_close.py plan  --stage prod --plan PLAN --exclude LIST.csv --pieces PIECES.json
python scripts/batch_no_speech_close.py apply --stage prod --plan PLAN --checksum SUM --exclude LIST.csv --limit 1
python scripts/batch_no_speech_close.py check --stage prod --plan PLAN --checksum SUM
python scripts/batch_no_speech_close.py undo  --stage prod --plan PLAN --checksum SUM --exclude LIST.csv
```

An answer `malformed_…` is an upload with a record that does not read as ours, with the kind of error. Nothing is written for
it. A few are broken rows. When there are many, or many of one kind, stop: it is more likely a mistake in this program.

`apply` ends with exit code 1 when the database fails or something unexpected happens. Uploads before that point may be closed
already, each of them whole. Run `check`, then the same `apply` again: it skips what is done.

`plan` writes nothing to the database. `apply` needs an approval of the checksum, and the deploy of the phone's answer
(`durable_status`) first: without it the phone hears "failed". Start with one upload, read it back, then the rest. A
second `apply` skips what is done.

**How many.** The hourly count of stuck people reads every closed piece, for 45 days. That pass may read 20,000 rows and
uses about 11,500. When they run out, the count is not published at all. An upload is closed with every piece of it that
waits, also those `--pieces` does not name. `plan` prints that number as `closes_pieces` and refuses more than 3,000. Keep all
runs of 45 days together below 3,000 as well.

**Undo** puts every row back as it was, for 29 days. The clocks of the finished projection start anew, and a record whose
old end date has passed keeps the later one. After 29 days the sound may be gone and `undo` answers `too_late`. What was
erased meanwhile stays erased. When a piece or its card changed in another way, or a repair of it began, `undo` answers
`upload_changed` and writes nothing. An account with a legal hold and those `--exclude` names keep the closed upload: give
`undo` the lists of the day.

**Deploy and rollback.** A server without this change tells the phone that a closed upload has "failed". The app then marks
the recording as not uploaded and sends it again. No sound is lost, but the upload comes back. So run `apply` only when
every server has the change, and `undo` before a rollback of it.

**Go.** The route `requeue-quarantined` of `backend-go` does not know a closed piece. It is not mounted today. Whoever
mounts it adds the check first.
