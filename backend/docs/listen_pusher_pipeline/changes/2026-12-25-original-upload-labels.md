# Labels of the phone's original uploads

The phone's original uploads (`raw-sync/`, `raw-mobile-batch/`) are stored before the server knows which conversations
their speech goes to. Each stored file carries a label with the conversations that use it.

**The rule:** an original is erased only when a person has deleted every conversation linked to it. When in doubt it
is kept.

- **Counts as a person's delete** (`conversation_tombstones.deleted_by_owner`): the marker of their delete, which has
  `client_session_id`, and the marker (`owner_deleted_recording`) or the row (`v3_audio_erased`) of a recording whose last
  conversation they deleted. That recording's marker has the times of the whole recording, so it does not carry
  `client_session_id`.
- **Does not count:** a missing row, a merge, a rollback or the automatic removal of an empty live session.
- **An upload that still has speech to place** keeps its files, because nobody can name all its conversations yet.

## When the label is written

`utils/batch_pipeline/upload_originals.py` writes it for exactly the files that the upload's intake row lists
(`raw_capture_paths`). A conversation that the phone named keeps its link.

| When | What is linked |
| --- | --- |
| The whole upload is finished: every unit is placed, and the phone's result is saved | Every conversation it fed that still exists, or the deleted ones if none does |
| A purge is about to remove the intake row of an upload that is not linked yet. Also the purge of a new data protection level, which keeps the conversations | Every conversation it fed, and the purged ones its units belong to |
| A purge takes only some units of an upload | Nothing yet. The row keeps how many units it lost and which conversations they used, deleted ones too (`originals_also_used_by`), for the finish of the rest |
| The upload belongs to a recording the server already holds, whether the file is new or stored earlier | That recording's conversation |
| Every unit is placed, but the finish is refused because a merge removed a conversation the upload fed | Every conversation it fed, or the merged one in its place. The refusal stands |

- **Not earlier:** one upload can feed several conversations, and the files belong to all of them.
- **A failure** leaves the rows in place (`ProjectionBlocked`, or a purge that runs again), so the same step repeats
  with the same files. A repeat writes nothing that is already there.
- **Conversation deleted before the label:** the unit's receipt keeps its ID (`deleted_conversation_id`), the file is
  linked to it, and one more audio erasure is owed ([`session_audio_purge_jobs`](2026-12-23-go-session-audio-purge.md)).
  That erases the file and no memories or tasks.
- **Conversation merged before the label:** the merged conversation is linked in its place, also where the phone had
  named the source. If the merge becomes final during that write, a second write follows.
- **Not known exactly:** the file loses its links, also the one the phone named. A file without any gets the same
  label (`multiple`, no ids), so nothing erases it. It is counted. This
  is the case when a purge removes an upload while another of its units is not placed or its rows are gone, and when a
  purge stopped after it erased where a unit's speech went. The file of an upload without speech keeps the link it has.
- **A unit is placed part by part**, and its next part can go to a conversation that nobody knows yet. So a unit that a
  purge takes between two parts, with a part on hold, or only because an earlier choice of it was deleted
  (`source_alias_fallback`), counts as not known. A unit without any placed part that names a deleted conversation is
  never placed, so it counts for that conversation.
- **Units taken by a server without this change** left no note. The row says how many units it was accepted with
  (`total_units`), so the finish and the next purge see that some are missing, and the file counts as not known. For a
  row stored before `total_units`, the units' own rows name the full list while they exist.
- **The purge of a new data protection level** takes the intake rows first, while their units can still say where the
  speech went. If it stops halfway, the next attempt finds the labels complete.
- **Two purges on one upload:** the transaction that takes units off the row notes who used the files, null if a unit
  cannot say. If it finds that no other unit is left, it writes nothing. The purge then links the files of the whole
  upload before the row goes: the inline one at once, the resumable one when it reads the page again.
- **Lost links stay lost:** another upload of the same file knows only its own conversations, so it adds none.
- **Finished before this change:** the row of such an upload does not say `originals_linked`, so the first purge that
  meets it still asks where its units went. The label alone could name only the conversation the phone had asked for.
