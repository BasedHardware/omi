# External Go Batch upload intake

The apid write route admits a bounded multipart WAL for an eligible external
Go owner. Firestore supplies the stage ramp, owner pin, privacy generation,
account policy and target. A prior Python content receipt, a malformed pin or
a control read failure keeps custody on the device. Only workerd's Postgres
session manifest can issue the public upload handle. This adapter makes no
calls to a Python service and never writes a second admission ledger.

The first claim uses sessionstore.ExternalOwners inside the queue and SQL
privacy fences. Only an ordinary upload with ready storage, dark legacy
policy and all three cohort checks can claim a Python owner. The new
`to_go` epoch admits Go while preserving Python drain rights. Intake never
declares the legacy drain complete. It rechecks the pin before staging and
after admission. The percentage applies only to the first move to Go. The pause document
`rollout_cohorts/go-batch-intake` is read in the same fenced transaction, so absent or
malformed refuses before staging and again at the recheck. A parked `to_python` owner resumes even after the ramp
increases. The final empty page alone reopens Python.

The queue's tenant barrier, per-content subject lock and session privacy lock
span staging and admission. Within workerd's encrypted owner prefix, the
original key derives from the content HMAC and epoch. The WAL1 bundle contains
sorted pairs of filename and original bytes, each prefixed by a uvarint length.
Reopen the exact generation and compare before admission. Decode a first WAL
before claiming an owner so a torn file cannot change engines. The SQL transaction
checks capture spans, usage, the engine seal and the admission deadline.
Replays read committed worker status. When one part of an upload was purged, the
others keep its receipt: a replay answers for them, and 409 comes only when no part
is left. The time of a file can lie in the purged part, so a refusal by the capture
fence is followed by one more pass that may answer or repair a committed upload and
admits nothing. When Go cannot answer for the account in that pass, the refusal stands
and the upload is not handed to Python, which does not check purged times. The pass
reads the delete marks of the parts that are left; an unreadable mark answers 503.
A failed upload can remove only its own
new, unreferenced generations under the exclusive privacy lock. A lost response,
cancellation or unavailable database leaves unconfirmed generations to the
bucket's seven-day lifecycle. Account and conversation purge include originals.

* TestStrictWAL and TestClockPacking cover malformed frames, interruption,
  decoder failure, clock overlap, padding and silence.
* sessionstore TestPinCohort and TestOriginalOrder pin the ramp and deterministic packing.
* cmd/apid TestSyncUploadEnrollConcurrent, TestSyncUploadEnrollFences and
  TestSyncUploadEnrolledOwnerIgnoresPercentButHonorsPause exercise ownership through HTTP.
* cmd/apid TestSyncUploadRecorded, TestSyncUploadRefusals and
  TestSyncUploadConcurrentAndPartial run multipart requests through Firestore
  and Postgres. Regenerate the synthetic recording from backend with the
  offline Python environment and libopus using
  `PYTHONPATH=. PROVIDER_MODE=offline OMI_ENV_STAGE=offline .venv/bin/python ../backend-go/internal/adapters/syncintake/testdata/record.py`.
* cmd/apid TestPartlyPurgedUploadKeepsItsReceipt and its neighbours run the real purge
  of one part and of both, and repair a failed chunk that is left.
* sessionprivacy TestOriginalRollbackAndPurge checks shared generations,
  ambiguous commits and conversation deletion.

## Firestore read budget

Each authority walk reads the deletion marker, owner pin, privacy
document, prior Python content receipt and account, plus a tombstone and row
per target hop. Submit walks only under the SQL privacy lock, the tenant
erasure barrier and the content lock it holds until admission:

1. Before any byte is staged, with the upload policy (fair use, backfill
   cap). Preflight answers only the configured pauses, so no read taken
   before these barriers can admit a WAL. A handback owner is resumed after
   Submit releases them; a first upload decodes, enrolls and reads again.
2. After every decoded chunk is staged and immediately before SQL admission.
   It must return the same epoch, privacy generation, handback, language and
   target, or the request discards every generation it created. Admission
   reserves against this read's plan, with no second account read.

A replay reads once, before its receipt lookup. No walk follows the SQL
commit: it could change only the reply, never custody. A revocation after
read 2 waits on the shared privacy lock and then retires or purges the
committed rows, exactly as one landing after the reply would. No result is
cached across requests.

For a new one-target upload, the walks take 16 reads, down from 34, and the
v3 verdict two more (the deletion marker and `rollout_cohorts/{uid}`, cached
for a minute); an exact
replay takes 8, down from 24. Record discovery adds two reads first. A
no-target upload with the open gate takes 14 and 6. The ordinary POST wave
reads the stage ramp once per request under the barriers. A rollout change
applies to the next request, including an exact retry. Both walks still
check the owner and custody documents. With a cold deletion gate this costs
15 reads on admission and 7 on replay (TestUploadWaveColdGateBudget).
Other paths read the ramp on both walks. No path writes to Firestore. cmd/apid
TestSyncUploadFirestoreBudget counts these reads on the emulator.
TestSyncUploadPreStagingFence revokes custody between Preflight and Submit
and requires that no byte is staged. TestSyncUploadPreAdmissionFence revokes
it while the original or the decoded chunks are staged and requires that
nothing commits. TestSyncUploadPlanAtAdmission ends a paid period during
chunk staging and requires a free-allowance reservation.

