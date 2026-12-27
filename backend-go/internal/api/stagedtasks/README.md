# Staged-task routes

`TestProjectionUsesTerminalEvidenceAndCanonicalPrecedence` covers legacy suppression by terminal evidence, canonical precedence, relevance order and timestamp fallback.

`TestSuggestedSuppressesBySemanticIdentityAndExpiresOldRows` covers override and terminal suppression, duplicate identity and the fallback expiry boundary.

## Task route replay

Keep these units out of deployed allowlists. The full-mode registry selects
`candidate-accept` and `staged-promote` separately from the read and creation
units. `TestTaskProviderAdmission` checks the production exclusions and missing
configuration. `TestTaskProviderBindings` exercises both POST handlers and work
intents against loopback, including direct, gateway and index-disabled modes.

Both handlers use the current task after local dispatch. Local dispatch
settles the outbox atomically when no provider is configured. The sender
independently fences its token read. The mobile client schedules the alarm
from the data message. Python resends on explicit receipt replay. Go sends
once per decision, including when the first delivery failed.
`TestConcurrentAcceptCreatesOneTask` and `TestConcurrentPromoteCreatesOneTask`
race two callers and check the stored task and send count.

`TestTaskRemindersPython` compares method, path and canonical JSON digest per
device, ignoring arrival order. The edits fixtures commit a second writer
before dispatch or index refresh. Firestore reads (Go / Python) are 18 / 23
for a due task, 19 / 24 for three devices, 20 / 24 for stale token cleanup,
14 / 14 for completion, 28 / 34 for promotion with a deadline, 27 / 31 for
accepting a workstream with indexing and 10 / 14 for explicit retry.
Concurrent deletion costs 15 / 16 for acceptance and 25 / 27 for promotion.

Full mode currently requires a loopback Firestore emulator. Set
`FCM_EMULATOR_HOST` to a loopback IP and port. Before any live selection,
verify application default credentials for FCM messages.send in
`FIRESTORE_PROJECT`, Firestore token list/read/delete and task transaction
grants, Redis invalidation, and the workstream index settings described in
the workstreamstore README. No new composite index is needed.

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

For a fresh candidate-due archive, run
`python3 parity/port_goldens/candidate_due.py "$dir"` from `backend-go`
with an empty directory in place of the extraction step below. Record
using candidate-validation. The 553 requests alternate between due_at
and due.instant across 551 distinct JSON values. The 108 successes cost
8 / 8 Firestore reads and the 445 validation errors cost 1 / 3 (Go / Python).
Preserve the pinned parser's negative fraction behavior. As epoch seconds,
JSON number `-1.25` yields 23:59:58.250000 UTC on 1969-12-31 while the
string `"-1.25"` yields 23:59:58.750000 UTC.

To regenerate from the repository root with a loopback Firestore emulator
running, unpack each archive, record with the Python backend, then repack.

```bash
set -eu
cd backend
export PYTHONPATH=../backend-go
for unit in work-intents-more work-intents-extra work-intents-edits candidate-accept-edits staged-promote-edits candidate-due work-intents-index candidate-accept-push candidate-retry-push staged-promote-push candidate-fields candidate-wire candidate-create candidate-summary candidate-accept candidate-retry candidate-validation \
            pending-work staged-promote staged-writes task-attribution task-context work-intents workstream-detail
do
    dir=$(mktemp -d)
    archive="../backend-go/cmd/apidreplay/testdata/$unit.tar.gz"
    tar -xzf "$archive" -C "$dir"
    recorder=${unit%-push}
    recorder=${recorder%-index}
    recorder=${recorder%-edits}
    recorder=${recorder%-more}
    recorder=${recorder%-extra}
    if [ "$unit" = candidate-due ] || [ "$unit" = candidate-fields ] || [ "$unit" = candidate-wire ]; then recorder=candidate-validation; fi
    .venv/bin/python -m parity.port_goldens record --unit "$recorder" --dir "$dir" --jobs 3
    (cd "$dir" && tar --owner=0 --group=0 --mtime=@0 -cf - *.json) | gzip -n > "$archive"
done
cd ../backend-go
./scripts/with-redis.sh go test -count=1 ./cmd/apidreplay \
    -run 'Test(WorkIntentIndex|TaskReminders|StagedWrites|StagedPromote|CandidateCreate|TaskAttribution|TaskContext|WorkIntents|WorkstreamDetail|PendingWork)Python'
```

The original recordings exercise task storage with Pinecone disabled.
Verify connected provider dispatch before rollout. Connected integrations
currently leave the dispatch pending for the Python sweeper, which skips
pending rows younger than ten minutes. Promotion returns declared
action-item fields and preserves absent optional keys.
Python's promotion model accepts additional fields.
