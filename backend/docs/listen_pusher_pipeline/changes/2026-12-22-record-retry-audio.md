# Verify a mobile retry before partial processing

[Sync and recovery](../sync-and-recovery.md) requires a phone to keep its copy until the server proves custody.
The storage helper verifies at most 300 seconds of contiguous 16 kHz audio against the owner's archived originals.
It rejects mixed, clipped or overlapping ranges. It creates encrypted PCM chunks only at absent keys, verifies each
generation on replay, and returns a proof for a separate admission transaction. It never closes or acknowledges a
recording. The caller must hold an exclusive lease and recheck the session, privacy generation and consent.
This helper alone enables no route or flag.

Synthetic tests in `backend/tests/unit/test_record_retry_audio.py` cover the four supported filename layouts,
a retry after an interrupted write, and conflicting ownership, generations and sample ranges.
