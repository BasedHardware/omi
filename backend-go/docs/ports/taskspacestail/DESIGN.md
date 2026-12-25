# taskspacestail

The unit declares 21 HTTP routes. It has no binary registration, worker, migration or client initialization. All paths below are relative to `backend/routers/` unless otherwise specified.

## Route ownership

The audit parsed HTTP decorators on `origin/main` at `a9406ce70cd8` and compared method and literal path with Go sources read using `git show`. The shutdown hook at `task_integrations.py:953` has no HTTP method. This base includes the eight gp-38 pairs and no additional matches. Subtracting 10 peer routes leaves 21 unique pairs with zero overlap. `TestInventory` checks both sets and mounts the unit in the test shell.

| Method | New path | Python decorator |
| --- | --- | --- |
| PUT | `/v1/task-integrations/default` | `task_integrations.py:254` |
| PUT | `/v1/task-integrations/{app_key}` | `task_integrations.py:261` |
| DELETE | `/v1/task-integrations/{app_key}` | `task_integrations.py:277` |
| GET | `/v1/task-integrations/{app_key}/oauth-url` | `task_integrations.py:302` |
| POST | `/v1/task-integrations/{app_key}/tasks` | `task_integrations.py:391` |
| GET | `/v1/task-integrations/asana/workspaces` | `task_integrations.py:445` |
| GET | `/v1/task-integrations/asana/projects/{workspace_gid}` | `task_integrations.py:486` |
| GET | `/v1/task-integrations/clickup/teams` | `task_integrations.py:541` |
| GET | `/v1/task-integrations/clickup/spaces/{team_id}` | `task_integrations.py:580` |
| GET | `/v1/task-integrations/clickup/lists/{space_id}` | `task_integrations.py:621` |
| GET | `/v2/integrations/todoist/callback` | `task_integrations.py:783` |
| GET | `/v2/integrations/asana/callback` | `task_integrations.py:813` |
| GET | `/v2/integrations/google-tasks/callback` | `task_integrations.py:866` |
| GET | `/v2/integrations/clickup/callback` | `task_integrations.py:923` |
| GET | `/v1/what-matters-now` | `task_recommendations.py:127` |
| POST | `/v1/what-matters-now/evaluate` | `task_recommendations.py:151` |
| POST | `/v2/candidate-integrations/sweep` | `candidate_integration_sweep.py:17` |
| GET | `/v1/spaces/{sid}/snapshot` | `spaces.py:196` |
| POST | `/v1/spaces/{sid}/mutations` | `spaces.py:218` |
| POST | `/v1/spaces/{sid}/cursors` | `spaces.py:254` |
| POST | `/v1/wrapped/{year}/generate` | `wrapped.py:92` |

## Excluded routes

The gp-38 source is `origin/lane/cloud-w6-wave4-part-b` at `842c8dfd6efc`, `internal/api/taskintegrations/unit.go:54-75`.
The other two sources are `origin/lane/cloud-w6-d4-batch3` at `1977f982fcba`, `internal/api/review/changes.go:207-211` and `internal/api/insights/unit.go:134`.

| Method | Existing path | Python decorator | Owner |
| --- | --- | --- | --- |
| GET | `/v1/task-integrations` | `task_integrations.py:233` | taskintegrations |
| GET | `/v1/task-integrations/default` | `task_integrations.py:247` | taskintegrations |
| POST | `/v1/task-intelligence/interventions` | `task_recommendations.py:174` | taskintegrations |
| POST | `/v1/task-intelligence/feedback` | `task_recommendations.py:190` | taskintegrations |
| POST | `/v1/task-intelligence/outcomes` | `task_recommendations.py:206` | taskintegrations |
| PUT | `/v1/task-intelligence/context-snapshot` | `task_recommendations.py:222` | taskintegrations |
| PUT | `/v1/task-intelligence/open-loop-snapshot` | `task_recommendations.py:243` | taskintegrations |
| GET | `/v1/task-intelligence/debug/evaluations/{evaluation_id}` | `task_recommendations.py:264` | taskintegrations |
| GET | `/v1/spaces/{sid}/changes` | `spaces.py:177` | review |
| GET | `/v1/wrapped/{year}` | `wrapped.py:52` | insights |

## Reads

