# pipelinehttpstore

| Rule | Test |
|---|---|
| Route handlers use real Firestore and Redis with isolated external effects | TestLiveRoutes |
| No-op revisions, conflict receipts and replays survive subsequent edits | TestReceipts |
| Locked or deleted parents do not reveal links and cursors bind the query | TestPresenceAndCursor |
| Rotated outbox tokens fence stale workers | TestOutboxFence |
| Redis locks, owner custody, generations and epochs agree | TestFinalizationFences |
| Marker changes prevent settlement | TestDeletionDuringDelivery |
| Completion requires admission and exact replay | TestCompleteFence |
| Retry and exhaustion responses differ by route | TestRetryPolicies |
| V3 task claims and backfill partitions exclude concurrent execution | TestNamedTaskAndBackfill |
| Two retries converge on one commit revision | TestConcurrentMutation |
| Linked jobs preserve head order and honor privacy | TestQueueAndPrivacy |
| An early delivery rotates its token and redispatches | TestAgeAndWake |
| Fresh demotion preserves identity and a first-week exception | TestFreshQueue |
| Missing price and reservation authorities fail closed | TestComputePolicy |
