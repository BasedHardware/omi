# Staged-task routes

`TestProjectionUsesTerminalEvidenceAndCanonicalPrecedence` covers legacy suppression by terminal evidence, canonical precedence, relevance order and timestamp fallback.

`TestSuggestedSuppressesBySemanticIdentityAndExpiresOldRows` covers override and terminal suppression, duplicate identity and the fallback expiry boundary.

## Task route replay

Keep the task units out of deployed allowlists. Two POST routes are replay-only
and absent from the apid registry, even in full mode.

- `/v1/candidates/{candidate_id}/accept`
- `/v1/staged-tasks/promote`

Both routes can accept a Candidate. Python reconciles the phone reminder
after commit. `TestTaskRemindersPython` wires the pushdfcm sender to a
loopback Firebase endpoint. The winning transaction supplies the task to
avoid a second fenced lookup. Python rereads it, so a simultaneous edit
can change the reminder it sends. The explicit acceptance retry sends
another message in Python. Go sends once per decision. Keep both routes
out until the retry contract and apid sender wiring are settled. `TestTaskRoutesAwaitReminderSender`
checks the registry. `TestConcurrentAcceptCreatesOneTask` and
`TestConcurrentPromoteCreatesOneTask` race two callers at the write boundary
and check the stored task against both results.

The mobile client schedules the alarm. A data message changes or cancels
it by task ID. Replay compares method, path and canonical JSON digest per
device, ignoring arrival order. Firestore reads (Go / Python) are 20 / 23
for a due task, 21 / 24 for three devices, 22 / 24 for stale token cleanup,
30 / 34 for staged promotion with a deadline and 10 / 14 for the explicit
retry. Validation failures use 1 / 3 reads and failed authentication 0 / 0.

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

The candidate-fields and candidate-wire archives add ordered validation failures for nested
task, evidence, reminder, workstream and summary fields. They use the
candidate-validation recorder. Invalid bearer cases disable local development
authentication. The recorded revision is the last change to the unit's Python
sources at the lane base.

To regenerate from the repository root with a loopback Firestore emulator
running, unpack each archive, record with the Python backend, then repack.

```bash
set -eu
cd backend
export PYTHONPATH=../backend-go
for unit in work-intents-index candidate-accept-push candidate-retry-push staged-promote-push candidate-fields candidate-wire candidate-create candidate-summary candidate-accept candidate-retry candidate-validation \
            pending-work staged-promote staged-writes task-attribution task-context work-intents workstream-detail
do
    dir=$(mktemp -d)
    archive="../backend-go/cmd/apidreplay/testdata/$unit.tar.gz"
    tar -xzf "$archive" -C "$dir"
    recorder=${unit%-push}
    recorder=${recorder%-index}
    if [ "$unit" = candidate-fields ] || [ "$unit" = candidate-wire ]; then recorder=candidate-validation; fi
    .venv/bin/python -m parity.port_goldens record --unit "$recorder" --dir "$dir" --jobs 3
    (cd "$dir" && tar --owner=0 --group=0 --mtime=@0 -cf - *.json) | gzip -n > "$archive"
done
cd ../backend-go
./scripts/with-redis.sh go test -count=1 ./cmd/apidreplay \
    -run 'Test(WorkIntentIndex|TaskReminders|StagedWrites|StagedPromote|CandidateCreate|TaskAttribution|TaskContext|WorkIntents|WorkstreamDetail|PendingWork)Python'
```

The base recordings exercise local task storage with Pinecone disabled. Before
admission, verify workstream association refresh, connected provider
dispatch and device reminder delivery separately. Connected integrations
currently leave the dispatch pending for the Python sweeper, which skips
pending rows younger than ten minutes. Promotion returns declared
action-item fields and preserves absent optional keys.
Python's promotion model accepts additional fields.
