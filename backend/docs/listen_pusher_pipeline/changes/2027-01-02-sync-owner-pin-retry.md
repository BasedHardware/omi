# Defer sync uploads when the owner pin is unreadable

SCA-11412 changes [sync admission](../sync-and-recovery.md#sync-admission-no-audio-clips-and-bounded-refusals)
without a new flag. For Step 0 and in-bucket owners, `admission_pin` now
matches `record_upload_pin`. The app [pauses the account](../../../../app/lib/services/wals/sync_upload_gate.dart#L620)
for the server's retry interval instead of counting a 500 as a server failure.

Before returning 503, intake logs the original failure. `operation` skips
the Firestore read and deadline wrappers. When available, `rpc` names the
bound Firestore method, including when a read budget wraps the deadline.
The [upload test](../../../tests/unit/test_mobile_standard_batch.py) checks
the response, caller, RPC and redaction. The [routing test](../../../tests/unit/test_batch_go_engine.py)
checks both sides of the bucket boundary.
