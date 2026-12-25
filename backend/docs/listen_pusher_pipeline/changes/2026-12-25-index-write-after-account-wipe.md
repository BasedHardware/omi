# Take out an index entry whose conversation went away during the write

An index write reads the conversation, then sends it to Typesense. An account wipe could erase the row and purge
the index between those two steps, and the write then put the entry back for an erased account.

A write now reads the conversation once more after it lands and removes the entry when the row is gone
(`utils/conversations/typesense_index.py`, `_upsert_entry`). The wipe erases the rows before it purges the index,
so an entry that lands after the purge finds no row, and one that lands before it is purged. The retry loop asks
the legal hold first, as for any removal. Cost: one more Firestore read per index write of a living conversation.
See `tests/unit/test_search_index_retry.py`.
