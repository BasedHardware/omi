# The builder makes no conversation from a recording its owner deleted

A deletion writes its marker first and removes the recording's row after that. A builder pass that already had the
recording could place it into a new conversation in between.

- `commit_projection` now reads the markers of the recordings that no conversation has yet, in the same transaction that
  writes the conversations. A recording its owner deleted stops the commit with the ordinary `source_changed` conflict.
- `_set_aside_deleted` then takes that recording out of the builder's work (`v3_owner_deleted`), so the next pass places
  the other recordings. It is counted in `omi_conversations_v3_set_aside_total{reason="source_deleted"}`.
- The row itself stays as it is for the deletion to remove.
- A recording that a merge absorbed also has a marker. Its words live on in the other conversation, so it is not
  affected. Neither is a recording that a conversation already has.

Cost: one marker for each recording that joins a conversation for the first time, in the same batch read as before.

No flag or data rewrite. See `tests/unit/test_conversations_v3_deleted_source.py`.
