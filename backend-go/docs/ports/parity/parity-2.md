# Parity 2 · 2026-12-12 UTC

The consolidated branch was rerun live against the locked FastAPI app.

**309 of 318 strict comparisons passed, up from 243.** All six cases passed on 48 of 53 GET routes, up from 36. Both runs covered every eligible route. Nine differences remain and `apiddiff --require-coverage` exits 1. No production routing changed.

## Reproduction

Run from `backend-go` with the local Go tools, Java, cached Firestore emulator, Firebase CLI and Redis available.

```bash
source ~/.local/omi-env.sh
../backend/scripts/sync-python-deps.sh
scripts/parity/run.sh --cohort 2
REVIEW_SURFACE_MODE=on scripts/parity/run.sh --cohort 2
```

The runner starts FastAPI from the locked Python 3.11 environment and a read-only apid with fresh loopback Auth, Firestore and Redis. It signs the Auth emulator claims with a disposable RSA key for the Go verifier. The shared runner retains all nine strict differences and checks their classifications separately. The historical baseline used merge aaf5682645 with only the local JWKS transport added to apid. Both measurements used the same seed and Cache-Control comparison. Python source was unchanged.

Each route has six cases in order of empty, single, many, soft-deleted, locked and malformed users. The journal and recap fixtures use UTC midnight as their daily anchor. The labels describe the user data. Some endpoints ignore those fields or have global state, such as announcements. Required queries are omitted in the malformed case. The comparison checks HTTP status, media type, Cache-Control, structured JSON including numeric types and array order, or raw non-JSON bytes. It ignores JSON object order and media type parameters. No client dependency on object order was identified.

## Strict results

Each pair gives **passed / failed**. Status counts describe the reference responses after the fixes. Matching errors are included, even the shared malformed folder failure.

| Unit | GET path | Before | After | Python status × count |
| --- | --- | ---: | ---: | --- |
| chat-sessions | `/v1/users/stats/chat-messages` | 6 / 0 | 6 / 0 | 200 × 6 |
| chat-sessions | `/v2/chat-sessions` | 6 / 0 | 6 / 0 | 200 × 6 |
| chat-sessions | `/v2/chat-sessions/{session_id}` | 5 / 1 | 5 / 1 | 200 × 4, 404 × 1, 500 × 1 |
| chat-sessions | `/v2/desktop/messages` | 6 / 0 | 6 / 0 | 200 × 6 |
| chat-sessions | `/v2/desktop/messages/reconcile` | 6 / 0 | 6 / 0 | 200 × 6 |
| conversations | `/v1/conversations/count` | 6 / 0 | 6 / 0 | 200 × 6 |
| conversations | `/v1/conversations/hidden-noise-counts` | 5 / 1 | 6 / 0 | 200 × 5, 422 × 1 |
| entitlements | `/v1/users/me/llm-usage` | 6 / 0 | 6 / 0 | 200 × 6 |
| entitlements | `/v1/users/me/llm-usage/top-features` | 6 / 0 | 6 / 0 | 200 × 6 |
| entitlements | `/v1/users/me/llm-usage/total` | 0 / 6 | 6 / 0 | 200 × 6 |
| entitlements | `/v1/users/me/paywall` | 6 / 0 | 6 / 0 | 200 × 6 |
| entitlements | `/v1/users/me/trial` | 6 / 0 | 6 / 0 | 200 × 6 |
| entitlements | `/v1/users/me/usage` | 6 / 0 | 6 / 0 | 200 × 6 |
| folders | `/v1/folders/{folder_id}` | 6 / 0 | 6 / 0 | 200 × 4, 404 × 1, 500 × 1 |
| folders | `/v1/folders/{folder_id}/conversations` | 6 / 0 | 6 / 0 | 200 × 5, 404 × 1 |
| goals | `/v1/daily-score` | 6 / 0 | 6 / 0 | 200 × 6 |
| goals | `/v1/goals` | 2 / 4 | 6 / 0 | 200 × 6 |
| goals | `/v1/goals/all` | 2 / 4 | 6 / 0 | 200 × 6 |
| goals | `/v1/goals/canonical/list` | 2 / 4 | 6 / 0 | 200 × 6 |
| goals | `/v1/goals/{goal_id}` | 1 / 5 | 5 / 1 | 200 × 5, 404 × 1 |
| goals | `/v1/goals/{goal_id}/detail` | 1 / 5 | 5 / 1 | 200 × 4, 404 × 1, 500 × 1 |
| goals | `/v1/goals/{goal_id}/history` | 2 / 4 | 6 / 0 | 200 × 6 |
| goals | `/v1/goals/{goal_id}/progress-events` | 6 / 0 | 6 / 0 | 200 × 6 |
| goals | `/v1/scores` | 0 / 6 | 6 / 0 | 200 × 6 |
| insights | `/v1/advice` | 6 / 0 | 6 / 0 | 200 × 6 |
| insights | `/v1/knowledge-graph` | 6 / 0 | 6 / 0 | 200 × 6 |
| insights | `/v1/knowledge-graph/canonical` | 6 / 0 | 6 / 0 | 503 × 6 |
| insights | `/v1/wrapped/{year}` | 6 / 0 | 6 / 0 | 200 × 6 |
| memories | `/v3/memories/review-queue/{review_id}` | 6 / 0 | 6 / 0 | 200 × 5, 404 × 1 |
| review | `/v1/entities` | 0 / 6 | 6 / 0 | 404 × 6 |
| review | `/v1/review/changes` | 0 / 6 | 6 / 0 | 404 × 6 |
| review | `/v1/review/open-loops` | 0 / 6 | 6 / 0 | 404 × 6 |
| review | `/v1/spaces/{sid}/changes` | 0 / 6 | 6 / 0 | 503 × 6 |
| staged-tasks | `/v1/candidates` | 6 / 0 | 6 / 0 | 200 × 6 |
| staged-tasks | `/v1/candidates/control` | 6 / 0 | 6 / 0 | 200 × 6 |
| staged-tasks | `/v1/candidates/{candidate_id}` | 6 / 0 | 6 / 0 | 200 × 4, 404 × 2 |
| staged-tasks | `/v1/staged-tasks` | 5 / 1 | 5 / 1 | 200 × 5, 500 × 1 |
| telemetry | `/email/unsubscribe` | 6 / 0 | 6 / 0 | 400 × 6 |
| telemetry | `/v1/announcements/all` | 6 / 0 | 6 / 0 | 200 × 6 |
| telemetry | `/v1/announcements/changelogs` | 6 / 0 | 6 / 0 | 200 × 6 |
| telemetry | `/v1/announcements/features` | 6 / 0 | 6 / 0 | 200 × 5, 422 × 1 |
| telemetry | `/v1/announcements/general` | 6 / 0 | 6 / 0 | 200 × 6 |
| telemetry | `/v1/announcements/{announcement_id}` | 6 / 0 | 6 / 0 | 200 × 4, 404 × 2 |
| telemetry | `/v1/telemetry/client/aggregates` | 1 / 5 | 1 / 5 | 200 × 5, 422 × 1 |
| users | `/v1/users/assistant-settings` | 6 / 0 | 6 / 0 | 200 × 6 |
| users | `/v1/users/available-languages` | 6 / 0 | 6 / 0 | 200 × 6 |
| users | `/v1/users/language` | 6 / 0 | 6 / 0 | 200 × 6 |
| users | `/v1/users/location-context-consent` | 6 / 0 | 6 / 0 | 200 × 6 |
| users | `/v1/users/private-cloud-sync` | 6 / 0 | 6 / 0 | 200 × 6 |
| users | `/v1/users/profile` | 1 / 5 | 6 / 0 | 200 × 5, 410 × 1 |
| users | `/v1/users/store-recording-permission` | 6 / 0 | 6 / 0 | 200 × 6 |
| users | `/v1/users/training-data-opt-in` | 6 / 0 | 6 / 0 | 200 × 6 |
| users | `/v1/users/transcription-preferences` | 6 / 0 | 6 / 0 | 200 × 6 |

