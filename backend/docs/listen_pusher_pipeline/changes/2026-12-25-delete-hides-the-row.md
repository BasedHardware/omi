# A delete hides its conversation in one transaction

`record_deletion` (`database/conversation_tombstones.py`) now commits the tombstone, `deleted: true` on the row and the
purge obligations together, as `accept_deletion` already did. It has one transactional path. A delete that stops at
any later step leaves a hidden row, and repeating the delete finishes the cleanup, on the Developer API too.

A deleted ID stays deleted. `create_if_absent` and the create branch of `upsert_conversation_with_lifecycle` read the
tombstone inside their transaction and add no row when it exists. This costs one document read per create.

A row at Firestore's size ceiling has no room for the flag. Its delete drops `structured` and an inline transcript in
the same commit; the delete erases both next anyway.

The claim that erases a closed recording hides each retained merge donor with that donor's tombstone too.
