# The builder checks deletion markers before skipping unchanged writes

The [projection commit](../conversations-v3.md#day-pagination-and-reconcile-reads) keeps its default behavior for every account.
The unused experiment that limited checks to written rows has been removed. Each transaction
checks every planned ID along with patched and retiring IDs before it skips unchanged writes.

If a deletion marker exists for an unchanged neighbor whose claims are still held, the pass
refuses the update with `target_deleted`. A confirmed deletion fed by pending recordings still
uses the existing omission path. Neither case rewrites the deleted conversation.

The strict transaction tests in `tests/unit/test_conversations_v3_fewer_requests.py` cover new,
changed, unchanged and multipart rows. The Firestore proof in
`tests/integration/test_conversations_v3_fewer_requests_firestore.py` compares the stored revisions
and neighboring speech with the remaining experiments on and off.
