# Review and workflow transactions

Run from backend-go with `./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 ./internal/adapters/reviewworktailstore`.

| Rule | Test |
| --- | --- |
| Reject stale generation, cross-owner access and deleting accounts | `TestTenantFences` |
| Deduplicate promotion and retire legacy rows | `TestStaging` |
| Accept once, verify summary evidence and drain outbox | `TestCandidateLifecycle` |
| Replay intents and imports with matching content | `TestWorkflows` |
| Offer by version and enforce the daily budget | `TestReviewAnswers` |
| Serialize competing answers | `TestOpenLoopRace` |
| Guard journal targets and project owner entities | `TestJournalAndEntities` |
| Isolate Redis jobs and pin attention retries | `TestPendingAndRetry` |
| Preserve abandoned attempts | `TestLeaseTakeover` |
| Coalesce pending evidence and replay linked summary decisions | `TestClaimAndSummaryReplay` |
| Prevent stale completion after lease replacement | `TestLateWorkerCannotCompleteReplacement` |
| Enforce default-off gates and nested input validation | `TestFeatureGatesAndBodyBounds` |
| Suppress represented jobs and duplicate recordings | `TestOwnerSyncProjection` |
| Delegate specialized reversals to the owning journal | `TestSpecialJournal` |
