# Verify a mobile retry before partial processing

[Sync and recovery](../sync-and-recovery.md) requires a phone to keep its copy until the server proves custody.
The storage helper verifies at most 300 seconds of 16 kHz audio against the owner's archived originals.
It rejects mixed, clipped or overlapping ranges. It creates encrypted PCM chunks only at absent keys, verifies each
generation on replay, and returns a proof for a separate admission transaction. It never closes or acknowledges a
recording. The caller must hold an exclusive lease and recheck the session, privacy generation and consent.
Each file retains its own capture time and exact sample count. A pause between files contributes
no coverage. A negative offset, even one microsecond, blocks the bundle before the first write.
This prevents clock jitter from silently trimming speech or charging twice for the same samples.
An independent packet inside a prior gap can fill the missing interval.

Synthetic tests in `backend/tests/unit/test_record_retry_audio.py` cover the four supported filename layouts,
a retry after an interrupted write, and conflicting ownership, generations and sample ranges.

An interrupted continuation leaves `partial_run.retry_nonce` on the completed page. Its lease expires after
five minutes. Expiry permits a fresh reservation, but only a verified commit removes the marker. Hourly polls
and aged repair cannot schedule unverified chunks. Already projected speech, the coverage and the completed
ledger stay intact. Disabling new retry admissions leaves this fence in place.

Resume by enabling the same recording for another authenticated phone retry. If any chunks were written,
the same packet must be retried so every original and stored chunk is proved again. A different packet cannot
inherit extra objects. Replays of previously covered ranges cannot reserve the coordinator. A successful
commit wakes the existing coordinator and only newly covered frames can become work. If the packet is missing
or its proof fails, keep the partial and the phone copy. Do not clear the marker or acknowledge custody by hand.

A later packet requires the prior retry proof, a current partial barrier and committed 16 kHz frame coverage
from the server. Each covered range must still appear in the retained inventory. The packet cannot move
the current start or overlap prior audio. A retry of an interrupted write may reuse identical uncommitted
chunks after reading them back. A changed prior inventory prevents admission.

## Recovery on the next phone upload

The default value of `SYNC_RECORD_RETRY_PARTIAL_KEY` is empty. The sync handler invokes recovery only
for one selected canonical digest from `record_identity`. Never publish this value or the underlying identifiers.
Before a trial, verify Python ownership, private sync with enhanced protection, an empty live reservation
at least two hours old, both leases expired, partial processing enabled, token lease mode off and WAL
handoff disabled. Use the regular backend-sync deployment process. Do not issue a synthetic upload.

An ordinary retry after archival can acquire a bounded producer lease. The original producer and session
expirations, capture boundary and 30-minute quiet interval bound the retry even after a crash. The placeholder
finish of an empty record does not prove coverage. Only verified retained audio supplies the partial record
timestamps. The lifecycle writer registers a single coordinator atomically and leaves incomplete audio marked
partial. The response stays pending. An acknowledgement still requires independent custody proof.

Confirm one registration, a committed unit for the original record and one matching projection before
any expansion. Inspect partial runs as well as normal intakes. A page uses its own content key. Stop on
duplicate admission, changed bytes, charge mismatch, unexpected conflict, consent change or missing projection.
Clear the selector on all serving revisions to prevent new work. The coordinator may finish already admitted
work. Keep phone originals, existing receipts, lease history and retention unchanged. Earlier or overlapping
packets, unknown clock bounds, incompatible audio, and unverified tails remain unresolved.

Upgrade all partial drainers before setting the selector. Do not roll back a drainer to a version
unaware of this fence while work is outstanding.

Each create-only write requires pessimistic Firestore locking on the consent and deletion records.
A timed-out storage request can outlive the caller. Keep the selector empty until purge-side
verification covers a late object after the transaction is gone. The writer makes no second attempt
and never treats a timeout as proof of custody.
Encrypted chunks over 8 MiB remain on the phone. Resumable storage transfers can issue automatic deletes on checksum failure.
