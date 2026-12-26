# Staged-task routes

`TestProjectionUsesTerminalEvidenceAndCanonicalPrecedence` covers legacy suppression by terminal evidence, canonical precedence, relevance order and timestamp fallback.

`TestSuggestedSuppressesBySemanticIdentityAndExpiresOldRows` covers override and terminal suppression, duplicate identity and the fallback expiry boundary.

## Promotion and acceptance

The full-mode `staged-promote` unit ranks the same projection as GET. It reads
continuation pages before ranking, including when the best row is past 5,000.
A warm negative cache still checks the generation. Candidate aliases and
semantic claims precede resolution. Acceptance writes the task, receipt,
optional summary link and integration outbox within the tenant fence.

Keep the new units out of serving allowlists. Local acceptance covers missing
and disconnected default integrations. Connected dispatches stay pending for
the Python sweeper. Immediate provider delivery and device reminder sync
remain rollout blockers. Work intent replays use the default Pinecone setting
(off). Keep Python responsible for vector refresh when enabled. The candidate,
attribution and work intent units use the Firebase auth declared in the policy
manifest. The replay harness substitutes a fixture principal.

## Reproduce the task corpus

From backend, run

```sh
../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go OMI_PINECONE_ENABLED=false .venv/bin/python -m parity.port_goldens.task_cases
```

Each archive in `parity/port_goldens/tasks` contains the input cases and the
recorder manifest. The recorder runs each request through Python. To replay
from backend-go, run

```sh
./scripts/with-firestore.sh ./scripts/with-redis.sh go test -count=1 -v ./cmd/apidreplay -run 'TestStaged|TestPendingWork|TestCandidate|TestTask|TestWorkstreamDetail|TestScreenAdmission|TestWorkIntents'
```

Replay compares status, headers, typed JSON, changed documents and Redis
entries including TTLs. Version tokens must be 32 lowercase hex digits and
match their marker keys. The tests log Firestore reads per request.

## Rollout checklist

* Recalculate the combined apid series budget after merging parallel units.
* Verify Firestore read and write grants for tenant collections, including
  workflow control, task links, aliases, claims, outbox, settings, attention,
  journal, goals and attribution receipts. Verify the existing candidate and
  action item indexes, conversation status queries and attribution chain plus
  account generation filters against the production index definitions.
* Verify Redis scripting, expiry, sorted set and hash permissions. OAuth
  initiation needs BASE_API_URL and the TODOIST_CLIENT_ID, GOOGLE_TASKS_CLIENT_ID,
  CLICKUP_CLIENT_ID and ASANA_CLIENT_ID settings. Keep the Python callbacks serving until the Go
  callbacks have the same Redis GETDEL access, provider secret grants and
  egress. Callback exchanges also need TODOIST_CLIENT_SECRET and
  CLICKUP_CLIENT_SECRET. Todoist exchanges use todoist.com.
* Review read amplification on duplicate promotion, staged clears and
  workstream detail before serving. The emulator does not enforce composite
  index availability or measure billed reads.

Directory reads use api.clickup.com and app.asana.com. Task creation also
uses api.todoist.com and tasks.googleapis.com. Asana reads and task creation
can refresh OAuth grants. Provision ASANA_CLIENT_SECRET, GOOGLE_TASKS_CLIENT_SECRET
and the corresponding client IDs only on the processes that need them.
Google Tasks refresh uses oauth2.googleapis.com. Keep the callback state in
the same Redis database as the Python consumers. Do not enable external
writes until deletion checks and retry semantics have been reviewed.
The replay provider is loopback only and compares method, path, query,
synthetic authorization, call count, order and body digest.

## Measured Firestore reads

These are per-request counts from the Go accounting callback and the Python
recorder. The inputs are the named cases under `parity/port_goldens/tasks`.
The large promotion case scans 5,001 source rows.