User requests pass through the apix deletion gate. The task connection store uses fenced transactions under `users/{uid}/task_integrations/{app_key}` and keeps secrets out of response models. See `../database/users.py:2952-2989` and `task_integrations.py:130-173`. Reads of Wrapped use `users/{uid}/wrapped/2025` and its timestamp heartbeat per `../database/wrapped.py:28-44,220-241`.

## Implicit state

The following ledger lists side effects even for GET requests. The unit conservatively declares mutations so a read-only mount cannot expose an exchange, refresh or generation. The only concrete clients are the injected Firestore and Redis handles. Provider, directory, cell, compute, recommendation and sweep implementations are absent from this dark unit.

| Operation | Reads and admission | Effects and boundary |
| --- | --- | --- |
| Default, connection, delete | Authenticated owner and current connection | Merge selection updates, remove explicitly null selections, preserve omitted tokens and clear a matching default atomically. `../database/users.py:2992-3056` |
| Authorization URL | Configured provider, base URL and client ID | Write `oauth_state:{state}` for 600 seconds with 32 random bytes. Reject invalid configuration before creating state. `task_integrations.py:302-372` |
| Public callbacks | Redis GETDEL and app match supply the only owner. Check the marker before exchange. | Provider exchanges code and supplies enrichment and expiry. A grant binds the fenced merge to that owner and app. HTML carries the Omi deep link, with simplified styling. `task_integrations.py:39-126,680-780,835-849,888-906` |
| Provider create and lists | Connected account and access token, optional ISO due date | Provider owns token retry and refresh persistence. Create uses a call operation ID. Asana project offsets must advance. `task_integrations.py:396-435,510-533,542-660` |
| What Matters Now | Generated compute entitlement, product eligibility and device binding. Accept legacy hash or canonical ID. | Evaluation port owns judgment and its records. Recheck product generation before release. No development fixture seeding or LLM client. `task_recommendations.py:42-171` and `../utils/client_device.py:65-94` |
| Candidate sweep | Service OIDC only, sync-job timeout | One sweep port invocation, 200 rows and 50 seconds. The job owns cursor persistence, per-owner deletion checks, leases, retry safety, dead letters and provider dispatch. Return closed counts. `../utils/task_intelligence/candidate_integration_sweeper.py:38-46,186-326,346-414` |
| Spaces | Disabled by default before body or auth. Require personal SID, active owner and cell1. | Cell port owns Postgres fences, keyset queries, mutation replay and monotonic cursor transaction. Bind HMAC-SHA256 to SID, since and address. Map 404, 409, 425 and 503 without SQL details. `spaces.py:40-174,196-279` and `../models/space_sync.py:77-178` |
| Wrapped | Only 2025. Skip compute for done or fresh processing. Disallow BYOK on new work. | Recheck and claim in Firestore, reset on error or stale heartbeat, then invoke submission port once. Generation and error persistence belong to its worker. `wrapped.py:41-50,92-145` and `../database/wrapped.py:86-112,190-218` |

Redis fixed windows use `rl:{policy}:{uid}` and fail open on counter outages per `../utils/rate_limit_config.py:99-105,260` and `spaces.py:161-174`. Cursors allow 600/minute, mutations 120/hour and Wrapped 2/day. Snapshot uses custom admission to charge starts and invalid signatures 30/hour, valid continuations 600/minute. The shell handles the other three budgets.

## Crash and race table

| Interruption or race | Result |
| --- | --- |
| OAuth callback replay or wrong provider | Atomic consumption allows only one attempt. Restart authorization after a crash. |
| Marker appears during exchange | The grant rechecks it in the write transaction. An external exchange cannot be rolled back. |
| Delete races default selection | The transaction retries against the current profile before clearing the field. |
| Provider response lost | No handler retry. Provider implementations must reconcile by operation ID before retrying a create. |
| Generation changes during evaluation | Hide the result with 404. |
| Snapshot token presented with a different SID or since | Reject with 422 and spend the start budget. |
| Concurrent Wrapped POSTs | The second claim sees processing. A crash after claim and before dispatch can be recovered after more than 15 minutes without a heartbeat. |

## Verification

Run the two package tests with `-race -count=1` through `scripts/with-firestore.sh scripts/with-redis.sh`. With `REDIS_TEST_ADDR=""` the Redis-dependent tests skip before a fixture is used. The standalone validation, signature and inventory tests run without either service.
