# Request: the account wipe covers every Go-written per-tenant store

To: the coordinating thread (owner of `backend/services/users/account_deletion.py` and `backend/database/user_data_deletion.py`),
and the owner of the search-index intent consumer (`conversations-write/requests/search-index-convergence.md`).
From: `gp-28-account-lifecycle`. Blocks: `gp-22` slice 1 routes that write search intents (R1, R4, R5), and slice 3 (R12).
Rev 3 adds the Pipeline goal owner's ruling (`SCA-8321`, 2026-12-11T06:22Z): the item 2 crash recovery and item 5.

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
   **Crash recovery** (DESIGN §2 G3.2): if the consumer dies after the external upsert and before this post-check, the retry cannot
   rely on the intent document, which wipe step 14 may already have purged. The consumer therefore runs from an at-least-once
   delivery outside the tenant's Firestore stores (Cloud Task, Pub/Sub or equivalent), acked only after the post-check. The payload
   carries `uid`, `conversation_id` and the deterministic external keys it may write. A retry reads the marker first and, if it
   blocks (`completed` blocks forever), deletes those keys and acks without upserting. Exhausted deliveries dead-letter with their
   payload and run the same delete. Test: DESIGN §7 case 16, `…-crash-before-postcheck`.
3. **Dream `Stage` stores.** Every top-level store Go's Dream `Stage` writes is bound by the same rule as item 1 or item 2; there is
   no carve-out (DESIGN §2 G2.2, G3.1). Ratification is contingent on the tracked private prerequisite `SCA-8351` item 1.
   Test: DESIGN §7 case 6 finds no uid-keyed document in those stores. The prerequisite closes on `SCA-8351` only with that
   emulator readback.
4. **Rule for later stores.** Any future Go-written per-tenant top-level store ships with item 1 (a uid purge in the wipe) or item 2
   (self-erasing on a blocked marker), named in its design. The unit that introduces the store owns adding it.
5. **Erasure runner honours the authoritative marker (before Go mounts R12).** A test proves the Python erasure runner finishes
   `held` when the authoritative data-plane marker blocks, including when its default Firestore client points elsewhere.
   Context is private: see `SCA-8351`. Test: DESIGN §7 case 20.

## Why

The `Fenced` transaction stops Go from writing these documents once the marker blocks. It cannot erase documents written before the marker.
Without item 1 they outlive a completed wipe. Without item 2, a consumer that read the row before the marker can upsert after the wipe's
Typesense purge (step 15).