## Changes and remaining differences

- Go preserves whole-valued floats in goals, metric aliases, history, scores and total LLM cost. It retains integer counts.
- Hidden-noise validation reports both missing date fields in request order. Profiles include stored language and recording permission, including false. The Go profile remains an explicit projection. Python allows extra fields, so untested profile keys can still differ.
- Review and Spaces now respect Python's default disabled settings. The earlier branch run with Review on matched all 24 Review cases including 17 successful reads, one validation error and six disabled Spaces responses. The canonical knowledge graph returned 503 on both sides. These cases provide no evidence for an enabled Spaces backend or a populated canonical graph.
- Five aggregate responses differ only at `/generated_at` (cases 44, 97, 150, 203 and 256). Case 285 falls back to the current time for both dates on a malformed goal. Go now truncates its fallback to microseconds. The separate check re-requested all six pairs and verified consistent UTC timestamps within each request window. The strict totals retain all six differences.

### python_bug

The malformed seed supplies `created_at="invalid"` and omits other required fields. These failures occur during response validation. No client dependency on the crashes was identified.

| Case | Python evidence | Go result |
| --- | --- | --- |
| 268 · chat session | FastAPI ResponseValidationError on created_at and updated_at, HTTP 500 text/plain | 200 with fallback dates |
| 286 · goal detail | routers/goals.py get_goal_detail raises Pydantic GoalResponse validation errors for both dates, HTTP 500 text/plain | 200 with fallback dates |
| 302 · staged tasks | FastAPI ResponseValidationError on items[0].created_at and updated_at, HTTP 500 text/plain | 200 |
| 279 · folder | FastAPI ResponseValidationError on missing name, invalid created_at and missing updated_at | Existing 500 matches, no behavior added |

### Boundaries

The four mountable POSTs for legacy restoration and migrations are unsupported by apiddiff. The read-only manifest excludes conversation detail because paid-lock recovery can write. No eligible GET returned 402. The locked conversation error is checked separately by `TestLockedConversationPaymentDetail` against the detail in `backend/routers/conversations.py`. This is unit coverage only. The runner leaves all excluded routes out of the comparison.