| Case | Go | Python |
| --- | ---: | ---: |
| staged-promote-empty | 6 | 6 |
| staged-promote-warm | 3 | 4 |
| staged-promote-one | 32 | 34 |
| staged-promote-duplicate | 21 | 17 |
| staged-promote-many | 34 | 36 |
| staged-promote-deep | 5032 | 5034 |
| staged-list-one | 5 | 6 |
| staged-writes-create-simple | 8 | 8 |
| staged-writes-clear-one | 17 | 14 |
| candidate-create-one | 8 | 8 |
| candidate-accept-one | 17 | 23 |
| candidate-retry-one | 11 | 14 |
| candidate-summary-one | 11 | 9 |
| pending-work-one | 7 | 7 |
| task-attention-list-one | 5 | 6 |
| task-presence-owned-ids | 7 | 8 |
| work-intents-task | 6 | 7 |
| workstream-detail-one | 11 | 8 |
| task-journal-post-events-one | 5 | 6 |
| task-stream-patch-one | 5 | 6 |
| task-goals-create-one | 3 | 4 |
| task-canonical-create-one | 4 | 5 |
| task-settings-default-one | 2 | 4 |
| task-oauth-asana | 1 | 3 |
| task-clickup-lists-one | 3 | 4 |
| task-asana-projects-one | 3 | 4 |
| task-asana-workspaces-rotated | 5 | 6 |
| task-attribution-interventions-one | 4 | 6 |
| task-attribution-outcomes-one | 5 | 8 |
| task-context-context-snapshot-one | 11 | 12 |
| task-context-feedback-one | 5 | 7 |
| screen-admission-one | 3 | 4 |
| task-provider-asana-one | 3 | 4 |
| task-provider-clickup-one | 3 | 4 |
| task-provider-google-tasks-one | 3 | 4 |
| task-provider-todoist-one | 3 | 4 |
| task-callback-asana-one | 2 | 2 |
| task-callback-clickup-one | 2 | 2 |
| task-callback-google-tasks-one | 2 | 2 |
| task-callback-todoist-one | 2 | 2 |

## Handoff boundaries

The retained units cover staged reads and writes, bulk promotion, candidate
creation and decisions, workstream detail and journal, pending work,
attention list/seen/dismiss, goals, presence, admission, task integrations
and task intelligence receipts. The archives include older migration
responses that were already mounted. Keep the Python handlers until the
auth, generation and external effects above have been checked at cutover.
The staged scan does not consume the optional S5 compatibility cache.
The emulator proof uses the default setting. Validation of less common
reminder payloads and ISO week dates still needs coverage.

Leave the scheduler sweep and attention retries on Python. They need a
lease-aware dispatcher and the conversation reprocessing worker. The
task-bearing conversation page needs paid lock recovery and search.
The screen gate, recommendation evaluation and goal suggestions/advice
need the managed compute decision and model clients. Do not substitute
the admission response for the gate.

No direct client was found for single staged promotion, legacy migration
and restore, candidate drain and migration, task-goal migration, open-loop
snapshot, evaluation debug, goal progress extraction or spaces routes.
Retire their Python registrations after confirming there are no external
callers. Keep helpers used by the bulk promotion path.

## Verification scope

From backend-go, the individual checks for this lane use the following
package list in Bash. The wrapper scripts supply the local stores.

```bash
packages=(./internal/api/stagedtasks ./internal/adapters/stagedtaskstore
  ./cmd/apidreplay ./cmd/apid
  ./internal/api/workstreams ./internal/adapters/workstreamstore
  ./internal/api/taskintegrations ./internal/adapters/taskintegrationsstore/...
  ./internal/api/pipelinehttp ./internal/adapters/pipelinehttpstore
  ./internal/api/goals ./internal/adapters/goalstore)
go build ./...
go vet ./...
go run ./tools/archcheck .
golangci-lint run "${packages[@]}"
make apiddiff
./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh \
  bash -c 'go test ./cmd/apid && go test -race -count=1 "$@"' _ "${packages[@]}"
```

The read-only coverage check does not replay these writes. Run the recorded
corpus above to compare them. The Python harness provides its own Redis
fixture. The Go replay runs against Redis and Firestore, with loopback
HTTP responses for providers. A match covers only the recorded cases and
headers. It does not establish production grant, quota or index readiness.
