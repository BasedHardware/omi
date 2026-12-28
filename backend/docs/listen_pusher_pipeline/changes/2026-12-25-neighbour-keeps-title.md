# A deletion no longer takes the title and summary of the conversation beside it

A deletion leaves a permanent deleted span on the recording. `media_disclosure` hid the title and summary of
every living conversation whose time touches such a span, on every read, and nothing owed that conversation new notes.

After a [conversation erasure](../conversation-lifecycle.md#accepted-conversation-erasure) commits its cut,
`conversations_v3_beside_deletion.py` checks the other conversations on those recordings.
It also checks nearby conversations on other devices. A merge skips this step: the merged conversation takes the lines in
`v3_beside_unmarked` over from its parts, and counts as clean of a deletion only if every part in the deleted time does
and the check of that deletion is not still owed to one of the parts, or to a conversation merged into one before.

- **Shared recordings.** Lines that overlap deleted time leave the stored transcript. A later line that starts
  exactly where a marked one ends stays. The conversation gets a new title and summary from the remaining lines.
  Media, background and very short conversations get a title from their own first words.
- **Separate recordings.** During overlapping conversations, the check compares runs of three words in order,
  or two for lines of up to five words. It checks each unshared recording even if another recording is shared.
  A repeated passage leaves the transcript. If more than half the words of a separate conversation match,
  the owner has a second copy. That entry keeps its transcript, title and summary.
- **Nearby notes.** One outline can name conversations on either side of a short silence. The check uses the
  builder's silence gap and a bounded read. With no overlap, all transcript lines stay. The notes are rewritten
  if they contain a distinctive word spoken only in the deleted conversation, or two distinctive words from
  its notes. Only template results that repeat deleted content are removed when the transcript stays intact.

**When.** A pending notes pass that could have read the deleted conversation must restart, even if its own transcript
stayed intact. A live summary that began before the deletion is not stored either. One stored before it goes: it is
encrypted and only a cache, so its words are not compared, and the open page asks for a new one. The same goes for a
summary that somebody is opening at that moment (its lease says so), and for the encrypted line below the early name of
an open conversation: it goes, and the next builder pass plans a new name from the lines that stay. While an open
conversation still names deleted lines (`v3_beside_unmarked`), it gets no name. After erasure the
deletion wakes these conversations. The delayed purge retries a failed wake before it closes the job, up to
`NEIGHBOUR_ATTEMPTS`. If a deletion stopped before the erasure and nobody repeats it, that purge wakes them too, and
waits for the work. A task that came from a deleted conversation can stay in the list, but a notes pass uses none as
context.
`source_conversations` names every conversation a task came from, also when it was accepted from a suggestion. An
unreadable line or section cannot interrupt the deletion. The marker keeps unfinished checks for the purge.

**Conversations this step does not write.** Backfilled and private ones stay as they are, and the marker lists them under
`blind`. One that Go owns, or an early recording under `pre_pairing_quarantine_hold`, stays on the marker as left: a later
pass looks at it if that has ended. None of them counts as clean, neither by itself nor in a merge.

**Early recordings that are closed.** One without that hold loses the deleted
lines like every neighbour and gets a title from its own first words, but no notes are owed: a notes pass skips a closed
recording, so an owed one would leave it without a summary when Support opens it.

**What a rewrite does.** It writes the title and summary without sending webhooks, notifications or exports,
or creating tasks or memories. The owner's title, summary, tasks and events stay as they are. A conversation
that never had notes gets its first ones as usual, and a pass that was owed before the deletion makes what it always
makes.

**Time.** The delete request waits at most 2 seconds for this step before the erasure and 1 second after it. The work
goes on in the background for up to 25 seconds, on four threads that nothing else uses. It can wait 20 seconds for one of
them without losing any of its own time, and it keeps none while it waits for a merge. The commit of the deletion lists what is to be looked at on its marker,
and the delayed purge of the same deletion finishes what is still listed, in up to five passes (`NEIGHBOUR_ATTEMPTS`).
What is left after those stays on the marker, and the conversation stays without title and summary. The deleted words are
gone by then, so a conversation that could not be compared with them loses its title, its summary and all its template
results. It gets a new title and summary; the template results are not made again.

A deletion that begins less than two minutes after the end of a conversation can reach into its last line. The change
journal in Go reads no line, so it holds back every change of that conversation until it is clean of the deletion. One
that was compared and keeps everything is therefore marked as clean too, and nothing else of it is written.

A conversation counts as clean only after a comparison. When the words are gone and another device recorded a line at the
same time, nothing can tell whether that line repeats them. The conversation then does not name the deletion as done, and
the marker lists it under `blind`: later passes, a merge and the next deletion do not count it as clean either, and it is
not looked at again. A line said before or after the deleted conversation is no reason for this; the marker keeps the
time of the last deleted line (`last_said`), as one can run past the end.

The builder merges two closed conversations only if both are clean of the same deletions. One that takes over a retired
conversation stays clean only of what that one was clean of too. The builder leaves the trace of its merge on the
conversation that went, so a later merge or deletion follows the marker's list to where those conversations are now. If
that is unknown, or the list is longer than 50, the conversation does not count as clean.

A merge by hand takes over the texts first and the recordings after that. It stops when a text has changed since it was
read. A deletion between the two leaves the source alone and looks for the merged conversation up to three times, three
seconds apart, while it still knows the deleted words. After that the marker keeps it for the purge.

A merge that is taken up again after its worker was lost gets its parts as they are stored, and decodes their lines to
see whether one runs into deleted time. If a part's text is already erased or cannot be read, the part counts as two
minutes longer than its end.

A pass visits no conversation that already names the deletion, and it writes down what is left even when its time is up,
so the next one goes on from there. It follows a conversation that was merged in between to where its lines are now. A
merge by hand leaves no trace of that. Then the pass looks at every conversation around the deletion except those the
marker lists as `compared`, which keep their title, summary and template results. A
delete that is repeated keeps the unmarked lines of the first one: only its marker still knows them. If the first one
could not read the words and the repeated one can, the exact lines take the place of the whole time (`exact`).

**Words that come too late.** The request waits one second for the deleted words. Until they are read, the marker names
the whole time of the deleted conversation. The work in the background reads them again and puts the exact lines there. If
they cannot be read at all, a conversation on the same recording is not shown its part of that time. Its own lines stay
stored.

**Lines without an id.** Only its time can name such a line, so everything said in that time is left out.

**Locked conversations.** They lose the deleted lines like the others. No notes are owed: a notes pass skips a locked
conversation, and it gets them when it is opened later.

**Summaries made while the page is open.** The summary on opening and the live catch-up read the stored transcript
themselves. Both ask the reader's rule before the model is called, and again right before the result is stored. While a
deleted line is still stored, or when that cannot be read, no model is asked and nothing is stored. A conversation that
names such a line is answered on opening as its page is: without title and summary.
Finished notes and a finished live recap are given out as the conversation page would show them.

**Transcripts in parts.** They are not edited here. The conversation names the lines it would have lost, and readers leave
them out together with title and summary.

New fields, none of which holds readable text:

| Field | On | Meaning |
|---|---|---|
| `v3_clean_of_deletions` | conversation | Deletions this step is done with. Beside these the reader shows title and summary. |
| `v3_cleaned_at` | conversation | When it last became clean of one. A save of text that was read before is refused, and the change journal hides what was written until then. |
| `v3_notes_after_erasure` | conversation | Deletions its notes still wait for. `policy.processing_due` is false while it is set. |
| `v3_notes_void_before` | conversation | The content revision at which a deletion invalidated an earlier notes pass. A pass that read an older one stores nothing. |
| `v3_rewrite_was_quiet` | conversation | These notes replace earlier ones. Holds the value `v3_quiet_repair` gets back when they are stored. |
| `v3_beside_unmarked` | conversation | Deleted lines whose recording has no room for a mark, by id. The builder and the readers leave out exactly these lines; title and summary are withheld only while one of them is stored. An entry without ids is the whole time of a deleted conversation whose words nobody could read: readers cut it. |
| `v3_beside_unchecked` | deletion marker | The recordings and the time whose conversations are still to be looked at, the lines without a mark, when the last line ended, later the ids of those left, of those that were compared and of those nobody can compare any more. |
| `v3_notes_beside` | deletion marker | The conversations to wake once the erasure is done. |
| `v3_beside_deleted_spans` | recording | Deleted time on another recording of a neighbour. The outline skips it like `deleted_spans`. Sound and readers ignore it. |
| `v3_deleted_lines` | recording | Deleted lines inside time a neighbour owns: id, time and a keyed hash. The outline skips them. |

The line marks are written in the commit that holds the deletion mark and the cut, and both recording fields belong to
`SOURCE_FENCE_FIELDS`. The rule for the deleted interval (`recording_cuts.py`) is unchanged.

**Room for the marks.** They may use half of the space `conversation_headroom.py` keeps free. A nearly full recording
gets marks with the id alone. Without room for those the conversation is not marked as clean, so its title and summary
stay hidden, and the marker keeps it for another look, within the five passes of the purge.

A line whose recording has no room for a mark is named on the conversation instead, with its id, its time and a keyed
hash (`v3_beside_unmarked`). Every later builder pass and every reader leaves out these lines and no other. Beyond 100
of them the rest are named by their ids alone. One conversation or marker names at most 5,000 lines, with those an
earlier attempt put there. Beyond that the deletion with the most lines is named by its time, from its first to its last
line, and living lines said in it are left out too. A reader withholds title and summary only while a named line is stored,
as an older builder could still store one. The deletion marker keeps the names for a look that comes later, and that
look reaches any conversation in their time, also one a builder pass made in between.

**Readers.** Lists, search, MCP, the Developer API and the shared chat read both marks and follow the same rule as the
conversation page. A search result keeps a title that was written again.

**Go.** The detail read in `apid` follows the rule too (`readmodel/disclosure`, held to Python by `TestPythonAnswers`).
In both a mark that cannot be read hides nothing: the living words must not go with it. A transcript that was not decoded
counts as one that holds a named line.
Release `apid` before the backend: an older one hides the new title and summary and does not know `v3_beside_unmarked`.

**An earlier deletion nearby.** One whose own check is finished is cleaned up together with the new one. One whose check
still has to look at this conversation keeps its own turn, and until then title and summary stay hidden. They also stay
hidden for one that no check ever named, if the conversation has a second recording with a line said at that time: nothing
can tell what it repeats. At most 20 earlier deletions are cleaned up at once.

**Many conversations at one time.** One pass reads up to 500 around a deletion. With more, it changes none and the marker
keeps the whole check for the purge.

**Rolling back.** An older backend hides the new titles again and ignores the new fields. What it writes meanwhile is not
looked at again after the next release.

A failure, unreadable words or a recording without room for the marks count as
`omi_fallback_total{from="rewrite",to="hidden"}`. Under a legal hold nothing is cut and nothing here runs, and each neighbour's own transaction reads the hold again. While a cut is still owed (an accepted
deletion, or a recording without room), this step waits for the cut; a neighbour in deleted time is hidden meanwhile.

**The switch.** `CONVERSATIONS_V3_BESIDE_DELETION` (default on) stops the step in an emergency. The cut and the marker are
written as before, no neighbour is read or changed, and the last purge waits without using up its attempts. What that
costs is in the [runbook](../../runbooks/conversations-v3.md#the-conversations-beside-a-deletion).

There is no backfill. The tests are in `backend/tests/unit/test_conversations_v3_beside_deletion.py`,
`test_conversations_v3_beside_deletion_limits.py`, `test_conversations_v3_uncompared_neighbours.py` and `test_summary_stream_deleted_lines.py` beside it, and
`backend/tests/integration/test_card_delete_atomic_firestore.py`.
