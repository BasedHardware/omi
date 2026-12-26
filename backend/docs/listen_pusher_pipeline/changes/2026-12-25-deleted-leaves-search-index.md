# Take a deleted or merged conversation out of the search index, with a retry

Search never showed a deleted conversation, but its title and summary could stay in the Typesense
`conversations` collection. The delete and merge paths made one call after their commit, and a crash or a
Typesense error lost it. The v3 audio purge, the v3 merge and the v3 undo paths never made one.

Each of those commits now also writes a small row that says "look at this conversation again in two minutes"
(`database/search_index_retry.py`, in `conversation_batch_purge_jobs`). The backend's one-minute leader loop reads
the rows that are due (`utils/conversations/search_index_retry.py`) and reads Firestore again before it acts. A
conversation that is gone, marked deleted or merged into another leaves the index. A living one, such as the
survivor of a merge, is written again. A failed read or a Typesense error changes nothing and is retried after 2
minutes, then 4, up to an hour. A legal hold keeps the entry with the row it describes, and is asked again every hour.

An index write now also reads the deletion mark, so it cannot put back a conversation whose row still exists.

`omi_conversation_typesense_index_events_total` gains `retry_settled`, `retry_held` and `retry_failed`.
`omi_conversation_typesense_index_waiting` is the number of rows still owed.

No flag, index or new collection. Entries left behind before this change are not touched: only a new commit
writes a row. The Go writers that delete or merge (`finalizationdocs`, `devtailstore`, `convwritestore`) are not serving and must
write the same row before they do.
See `tests/unit/test_search_index_retry.py`.
