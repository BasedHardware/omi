# Staged-task routes

`TestProjectionUsesTerminalEvidenceAndCanonicalPrecedence` covers legacy suppression by terminal evidence, canonical precedence, relevance order and timestamp fallback.

`TestSuggestedSuppressesBySemanticIdentityAndExpiresOldRows` covers override and terminal suppression, duplicate identity and the fallback expiry boundary.

## Task route replay

Keep the task units out of deployed allowlists. Two POST routes are replay-only
and absent from the apid registry, even in full mode.

- `/v1/candidates/{candidate_id}/accept`
- `/v1/staged-tasks/promote`

Both routes can accept a Candidate. Python reconciles the phone reminder
after commit. Go lacks the `action_item_update` and `action_item_delete` push
sender. This blocks mounting either route. `TestTaskRoutesAwaitReminderSender`
checks the registry. `TestConcurrentAcceptCreatesOneTask` and
`TestConcurrentPromoteCreatesOneTask` race two callers at the write boundary
and check the stored task against both results.

Both summary preparation and acceptance refuse a quarantined conversation
with 404 before writing. Repeated explicit reminders preserve accepted and
rejected decisions and only add evidence and an idempotency alias. With
`ACTION_ITEM_REMINDER_REDESIGN_ENABLED=false`, a fresh explicit reminder
dispatch is suppressed with reason `reminder_policy_disabled`.

Promotion ranks the entire projection in 500-row scan pages, including rows
past the GET scan budget. It checks deletion markers in rank order, starting
with the top row and continuing in bounded batches until a visible row wins.
`staged-promote-deleted-source-exception` records the deliberate difference
from Python. A deleted conversation's staged row stays hidden, as it does on
GET. Python promotes the fixture's only row. The case keeps that recording
in `then` and uses the recorded `staged-promote-empty` result in `expect_go`,
including the negative cache entry and no Firestore changes.

The clear cursor advances through 25 raw rows per page. Batch scoring writes
direct scores first. If a legacy proposal fails, earlier materializations
survive without alias scores.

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
currently leave the dispatch pending for the Python sweeper, which skips
pending rows younger than ten minutes. Promotion returns declared
action-item fields and preserves absent optional keys.
Python's promotion model accepts additional fields.

## Screen admission

`screen-admission` is a separate full-mode unit. The stop switch precedes
the macOS build floor (12435 by default). Python's eligibility query tests
only `completed == true`, even on hidden, locked or deleted tasks. It uses
the single-field index and stops after one match. A cold poll costs three
Firestore reads in Go versus four in Python, a warm one costs one versus
three. Recording platform activity adds two in either runtime.

`TestScreenAdmissionPython` in cmd/apidreplay checks the lease, typed refusal,
activity writes, eligibility cache and TTL against the base Python app.
Extract `cmd/apidreplay/testdata/screen-admission.tar.gz` into an empty directory
and use the [recorder](../../../parity/port_goldens/README.md) with
`--unit screen-admission --dir <directory>` to refresh. Include MANIFEST.json
when repacking. No model credentials or SQL tables are used.
