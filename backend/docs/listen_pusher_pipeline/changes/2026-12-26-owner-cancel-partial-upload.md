# Deleting a recording whose upload is only partly transcribed

`DELETE /v2/sync-local-files/{job_id}` on an upload that is partly in a conversation: the request is recorded in the
first transaction, the pieces outside a conversation are stopped and erased, and `already_processed` is the last answer.

- **Recorded first**, unless the whole upload is already processed, cannot be cancelled, or is under a hold. One
  transaction stamps `owner_cancelled_at` on the intake and stops every piece that nothing is working on. If some piece
  is running or already in a conversation, the content ledger keeps its status and gets `owner_cancel_requested_at`,
  which stays as long as the ledger row.
- **No new text.** Assignment (`ProjectionSession.persist`) reads that ledger row in the transaction that writes the
  words. Under the mark it closes the piece without text, so a running piece, a recovery, a redrive, a released hold
  or a reprojection cannot publish, and the owner's later recordings are not held up. Admission treats the mark like
  `owner_cancelled`: the same bytes sent again are not admitted.
- **Answers.** 409 `sync_job_processing` while a piece runs or erasure is unfinished; the phone keeps its request and
  asks again. `already_processed` with the conversation ids once everything else is erased; a completed upload answers
  it at once and is not changed. `cancelled` when nothing reached a conversation. 409 `sync_job_not_cancellable` for
  coalesced uploads, live handoffs and `bp_go_` handles; nothing is recorded. Text in a conversation is not changed by
  this route.
- **Originals.** A private-cloud original stays if a published piece came from it or may have: the file the piece
  starts with and every file joined into it. A piece that starts in the middle of a file also keeps the earlier files.
  If the clock or the length of a published piece is not known, no original is erased. The intake keeps the paths of
  the originals that stay (`raw_capture_paths`), so they can be found from it.
- **Other recordings in the same upload.** The status poll answers held `processing` (`batch_unit_held`) until the
  request settles, so the phone keeps their files. Then it answers `failed` (`owner_cancelled`) and the phone uploads
  them again, but only if every published piece has a source-reuse key, so its text is recognised and not added twice.
  Otherwise the answer stays held and the phone keeps the file; its text is not added automatically.

No new switch: `SYNC_JOB_OWNER_CANCEL_ENABLED` still pauses the route. Rollback: stopped units stay stopped.

Contract: [batch unit states](../../../utils/batch_pipeline/CONTRACT.md).
