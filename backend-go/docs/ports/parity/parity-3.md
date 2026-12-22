# Live Python and Go parity, 2026-12-12 UTC

**443 of 462 API observations matched strictly, up from 416.** All 77 eligible
routes had six observations. The gateways matched on all six original scenarios, up
from three, and both additional proactivity refusal cases. The consolidated
run matched 8/8 gateway scenarios. No production routing changed.

| Cohort | Before, matching cases | After, matching cases | Before, all cases pass | After, all cases pass |
| --- | ---: | ---: | ---: | ---: |
| Batch 4 | 240/264 | 246/264 | 40/44 | 41/44 |
| AuthActivity | 176/198 | 197/198 | 25/33 | 32/33 |
| API total | 416/462 | 443/462 | 65/77 | 73/77 |

The strict comparison exits 1. It reports 18 differences in fields that vary
by runtime or request and one malformed document failure. No differing
values were removed from the comparison. The independent checks below
accounted for all 19. The Python status distribution was 324 × 200, 6 × 401,
3 × 402, 76 × 404, 30 × 410, 18 × 422, 2 × 500 and 3 × 503. A matching 500
on the malformed action item counts as a wire match only.

## Method and reproduction

From `backend-go` with the cached Firestore emulator JAR, Java 21, Postgres,
Redis and the workspace Go toolchain installed, run

```bash
source ~/.local/omi-env.sh
../backend/scripts/sync-python-deps.sh
./scripts/parity/run.sh --cohort 3
```

The runner prints a private temporary directory containing the manifest,
`api.json`, `routes.txt`, `gateway.json` and process logs. It removes the
temporary bearer cases and key set on exit. A new run uses clean local
stores. Python served the unmodified `main:app` with offline providers and
`llm_gateway.main:app` with a loopback OpenAI base. The repository network
guard was active in both processes. Firebase Admin used emulator verification
mode. Go verified the same synthetic tokens against a fresh local RSA public
key. Only the disposable Auth emulator received synthetic users.

The historical baseline used merge `91785c0a8c` plus local fixture wiring and the
Cache-Control comparison, before response fixes. The rerun used the same scenarios with claims from the Auth emulator. Batch 4 follows `cmd/apid/batch_test.go`. Full mode
allows the 33 activity-gated GETs on the emulator. Only the manifest's read
GETs and HEAD were dispatched. Six read POSTs were reported as
`unsupported_method` and received no requests. They are listed below.

Each route ran as empty, single, many, soft-deleted, locked and malformed
users, in that order. The seed uses fixed IDs, timestamps and document data.
Some routes ignore user data. For example, health and retired routes are
static, release reads exercise missing data or required headers, the map
checks invalid inputs, and the offline search index has no candidates.
The six cases do not imply six distinct responses for every endpoint.
The locked action item and both related conversation reads exercised 402.

The runner uses `apiddiff --require-coverage` with explicit loopback bases.
It checks status, parsed media type, Cache-Control, JSON shape, array order,
nulls, missing fields and numeric types. JSON object order is ignored and
other bodies are compared as bytes. It does not measure production latency,
real provider behavior, every valid parameter combination or the order of
arbitrary API object keys.

## Go fixes

- Offline action-item search returns an empty candidate list. Disabled
  messaging channels list links without requiring a plan reader.
- Frame status supplies a missing request ID from the owner-scoped snapshot.
  Checkpoint reads skip extra fields rejected by Python's strict schema by
  rejecting the whole malformed row.
- Missing desktop release headers return FastAPI's 422 detail. Webhook enum
  failures include the expected choices. Invalid recap timestamps now reach
  the existing 503 path for list, search and detail.
- Gateway authentication refusals carry the request ID. OpenAI chat streaming
  requests include usage. Go waits for an event before committing, flushes
  SSE data, annotates usage and records the attempt. The stream comparison
  covers a successful local stream and a capability refusal. It does not
  establish parity for all stream failures or other provider protocols.

## Runtime and clock checks

The root and health endpoints identify Python as `python` and Go as `go`.
The 12 responses differed only at `/runtime_implementation`. The disabled
feed's six pairs differed only at `/server_time`. The runner independently
repeated each request and checked both runtime names and that each UTC
timestamp fell between local request start and response completion. All
18 checks passed. Reporting Python as the Go runtime or freezing server
time would give callers incorrect information.

## python_bug

