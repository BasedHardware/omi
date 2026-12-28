# Staged-task routes

`TestProjectionUsesTerminalEvidenceAndCanonicalPrecedence` covers legacy suppression by terminal evidence, canonical precedence, relevance order and timestamp fallback.

`TestSuggestedSuppressesBySemanticIdentityAndExpiresOldRows` covers override and terminal suppression, duplicate identity and the fallback expiry boundary.

## Task route replay

Keep these units out of deployed allowlists. The full-mode registry selects
`candidate-accept` and `staged-promote` separately from the read and creation
units. `TestTaskProviderAdmission` checks the production exclusions and missing
configuration. `TestTaskProviderBindings` exercises both POST handlers and work
intents against loopback with the association index disabled.

Both handlers give the decision transaction ten seconds independent of the
client connection. The server shutdown fence still applies. The decision
stores a random attempt token, generation and task ID under
`candidate_resolution_claims/{id}.pending_reminder`. Python treats the
claim as a dictionary and checks its lease fields. The strict Candidate
schema stays unchanged. A lost commit reply can be reconciled by token.
Local dispatch has a separate ten seconds. Even on local failure, a handler
has thirty seconds to consume the marker, read the current task and send.
Consuming the marker and reading the task share a fenced transaction.
The sender independently fences its token read.

`TestDecisionReplyLost` covers a connected client and a disconnect while
the reply is withheld, then retries each route. `TestInterruptedBeforeReminder`
exits a subprocess immediately after commit. As in Python, promotion skips
an already accepted task and an explicit accept retry can send the reminder.
There is no automatic recovery. Unlike Python, Go skips subsequent replays.
An exit or lost acknowledgment after marker consumption and before the
provider call can still lose the send. Delivery to a device is best effort.
`TestDisconnectAfterCommit` covers both handlers and
`TestLocalFailureStillSendsReminder` covers recovery of a pending outbox
row without a second push.
`TestConcurrentAcceptCreatesOneTask` and `TestConcurrentPromoteCreatesOneTask`
race two callers and check the stored task and send count.

`TestTaskRemindersPython` compares method, path and canonical JSON digest per
device, ignoring arrival order. The edits fixtures commit a second writer
before local dispatch. Firestore reads (Go / Python) are 17 / 23
for a due task, 18 / 24 for three devices, 19 / 24 for stale token cleanup,
13 / 14 for completion, 30 / 34 for promotion with a deadline and 9 / 14
for explicit retry.
Concurrent deletion costs 14 / 16 for acceptance and 27 / 27 for promotion.

Full mode currently requires a loopback Firestore emulator. Set
`FCM_EMULATOR_HOST` to a loopback IP and port. Before any live selection,
verify application default credentials for FCM messages.send in
`FIRESTORE_PROJECT`, Firestore token list/read/delete and task transaction
grants and Redis invalidation. No new composite index is needed.

**Before traffic:** Python can refresh the workstream association index
when enabled. Go supports only the default Python behavior with indexing
off. Verify `OMI_PINECONE_ENABLED=false` before selecting `candidate-accept`
or `work-intents`. Go refuses to start those units without an explicit off
setting. An environment requiring vector updates must stay on Python.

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
for unit in candidate-accept-edits staged-promote-edits candidate-due candidate-accept-push candidate-retry-push staged-promote-push candidate-fields candidate-wire candidate-create candidate-summary candidate-accept candidate-retry candidate-validation \
            pending-work staged-promote staged-writes task-attribution task-context work-intents workstream-detail
do
    dir=$(mktemp -d)
    archive="../backend-go/cmd/apidreplay/testdata/$unit.tar.gz"
    tar -xzf "$archive" -C "$dir"
    recorder=${unit%-push}
    recorder=${recorder%-edits}
    if [ "$unit" = candidate-due ] || [ "$unit" = candidate-fields ] || [ "$unit" = candidate-wire ]; then recorder=candidate-validation; fi
    .venv/bin/python -m parity.port_goldens record --unit "$recorder" --dir "$dir" --jobs 3
    .venv/bin/python -m parity.port_goldens record --unit "$recorder" --dir "$dir" --jobs 3 --check
    (cd "$dir" && tar --owner=0 --group=0 --mtime=@0 -cf - *.json) | gzip -n > "$archive"
done
cd ../backend-go
./scripts/with-redis.sh go test -count=1 ./cmd/apidreplay \
    -run 'Test(TaskReminders|StagedWrites|StagedPromote|CandidateCreate|TaskAttribution|TaskContext|WorkIntents|WorkstreamDetail|PendingWork)Python'
```

The original recordings exercise task storage with Pinecone disabled.
Verify connected provider dispatch before rollout. Connected integrations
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
