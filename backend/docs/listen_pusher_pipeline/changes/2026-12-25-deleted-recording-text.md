# The words and batch files of a deleted recording go too

When an owner deleted every conversation on a v3 recording, `purge_audio` erased its sound and kept its
transcript. Its batch rows and files stayed as well: `claim_audio_purge` owes their purge only for a recording with
retained custody, and the purge of the deleted card looks for the card's id while the rows carry the recording's.

- `utils/conversations/v3/recording_text.py` now runs inside the gate that erases the sound. It empties the row, its
  children (transcript parts, photos) and its transcript corrections, and owes the ordinary first and delayed batch
  purge for the recording. Rows merged into the recording hold a copy of the words, so they go the same way.
- `v3_text_erasure` on the row says how far it is: `owed`, then `erased` once nothing is left
  anywhere. A batch unit or an original upload that stays because another conversation needs it makes it `files_kept`:
  `v3_audio_purge_kept` then holds a link to the file with the reason and the time, never words. Such a row is not
  finished, and the sweep does not read it again. `v3_audio_purge_pending` clears last, once the first
  batch purge is done. The sweep looks again every five minutes.
- Only an owner's deletion counts. The delete routes write `deleted_by_owner` on the tombstone. Without it, or when
  words lie outside what the owner deleted or landed later, the words and the batch files stay and are counted.
  The sound goes in every case, as before.
- A row that stays keeps its ids, times, flags, claims, `deleted_spans` and merge links (`KEPT_FIELDS` in
  `database/conversations_v3_text_erasure.py`). Any other text, list or map goes, including fields added later.
- The purge of a raw recording leaves a batch unit whole while another living recording has speech in it
  (`database/batch_shared_units.py`). A lookup that fails keeps the obligation open.
- Recordings deleted before this change are not touched.

Switch: `DELETED_RECORDING_TEXT_ERASURE_ENABLED`, default on. A recording purged while it is off keeps its words.
Metric: `omi_conversations_v3_recording_text_total{outcome}`.
