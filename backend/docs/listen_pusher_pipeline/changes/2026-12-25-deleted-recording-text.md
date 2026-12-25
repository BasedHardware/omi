# The words and batch files of a deleted recording go with its sound

When an owner has deleted every conversation on a v3 recording, `purge_audio` erases its words, sound, batch rows and
files together, under one hold check.

- `utils/conversations/v3/recording_text.py` runs inside the gate that erases the sound. It empties the row, its
  children (transcript parts, photos, screen frames) and its transcript corrections, and owes the ordinary first and
  delayed batch purge for the recording. Rows merged into the recording go the same way.
- `v3_text_erasure` on the row says how far it is: `owed`, then `erased` once nothing is left
  anywhere. A batch unit or an original upload that has to stay makes it `files_kept`:
  `v3_audio_purge_kept` then holds a link to the file with the reason and the time, never words. Such a row is not
  finished, and the sweep does not read it again. `v3_audio_purge_pending` clears last, once the first
  batch purge is done. The sweep looks again every five minutes.
- Only an owner's deletion counts. The delete routes write `deleted_by_owner` on the tombstone. Without it, or when
  words or a picture lie outside what the owner deleted, a picture has no time, or words landed later, the words and
  the batch files stay and are counted.
- A row with `v3_text_erasure` takes no more words, whatever its state: `update_conversation` and
  `update_conversation_segments` answer as for a row that is gone. Each attempt compares the words with the deletion
  again, in the transaction that empties the row. That transaction also reads the hold and the gate.
- A row that stays keeps its ids, times, flags, claims, `deleted_spans` and merge links (`KEPT_FIELDS` in
  `database/conversations_v3_text_erasure.py`). Any other text, list or map goes, including fields added later.
- A recording with retained custody owes the delayed batch purge too.

## A batch unit that names other conversations

`database/batch_shared_units.py` decides for a raw recording. The unit goes only if the owner deleted every
conversation that its job, result or receipts name. It stays, with a link and a counted reason, when one of them

- is living, or was merged into a living one, or was deleted by anyone but the owner (`kept_other_conversation`);
- has neither a row nor an owner's deletion record (`kept_unproven`). A merge removes rows too.

The first `conversation_id` of an ordinary upload is made from its capture time. Once `conversation_ids` names where
the speech went, that first id is skipped, unless a row or a deletion record has it. Without `conversation_ids` it
counts like any other id. A lookup that fails keeps the obligation open.

Recordings deleted before this change are not touched.

Switch: `DELETED_RECORDING_TEXT_ERASURE_ENABLED`, default on. A recording purged while it is off keeps its words.
Metric: `omi_conversations_v3_recording_text_total{outcome}`.
