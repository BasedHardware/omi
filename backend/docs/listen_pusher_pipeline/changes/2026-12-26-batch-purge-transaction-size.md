# Oversized conversation batch purges

The batch purge consumer now shrinks rejected Firestore transactions. A shared
scan hands back each member with a discovery cursor so it cannot immediately
re-form the same group. Segment records commit before the page cursor. Delayed
batches can admit fewer members and settle completed members in smaller groups.

An indivisible transaction that still exceeds the limit leaves an unscheduled
obligation with `last_outcome=transaction_too_big`. This is a terminal failure
requiring investigation. It never counts as erasure. The tombstone, segment
journal and any sealed delayed membership remain in place. See the
[operator and rollback notes](../../runbooks/conversation-purge-coalescing.md#transaction-size-rejections).

No new switch or index is required. Synthetic coverage lives in
`tests/unit/test_conversation_purge_oversize.py`. After approved rollout,
compare handler failures, terminal outcomes and pending age over 24 hours.
