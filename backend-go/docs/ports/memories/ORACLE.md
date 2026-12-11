# Memories review-detail oracle

Slice 1 covers `GET /v3/memories/review-queue/{review_id}`. The queue row and optional source are read in one owner-fenced Firestore snapshot. The decoder checks the persisted `MemoryItem` and embedded evidence before using the source's authority fields. The remaining routes stay on Python.

The Python recorder uses the real FastAPI route on the Firestore emulator. Cases cover absent and legacy rows, current and stale sources, invalid persisted fields, terminal review states, tenant isolation and the deletion gate. The Go adapter emulator test also exercises the transaction's independent deletion fence.

The Firestore comparison counts both the shell's deletion-marker check and the transaction's marker read, including misses. Corpus values retain the recorder's counts.

Captain integration owns the generated `apid` mount list, the parityd factory map, and the unit registry. Register the supplied mount and factory there when accepting the lane. Add the templated review-detail route, `MEMORIES-REVIEW-DETAIL`, and the review-source paths in [sources.yaml](sources.yaml) to the parity unit registry.

| Case path | Recorded Python reads | Go read path |
| --- | ---: | ---: |
| Blocked at the deletion gate | 1 | 1 |
| Absent row or row without a source read | 4 | 3 |
| Row with a source lookup | 5 | 4 |

Local replay uses a Go overlay for the Captain-owned factory map. The tracked corpus contains 62 recordings from `port-goldens/1` at recorder source revision `6affc59d5cd0`.
