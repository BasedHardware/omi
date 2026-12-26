# Memories

| Rule | Test |
| --- | --- |
| MEMORIES-REVIEW-DETAIL passes the authenticated tenant and path ID to the reader and returns Python's missing-item response. | `TestReviewDetailNotFound` |

The memory-history and memory-list units use the full binding for user
activity and Redis. The graduated review detail declaration stays separate.
TestMemoryHistoryPython includes two pages across a 501-row scan.
TestMemoryListPython covers canonical and legacy rows, mixed pages, device
scope, encrypted content, locked previews, archive reads and signed cursors.

## Refresh the Python comparisons

Use one unit at a time with the emulator running and FIRESTORE_EMULATOR_HOST
set. The same procedure applies to memory-history, memory-list, memory-search,
memory-imports, import-jobs, import-reads and knowledge-graph. Each archive
contains the recorder inputs, Python responses, state changes and manifest.
Preserve the recorded owner for signed continuations and stable import IDs.
The verbose replay logs MEMORY-READS with the Go and Python Firestore
counts for each request. This includes the admission path in each harness.
The separate TestCanonicalGraphReplay compares the graph reads alone.

From backend-go with GNU tar and the backend virtual environment installed

```bash
unit=memory-history
cases=$(mktemp -d)
archive=cmd/apidreplay/testdata/$unit.tar.gz
tar -xzf "$archive" -C "$cases"
(cd ../backend && PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit "$unit" --dir "$cases" --jobs 1)
(cd "$cases" && tar --sort=name --mtime=@0 --owner=0 --group=0 -cf - *.json) | gzip -n -9 >"$archive"
./scripts/with-redis.sh ./scripts/with-firestore.sh go test -count=1 -v ./cmd/apidreplay -run 'Test(Memory|Import|Knowledge).*Python'
```

The memory-queue archive uses the same commands. TestMemoryQueuePython
checks response order, missing rank fields, versioned repairs, cursor
rotation, deletion refusal and the shared memories:review limit.

## Cutover boundaries

Leave memory creation, extraction, editing, review resolution, revert and
deletion with Python. A successful product mutation requires the canonical
operation ledger, historical materialization where applicable, projection
cleanup and vector outbox effects. The batch evidence endpoint is independent
of that transaction. Keep admin reporting on Python too.

The sampled traffic and client trees had no callers for /memory/vector/search,
/memory/archive/search or the short-term lifecycle admin run. These are
Python deletion candidates. Retain transcript upload and graph rebuild for
the app and desktop clients.

## Product search

TestMemorySearchPython replays GET /memory/search including deny responses,
mixed origins, evidence, deleted sources and user-visible pagination. The
released Python route accepts view and timezone-aware as_of but ignores
their values for selection. This search uses no vector service or outbox.
It requires the same activity and decryption dependencies as memory-list.
The optional global gate and consumer state must be readable, including
memory_control/global_read_gate and users/{uid}/memory_control/state.
