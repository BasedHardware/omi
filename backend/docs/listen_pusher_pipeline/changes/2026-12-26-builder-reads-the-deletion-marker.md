# The builder makes no conversation from a recording its owner deleted

- `commit_projection` now reads the marker of every recording that joins a conversation, in the same transaction that
  writes the conversations. A recording its owner deleted stops the commit with the ordinary `source_changed` conflict.
  This holds for the live builder and for backfill.
- `_set_aside_deleted` then takes that recording out of the builder's work (`v3_owner_deleted`), so the next pass places
  the other recordings, and an earlier recording does not wait for it. It is counted in
  `omi_conversations_v3_set_aside_total{reason="source_deleted"}`. If that write fails, the pass still ends as an
  ordinary race and the next one tries again (`outcome="left"`). Each attempt reads the account deletion marker
  within the write transaction and stops without a write if it blocks access.
- The flag replaces the queue timestamp, even if null. A later pass never puts that field back on a parked row.
  A source without that field and within 128 bytes of the document limit uses its existing marker instead. Its loader
  reads the marker by ID before decoding and sets the flag in memory only. A queue-only change does not stamp
  a new Home version. A mixed update still invalidates Home.
- A redirect on the marker or the source distinguishes a merge. A bare marker cannot distinguish an interrupted
  merge from a deletion and blocks new use. Only the successor inherits a donor's recordings. With no explicit
  successor, the old copy must be removed in the same transaction and only one new conversation may take its place.
  The same transaction checks the deletion marker of each copy it removes. A marked copy cannot pass on a recording.
  A parked donor linked to an existing copy stops the backfill partition before it can retire the copy.
- A live re-derive keeps the conversation of a recording that was set aside as it is.

Cost: one more batch read for a commit that places something new, with one marker for each recording that joins.

No flag or data rewrite. See `tests/unit/test_conversations_v3_deleted_source.py`.