- **Owed once:** a step that repeats does not add another owed erasure. A file that gets its label while the last owed
  look runs is looked at again.

## A manual merge

The merge moves the label to the merged conversation (`database/audio_purge.py`, `move_linked_originals`).

- **When:** as the last storage step of removing a source, after the merge can no longer be rolled back and before the
  source's row goes.
- **How:** one conditional metadata write per stored version. A stopped move leaves every original labelled with the
  source or the merged conversation, and a repeat moves the rest.
- **A deletion running on the account** refuses the move, which tries again for up to 30 seconds. After that the merge
  stops there and its next attempt finishes the move. A legal hold does not refuse it, because nothing is erased.
- **Merged conversation deleted meanwhile:** the later erasures that every delete owes also take the originals of a
  conversation that a person deleted, so they find what moved after the first erasure.
- **Rolled back:** the label of an upload that finished into the merged conversation goes to its sources, before the
  merged row is removed. If that fails, the row stays and the rollback runs again.
- **An original whose links cannot be read** is counted and left as it is. Nothing erases it, so the merge goes on.
- **Merging the merged conversation again** is refused (409) until its own merge has removed every source, because
  until then it still receives originals.

## The deletion

| Another conversation linked to the original | Effect |
| --- | --- |
| Exists | The original stays and loses the deleted link |
| Was merged | The original stays, linked to the conversation that holds the speech now |
| Deleted by a person too | Ignored |
| Gone, but not by a person | The original stays, linked to it |
| Its row, marker or merge cannot be read | The original stays as it is and the purge fails, to be repeated |

If no other conversation is left on the label, the uploads that list the file decide (`batch_pipeline_purge.upload_users`):

| The upload | Effect |
| --- | --- |
| Finished with its files linked (`originals_linked`), or its row is gone | The original is erased |
| Every unit is placed, but it did not finish. Or it finished before this change | The conversations its units went to count as linked |
| Has a unit that is not placed, also one that is held | The original stays as it is (`awaited`). Its finish or its purge links it and owes the erasure |
| Has a unit that a purge erased, and stopped before it took the unit off the row | The original stays as it is (`awaited`), because nobody can say where that unit's speech had gone |
| Cannot be read | The original stays as it is and the purge fails, to be repeated |

- **A deleted conversation that was merged:** a person can tap a source on an old screen after its merge became final.
  Its original then goes to the merged conversation and is not erased.
- An original whose own list of links cannot be read also stays. If its `conversation_id` is the deleted conversation,
  the purge fails after everything else is erased. If it only says `multiple`, the original is counted (`unreadable`)
  and the purge goes on, because otherwise no conversation of the account could be deleted.
- **A cancelled upload:** what waited for its end is owed again (`owe_waiting`).
- Conversations joined to the deleted one earlier (`sync_merged_from`) are erased with it, in the same purge. A failure
  fails the request or leaves the purge owed.
- Every erasure and relabel in Cloud Storage requires the version and label that were listed. If the label changed
  since, it fails and the purge is repeated.
- Storage errors leave these steps as their type only, because their text names the object.

`omi_audio_purge_originals_total{outcome}` counts stored versions: `erased`, `still_used`, `awaited`, `moved`, `linked`,
`unreadable` and `unnamed` (no conversation is known). A purge that is repeated counts again. `lost` counts each file
once, when it loses its links because nobody can say who needs it. No job erases such a file later; only the deletion of
the account does. It can be found in a listing by its label: `multiple` with the empty list.

The label format is unchanged: `conversation_id` (one ID, `multiple` or `unknown`) and `conversation_ids` (a sorted JSON
list). Smart merges and sync bridges keep the originals under the earlier conversation's ID. The deletion rules are in
the [archive runbook](../../runbooks/sync-ingest-archive.md).

These labels cover uploads that Python accepts. Go keeps its receipt of an upload under its `content_id`, so the upload
route now also stores the `content_id` in the metadata of every new original.
