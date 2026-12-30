# Deleting a recording whose upload is being transcribed or is partly in a conversation

`DELETE /v2/sync-local-files/{job_id}`: the request is recorded in the first transaction, the pieces outside a
conversation are stopped and erased, and the owner is told that the request was accepted.

- **Recorded first**, unless the whole upload is already processed, cannot be cancelled or has to be left alone (the
  next two points). One transaction stamps `owner_cancelled_at` on the intake and stops every piece that nothing is
  working on. That includes a piece whose text is stored but not yet assigned (`result_ready`) and one that waits for a
  speech provider (`provider_pending`). If some piece is running or already in a conversation, the content ledger keeps
  its status and gets `owner_cancel_requested_at`, which stays as long as the ledger row. A ledger row that names
  another upload of the same file is not touched.
- **Several files.** The request does not say which recording was deleted, so it stops all that wait, and the phone sends
  the others again. If one of them could not come back, nothing is stopped or recorded: the answer is 409
  `sync_job_processing`, what can still finish does, and then the request ends with `already_processed`. If the rest
  ran out of time, nothing finishes any more and the answer stays 409. That is so
  - while a piece runs, and under a legal hold;
  - if a piece has text in a conversation that would be added a second time: nothing would recognise its file for the
    next 14 days, or its conversation was deleted or merged by hand;
  - if nothing says which original a piece with text came from: its clock or its length is not known, the upload has no
    list of originals, or neither the file of that piece nor an earlier file of the upload has a stored one.
- **An upload of which a part has ever waited for the monthly allowance** is treated as before this change: the whole
  upload goes, or nothing is stopped or recorded. The app also asks by itself, once the phone has its own text of such a
  recording, and the request does not say who asked. The upload goes when nothing works on any piece and no piece has
  ended, has a stored transcript, waits for a speech provider or was stopped by an operator. Otherwise the answer is 409
  `sync_job_processing`, or `already_processed` once the receipt of the upload is `partial`, or 409
  `sync_job_not_cancellable` if a piece is or was a copy of an identical file. Under a legal hold nothing is stopped
  either. Two answers are new: when a piece went with its deleted conversation, the rest stays and the answer is 409,
  and an upload of several files gets 409 instead of `cancelled` until its erasure is done.
- **A piece whose row is gone** (it went with its conversation, or by its end date): nothing says whether it had waited.
  Then the rest of an upload of one file is stopped only if all of it would go by the rule above. Otherwise the answer
  is the one given there, and nothing is stopped or recorded.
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
  a piece that waits for an identical file, or a `bp_go_` handle. A recorded request has no end date either: every request
  takes `expires_at` off the intake and the stopped pieces, and completion sets none on an intake with a request. The
  erasure sets it when it is done. The rows of a published piece keep their end date; the intake remembers its
  conversations (`owner_cancel_published`), so the answer and what the phone does with the other recordings stay the
  same after those rows are gone or the conversation is deleted. A piece whose rows ended before the first request
  counts as published in an unknown place, and so does a piece whose conversation was deleted or merged by hand before
  it: that takes the piece off the intake, but the content ledger still names it.
- **Stopped, not erased.** Under a legal hold the request for an upload of one file is recorded and its pieces are
  stopped, and the first request after the hold erases them (not if a part waited for the allowance, see above).
- **The same file sent again.** A stopped piece neither owns its source file (`projections/source-<key>`) nor waits for
  another owner of it. So another recording of the upload that the phone sends again is transcribed once, whichever of
  the two copies the server takes first. A piece's id comes from its file, so the same file under a later upload has a
  piece of the same id, and it can have the same originals. An open request leaves both alone and stays open until the
  rows of that later upload are gone. If the Go worker has the later upload, only the content ledger names it: then the
  originals stay until that row says that the upload has ended.
- **Originals.** A private-cloud original stays if a published piece came from it or may have: the file the piece
  starts with and every file joined into it. A piece that starts in the middle of a file also keeps the earlier files,
  and so does a piece whose own file has no stored original: it cannot be told from the middle of an earlier one.
  The intake keeps the paths of the originals that stay or may have stayed (`raw_capture_paths`), so they can be found
  from it. The
  follow-up of an upload files all its originals under all its conversations (`final_conversation_ids`), also those of a
  recording without text there. For an original on the upload's own list that filing is no reason to stay; the filing
  under a living conversation of another upload is, unless this upload has text in the same conversation. If the owner
  has deleted every conversation of a published piece by the time of the erasure, its original goes with the others. A
  merge that the request can follow is not a deletion: there the original stays until the conversation that has the text
  now is deleted.
- **One file whose piece was taken off the intake before the request.** Nothing on the upload says whether its
  conversation was deleted or merged by hand. So the filing decides: the original goes if all conversations it is filed
  under are deleted, and it stays if one is left. An original that is not filed goes: nothing is filed before the upload
  is complete or partial.
- **An upload without a list of originals** (older rows, and uploads whose files get none). The erasure takes every
  unlinked original that names the upload, if none of its text is in a conversation, or none is left there. Otherwise
  all originals of an upload of one file stay, and an upload of several files is left alone (see above). A file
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
  owner's next request takes them over and erases them, unless the upload has to be left alone (several files, or a part
  that waited for the allowance; see above). Then they stay stopped, and whoever stopped them has to end them. The late
  privacy sweep of a recording setting leaves them alone (`recording_job_parked`), as it does with a quarantined piece;
  the sweep of a deleted account erases them.
- **In the log.** The line `event=sync_owner_cancel` of a finished erasure says `asked_by=owner`, or `asked_by=unknown`
  for an upload that waited for the allowance or may have, for one whose request is older than this change, and for
  every legacy one.

No new switch: `SYNC_JOB_OWNER_CANCEL_ENABLED` still pauses the route. Rollback: stopped units stay stopped.

Contract: [batch unit states](../../../utils/batch_pipeline/CONTRACT.md).