One case, `GET /v1/frame-requests/status/malformed0`, returned Python 500
with plain text `Internal Server Error` and Go 503 with JSON detail
`Screen frames unavailable`. The Python log showed
`database.read_boundary.MalformedDocError` for
`users/parity-malformed/frame_requests/malformed0`. Strict parsing in
`backend/database/frame_requests.py` rejected the invalid creation date
and unexpected name and description fields. The exception escaped through
ASGI. This is an unhandled validation exception with no known client
dependency. Go retains its structured unavailable response.

## Gateway

One loopback provider on port 18089 served both binaries. Comparisons cover
upstream path, authorization, media type and decoded request object, exact
downstream body including SSE framing, status, Content-Type, Cache-Control,
WWW-Authenticate, Retry-After and X-Omi headers. Refusals made no provider
calls. The successful cases made one call per gateway.

| POST /v1/chat/completions scenario | Before | After | Status after |
| --- | --- | --- | ---: |
| Structured completion | Pass | Pass | 200 |
| Unsupported structured stream | Pass | Pass | 400 |
| Conversation structure stream | Fail | Pass | 200 |
| Invalid service token | Fail | Pass | 401 |
| Missing caller | Fail | Pass | 403 |
| Unknown lane | Pass | Pass | 404 |
| Uppercase proactivity item | Unmeasured | Pass | 400 |
| Disabled proactivity producer | Unmeasured | Pass | 400 |

Both new responses matched Python's `invalid_request` code and message.
The Python producer registry is empty. Go tests use a synthetic enabled
producer to cover call attribution, the allowed steps and the phrase-only
restriction. The gateway still refuses to spend without a budget implementation.

## API route results

Each cell counts strict matching observations. A route passes when all six match.

