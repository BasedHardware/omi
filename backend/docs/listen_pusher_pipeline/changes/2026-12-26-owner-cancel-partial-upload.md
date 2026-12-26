# Deleting a recording whose upload is only partly transcribed

`DELETE /v2/sync-local-files/{job_id}` answered `already_processed` as soon as some pieces of an upload were in a
conversation, and recorded nothing. The phone forgets its request on that answer, so waiting pieces could still be
transcribed later. The route now records the request first and gives that answer last.

- **Recorded always.** One transaction stamps `owner_cancelled_at` on the intake and stops every piece that nothing
  is working on, by the same rules as before. If some piece is running or already in a conversation, the content
  ledger keeps its status and gets a permanent `owner_cancel_requested_at`.
- **No new text.** Assignment (`ProjectionSession.persist`) reads that ledger row in the transaction that writes the
  words. Under the mark it closes the piece without text, so a running piece, a recovery, a redrive, a released hold
  or a reprojection cannot publish, and the owner's later recordings are not held up. Admission treats the mark like
  `owner_cancelled`: the same bytes sent again are not admitted.
- **Answers.** 409 `sync_job_processing` while a piece runs or erasure is unfinished; the phone keeps its request and
  asks again. `already_processed` with the conversation ids once everything else is erased. `cancelled` as before when
  nothing reached a conversation. Text in a conversation is not changed by this route.
- **Originals.** Private-cloud originals are erased except the files a published piece came from. If those cannot be
  told apart, all are kept with the conversation.
- **Other recordings in the same upload.** The status poll answers held `processing` (`batch_unit_held`) until the
  request settles, so the phone keeps their files. Then it answers `failed` (`owner_cancelled`) and the phone uploads
  them again, but only if every published piece has a source-reuse key, so its text is recognised and not added twice.
  Otherwise the answer stays held and the phone keeps the file.

No new switch: `SYNC_JOB_OWNER_CANCEL_ENABLED` still pauses the route. Rollback: the previous revision ignores the mark on
the ledger; units already stopped stay stopped.

Contract: [batch unit states](../../../utils/batch_pipeline/CONTRACT.md).
