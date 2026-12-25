# A delete and its hidden row are one commit

`record_deletion` (`database/conversation_tombstones.py`) commits the tombstone, `deleted: true` on the row and the
purge obligations in one transaction, as `accept_deletion` does. The Go delete does the same for every outcome. A
delete that stops at any later step leaves a hidden row, and repeating the delete finishes the cleanup, on the
Developer API too. The claim that erases a closed recording hides each retained merge donor with that donor's
tombstone. A delete outside `defer_batch_purges` reads two documents in its transaction, the row and the tombstone.

A row at Firestore's size ceiling has no room for the flag. Its delete drops `structured` and an inline transcript in
the same commit; the delete erases both next anyway. The Go delete does this too, except when a hold or a deferred
erasure keeps the content.

The smart merge (`database/smart_merge.py`) reads the tombstones of both rows inside its write transaction and keeps
the rows separate when either exists, as the Go merge does. That is two document reads per merge attempt.

## Scripts

`scripts/hide_deleted_conversations.py` sets the flag on rows that have a tombstone and no flag. It counts only by
default, hides with `--apply`, resumes from `--checkpoint`, prints no IDs and erases nothing. It also sets
`erase_owed: true` on the tombstone in the same commit. A recording that started after its tombstone is hidden and counted
`hidden_newer`, without `erase_owed`. `scripts/complete_half_deleted_conversations.py` only counts, and reports the
marked rows as `conversation_erase_owed`.

Run it once every service that deletes conversations serves this change, then repeat the dry run until `to_hide` and
`too_large` are both 0. Readers keep their tombstone lookup. Removing one also needs creates that check the tombstone,
because a create for a deleted ID can still add a row without the flag.
