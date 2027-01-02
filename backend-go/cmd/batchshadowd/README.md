# batchshadowd

`migrate` installs the queue, shadow sink and persistent budget schema.
`serve` runs the leader, queue workers and maintenance. `report` prints the sink's aggregate
JSON to stdout. All three commands require the shadow `DATABASE_URL`. Serve also requires a
Firestore project, matching shadow namespace and a cohort file. Every database URL must
select `batch_shadow`. Remote connections also require TLS.

The cohort is read at startup. An empty cohort or `BATCH_SHADOW_INGEST=false` leaves the
pod healthy and idle for Firestore, while Postgres retention continues. Apply an ingest setting or
cohort change with a pod restart. At startup the daemon checks the database marker installed by
`migrate`, derives removed owners from the dedicated queue's tenant rows and passes them to the
family's previous-cohort cleanup. Removal erases their evidence
and writes a shadow queue tombstone. Health is on `:8080/health`, readiness on `:8080/ready`, and
Prometheus metrics on `:9090/metrics`.

The day and hour caps default to 36,000 and 2,000 Firestore document read reservations.
The daily cap resets at midnight UTC. The hourly cap uses a rolling window rounded up to a
minute. A bounded query reserves its full limit, then returns the unused portion after success.
An empty query counts one. Errors keep their reservation. These are application-level document
read bounds. Firestore billing and SDK transport retries have provider-side accounting.
Every Reader attempt also increments the Firestore call counter with a fixed
`batchshadowd:<op>` caller. The `omi_batch_shadow_external_calls_total` destination counter covers Reader calls,
instrumented Postgres queries and logical operations at the queue boundary. It does
not count each query on the queue's internal connection pool.

| Rule | Test |
| --- | --- |
| The binary has only shadow composition dependencies, no Firestore write path or paid HTTP client path | `TestShadowDependenciesHaveNoWriterOrPaidClient` |
| A forbidden setting blocks all commands even when explicitly empty | `TestForbiddenEnvironmentRefusesEveryCommand` |
| The cohort is capped at 25 and invalid or duplicate entries fail closed | `TestCohortRefusesInvalidDuplicateAndOversizedFiles` |
| Firestore project, database and namespace agree | `TestShadowFirestoreScopeMustMatchTheStage` |
| Postgres always uses the dedicated shadow database, with TLS required outside loopback | `TestDatabaseURLAlwaysRequiresTheDedicatedDatabase` |
| Polling, retention and read caps use validated bounds and ingest defaults on | `TestShadowLimitsFailClosed`, `TestShadowConfigDefaultsAndDisabledIngest` |
| Only one live Postgres session holds leadership, and terminating it stops the leader | `TestAdvisoryLeadershipIsExclusiveAndReleasedWithTheSession`, `TestLeaderWatchFailsAfterPostgresTerminatesTheSession` |
| A shutdown signal stops claims and lets a running handler finish for 20 s, then cancels it and returns its lease with the attempt. Lost leadership ends the grace at once, even when a signal arrives first | `TestShutdownLetsARunningHandlerFinish`, `TestShutdownReturnsTheLeaseOfAHandlerItCancels`, `TestLostLeadershipEndsTheGraceAfterASignal` |
| The budget survives a replacement leader and keeps its hourly limit across the daily reset | `TestReadBudgetSurvivesRestartAndResetsAtUTCMidnight` |
| Health and readiness have distinct meanings, and readiness waits for worker startup | `TestHealthAndReadinessHaveDistinctSemantics`, `TestReadinessWaitsForWorkersToStart` |
| G3 reports only Firestore reads and Postgres, and Reader metrics label the caller | `TestMetricsExposeOnlyShadowDestinationsAndReaderCallers` |
| Migration is repeatable and report returns aggregates | `TestMigrateIsRepeatableAndReportOnlyReturnsAggregates` |
| Cohort reconciliation requires a migration marker and erases removed owners before workers start | `TestCohortReconciliationRequiresMigrationMarker`, `TestRemovedCohortOwnersAreErasedBeforeWorkersStart` |
| The reader meters empty and failed calls, and the next read is stopped at the cap | `TestMeteredReaderCountsEmptyAndFailedCallsAndBlocksTheNextRead` |
| Ingest and observe share one pass budget | `TestIngestAndObserveShareOnePassBudget` |
| A failed budget query spends a work attempt, and a cap hit during recovery schedules the budget retry | `TestBudgetQueryFailureDoesNotRefundTheWorkAttempt`, `TestReconcileKeepsTheBudgetStopCauseAndDelay` |
