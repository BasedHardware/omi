# gp-sync-http

Unit builds the 16 routes specified in [DESIGN.md](../../../docs/ports/synchttp/DESIGN.md); no binary mounts it.
ReceiptsWaitUnit builds `POST /v2/sync-local-files/receipts/wait` alone, gated per account by `receipt_long_poll`; `cmd/apid` registers it as `synchttp-receipts-wait` ([apid README](../../../cmd/apid/README.md#synchttp-receipts-wait)).
StatusPollUnit builds `GET /v2/sync-local-files/{job_id}` alone for Go Batch session handles (`bp_go_<64 hex>`): any other id is a misroute and gets the retrying 503 without a read; `cmd/apid` registers it as `synchttp-status-poll` ([apid README](../../../cmd/apid/README.md#synchttp-status-poll), including its cached deletion gate).

The upload lease uses the owner and original WAL content HMAC. Its committed
`job_id` can be the distinct `bp_go_` handle of the decoded manifest.
`syncreceipts.Admission` checks the complete owner-bound manifest. A staging-only
reply cannot acknowledge custody. Replays and exact-file PUT lookups reread session
status. A missing session keeps the phone responsible for the original audio.
TestReceiptAfterCollisionUpload in cmd/apid checks that a phone can use the original
collision suffix to recover the same job after a lost POST reply. Only receipt
lookups use the staged spelling. Signed retry claims keep their wire names.

The [Go upload integration test](testdata/wiring/session_test.go) uses a known silent
decoder output, real session admission in Postgres, the Firestore emulator and Redis.
Production POST still needs original-file archival, policy and custody checks, WAL
decode and the workerd handoff. Playback still needs the owner-fenced artifact
reader, signing and merge scheduling. Neither surface is selected in apid.

* TestFilename, TestMultipart, TestEmpty and TestBoundsAndOffsets cover the WAL parser and admission limits.
* TestRouteAuth exercises route construction and the shell. TestLivePollAndFence exercises the real Redis script and Firestore fence. TestReceiptWaitOutcomes covers the receipts/wait answer for each waiter outcome. TestReceiptsWaitUnitGatesPerAccount covers the focused unit, its flag check before the poll counter and its policy. TestStatusPollGuardReadsNothing and TestStatusPollAnswers cover the status poll unit: the guard, each answer and its reads.
* TestCustody (through the real Redis receipt waiter), TestConcurrentAdmission, TestCaptureAndPlayback and TestCaptureEnd in the wiring fixture exercise both packages together against the emulators.

## Upload 503s on released phones

Every 503 on the two upload POSTs passes through `settle` (`Route.Refused`), whether a
handler, the shell or a failed backend-sync hop produced it. It applies the rule of
`backend/utils/sync/upload_retry_mark.py` (SCA-10562): a recording wait gets
`X-Omi-Record-Retry`, and an affected build's file of 71 hours or older gets the
daily-retry form. A backend-sync 503 passes through, because Python has already settled it.

* Python has always parsed the form before it refuses. Go refuses some uploads unread, so for an affected build it reads the part headers first and stops at the first old file. After a failed streamed hop, a stalled body or the end of the shutdown grace the names are unknown, which counts as old.
* A recording wait here has no `Retry-After`; none is added.
* The PUT probe answers 204 for an old file instead of a 503. A receipt lookup keeps its answer.
* `omi_sync_upload_retry_mark_total{method,outcome,client,reason}` has Python's labels. `reason` is the original code, or the shell's reason.
* There is no Go switch. Rollback is the `sync-upload` route share.

TestUploadRefusalMatchesPython replays Python's recorded answers. TestShellUploadRefusals,
TestBusyUploadRefusal, TestUnreadableUploadCountsAsOld and TestStalledUploadIsStillAnswered cover the unread bodies. When the
Python rule changes, rerun, from a backend/ that has it,
`OMI_ENV_STAGE=local PROVIDER_MODE=offline PYTHONPATH=. ENCRYPTION_SECRET=omi_test_secret_0123456789abcdef0123 SYNC_CONTENT_ID_SECRET=synthetic-test-key .venv/bin/python ../backend-go/internal/api/synchttp/testdata/record_retry_mark.py "<source>"`.

Run from backend-go. Include the composition fixture explicitly because Go wildcards omit testdata.

    TEST_FIRESTORE_REQUIRED=1 TEST_REDIS_REQUIRED=1 ./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 ./internal/api/synchttp ./internal/adapters/syncstore ./internal/adapters/syncreceipts ./internal/api/synchttp/testdata/wiring

UploadUnit binds just the multipart POST in apid as
[`synchttp-upload`](../../../cmd/apid/README.md#synchttp-upload).
It shares parsing and validation with Unit, then submits the original bytes
directly to the session intake. TestSyncUploadRecorded in cmd/apid checks
the response against the Python decoder and upload handle.
