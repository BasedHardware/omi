# Go sessions follow merged conversations

A merge marks the absorbed conversation deleted and moves its words to another conversation. Go
sessions now treat that as a merge, not as a deletion.

- **Inferred cleanup (workerd).** Before an inferred cleanup runs, workerd follows `sync_merged_into`. If
  the surviving conversation is live, workerd removes the cleanup row and keeps the session's SQL rows.
  The row does not wait or retry. If the surviving conversation is missing, deleted or tombstoned,
  cleanup runs as before.
- **Unbound sessions (workerd).** A session that names a merged recording gets its own conversation. A
  session that had matched a merged recording by device queues no cleanup.
- **Manual merge (backend).** A source with a Go session (`sync_batch_session_id`) is replaced by a
  redirect without content, in the same shape automatic merges leave. The merged conversation lists it
  in `sync_merged_from`. No cleanup notice is written. Sources without a Go session are removed as before.
- **Real deletions.** Deleting the surviving conversation notifies workerd for every ID in
  `sync_merged_from`, so the absorbed part goes too. Account deletion is unchanged. A source its owner
  deletes while the merge runs is still cleaned up.

Words that reach a merged conversation late are covered in
[Go sessions start a new conversation](2026-12-22-go-session-successor.md).

Rollout: no flag and no migration. Backend and workerd can deploy in either order. A merge handled by an
older backend still writes a cleanup notice, so both must be live before Go Batch takes traffic.

Tests: `backend-go/cmd/workerd/session_merged_test.go`, `backend/tests/unit/test_go_merge_redirect.py`.
