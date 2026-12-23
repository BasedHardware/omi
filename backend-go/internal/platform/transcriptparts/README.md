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

`testdata/go_written_vectors.json` is written by `TRANSCRIPTPARTS_WRITE_VECTORS=1 go test`
with the backend test suite's synthetic secret.
