# Staged-task routes

`TestProjectionUsesTerminalEvidenceAndCanonicalPrecedence` covers legacy suppression by terminal evidence, canonical precedence, relevance order and timestamp fallback.

`TestSuggestedSuppressesBySemanticIdentityAndExpiresOldRows` covers override and terminal suppression, duplicate identity and the fallback expiry boundary.

## Task route replay

The eight selections require full wiring and explicit admission. Keep them
out of deployed allowlists. Promotion ranks the entire visible projection,
including rows past the GET scan budget. The clear cursor advances through
25 raw rows per page. Batch scoring writes direct scores first. If a legacy
proposal fails, earlier materializations survive without alias scores.

`cmd/apidreplay/tasks_test.go` uses the memory replay harness. Every archive
under `cmd/apidreplay/testdata` named below contains the input, Python
response, store deltas, read counts and recording manifest. The extra
candidate archives exercise the same three handlers. A stable synthetic
owner keeps receipt hashes comparable. Compare generated Redis versions
and conversation UUIDs by role, and check every request against its own
Python Firestore read count. These routes have no SQL store.

To regenerate from the repository root with a loopback Firestore emulator
running, unpack each archive, record with the Python backend, then repack.

```bash
set -eu
cd backend
export PYTHONPATH=../backend-go
for unit in candidate-create candidate-summary candidate-accept candidate-retry candidate-validation \
            pending-work staged-promote staged-writes task-attribution task-context work-intents workstream-detail
do
    dir=$(mktemp -d)
    archive="../backend-go/cmd/apidreplay/testdata/$unit.tar.gz"
    tar -xzf "$archive" -C "$dir"
    .venv/bin/python -m parity.port_goldens record --unit "$unit" --dir "$dir" --jobs 3
    (cd "$dir" && tar --owner=0 --group=0 --mtime=@0 -cf - *.json) | gzip -n > "$archive"
done
cd ../backend-go
./scripts/with-redis.sh go test -count=1 ./cmd/apidreplay \
    -run 'Test(StagedWrites|StagedPromote|CandidateCreate|TaskAttribution|TaskContext|WorkIntents|WorkstreamDetail|PendingWork)Python'
```

The recordings exercise local task storage with Pinecone disabled. Before
admission, verify workstream association refresh, connected provider
dispatch and device reminder delivery separately. Connected integrations
currently leave the dispatch pending for the Python sweeper. Promotion
returns declared action-item fields and preserves absent optional keys.
Python's promotion model accepts additional fields.
