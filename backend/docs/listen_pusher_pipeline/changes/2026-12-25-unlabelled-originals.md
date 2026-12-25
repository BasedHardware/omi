# An original upload without a label goes with the recordings it fed

The phone's original files under `raw-mobile-batch/` are erased by the conversation in their label. Batch uploads
write no label, so nothing erased their originals after the owner deleted the conversation.

- The only link is the batch intake, which names the file in `raw_capture_paths`. The batch purge erases that intake,
  so it now judges the originals first (`database/batch_unlabelled_originals.py`). A crash keeps the intake.
- An original goes only on proof: every intake that names it belongs to a complete upload, the upload's ledger names
  the recordings it fed, the owner's deletion erased the words of each one, and no earlier upload wrote the file.
- Otherwise it stays, is counted, and its path is noted on the emptied recording (`kept_original_uploads`: path,
  upload and reason), because the intake goes. A labelled original is left to the purge of the conversations in its
  label. An unreadable label keeps the purge owed.
- Uploads the Go service took have no such link. Their originals stay.

Switch: `DELETED_RECORDING_TEXT_ERASURE_ENABLED`, the same as for the words.
Metric: `omi_unlabelled_originals_total{outcome}`.
