# A deletion no longer takes the title and summary of the conversation beside it

A deletion leaves a permanent deleted span on the recording. `media_disclosure` hid the title and summary of
every living conversation whose time touches such a span, on every read, and nothing owed that conversation new notes.

`backend/database/conversations_v3_beside_deletion.py` now looks once at each living conversation on the same
recordings, and at those of the same time on another device, right after `record_deletion` has committed the cut:

- **The deletion cuts into its time**, or into a line that runs past its end. Lines that touch deleted time leave its stored transcript. Title, summary, app
  results and other text made from them are removed, and title and summary are written again from the lines that
  remain. A media, background or very short conversation gets a title from its own first words.
- **Its time is untouched.** It keeps both, unless they hold a word that the deleted conversation spoke and its own
  lines do not, or two words that only the notes of the deleted one used. Everyday words do not count
  (`conversations_v3_deleted_words.py`).
- **Its notes were already written again after an earlier deletion**, and it loses no line now. It keeps both.
- **Another device heard deleted lines too.** Those lines leave its transcript, and both are written again.

**App results.** In a conversation whose lines all stay, only the entries that hold such a word go; the others stay. The
owner gets the new title and summary, and can run the template again.

**When.** The new notes start only after the deletion has erased the conversation. The end of the deletion wakes them;
if it has no time or fails, the delayed purge of the same deletion does. A notes pass that began before the deletion
stores nothing: `settle_processing` and `fail_processing` refuse it, and the next pass reads the remaining lines. No
remaining line touches deleted time, so the check of the builder (`media_disclosure.read_card`) lets that pass run. What
the notes and the outline read about other conversations leaves out those with a deletion marker.

**What a rewrite does not do.** It writes title and summary only: no webhook, no notification, no export, no new tasks
or memories. The owner's title, summary, tasks and events stay as they are. A conversation that never had notes gets
its first ones as usual.

**Time.** The delete request waits at most 2 seconds for this step before the erasure and 1 second after it. The work
goes on in the background for up to 25 seconds. The commit of the deletion lists what is to be looked at on its marker,
and the delayed purge of the same deletion finishes what is still listed. The deleted words are gone by then, so a
conversation that could not be compared with them loses its title and summary and gets new ones.

New fields, none of which holds readable text:

| Field | On | Meaning |
|---|---|---|
| `v3_clean_of_deletions` | conversation | Deletions this step is done with. Beside these the reader shows title and summary. |
| `v3_notes_after_erasure` | conversation | Deletions its notes still wait for. `policy.processing_due` is false while it is set. |
| `v3_notes_void_before` | conversation | The content revision at which a deletion took the notes away. A pass that read an older one stores nothing. |
| `v3_rewrite_was_quiet` | conversation | These notes replace earlier ones. Holds the value `v3_quiet_repair` gets back when they are stored. |
| `v3_beside_unchecked` | deletion marker | The recordings and the time whose conversations are still to be looked at, later the ids of those left. |
| `v3_notes_beside` | deletion marker | The conversations to wake once the erasure is done. |
| `v3_beside_deleted_spans` | recording | Deleted time on another recording of a neighbour. The outline skips it like `deleted_spans`. Sound and readers ignore it. |
| `v3_deleted_lines` | recording | Deleted lines inside time a neighbour owns: id, time and a keyed hash. The outline skips them. |

The line marks are written in the commit that holds the deletion mark and the cut, and both recording fields belong to
`SOURCE_FENCE_FIELDS`. The rule for the deleted interval (`recording_cuts.py`) is unchanged.

A failure, or deleted words that
cannot be read, count as `omi_fallback_total{from="rewrite",to="hidden"}`. Under a legal hold nothing is cut and
nothing here runs, and each neighbour's own transaction reads the hold again. While a cut is still owed (an accepted
deletion, or a recording without room), this step waits for the cut; a neighbour in deleted time is hidden meanwhile.

There is no flag and no backfill. Tests: `backend/tests/unit/test_conversations_v3_beside_deletion.py`.
