# Keep a completed Python recording eligible after a routing change

Refs #29267. A phone can retry an [old original](2026-12-22-old-phone-original.md)
after its account starts sending new recordings to Go. An unsigned upload
has no preloaded recording owner. Keep ordinary batch dispatch and let its
existing Record callback discover the target. Only a strict expired S1
rollover may reach the extra check. Same-session uploads keep their route.

## Admission and cleanup

The account route grants no recording rights. The external marker, route and
positive epoch must stay unchanged throughout the request, with no handback
cursor. Require completed Python content, intake and committed units for the
authenticated target and no Go claim on the original recording or upload.
Check account policy, refusal markers, both closed session bindings, deletion
and consent again in the reservation, pre-write and publication checks.
Missing or conflicting evidence cannot authorize separate storage.

The existing storage path verifies object generation, checksums, plaintext
bytes and decoding before acknowledgement. An identical retry uses the same
receipt. No Go writes, new jobs, transcript edits or billing. The separate
original follows existing record-wal retention until erasure, including
conversation and account deletion. The six-hour cutoff determines eligibility
and does not expire stored audio.

## QA and rollback

Default off. No deployment binding. On backend-sync the new
`RECORD_WAL_RETAIN_PYTHON_RECORD_OWNER_KEY` must select the same single QA
owner as all three old-original gates. Unsigned replay must stay off.
Verify two playable originals before phone cleanup and one forced failure
where the phone keeps its file. Check ordinary uploads on the same device.
Clear the new key to stop new saves across routes. Existing playback,
polling and deletion remain available.
