# External Go Batch upload intake

The apid write route admits a bounded multipart WAL for an existing external
Go owner. Firestore supplies the stage ramp, owner pin, privacy generation,
account policy and target. A prior Python content receipt, a missing pin or
a control read failure keeps custody on the device. Only workerd's Postgres
session manifest can issue the public upload handle. This adapter makes no
calls to a Python service and never writes a second admission ledger.

The queue's tenant barrier, per-content subject lock and session privacy lock
span staging and admission. Within workerd's encrypted owner prefix, the
original key derives from the content HMAC and epoch. The WAL1 bundle contains
sorted pairs of filename and original bytes, each prefixed by a uvarint length.
Reopen the exact generation and compare before decoding. The SQL transaction
checks capture spans, usage, the engine seal and the admission deadline.
Replays read committed worker status. A failed upload can remove only its own
new, unreferenced generations under the exclusive privacy lock. A lost response,
cancellation or unavailable database leaves unconfirmed generations to the
bucket's seven-day lifecycle. Account and conversation purge include originals.

* TestStrictWAL and TestClockPacking cover malformed frames, interruption,
  decoder failure, clock overlap, padding and silence.
* TestPinCohort and TestOriginalOrder pin the ramp and deterministic packing.
* cmd/apid TestSyncUploadRecorded, TestSyncUploadRefusals and
  TestSyncUploadConcurrentAndPartial run multipart requests through Firestore
  and Postgres. Regenerate the synthetic recording from backend with the
  offline Python environment and libopus using
  `PYTHONPATH=. PROVIDER_MODE=offline OMI_ENV_STAGE=offline .venv/bin/python ../backend-go/internal/adapters/syncintake/testdata/record.py`.
* sessionprivacy TestOriginalRollbackAndPurge checks shared generations,
  ambiguous commits and conversation deletion.

The conversation fence walks server-owned merge redirects and checks each
deletion tombstone in the same snapshot. Missing account policy fields use
the existing enhanced-protection and cloud-sync defaults. Fresh signed uploads
use the live speech meter and the plan's three rolling limits. A tolerated
clock offset shifts every decoded chunk together, preserving the original
filenames and content ID. See cmd/apid TestSyncUploadTargetFence,
TestSyncSilentPurge, TestSyncUploadClockSkewAndDefaults and
TestSyncFreshRestrictions for the HTTP and storage regressions.
