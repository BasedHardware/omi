# A word without a length no longer brings a deleted conversation back

Deleting a conversation writes its interval to the `deleted_spans` of its recordings, and the builder leaves out
every line that overlaps it. The test was strict on both edges. Recognizers give some single words the same start
and end, so a deleted conversation that began or ended with such a word left that word behind:

- The first word planned a new card. A card's id comes from its start, so it was the deleted conversation's own id.
  The commit refuses an id that has a deletion marker (`target_deleted`), on every pass, and the account got no new
  cards from then on.
- The last word came back as a card of its own.

`outline._deleted` now also takes a line that has no length and lies on an edge of the interval, and a line that
starts at an interval without a length. Stored times of one word can differ by a microsecond, so an edge is one
millisecond wide. Lines before and after the interval stay.

Accounts that were stopped by this start again by themselves on their next pass. Their waiting recordings then become
cards, so this must be released after `2026-12-25-v3-quiet-late-cards.md`. No switch; revert to undo. Watch
`omi_conversations_v3_blocked_total{reason="target_deleted"}`.

Checked by `tests/unit/test_conversations_v3_deleted_edges.py`: the real builder makes a card, the person deletes it,
and the next pass has to commit the rest without it.