| Unit | Method and route | Before | After |
| --- | --- | ---: | ---: |
| action-items | `GET /v1/action-items` | Pass 6/6 | Pass 6/6 |
| action-items | `GET /v1/action-items/ids` | Pass 6/6 | Pass 6/6 |
| action-items | `GET /v1/action-items/pending-sync` | Pass 6/6 | Pass 6/6 |
| action-items | `GET /v1/action-items/search` | Fail 0/6 | Pass 6/6 |
| action-items | `GET /v1/action-items/{action_item_id}` | Pass 6/6 | Pass 6/6 |
| action-items | `GET /v1/conversations/{conversation_id}/action-items` | Pass 6/6 | Pass 6/6 |
| action-items | `GET /v1/conversations/{conversation_id}/action-items/count` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/app-capabilities` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/app-categories` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/app/payment-plans` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/app/plans` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/app/proactive-notification-scopes` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/approved-apps` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/apps` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/apps/enabled` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/apps/popular` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/apps/tester/check` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/apps/{app_id}` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v1/apps/{app_id}/reviews` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v2/apps` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v2/apps/capability/{capability_id}/grouped` | Pass 6/6 | Pass 6/6 |
| appscatalog | `GET /v2/apps/search` | Pass 6/6 | Pass 6/6 |
| desktop | `GET /.well-known/apple-developer-domain-association.txt` | Pass 6/6 | Pass 6/6 |
| desktop | `GET /health` | Fail 0/6 | Fail 0/6 |
| desktop | `GET /ready` | Pass 6/6 | Pass 6/6 |
| desktop | `GET /v2/agent/status` | Pass 6/6 | Pass 6/6 |
| desktop | `GET /` | Fail 0/6 | Fail 0/6 |
| edge | `GET /metrics` | Pass 6/6 | Pass 6/6 |
| edge | `GET /v1/flags` | Pass 6/6 | Pass 6/6 |
| edge | `GET /v1/frame-requests/temporary/{request_id}/image` | Pass 6/6 | Pass 6/6 |
| edge | `GET /v1/health` | Pass 6/6 | Pass 6/6 |
| edge | `GET /v1/jit/knowledge-ledger/mirror-snapshot` | Pass 6/6 | Pass 6/6 |
| edge | `GET /v1/jit/knowledge-ledger/prompt-snapshot` | Pass 6/6 | Pass 6/6 |
| edge | `GET /v1/jit/rollout-decision` | Pass 6/6 | Pass 6/6 |
| edge | `GET /v1/jit/trigger-snapshot` | Pass 6/6 | Pass 6/6 |
| edge | `GET /v1/proactivity/feed` | Fail 0/6 | Fail 0/6 |
| edge | `GET /v1/static-map` | Pass 6/6 | Pass 6/6 |
| edge | `GET /v1/trends` | Pass 6/6 | Pass 6/6 |
| edge | `HEAD /v1/health` | Pass 6/6 | Pass 6/6 |
| integrations | `GET /v1/calendar/meetings` | Pass 6/6 | Pass 6/6 |
| integrations | `GET /v1/calendar/meetings/{meeting_id}` | Pass 6/6 | Pass 6/6 |
| integrations | `GET /v1/calendar/onboarding/status` | Pass 6/6 | Pass 6/6 |
| integrations | `GET /v1/import/jobs` | Pass 6/6 | Pass 6/6 |
| integrations | `GET /v1/import/jobs/{job_id}` | Pass 6/6 | Pass 6/6 |
| integrations | `GET /v1/integrations/{app_key}` | Pass 6/6 | Pass 6/6 |
| integrations | `GET /v1/messaging/links` | Fail 0/6 | Pass 6/6 |
| integrations | `GET /v1/x/connection-status` | Pass 6/6 | Pass 6/6 |
| integrations | `GET /v1/x/posts` | Pass 6/6 | Pass 6/6 |
| screen-frames | `GET /v1/conversations/{conversation_id}/photos/{photo_id}/image` | Pass 6/6 | Pass 6/6 |
| screen-frames | `GET /v1/frame-requests/status/{request_id}` | Fail 1/6 | Fail 5/6 |
| screen-frames | `GET /v1/screen-activity` | Pass 6/6 | Pass 6/6 |
| screen-frames | `GET /v1/screen-activity/summary` | Pass 6/6 | Pass 6/6 |
| screen-frames | `GET /v1/screen-frame-egress/settings` | Pass 6/6 | Pass 6/6 |
| updates | `GET /v2/desktop/appcast.xml` | Pass 6/6 | Pass 6/6 |
| updates | `GET /v2/desktop/download/beta` | Pass 6/6 | Pass 6/6 |
| updates | `GET /v2/desktop/download/latest` | Pass 6/6 | Pass 6/6 |
| updates | `GET /v2/desktop/download/windows` | Pass 6/6 | Pass 6/6 |
| updates | `GET /v2/desktop/previews/{slug}` | Pass 6/6 | Pass 6/6 |
| updates | `GET /v2/desktop/previews/{slug}/{source_sha}` | Pass 6/6 | Pass 6/6 |
| updates | `GET /v2/desktop/releases/{release_id}` | Fail 0/6 | Pass 6/6 |
| updates | `GET /v2/desktop/update-feed/windows` | Pass 6/6 | Pass 6/6 |
| updates | `GET /v2/desktop/update-policy` | Pass 6/6 | Pass 6/6 |
| updates | `GET /v2/firmware/latest` | Pass 6/6 | Pass 6/6 |
| updates | `GET /v2/firmware/stable` | Pass 6/6 | Pass 6/6 |
| updates | `GET /v2/firmware/version` | Pass 6/6 | Pass 6/6 |
| user-content | `GET /v1/users/analytics/memory_summary` | Pass 6/6 | Pass 6/6 |
| user-content | `GET /v1/users/daily-summaries` | Fail 5/6 | Pass 6/6 |
| user-content | `GET /v1/users/daily-summaries/search` | Fail 5/6 | Pass 6/6 |
| user-content | `GET /v1/users/daily-summaries/{summary_id}` | Fail 5/6 | Pass 6/6 |
| user-content | `GET /v1/users/developer/webhook/{wtype}` | Fail 5/6 | Pass 6/6 |
| user-content | `GET /v1/users/people` | Pass 6/6 | Pass 6/6 |
| user-content | `GET /v1/users/people/{person_id}` | Pass 6/6 | Pass 6/6 |
| workstreams | `GET /v1/focus-sessions` | Pass 6/6 | Pass 6/6 |
| workstreams | `GET /v1/focus-stats` | Pass 6/6 | Pass 6/6 |
| workstreams | `GET /v1/workstreams/{workstream_id}/artifacts` | Pass 6/6 | Pass 6/6 |
| workstreams | `GET /v1/workstreams/{workstream_id}/checkpoints` | Fail 5/6 | Pass 6/6 |
| workstreams | `GET /v1/workstreams/{workstream_id}/events` | Pass 6/6 | Pass 6/6 |

### Unsupported methods

- `POST /v2/agent/provision`
- `POST /v2/agent/vm/stop-self`
- `POST /v1/jit/proactivity/reservations`
- `POST /v1/jit/trigger-feedback`
- `POST /v1/proactivity/items/{item_id}/outcomes`
- `POST /v3/memories/{memory_id}/use`
