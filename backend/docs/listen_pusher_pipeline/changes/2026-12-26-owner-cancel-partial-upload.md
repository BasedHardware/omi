# Deleting a recording whose upload is being transcribed or is partly in a conversation

`DELETE /v2/sync-local-files/{job_id}`: the request is recorded in the first transaction, the pieces outside a
conversation are stopped and erased, and the owner is told that the request was accepted.

- **Recorded first**, unless the whole upload is already processed or cannot be cancelled. One transaction stamps
  `owner_cancelled_at` on the intake and stops every piece that nothing is working on. That includes a piece whose text
  is stored but not yet assigned (`result_ready`) and one that waits for a speech provider (`provider_pending`). If some
  piece is running or already in a conversation, the content ledger keeps its status and gets
  `owner_cancel_requested_at`, which stays as long as the ledger row.
- **No new text.** Assignment (`ProjectionSession.persist`) reads that ledger row in the transaction that writes the
  words. Under the mark it closes the piece without text, so a running piece, a recovery, a redrive, a released hold
  or a reprojection cannot publish, and the owner's later recordings are not held up. Admission treats the mark like
  `owner_cancelled`: the same bytes sent again are not admitted.
- **Answers.** `cancelled` when no text of the upload is in a conversation, also while a piece still runs: none will be.
  `erasure` is `pending` until the server copy is gone, and the phone asks again later. After `cancelled` the phone
  sends the upload's other recordings again, and the same file gets the same private-cloud original. So an upload with
  several originals answers 409 `sync_job_processing` until they are erased, also under a legal hold, and so does a
  legacy upload. If some text is in a conversation: 409 `sync_job_processing` while a piece runs or erasure is unfinished, then `already_processed` with the
  conversation ids; a completed upload answers it at once and is not changed. A piece that waits for the text of an
  identical file, or that ended and has no receipt, counts as text in a conversation. 409 `sync_job_not_cancellable` for
  coalesced uploads and live handoffs, and 409 `sync_job_processing` for `bp_go_` handles, so the phone keeps the
  request; nothing is recorded in either case. Text in a conversation is not changed by this route.
- **Stopped, not erased.** Under a legal hold the request is recorded and the pieces are stopped, and the first request
  after the hold erases them. The same goes for an upload with a piece that has ever waited for the monthly allowance
  (`allowance_held_at`): the app cancels such uploads by itself once the phone has transcribed them, and its request
  looks the same as the owner's. Those pieces and the originals are kept, and nothing publishes them. The first answer is
  `cancelled`, the next one `already_processed` without conversations, so the phone stops asking.
- **The same file sent again.** A stopped piece neither owns its source file (`projections/source-<key>`) nor waits for
  another owner of it. So another recording of the upload that the phone sends again is transcribed once, whichever of
  the two copies the server takes first.
- **Originals.** A private-cloud original stays if a published piece came from it or may have: the file the piece
  starts with and every file joined into it. A piece that starts in the middle of a file also keeps the earlier files.
  If the clock or the length of a published piece is not known, no original is erased. The intake keeps the paths of
  the originals that stay (`raw_capture_paths`), so they can be found from it. When an upload has been partly published
  for a while, its originals are already filed under that conversation; they all stay with it and go when it is deleted.
- **Other recordings in the same upload.** After `cancelled` the status poll answers `failed` (`owner_cancelled`) and the
  phone uploads them again. While the answer is 409, the poll answers held `processing` (`batch_unit_held`), so the phone
  keeps their files. After `already_processed` it answers `failed`, but only if every published piece has a
  source-reuse key, so its text is recognised and not added twice. Otherwise the answer stays held and the phone keeps
  the file; its text is not added automatically.
- **Pieces stopped by hand.** `token: stopped-dec26` marks pieces that an operator script stopped for the same request.
  The owner's next request takes them over and erases them.

No new switch: `SYNC_JOB_OWNER_CANCEL_ENABLED` still pauses the route. Rollback: stopped units stay stopped.

Contract: [batch unit states](../../../utils/batch_pipeline/CONTRACT.md).
