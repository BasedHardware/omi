# Multipart transcripts

Go's reader and writer for Python's `omi_transcript_parts_v1` format with the
`owner_encrypted_binary_v2` body codec (`backend/database/transcript_multipart.py`)
and its retirement marker (`transcript_part_retirement.py`).

| Rule | Test |
| --- | --- |
| Parts are cut like `prepare_write`: by the previous part starts, 96 segments, halved until a part fits 384 KiB. Unchanged parts keep their ID; late lines replace only their part. Output reads back in full. | `TestPrepareRoundTripsAndReusesUnchangedParts` |
| Out-of-order lines and a new transcript that fits one part are refused. | `TestPrepareRefusesWhatItCannotStoreInOrder` |
| The retirement marker is `plan_marker`: fresh server time for each retiring part, due at the oldest, at most 128, an invalid marker refused. | `TestPlanMarkerQueuesRetiredParts` |
| Go-written parts read back in Go, in Python's `Manifest.decode` and in the API reader, and the lineage fingerprint is Python's. | `TestGoWrittenVectorsDecode`, `backend/tests/unit/test_go_written_multipart_transcript.py`, `TestGoWrittenPartsReadByAPIReader` in storedcodec |
| A part's fingerprint is Python's `_fingerprint` byte for byte: revealed sidecars, ASCII-only JSON, no HTML escaping, Python float repr. Python checks the one Go stores. | `TestPythonFingerprints`, `TestPyFloatIsPythonRepr`, `test_go_stores_pythons_fingerprint_for_every_part` |
| A previous part whose stored content is unchanged is kept even when its stored fingerprint differs, so no conversation is rewritten whole. | `TestUnchangedPartsAreKeptByContent` |
| Speaker sidecars are limited per part, as `_protect_part` does, never across the conversation: 256 sidecars, 96 KiB sealed, 64 KiB of sealed plaintext (the record `prepareSegments` seals and `reveal_segments` opens). Python's own decisions at the 64 KiB boundary are the vectors. A Go flush of a long multipart conversation keeps its sidecars. | `TestSidecarCapsMatchPython`, `TestSidecarsAreCappedPerPart`; in batchconv `TestSidecarLimitIsPerPartInMultipartTranscripts`, `TestFlushKeepsSidecarsOfAMultipartConversation` |
| Python's sweep drains a Go-written marker, deletes only the replaced part and leaves every live part readable. | `TestGoWrittenRetirementVector`, `backend/tests/integration/test_go_written_retirement_firestore.py` (Firestore emulator) |
| Every Go delete of a conversation removes its parts, live, retired and marker, in the same commit (`Children`, `Erase`). A delete that is deferred or on legal hold keeps them with the row. | `TestDelete` in convwritestore, `TestConversations` in devtailstore, `TestMergeCleanupErasesTranscriptParts` in finalizationdocs |
| A growing recording retires nothing: new speech lands in the tail the parent holds. Each chunk older than the tail queues about one part. | `TestPartsRetireOnlyForLateChunks` in cmd/workerd |

`testdata/go_written_vectors.json` and `testdata/go_written_retirement.json` are written by `TRANSCRIPTPARTS_WRITE_VECTORS=1 go test`
with the backend test suite's synthetic secret; `testdata/python_fingerprints.json` by
`testdata/python_fingerprints.py` from backend/.
