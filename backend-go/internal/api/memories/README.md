# Memories

| Rule | Test |
| --- | --- |
| MEMORIES-REVIEW-DETAIL passes the authenticated tenant and path ID to the reader and returns Python's missing-item response. | `TestReviewDetailNotFound` |

The memory-history and memory-list units use the full binding for user
activity and Redis. The graduated review detail declaration stays separate.
TestMemoryHistoryPython includes two pages across a 501-row scan.
TestMemoryListPython covers canonical and legacy rows, mixed pages, device
scope, encrypted content, locked previews, archive reads and signed cursors.

The dark memory-review-writes unit serves GET /v3/memories/review-queue.
It requires full mode because a list can redact stale candidates, backfill
ranking fields and rotate the legacy cursor. TestMemoryReviewPython replays
the FastAPI responses and Firestore deltas. Canonical memory changes remain
on Python because each changed item commits projection and vector sync events.

## Refresh the Python comparisons

Use one unit at a time with the emulator running and FIRESTORE_EMULATOR_HOST
set. The same procedure applies to memory-history, memory-list, memory-review-writes, and memory-search. Each archive
contains the recorder inputs, Python responses, state changes and manifest.
Preserve the recorded owner for signed continuations.
The verbose replay logs MEMORY-READS with the Go and Python Firestore
counts for each request. This includes the admission path in each harness.

From backend-go with GNU tar and the backend virtual environment installed

```bash
unit=memory-history
cases=$(mktemp -d)
archive=cmd/apidreplay/testdata/$unit.tar.gz
tar -xzf "$archive" -C "$cases"
(cd ../backend && PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit "$unit" --dir "$cases" --jobs 1)
(cd "$cases" && tar --sort=name --mtime=@0 --owner=0 --group=0 -cf - *.json) | gzip -n -9 >"$archive"
./scripts/with-redis.sh ./scripts/with-firestore.sh go test -count=1 -v ./cmd/apidreplay -run 'TestMemory(List|History|Search)Python'
```

## Product search

TestMemorySearchPython replays GET /memory/search including deny responses,
mixed origins, evidence, deleted sources and user-visible pagination. The
released Python route accepts view and timezone-aware as_of but ignores
their values for selection. This search uses no vector service or outbox.
It requires the same activity and decryption dependencies as memory-list.
The optional global gate and consumer state must be readable, including
memory_control/global_read_gate and users/{uid}/memory_control/state.
