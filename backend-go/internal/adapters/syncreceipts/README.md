# syncreceipts: the receipt long poll on Redis

Implements `synchttp.ReceiptWaiter` for `POST /v2/sync-local-files/receipts/wait`, matching
Python's `_wait_for_sync_receipts` (`backend/routers/sync.py`). It reads the worker's completion
notes (`sync_receipt_done:{uid}:{job}`) and channel (`sync_receipt_ready:{uid}`) from
`backend/database/sync_jobs.py`, with the stage prefix outside prod. Redis only wakes the wait:
the unit rereads each named job's status and rechecks deletion before it answers.

`Hub` holds the instance's one Redis subscription: a single `PSUBSCRIBE` on
`[stage:]sync_receipt_ready:*` fans each wake out to the open waits of that owner. An open wait
holds no connection and no goroutine of its own, only a hub entry, about 4 KiB of heap
measured at 300 waits. It also borrows a pooled connection for one `MGET` at the start. While
the hub is not subscribed, a new wait is the transport fallback. When its connection drops,
every open wait is, because a wake may have been lost.

`cmd/apid` constructs it for the focused `synchttp-receipts-wait` unit and passes the
instance's drain signal. The worker and API share these receipt operations.

* `Lookup`, the read half of `SyncProcessor`: a `bp_go_<64 hex>` handle reads the Go Batch
  session status through the injected `Session` read (workerd's session-status query, wired
  by `cmd/apid`); every other handle is not found, so the unit reads its `sync_http_jobs`
  receipt or names it in `fallback`. It never admits, releases, finalizes a stale legacy job
  or restarts a durable Python poll.
* `Publish` writes the one-hour note before publishing the job ID. Workerd checks the
  same owner rule as apid and rechecks the whole upload after commit. Transcript results
  wait for publication. See `TestSettleWakesOnlyCommittedTerminalUploads` and
  `TestSessionPublicationAndSummaryOnPostgresAndFirestore` in cmd/workerd.
* `Poller` covers missed hints and older workers. One loop per instance checks up to
  128 distinct owner/handle pairs per `sessionstore.Store.Finished` call, in sequence
  with a 5 s timeout per call and a shared 10 s deadline. A failed read ends the pass.
  The pause starts at 2 s, doubles on consecutive failures up to 30 s and resets on
  success. The next pass starts at the first unchecked pair and wraps around. A woken handle is then
  reread with the tenant-scoped status read.
* `Gate`, Python's `reliability_experiments.enabled` for `receipt_long_poll`: the flag
  store's rule, `rules.Evaluate` with no platform and the PostHog SHA-1 bucket.

## Rules and the test for each

| Rule | Test |
| --- | --- |
| Register with the hub, then read notes: a job that finished before the wait answers at once, with the stage prefix | `TestANoteLeftBeforeTheWaitAnswersAtOnce` |
| A published completion of a named job wakes the wait; other jobs and owners do not | `TestAPublishedCompletionWakesTheWait` |
| The 20 s window, an instance drain or a disconnect answers nothing | `TestNothingFinishedAnswersEmptyAtTheWindowDrainOrDisconnect` |
| A hub that cannot subscribe (closed or silent Redis) is `ErrTransportDown`, so every job falls back to the status poll | `TestRedisDownIsTheTransportFallback` |
| A wait open when the hub loses its subscription falls back | `TestALostHubSubscriptionSendsOpenWaitsToThePoll` |
| 300 open waits share one subscription connection (client capped at one subscription and four call connections; no owner channel subscribed) | `TestOpenWaitsShareOneSubscriptionConnection` |
| A waiter built without Redis, a hub or a clock answers 503 instead of panicking | `TestAnIncompleteWaiterIsUnavailableNotAPanic` |
| A Go Batch session handle reads its session status; an absent session, any other handle or a legacy job is not found; a read failure or mismatched status is unavailable; writes are refused | `TestLookupReadsOnlyGoBatchSessions` |
| The rollout bucket is Python's SHA-1 formula | `TestRolloutBucketMatchesPython` |
| The gate evaluates the account's rule as `omi_flags.evaluate` does with no platform | `TestGateEvaluatesTheAccountsRule` |
| One read covers a small batch; nothing is read while idle; a new wait wakes an idle poller; each waiter gets only its own finished handles | `TestPollerBatchesEveryWaiterIntoOneReadPerTick` |
| A failed batch retains earlier wakes, pauses for 2 s and resumes at the tail | `TestPollerBoundsReadsAndResumesAfterError` |
| A stalled read times out after 5 s, retries back off until success and shutdown cancels an active read | `TestPollerTimeoutBackoffAndShutdown` |
| Batches in a pass share a 10 s deadline | `TestPollerSharesDeadlineAcrossBatches` |
| A session settled during the wait answers with workerd's status before the window ends | `checkSessionReceipt` in `cmd/apid` `TestCombinedHTTP` |
