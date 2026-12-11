# Request: the account wipe covers every Go-written per-tenant store

To: the coordinating thread (owner of `backend/services/users/account_deletion.py` and `backend/database/user_data_deletion.py`),
and the owner of the search-index intent consumer (`conversations-write/requests/search-index-convergence.md`).
From: `gp-28-account-lifecycle`. Blocks: `gp-22` slice 1 routes that write search intents (R1, R4, R5), and slice 3 (R12).

## What

The account wipe erases top-level stores by uid only when it knows them (`purge_user_subtree`,
`backend/database/user_data_deletion.py:113-196`). `gp-22` adds a new top-level per-tenant store,
`conversation_search_index_jobs/{sha256("search-index\0"+uid+"\0"+conversation_id)[:40]}` (fields `uid`, `conversation_id`,
`requested_revision`, `requested_at`, `due_at`). Its consumer writes Typesense, outside Firestore.

## Ask

1. **Wipe.** `purge_user_subtree` deletes `conversation_search_index_jobs where uid == <uid>` in pages, as it does the finalization jobs
   (`:42-65`), and the deletion is repeated on a rootless retry. Test: `al-wipe-crash-at-<step>` (DESIGN §7 case 6) finds no such document.
2. **Consumer, check-after-write.** After its Typesense write, the consumer reads `account_deletions/{uid}` with `fresh=True`
   (`backend/database/account_deletion_marker.py:79-93`). If the marker blocks, it deletes the uid's documents it just wrote and
   completes the job. For a row with `deleted=true` it runs delete-only. Test: DESIGN §7 case 16.
3. **Dream `Stage` stores.** Every top-level store Go's Dream `Stage` writes is bound by the same rule as item 1 or item 2; there is
   no carve-out (DESIGN §2 G2.2, G3.1). Ratification is contingent on the tracked private prerequisite `SCA-8351` item 1.
   Test: DESIGN §7 case 6 finds no uid-keyed document in those stores.
4. **Rule for later stores.** Any future Go-written per-tenant top-level store ships with item 1 (a uid purge in the wipe) or item 2
   (self-erasing on a blocked marker), named in its design. The unit that introduces the store owns adding it.

## Why

The `Fenced` transaction stops Go from writing these documents once the marker blocks. It cannot erase documents written before the marker.
Without item 1 they outlive a completed wipe. Without item 2, a consumer that read the row before the marker can upsert after the wipe's
Typesense purge (step 15).
