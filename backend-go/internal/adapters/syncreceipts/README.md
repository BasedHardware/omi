# syncreceipts: the receipt long poll on Redis

Implements `synchttp.ReceiptWaiter` for `POST /v2/sync-local-files/receipts/wait`, matching
Python's `_wait_for_sync_receipts` (`backend/routers/sync.py`). It reads the worker's completion
notes (`sync_receipt_done:{uid}:{job}`) and channel (`sync_receipt_ready:{uid}`) from
`backend/database/sync_jobs.py`, with the stage prefix outside prod. Redis only wakes the wait:
the unit rereads each named job's status and rechecks deletion before it answers.

Dark: no binary constructs it. The composition root passes the instance's drain signal.

## Rules and the test for each

| Rule | Test |
| --- | --- |
| Subscribe, then read notes: a job that finished before the wait answers at once, with the stage prefix | `TestANoteLeftBeforeTheWaitAnswersAtOnce` |
| A published completion of a named job wakes the wait; other jobs and owners do not | `TestAPublishedCompletionWakesTheWait` |
| The 20 s window, an instance drain or a disconnect answers nothing | `TestNothingFinishedAnswersEmptyAtTheWindowDrainOrDisconnect` |
| A Redis transport failure is `ErrTransportDown`, so every job falls back to the status poll | `TestRedisDownIsTheTransportFallback` |
| No subscription confirmation within 3 s is a 503, not the fallback | `TestAMissingSubscriptionConfirmationIsUnavailable` |
| A waiter built without Redis or a clock answers 503 instead of panicking | `TestAnIncompleteWaiterIsUnavailableNotAPanic` |
