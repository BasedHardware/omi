# The builder makes no conversation from a recording its owner deleted

A deletion writes its marker first and removes the recording's row after that. A pass that already had the recording
could place it into a new conversation in between.

- `commit_projection` now reads the marker of every recording that joins a conversation, in the same transaction that
  writes the conversations. A recording its owner deleted stops the commit with the ordinary `source_changed` conflict.
  This holds for the live builder and for backfill.
- `_set_aside_deleted` then takes that recording out of the builder's work (`v3_owner_deleted`), so the next pass places
  the other recordings, and an earlier recording does not wait for it. It is counted in
  `omi_conversations_v3_set_aside_total{reason="source_deleted"}`. If that write fails, the pass still ends as an
  ordinary race and the next one tries again.
- The row itself stays as it is for the deletion to remove.
- A recording that a merge absorbed also has a marker. Its words live on in the other conversation, so it is not
  affected. A conversation that replaces one with the same recording is not new either.

Cost: one more batch read for a commit that places something new, with one marker for each recording that joins.

No flag or data rewrite. See `tests/unit/test_conversations_v3_deleted_source.py`.
