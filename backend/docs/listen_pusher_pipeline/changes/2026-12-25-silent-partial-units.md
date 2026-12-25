# A silent unit of a partial record never changes text

A partial record lands in units, and every unit only fills empty time in the recording's conversation. Units with
words already followed that rule (`preserve_existing`). A silent unit did not:

- It replaced the whole of its own stretch, so text that was already there was removed. It now passes
  `preserve_existing` as well (`utils/batch_pipeline/projection.py:assign_record_silence`).
- Beside a full conversation it asked for a rollover although it has nothing to store, and the unit was held. It now
  settles on the full conversation without a rollover (`utils/sync/assignment.py:assign_in_transaction`).

Readers wait for a recording's first projection receipt. If the full conversation has none yet, the silent unit writes
`record_projection_revision` and `record_transcription_empty` and nothing else. After Firestore refused a commit for
size, it writes nothing to the conversation.

Unchanged: a complete record's silent pass still replaces provisional text, a deleted conversation stays deleted, and
a unit whose conversation was merged away stays held.
