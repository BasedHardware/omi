# Make progress past deleted results in Python ordered merge

A ready job for a deleted conversation can fail write authorization before purge
removes it. Repeated merge wakes then encounter the same job. After a typed
conversation deletion and any existing fresh probe, retry once in a new transaction.
Read at most nine pending rows in capture order. Recheck the owner and the exact
primary target of every skipped ready row. If the first live successor is backlog, read up to 32 more rows in that
transaction and give the first fresh row priority. Unresolved fresh order stops
the retry. Apply the normal engine, sibling, provider, depth, result and
write-authority checks.
Leave the deleted rows pending for purge. No new receipts or changes to erasure.

Count successful advances with the existing batch_merge event and
outcome=past_deleted_head. A longer deleted prefix, an unready row or another
privacy refusal can still block progress. Roll back the worker image to restore
the previous selection behavior. No migration or queue repair is needed.

Proof lives in backend/tests/unit/test_batch_pipeline_merge_deleted_head.py and
backend/tests/integration/test_batch_pipeline_deletion_firestore.py.
