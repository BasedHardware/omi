# A word without a length no longer brings a deleted conversation back

Deleting a conversation writes its interval to the `deleted_spans` of its recordings, and the builder leaves out
every line that overlaps it. The test was strict on both edges. Recognizers give some single words the same start
and end, so a deleted conversation that began or ended with such a word left that word behind:

- The first word planned a new card. A card's id comes from its start, so it was the deleted conversation's own id.
  The commit refuses an id that has a deletion marker (`target_deleted`), on every pass. When one waiting recording
  alone feeds that card, it is set aside after five attempts and the rest goes on. When no such recording can be
  named, the account stays stopped.
- The last word came back as a card of its own.

`outline._deleted` now also takes a line that has no length and lies on an edge of the interval, and a line that
starts at an interval without a length. An edge is one millisecond wide, as a margin for times that were stored and
read back. Lines before and after the interval stay.

Accounts that were stopped by this start again by themselves within an hour, a recording that was set aside up to a
day later. Their waiting recordings then become cards, so this must be released after
`2026-12-25-v3-quiet-late-cards.md`. Watch `omi_conversations_v3_blocked_total{reason="target_deleted"}`.

`CONVERSATIONS_V3_DELETED_EDGE_EXCEPT` names the owners for whom this stays off: their full `sha256(uid)`, by comma, or
`none`. This repository is public, so the list lives only in the Secret Manager secret of the same name, pinned to one
version on every loader. The rule acts for an owner only when the list is there, every entry has the right shape and
the owner is not on it. A list that is missing or did not arrive whole turns the rule off for everybody. To undo the
change, pin a version that holds `off`.

Checked by `tests/unit/test_conversations_v3_deleted_edges.py`: the real builder makes a card, the person deletes it,
and the next pass has to commit the rest without it.
