# A merge keeps the original uploads of its sources

A manual merge copied the audio chunks of its sources and then erased the phone's original uploads
(`raw-sync/`, `raw-mobile-batch/`), although the merged conversation now holds that speech. The merge now moves the
label of each original to the merged conversation (`database/audio_purge.py`, `move_linked_originals`).

- **When:** as the last storage step of removing a source, after the merge can no longer be rolled back and before the
  source's row goes. A merge that fails earlier has not touched a label.
- **How:** one conditional metadata write per stored version. A stopped move leaves every original labelled with the
  source or the merged conversation, and a repeat moves the rest. It writes under the owner write gate, so it waits
  for a running deletion. A legal hold does not refuse it, because nothing is erased.
- **Merged conversation deleted meanwhile:** its audio purge is owed once more, because the first one may have listed
  an original just before it moved.

A real deletion now erases an original only when no other conversation is linked to it. Otherwise it removes its own
link. If the links cannot be read, the original is kept and the purge fails, so it runs again.

Label format is unchanged: `conversation_id` (one ID, `multiple` or `unknown`) and `conversation_ids` (a JSON list).
Smart merges and sync bridges keep the originals under the earlier conversation's ID, as before. The deletion rules
are in the [archive runbook](../../runbooks/sync-ingest-archive.md).
