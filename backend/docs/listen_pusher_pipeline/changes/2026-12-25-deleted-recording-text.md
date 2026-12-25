# The words and batch files of a deleted recording go with its sound

When an owner has deleted every conversation on a v3 recording, `purge_audio` erases its words, sound, batch rows and
files together, under one hold check.

- `utils/conversations/v3/recording_text.py` runs inside the gate that erases the sound. It empties the row, its
  children (transcript parts, photos, screen frames) and its transcript corrections, and owes a first and a delayed
  batch purge for the recording. Rows merged into the recording go the same way.
- `v3_text_erasure` on the row says how far it is:

  | State | Meaning |
  |---|---|
  | `owed` | decided; the words are still there |
  | `files_owed` | the words are gone; a batch purge is still to come |
  | `files_kept` | both purges are done and a file had to stay |
  | `erased` | both purges are done and nothing is left |

  Only the end of the delayed purge writes one of the last two, because a worker may still write a file until then.
  `v3_audio_purge_kept` holds a link to each kept file with the reason and the time, never words.
  `v3_audio_purge_pending` clears once the first batch purge is done. The sweep looks again every five minutes.
- The words go and the batch purges are armed in one commit. So no file goes while the words stay.
- Only an owner's deletion counts. The delete routes write `deleted_by_owner` on the tombstone. Without it, or when
  words or a picture lie outside what the owner deleted, a picture has no time, or words landed later, the words and
  the batch files stay and are counted.
- A row with `v3_text_erasure` takes no more words, whatever its state: `update_conversation` and
  `update_conversation_segments` answer as for a row that is gone. Each attempt compares the words with the deletion
  again, in the transaction that empties the row. That transaction also reads the hold and the gate, and nothing else
  takes words off a row.
- A row that stays keeps its ids, times, flags, claims, `deleted_spans` and merge links (`KEPT_FIELDS` in
  `database/conversations_v3_text_erasure.py`). Any other text, list or map goes, including fields added later.
- A recording with retained custody owes the delayed batch purge too.

## A batch unit that names other conversations

`database/batch_shared_units.py` decides for a raw recording, and again right before each erase. The unit goes only if
the owner deleted every conversation that its job, result, artifacts or intakes name, in any field. It stays, with a
link and a counted reason, when

- one of them is living, or was merged into a living one, or was deleted by anyone but the owner
  (`kept_other_conversation`);
- one of them has neither a row nor an owner's deletion record (`kept_unproven`). A merge removes rows too;
- a part of it has no place yet, or is held (`kept_unproven`);
- it has no `conversation_ids`, unless its kind is `conversation` and its target is the deleted recording
  (`kept_unproven`).

The first `conversation_id` of an ordinary upload is made from its capture time. Once `conversation_ids` names where
the speech went, that first id is skipped, unless a row or a deletion record has it. A lookup that fails keeps the
obligation open.

## Switch and mixed versions

`DELETED_RECORDING_TEXT_ERASURE_ENABLED`, default off. Off, only the sound goes, as before. Set it on, with the same
value on every service that purges, dispatches or runs the batch purge, once all of them run this version.

- The batch purge of a recording is a row of its own in `conversation_batch_purge_jobs`. Its schedule is in
  `recording_due_at`, its lease in `recording_lease_until`, and its `lease_until` is the year 9999. A worker without
  the shared-file check never finds it due and never claims it.
- To roll back, set the switch off, then deploy the older version. Queued jobs wait, and no job has to be removed. An
  erasure that began stays `owed` or `files_owed` and goes on when the switch is on again.

Metric: `omi_conversations_v3_recording_text_total{outcome}`.
