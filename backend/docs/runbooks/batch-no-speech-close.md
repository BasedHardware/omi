# Old uploads without words

An upload stays `partial` while one of its pieces waits. Since 2026-11-24 a piece is closed when Modulate and Soniox both
answer with nothing. Pieces parked before that were heard by both as well, but nothing goes back to them: the upload
never ends on the server, and the phone keeps asking for it.

`scripts/batch_no_speech_close.py` finishes them. The rule is `database/batch_no_speech_close.py`.

**Which uploads:** every waiting piece is `quarantine_parked`, was heard as empty by both recognizers, and has less than
two seconds of speech in every measurement (held, worker, recognizers). With two seconds or more the phone keeps its own
copy, so such an upload is left alone. All other pieces are on their card already or are silent. Server recordings,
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
python scripts/batch_no_speech_close.py undo  --stage prod --plan PLAN --checksum SUM
```

`plan` writes nothing to the database. `apply` needs an approval of the checksum, and the deploy of the phone's answer
(`durable_status`) first: without it the phone hears "failed". Start with one upload, read it back, then the rest. A
second `apply` skips what is done.

**Undo** puts every row back as it was, for 29 days, only the clocks of the finished projection start anew. After that the
sound may be gone and `undo` answers `too_late`. What was erased meanwhile stays erased.

**Deploy and rollback.** A server without this change tells the phone that a closed upload has "failed". The app then marks
the recording as not uploaded and sends it again. No sound is lost, but the upload comes back. So run `apply` only when
every server has the change, and `undo` before a rollback of it.

**Go.** The route `requeue-quarantined` of `backend-go` does not know a closed piece. It is not mounted today. Whoever
mounts it adds the check first.
