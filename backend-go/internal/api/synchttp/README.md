# gp-sync-http

Unit builds the 16 routes specified in [DESIGN.md](../../../docs/ports/synchttp/DESIGN.md); no binary mounts it.
ReceiptsWaitUnit builds `POST /v2/sync-local-files/receipts/wait` alone, gated per account by `receipt_long_poll`; `cmd/apid` registers it as `synchttp-receipts-wait` ([apid README](../../../cmd/apid/README.md#synchttp-receipts-wait)).

* TestFilename, TestMultipart, TestEmpty and TestBoundsAndOffsets cover the WAL parser and admission limits.
* TestRouteAuth exercises route construction and the shell. TestLivePollAndFence exercises the real Redis script and Firestore fence. TestReceiptWaitOutcomes covers the receipts/wait answer for each waiter outcome. TestReceiptsWaitUnitGatesPerAccount covers the focused unit, its flag check before the poll counter and its policy.
* TestCustody (through the real Redis receipt waiter), TestConcurrentAdmission, TestCaptureAndPlayback and TestCaptureEnd in the wiring fixture exercise both packages together against the emulators.

Run from backend-go. Include the composition fixture explicitly because Go wildcards omit testdata.

    TEST_FIRESTORE_REQUIRED=1 TEST_REDIS_REQUIRED=1 ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 ./internal/api/synchttp ./internal/adapters/syncstore ./internal/adapters/syncreceipts ./internal/api/synchttp/testdata/wiring
