# Speech that arrives while a merge empties its sources

A manual merge copies its sources, writes the merged conversation, then seals the sources
(`transcript_corrections_moved_to`) before it removes them. Speech that reached a sealed source was
written there and removed with it. Python sync assignment and Go live publication now treat a sealed
source as already merged: Python writes the words to the merged conversation, and Go opens a
successor for them, as both did once the source had gone. An upload that replaces a recording's own
row still waits for the merge, then retries.

Workers from before this change can still write to a sealed source until they have drained.
