The account-deletion gate's marker read, through Python's `deletion_marker_cache` entry
(`backend/database/fsr_read_cache.py`): the same Redis keys, Lua scripts, envelope and 30 s cap.
Design: KB `projects/backend-target-architecture/apid-deletion-gate-cache-2026-12-15.md` (SCA-9191).

| Rule | Test |
| --- | --- |
| The scripts and key layout are Python's, byte for byte. | `TestScriptsArePythons`, `TestRootKeyMatchesPythonOrSkipsTheCache` |
| Requests for one uid inside the TTL bill one Firestore read; the entry dies within 30 s. | `TestRequestsInsideTheTTLBillOneRead` |
| Python's marker writer fences Go at once; a found marker is read every time. | `TestPythonWriterFenceIsSeenAtOnce`, `TestAMarkerIsNeverCached` |
| A write during Go's read refuses Go's publish; an older generation is a miss. | `TestWriterDuringTheReadCancelsThePublish`, `TestStaleGenerationIsAMiss` |
| A read that outlived the TTL is not published. | `TestSlowReadIsNotPublished` |
| `FSR_DELETION_NEGATIVE_TTL_SECONDS` parses as Python's `ttl()` and bounds the entry, its generation and the accepted read age. | `TestTTLSecondsMatchesPython`, `TestLoweredTTLLimitsTheEntry` |
| One request's checks reuse an absent answer only from Python's shared entry, until it expires. A marker that permits access is reused within the request for at most the TTL, while Redis confirms that no writer has run since. | `TestRequestConfirmsItsFirstAnswer`, `TestRequestReuseEndsWithTheTTL`, `TestRequestSeesAWriterSinceItsFirstAnswer`, `TestRequestReadsFirestoreWhenItCannotConfirm` |
| Redis down or off reads Firestore; an unreadable marker stays an error. | `TestRedisFailureStillReadsFirestore`, `TestOffReadsFirestoreWithoutRedis` |
| Python and Go reuse each other's entries; Python's `writing()` fences Go. | `TestPythonSharesTheEntry` (runs only with `OMI_TEST_DELETION_CACHE_PYTHON`) |
