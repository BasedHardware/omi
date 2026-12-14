# syncreceipts: the receipt long poll on Redis

Implements `synchttp.ReceiptWaiter` for `POST /v2/sync-local-files/receipts/wait`, matching
Python's `_wait_for_sync_receipts` (`backend/routers/sync.py`). It reads the worker's completion
notes (`sync_receipt_done:{uid}:{job}`) and channel (`sync_receipt_ready:{uid}`) from
`backend/database/sync_jobs.py`, with the stage prefix outside prod. Redis only wakes the wait:
the unit rereads each named job's status and rechecks deletion before it answers.

`cmd/apid` constructs it for the focused `synchttp-receipts-wait` unit and passes the
instance's drain signal. The package also holds that unit's two other read-only ports:

* `Lookup`, the read half of `SyncProcessor`: a `bp_go_<64 hex>` handle reads the Go Batch
  session status through the injected `Session` read (workerd's session-status query, wired
  by `cmd/apid`); every other handle is not found, so the unit reads its `sync_http_jobs`
  receipt or names it in `fallback`. It never admits, releases, finalizes a stale legacy job
  or restarts a durable Python poll.
* `Gate`, Python's `reliability_experiments.enabled` for `receipt_long_poll`: the flag
  store's rule, `rules.Evaluate` with no platform and the PostHog SHA-1 bucket.

## Rules and the test for each

| Rule | Test |
| --- | --- |
| Subscribe, then read notes: a job that finished before the wait answers at once, with the stage prefix | `TestANoteLeftBeforeTheWaitAnswersAtOnce` |
| A published completion of a named job wakes the wait; other jobs and owners do not | `TestAPublishedCompletionWakesTheWait` |
| The 20 s window, an instance drain or a disconnect answers nothing | `TestNothingFinishedAnswersEmptyAtTheWindowDrainOrDisconnect` |
| A Redis transport failure is `ErrTransportDown`, so every job falls back to the status poll | `TestRedisDownIsTheTransportFallback` |
| No subscription confirmation within 3 s is a 503, not the fallback | `TestAMissingSubscriptionConfirmationIsUnavailable` |
| A waiter built without Redis or a clock answers 503 instead of panicking | `TestAnIncompleteWaiterIsUnavailableNotAPanic` |
| A Go Batch session handle reads its session status; an absent session, any other handle or a legacy job is not found; a read failure or mismatched status is unavailable; writes are refused | `TestLookupReadsOnlyGoBatchSessions` |
| The rollout bucket is Python's SHA-1 formula | `TestRolloutBucketMatchesPython` |
| The gate evaluates the account's rule as `omi_flags.evaluate` does with no platform | `TestGateEvaluatesTheAccountsRule` |
