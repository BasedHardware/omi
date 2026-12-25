# Keep a conversation whole through merges

Found by checking every order of events in a conversation's life with an
[exact model](../../conversation_life_model/README.md). See the
[redirect contract](../conversation-lifecycle.md) and the [sync contract](../sync-and-recovery.md).

- A manually merged conversation now always leaves an empty redirect, as an automatic merge does. Only sources that Go
  Batch had written to kept one. For any other source, Go refused late words for ever, and Python made a second
  conversation of them. Deleting the merged conversation now deletes and marks those sources too. A v3 card still leaves
  none, because its words belong to its recording.
- Merging a merged conversation again no longer marks its earlier sources as deleted by their owner. That mark told the
  phone to drop audio it still held, although the words' conversation was visible.
- Speech that arrives after a merge has copied a conversation's words, and before the merge replaces that conversation,
  now goes to a conversation of its own. Go Batch and phone uploads used to write it into the row about to be emptied.
- A manual merge now keeps what a person set on a source: the first title, every typed summary (below the merged notes),
  a star, and the first chosen folder. They are taken over in the commit that empties the source, so an edit made while
  the merge runs is kept too. An edit of the merged conversation itself wins.
- A manual merge moves its sources' tasks to the merged conversation as they are. It used to delete them and extract new
  ones: finished tasks came back open, deleted ones came back, typed ones vanished, and without a rewrite of the notes all
  of them vanished. Tasks are now extracted during a merge only when no source ever had notes, for example when two
  hidden fragments become one conversation.
- Rewriting a conversation's notes (reprocess, a template, a recovery run) leaves alone the tasks a person finished,
  cancelled, typed or edited. It used to replace every task, so finished ones came back open and typed or edited ones were
  lost. New tasks that say the same as a kept one are dropped, and a finished task stays ticked in the rewritten notes.
  A task that a person finishes, edits or deletes while the rewrite runs is respected too.
- Deleting a conversation while its notes are being rewritten no longer leaves tasks or memories behind. A reprocess, a
  first open and a merge wrote them without looking, seconds or minutes after the delete had removed the earlier ones. The
  writes now read the deletion mark in their own transaction. Tasks the person typed are not affected.
- A manual merge whose notes could not be written shows its first words as a title and owes its notes, so the ordinary
  summary repair writes them. It used to end without a title or notes, and nothing looked for it again. A merged v3 card
  whose notes pass could not begin goes back to the v3 sweep. It used to say "writing" for ever.
- Deleting while a manual merge runs has one answer. A source deleted before the merge takes its words stops the merge.
  Once the merge has them, the delete answers 409 and the app tries again; it used to say "deleted" while the words stayed
  in the merged conversation. Deleting the merged conversation during the cleanup now also marks the sources that the
  cleanup had not reached, so late audio of a deleted conversation no longer brings a new one.
- The first notes of a conversation now enroll their tasks in its `action_item_refresh` receipt, which only the second
  notes used to do. So a task that a person deletes or rewords no longer comes back in its first words when late speech
  or a reprocess brings new notes. A manual merge gives the merged conversation the receipts of its sources. Tasks made
  before this change are enrolled by the next notes, as before.
- The merged conversation shows in the list while its notes are written, before the merge has its sources' words for
  good. Deleting it then also answers 409. It used to say "deleted", and the merge then gave both sources back.
