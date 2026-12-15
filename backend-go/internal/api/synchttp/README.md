# gp-sync-http

Unit builds the 16 routes specified in [DESIGN.md](../../../docs/ports/synchttp/DESIGN.md); no binary mounts it.
ReceiptsWaitUnit builds `POST /v2/sync-local-files/receipts/wait` alone, gated per account by `receipt_long_poll`; `cmd/apid` registers it as `synchttp-receipts-wait` ([apid README](../../../cmd/apid/README.md#synchttp-receipts-wait)).
StatusPollUnit builds `GET /v2/sync-local-files/{job_id}` alone for Go Batch session handles (`bp_go_<64 hex>`): any other id is a misroute and gets the retrying 503 without a read; `cmd/apid` registers it as `synchttp-status-poll` ([apid README](../../../cmd/apid/README.md#synchttp-status-poll), including its one-read Firestore exception).

The upload lease uses the owner and original WAL content HMAC. Its committed
`job_id` can be the distinct `bp_go_` handle of the decoded manifest.
`syncreceipts.Admission` checks the complete owner-bound manifest. A staging-only
reply cannot acknowledge custody. Replays and exact-file PUT lookups reread session
status. A missing session keeps the phone responsible for the original audio.

The [Go upload integration test](testdata/wiring/session_test.go) uses a known silent
decoder output, real session admission in Postgres, the Firestore emulator and Redis.
Production POST still needs original-file archival, policy and custody checks, WAL
decode and the workerd handoff. Playback still needs the owner-fenced artifact
reader, signing and merge scheduling. Neither surface is selected in apid.

* TestFilename, TestMultipart, TestEmpty and TestBoundsAndOffsets cover the WAL parser and admission limits.
* TestRouteAuth exercises route construction and the shell. TestLivePollAndFence exercises the real Redis script and Firestore fence. TestReceiptWaitOutcomes covers the receipts/wait answer for each waiter outcome. TestReceiptsWaitUnitGatesPerAccount covers the focused unit, its flag check before the poll counter and its policy. TestStatusPollGuardReadsNothing and TestStatusPollAnswers cover the status poll unit: the guard, each answer and its reads.
* TestCustody (through the real Redis receipt waiter), TestConcurrentAdmission, TestCaptureAndPlayback and TestCaptureEnd in the wiring fixture exercise both packages together against the emulators.

Run from backend-go. Include the composition fixture explicitly because Go wildcards omit testdata.

    TEST_FIRESTORE_REQUIRED=1 TEST_REDIS_REQUIRED=1 ./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 ./internal/api/synchttp ./internal/adapters/syncstore ./internal/adapters/syncreceipts ./internal/api/synchttp/testdata/wiring

UploadUnit binds just the multipart POST in apid as
[`synchttp-upload`](../../../cmd/apid/README.md#synchttp-upload).
It shares parsing and validation with Unit, then submits the original bytes
directly to the session intake. TestSyncUploadRecorded in cmd/apid checks
the response against the Python decoder and upload handle.
