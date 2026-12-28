# Source-aware card lists

[Accepted conversation erasure](../conversation-lifecycle.md#accepted-conversation-erasure) marks
linked recordings and cards with `v3_list_review`. Publishers retain the mark. When a mark
cannot commit alongside erasure, the batch purge job retries each document independently.
Home, folders, owner search, the task filter and the speaker picker check marked cards in batches.
See the [loopback cases](../../../tests/integration/test_card_list_review.py).

The source decision also publishes membership when a listed source becomes eligible later.
A separate review row on the source schedule retains failed updates across older purge consumers.
It shares the five-check dispatch allowance and does not enter the source age census.
After a rollback, pending marks may wait up to six hours once the new workers resume.

Recent changes and Undo check marked cards against their current recordings. One read
allowance covers all marked cards in the request. Only changes that depend on a card
that cannot be shown whole are withheld. Compact Home and attention omit marked headings.
