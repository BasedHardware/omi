# An original upload without a label goes with the recordings it fed

The phone's original files under `raw-mobile-batch/` are erased by the conversation in their label. An original
without a label goes with the recordings its upload fed.

- The only link is the batch intake, which names the file in `raw_capture_paths`. The batch purge erases that intake,
  so it now judges the originals first (`database/batch_unlabelled_originals.py`). A crash keeps the intake.
- An original goes only on proof: every intake that names it belongs to a complete upload, the upload's ledger names
  the recordings it fed, the owner's deletion erased the words of each one, and no earlier upload wrote the file.
- Otherwise it stays, is counted, and the emptied recording keeps a link to it (`database/batch_kept_files.py`). So
  does the original of an upload that also fed a living recording, and one whose label names another conversation.
- Every later deletion by the same person judges these links again and erases what is proven by then. Each file takes
  the account gate anew, so a legal hold that begins between two files keeps the next one. An upload that
  becomes complete without another deletion is not noticed.
- An unreadable label keeps the purge owed.
- Uploads the Go service took have no such link. Their originals stay.

Switch: `DELETED_RECORDING_TEXT_ERASURE_ENABLED`, the same as for the words.
Metric: `omi_unlabelled_originals_total{outcome}`.
