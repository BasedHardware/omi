# Keep a conversation whole through merges

Found by checking every order of events in a conversation's life. See the
[redirect contract](../conversation-lifecycle.md) and the [sync contract](../sync-and-recovery.md).

- A manually merged conversation now always leaves an empty redirect, as an automatic merge does. Only sources that Go
  Batch had written to kept one. For any other source, Go refused late words for ever, and Python made a second
  conversation of them. Deleting the merged conversation now deletes and marks those sources too. A v3 card still leaves
  none, because its words belong to its recording.
- Merging a merged conversation again no longer marks its earlier sources as deleted by their owner. That mark told the
  phone to drop audio it still held, although the words' conversation was visible.
- Speech that arrives after a merge has copied a conversation's words, and before the merge replaces that conversation,
  now goes to a conversation of its own. Go Batch and phone uploads used to write it into the row about to be emptied.
