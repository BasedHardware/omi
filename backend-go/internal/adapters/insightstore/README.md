# Insights Firestore adapter

- Advice CRUD, pagination, malformed rows, and cross-tenant isolation are covered by `TestAdviceHTTP` and `TestAdviceBatchAndOffset`.
- Wrapped response shaping and fixed error text are covered by `TestWrappedHTTP`.
- Canonical pagination, stale cursors, legacy citation authority, and deletion are covered by `TestCanonicalGraphHTTP` and `TestLegacyGraphAndDelete`.
- The Firestore deletion fence is covered by `TestStoreDeletionFence`.
- Python cursor bytes and the two stored assertion schemas are covered by `TestPythonGraphCursor` and `TestStoredGraphAssertions`.
- The canonical page answers as Python does, with no scan cap (a page past 5,000 scanned rows included), and bills no more reads than Python except the deletion fence's one on answers that stop at the head: `TestCanonicalGraphReplay` replays `testdata/canonical.json`, recorded by `scripts/parity/kg_canonical_oracle.py`.

TestKnowledgeGraphPython replays the HTTP shell for both reads and deletion.
Use the knowledge-graph archive as described in internal/api/memories/README.md.
Delete node batches before edge batches. Each fenced batch rechecks graph
authority. Canonical reads already include the deletion marker in the head
snapshot. The earlier admission gate precedes the per-user rate limit and
cannot share that snapshot under the current shell contract.
