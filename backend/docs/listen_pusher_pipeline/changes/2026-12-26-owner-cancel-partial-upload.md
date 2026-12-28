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
  sends the upload's other recordings again, and the same file gets the same private-cloud original. So an upload of
  several files answers 409 `sync_job_processing` until its originals are erased, whatever its list of originals says,
  and so does every legacy upload, whose row does not say how many files it had. If some text is in a conversation: 409
  `sync_job_processing` while a piece runs or erasure is unfinished, then `already_processed` with the conversation ids;
  a completed upload answers it at once and is not changed. A piece that waits for the text of an identical file, or
  that ended and has no receipt, counts as text in a conversation. 409 `sync_job_not_cancellable` for coalesced uploads
  and live handoffs, and 409 `sync_job_processing` for `bp_go_` handles, so the phone keeps the request; nothing is
  recorded in either case. Text in a conversation is not changed by this route.
- **409 has no time limit.** It lasts as long as its reason: a legal hold, a recovery that was prepared and never runs,
  a piece that waits for an identical file, or a `bp_go_` handle. So the request has no end date either: every request
  takes `expires_at` off the intake and the stopped pieces, and completion sets none on an intake with a request. The
  erasure sets it when it is done. The rows of a published piece keep their end date; the intake remembers its
  conversations (`owner_cancel_published`), so the answer and what the phone does with the other recordings stay the
  same after those rows are gone or the conversation is deleted. A piece whose rows ended before the first request
  counts as published in an unknown place: its text would not be recognised, so the phone keeps its files. So does a
  piece whose conversation was deleted or merged by hand before the request: that takes it off the intake, but the
  content ledger still names it.
- **Stopped, not erased.** Under a legal hold the request is recorded and the pieces are stopped, and the first request
  after the hold erases them. The same goes for an upload with a piece that has ever waited for the monthly allowance
  (`allowance_held_at`): the app cancels such uploads by itself once the phone has transcribed them, and its request
  looks the same as the owner's. The first request decides which of the two it is; a piece that begins to wait later is
  erased like the others. Those pieces and the originals are kept, and nothing publishes them. They have no end date of
  their own: the deletion of the account erases them. The first answer is `cancelled`, the next one
  `already_processed` without conversations, so the phone stops asking.
- **The same file sent again.** A stopped piece neither owns its source file (`projections/source-<key>`) nor waits for
  another owner of it. So another recording of the upload that the phone sends again is transcribed once, whichever of
  the two copies the server takes first.
- **Originals.** A private-cloud original stays if a published piece came from it or may have: the file the piece
  starts with and every file joined into it. A piece that starts in the middle of a file also keeps the earlier files.
  If the clock or the length of a published piece is not known, or its file has no stored original (only some kinds of
  files get one), no original is erased. The intake keeps the paths of the originals that stay (`raw_capture_paths`),
  so they can be found from it. The follow-up of an upload files all its originals under all its conversations
  (`final_conversation_ids`), also those of a recording without text there. For an original on the upload's own list
  that filing is no reason to stay; the filing under a living conversation of another upload is, unless this upload has
  text in the same conversation. If the owner has deleted every conversation of a published piece by the time of the
  erasure, its original goes with the others. A merge that the request can follow is not a deletion: there the original
  stays until the conversation that has the text now is deleted.
- **Originals of a piece that was taken off the intake before the request.** Its conversation was deleted or merged by
  hand, and nothing on the upload says which. So the filing decides: the original goes if all conversations it is filed
  under are deleted, and it stays if none is left to ask. A conversation with the upload's other text is left out only
  if it has no words from the time between the start of this original and the start of the next one: a recording with a
  pause can have words in two conversations. An original that is not filed goes, also after a merge by hand: nothing is
  filed before the upload is complete or partial. If the conversation was merged into one without other text of the
  upload, its filing also keeps the upload's other originals.
- **An upload without a list of originals** (older rows, and uploads whose files get none). The erasure takes every
  unlinked original that names the upload, if none of its text is in a conversation; otherwise all of them stay. A file
  that an earlier upload stored first names that one, so nothing proves that none is left while the owner has unlinked
  originals of other uploads: `erasure` stays `pending` until they are linked. The upload's other recordings do not wait
  for it. No original names this upload any more (`owner_cancel_unproven` on the intake), so a later erasure cannot take
  a file that was sent again. If an original of this upload cannot be read, the answer stays 409.
- **Other recordings in the same upload.** After `cancelled` the status poll answers `failed` (`owner_cancelled`) and
  the phone uploads them again. While the answer is 409, the poll answers held `processing` (`batch_unit_held`), so the
  phone keeps their files; a legacy handle keeps its own status answer. After `already_processed` it answers `failed`,
  but only if the row that recognises the source file of every published piece (`projections/source-<key>`) stands for
  one more day, so its text is recognised and not added twice. That row ends 45 days after the text was written. Every
  poll checks that again. Otherwise the answer stays held and the phone keeps the file; its text is not added automatically.
  The same goes after the owner deletes a conversation of the upload or merges it by hand: its words would come back as
  a new one. The deletion counts from the moment it hides the conversation, not from the later purge of its pieces.
- **Pieces stopped earlier.** `token: stopped-dec26` marks pieces that were already stopped for the same request. The
  owner's next request takes them over and erases them.

No new switch: `SYNC_JOB_OWNER_CANCEL_ENABLED` still pauses the route. Rollback: stopped units stay stopped.

Contract: [batch unit states](../../../utils/batch_pipeline/CONTRACT.md).