The conversation fence walks server-owned merge redirects and checks each
deletion tombstone in the same snapshot. Missing account policy fields use
the existing enhanced-protection and cloud-sync defaults. Fresh signed uploads
use the live speech meter and the plan's three rolling limits. A tolerated
clock offset shifts every decoded chunk together, preserving the original
filenames and content ID. See cmd/apid TestSyncUploadTargetFence,
TestSyncSilentPurge, TestSyncUploadClockSkewAndDefaults and
TestSyncFreshRestrictions for the HTTP and storage regressions.

## Metadata retry probe

The existing explicit PUT selection checks signed device, user, target, files
and expiry before a Redis lookup. Coverage uses the Python memo, precheck
percentage, retry cap and packet cohort. A missing or unreadable memo gives
204 so that the client proceeds to durable admission. Conversation hints
require handoff off and no durable handoff receipt. The optional recovery
cohort uses the first wait for the exact device, target and content. No probe
refreshes a TTL, stages audio or enrolls an owner. Receipt lookup still uses
the committed Go manifest and does not discover legacy Python receipts.

TestRetryFastAPI runs the selected PUT against Redis and the Firestore
emulator. TestWaitPolicy covers the default switches and invalid cohorts.
Regenerate the synthetic captures from backend/ with
`OMI_ENV_STAGE=local PROVIDER_MODE=offline PYTHONPATH=. ENCRYPTION_SECRET=omi_test_secret_0123456789abcdef0123 SYNC_CONTENT_ID_SECRET=synthetic-test-key .venv/bin/python ../backend-go/internal/adapters/syncintake/testdata/record_retry.py`.

## Registered Record uploads

A named POST looks up its existing dispatcher before ordinary session
enrollment. Only a pending reservation can repeat a conversation wait when
handoff is disabled and no handoff is present. Missing jobs return a 503
without caching it. A retry checks the current jobs even when a previous
server cached a missing job for another file in the same conversation.
Coverage memos bind every job field, filename and byte. A hit never renews
its TTL. Record waits pace just one upload through the response body. A
Retry-After header would pause unrelated uploads on shipped clients.

TestRecordFastAPI, TestRecordPCMAndMemo, TestRecordFences,
TestRecordDuplicateReplay and TestRecordEnvelope use the Firestore and
Redis emulators. The artifact fixture serves Python-sealed PCM on loopback.
Regenerate post.json using the retry fixture command above with
`record_post.py` in place of `record_retry.py`. The fixture records the
FastAPI response helpers and Python keys, not a production trace.

Only a committed native record with proven sample coverage can gain a
new content alias. Envelope settlement requires an already accepted,
owner-bound all-file bundle. The transaction rereads the owner, gates,
privacy generation, record and job versions, retains originals, and
releases only still-pending charges. An absent or inconsistent ledger
leaves the bundle pending. Neither proof enqueues a provider job.

Keep the Python route for first-time original handoff, recovery and gap
fill, source-position or packet proof, retained formats requiring an
unsupported decoder, and legacy ownership changes. No routing is enabled
here. Record artifact reads require BUCKET_BATCH_PIPELINE and a matching
encrypted, generation-pinned reference.

## Phone retry after a missing GPU upload

Deploy the worker, status readers and apid before enabling retries. Require
the second transcriber on every worker and apid. The independent document
`rollout_cohorts/phone-upload-retry` defaults closed. Require schema_version
1, environment prod, open true, percent 0 for QA, qa_owner_sha256 set to one
QA UID digest and chunks_per_minute between 1 and 128 per apid process.
Before open is set to true, the database login of apid needs UPDATE on
these `session_chunks` columns: `route`, `object_uri`, `object_generation`,
`attempts`, `authorized_at`, `staging_purge_at` and
`staging_purge_if_refused_at`. `deploy/apid/sql/apid-upload-grants.sql` does
not grant them. Without them the database refuses every repair.
Account for all replicas before increasing the stable owner percentage.
Set open false to stop repairs. Keep readers upgraded while accepted work
drains. Leave the global ramp and intake control unchanged.

Before opening it, cut a retry by its receipt here too. backend-sync can commit
a receipt whose pieces are not the decoded files (SCA-10803: repeated audio is
covered, the rest is sent as slices). This path decodes each file whole, so its
handle would not match and every retry would be refused. `Store.RepeatReceipt`
returns the pieces to cut by.

Only the original owner and exact committed upload can repair a missing
unsettled GPU chunk. Skip live or ambiguous device matches, refunded usage,
changed privacy or epoch, and any previous handover. The staged generation must
differ from the failed chunk's and read back byte for byte. It can be one that an
interrupted retry left behind, if that copy is at most an hour old or under a
hold: the bucket deletes it by age, and the queued work still needs it. An older
copy is refused until the bucket expires it. A failed retry discards only
generations it created itself. Keep the same receipt and send only failed chunks
through the existing second transcriber. A queued response keeps the phone
copy. An empty retry result cannot report completion. Check
`TestIncidentReplay` and `TestMissingRetry*` with the local emulators.
Verify a full and partial failure on a QA phone before a wider rollout.
