# Candidate control proof

**Adding or changing a unit** (keeps unit PRs from conflicting with each other):
1. Register it in `registeredUnits` (`selection.go`) in unit-name order, and in `requiresRedis` (`registry.go`), one name per line, sorted, if it needs no Redis.
2. Run `go test ./cmd/apid -run TestCombinedInventory -update` to rewrite `testdata/routes.jsonl`.
3. Add or change the unit's one row in the [unit table](#local-registry-and-docker-proof), in name order; the test prints the expected row.
4. Never hand-edit a route count anywhere: totals are not written down, and the smoke script derives its allowlist.

Run from `backend-go` with a loopback Firestore emulator and an RSA public JWKS
for test Firebase tokens. Only the `apidfixture` build reads the fixture key set;
the production binary (no build tag) verifies against Google's published keys
and never reads `APID_FIREBASE_JWKS_FILE`, so it refuses this proof. The Firestore project and the token audience must be
the same `demo-*` project.

```sh
FIRESTORE_PROJECT=demo-apid \
FIRESTORE_EMULATOR_HOST=127.0.0.1:8085 \
APID_FIREBASE_JWKS_FILE=/path/to/local-public-jwks.json \
go run -tags apidfixture ./cmd/apid --allowlist candidatescontrol
```

The listener defaults to `127.0.0.1:8080`. `/healthz` checks the listener,
`/readyz` checks the emulator, and `GET /v1/candidates/control` verifies the
caller and reads the control document in a deletion-fenced read-only snapshot.
The response matches the stored-generation projection in
`backend/routers/candidates.py` for demo accounts. This proof has no release
or routing configuration. Python continues to handle production authentication,
including BYOK and account routing, and its desktop transport-failure fixture.

```sh
env TEST_FIRESTORE_REQUIRED=1 ./scripts/with-firestore.sh go test -race -count=1 -v ./cmd/apid
```

Only exact GET paths are served. Both addresses require literal loopback IPs
and numeric ports. The one exception: `--mode=read-only` may bind the API
listener to `0.0.0.0:<port>` for the dark canary NEG, and the ops listener to
`0.0.0.0:<port>` for the Managed Prometheus scrape
([deploy/apid](../../deploy/apid/README.md)); `--mode=routes` may do the same.

`--mode=routes --routes=<file> --allowlist=<units>` serves the allowlist as
read-only does, plus the exact `METHOD pattern` lines in the file, writable. A
unit that owns a listed route is built with full wiring and mounts only its
listed routes and its read-only-eligible routes; every other unit is the
read-only selection. Boot refuses a listed route that no allowlisted unit
declares, any `DELETE`, a staged-tasks write (no resolution
wiring) and an activity route without the production hook. Unlike
`--mode=all`, it uses real Firestore and may bind `0.0.0.0:<port>`. Wave W1 is
[`deploy/apid/routes/w1.txt`](../../deploy/apid/routes/w1.txt);
`--dump-routes --mode=routes` marks its rows `"writable": true`.

In `--mode=routes` the activity routes (`AuthWithActivityHooks`) record Python's
platform and device activity through the writer the telemetry routes use, with
the same Redis throttle keys; without Redis they do not mount. Each listed
route's writes are counted in
`omi_apid_write_total{route,store,effect,outcome}` (every series starts at 0),
and a request answered below 500 after a write error is counted once in
`omi_apid_write_failed_requests_total{route}`. A request answered 4xx before
any write counts its primary effect `fenced` (403) or `refused`. A fenced
commit that rotates an owner's `batch_pipeline_privacy` token also writes
Python's `batch-privacy-write-window:v1` Redis marker. These counters are on the
ops listener's `/metrics`, which the `podMonitoring.enabled` scrape reads.
Port zero is allowed only for a loopback listener. Each flag may
appear once. Startup validates and snapshots the public JWKS (64 KiB maximum,
unique key IDs, RSA keys of at least 2048 bits). Restart to pick up key changes.
The bound address is printed on stdout and JSON logs go to stderr. An unavailable
emulator returns 503 on readiness while health stays live. SIGTERM and SIGINT
allow up to ten seconds for HTTP requests to drain.

## Local registry and Docker proof

Run these commands from `backend-go`. The inventory requires no credentials,
stores or listeners. Omitting the dump allowlist includes every registered unit.
Rows sort by unit, method and path. The Candidate proof and probes are separate.

```sh
go run ./cmd/apid --dump-routes --mode=all
go run ./cmd/apid --dump-routes --mode=read-only
./scripts/smoke-apid.sh
```

[`testdata/routes.jsonl`](testdata/routes.jsonl) pins every registered route, one
read-only dump row per line: unit, method, path, effect, `auth_activity`, `python_activity` and
`mountable_in_mode`. `TestCombinedInventory` compares it with the registry and checks the
unit table below against the same rows. After adding or changing a route, run
`go test ./cmd/apid -run TestCombinedInventory -update` and add the unit's table row; a unit
added on another branch then touches other lines. Totals are not written down: count them
from the file.

`--dump-routes --stubs` adds `stubs` to each row: the providers that do nothing behind that route
(`stubs.go`). The [oracle gate](../../internal/apiddiff/README.md#oracle-gate) refuses such a route.

`auth_activity` is Go's admission policy for the route, not a statement about Python.
`python_activity` is what Python does: `records` where its auth dependency
(`get_current_user_uid` or `get_current_user_uid_no_byok_validation`) writes `users/{uid}`
platform fields and `users/{uid}/client_devices/{id}`, `none` where it does not, `absent` where
Python has no such route. [`python_activity.json`](python_activity.json) holds it, generated by
`scripts/parity/python_activity.py` from the FastAPI app's dependency graph;
`TestPythonActivityCoversInventory` fails when it misses a route.

On a `read_only` route marked `records`, apid records as Python does only when
`APID_READONLY_ACTIVITY=on` (SCA-9306): same writer, fields and Redis throttle as the
`with_activity_hooks` routes, after the deletion gate and fences and before the rate limit, as
Python records before `with_rate_limit` counts. Otherwise a `read_only` route records nothing.
The prod chart cannot set the variable, and the writes need the `apidFirestoreWrite` grant.
`cmd/apidreplay` `TestActivityOnReadOnlyRoutes` replays twelve recorded Python cases.

Read GETs that declare `auth_activity=with_activity_hooks` require full mode because
admission can write. The emulator hook counts admissions without storing device hints or
recovering content. The four developer-key integrations routes remain outside this proof.

Read-only serving admits pure reads and the cache reads approved by exact unit, method and
path. The dump marks excluded routes with `mountable_in_mode=false`. Mixed units bind only
the eligible subset. Selecting a full-only unit rejects the entire read-only
allowlist before any client opens.

| Unit | Routes | Read handlers | Read GETs | Mountable reads | Mountable GETs |
| --- | ---: | ---: | ---: | ---: | ---: |
| account-reads | 2 | 2 | 2 | 2 | 2 |
| action-items | 18 | 7 | 7 | 1 | 1 |
| app-installs | 2 | 0 | 0 | 0 | 0 |
| app-keys | 3 | 1 | 1 | 0 | 0 |
| app-notification | 1 | 0 | 0 | 0 | 0 |
| app-oauth | 1 | 1 | 1 | 1 | 1 |
| app-personas | 2 | 2 | 2 | 0 | 0 |
| app-reauthorize | 1 | 0 | 0 | 0 | 0 |
| app-removal | 1 | 0 | 0 | 0 | 0 |
| app-summary | 3 | 1 | 1 | 1 | 1 |
| app-tasks | 1 | 1 | 1 | 1 | 1 |
| appscatalog | 15 | 15 | 15 | 15 | 15 |
| authsession | 5 | 0 | 0 | 0 | 0 |
| budget-choice | 2 | 1 | 1 | 0 | 0 |
| calendar-meetings | 2 | 0 | 0 | 0 | 0 |
| calendar-onboarding | 2 | 0 | 0 | 0 | 0 |
| candidate-accept | 1 | 0 | 0 | 0 | 0 |
| candidate-create | 2 | 0 | 0 | 0 | 0 |
| chat-data | 10 | 6 | 2 | 6 | 2 |
| chat-sessions | 9 | 5 | 5 | 5 | 5 |
| compat | 10 | 5 | 5 | 1 | 1 |
| conversation-entities | 1 | 1 | 1 | 1 | 1 |
| conversations | 8 | 4 | 4 | 4 | 4 |
| convwrite | 8 | 1 | 1 | 1 | 1 |
| desktop | 7 | 7 | 5 | 7 | 5 |
| desktop-chat | 1 | 0 | 0 | 0 | 0 |
| desktop-control | 7 | 0 | 0 | 0 | 0 |
| desktop-prompts | 1 | 1 | 1 | 1 | 1 |
| desktop-realtime | 1 | 0 | 0 | 0 | 0 |
| developer-cards | 1 | 0 | 0 | 0 | 0 |
| developer-goals | 5 | 0 | 0 | 0 | 0 |
| developer-key-writes | 4 | 0 | 0 | 0 | 0 |
| developer-keys | 3 | 3 | 3 | 3 | 3 |
| developer-reads | 4 | 0 | 0 | 0 | 0 |
| device-diagnostics | 1 | 0 | 0 | 0 | 0 |
| dream-cohort | 1 | 0 | 0 | 0 | 0 |
| edge | 16 | 16 | 11 | 16 | 11 |
| entitlements | 6 | 6 | 6 | 6 | 6 |
| entity-pages | 1 | 0 | 0 | 0 | 0 |
| fair-use | 3 | 2 | 2 | 2 | 2 |
| flag-experiments | 1 | 0 | 0 | 0 | 0 |
| folders | 9 | 2 | 2 | 2 | 2 |
| goals | 18 | 9 | 9 | 9 | 9 |
| import-jobs | 2 | 0 | 0 | 0 | 0 |
| insights | 9 | 4 | 4 | 4 | 4 |
| integration-callback | 1 | 0 | 0 | 0 | 0 |
| integration-url | 1 | 0 | 0 | 0 | 0 |
| integration-writes | 3 | 0 | 0 | 0 | 0 |
| integrations | 9 | 9 | 9 | 0 | 0 |
| mcp-hosted | 9 | 9 | 3 | 9 | 3 |
| mcp-metadata | 8 | 8 | 4 | 8 | 4 |
| memories | 1 | 1 | 1 | 1 | 1 |
| memory-history | 1 | 1 | 1 | 0 | 0 |
| memory-list | 1 | 1 | 1 | 0 | 0 |
| memory-review-writes | 1 | 0 | 0 | 0 | 0 |
| memory-search | 1 | 1 | 1 | 0 | 0 |
| messaging-links | 2 | 0 | 0 | 0 | 0 |
| messaging-proofs | 1 | 0 | 0 | 0 | 0 |
| pending-work | 1 | 0 | 0 | 0 | 0 |
| phone-calls | 6 | 0 | 0 | 0 | 0 |
| review | 4 | 4 | 4 | 4 | 4 |
| screen-admission | 1 | 1 | 1 | 0 | 0 |
| screen-frames | 17 | 6 | 6 | 1 | 1 |
| searchtools | 1 | 1 | 1 | 1 | 1 |
| spaces | 3 | 1 | 1 | 1 | 1 |
| speakers | 12 | 5 | 5 | 5 | 5 |
| speakerstail | 4 | 1 | 1 | 0 | 0 |
| speech-stt-availability | 1 | 1 | 1 | 1 | 1 |
| staged-promote | 1 | 0 | 0 | 0 | 0 |
| staged-tasks | 10 | 8 | 4 | 8 | 4 |
| staged-writes | 4 | 0 | 0 | 0 | 0 |
| synchttp-audio-file | 1 | 0 | 0 | 0 | 0 |
| synchttp-audio-precache | 1 | 0 | 0 | 0 | 0 |
| synchttp-audio-urls | 1 | 0 | 0 | 0 | 0 |
| synchttp-capture-end | 1 | 0 | 0 | 0 | 0 |
| synchttp-capture-manifest | 1 | 0 | 0 | 0 | 0 |
| synchttp-capture-receipts | 1 | 0 | 0 | 0 | 0 |
| synchttp-capture-upload | 1 | 0 | 0 | 0 | 0 |
| synchttp-held-manifest | 1 | 1 | 1 | 1 | 1 |
| synchttp-receipts-wait | 1 | 1 | 0 | 1 | 0 |
| synchttp-status-poll | 1 | 1 | 1 | 1 | 1 |
| synchttp-upload | 3 | 1 | 0 | 0 | 0 |
| task-asana | 2 | 0 | 0 | 0 | 0 |
| task-attribution | 2 | 0 | 0 | 0 | 0 |
| task-callback | 4 | 0 | 0 | 0 | 0 |
| task-clickup | 3 | 0 | 0 | 0 | 0 |
| task-context | 2 | 0 | 0 | 0 | 0 |
| task-integrations-reads | 2 | 2 | 2 | 2 | 2 |
| task-oauth | 1 | 0 | 0 | 0 | 0 |
| task-presence | 1 | 1 | 0 | 1 | 0 |
| task-provider | 1 | 0 | 0 | 0 | 0 |
| task-settings | 3 | 0 | 0 | 0 | 0 |
| telemetry | 22 | 7 | 7 | 7 | 7 |
| updates | 12 | 12 | 12 | 12 | 12 |
| usage-quota | 1 | 1 | 1 | 1 | 1 |
| user-content | 23 | 8 | 8 | 1 | 1 |
| user-migration | 1 | 0 | 0 | 0 | 0 |
| user-notifications | 8 | 0 | 0 | 0 | 0 |
| users | 16 | 8 | 8 | 8 | 8 |
| userstail | 2 | 0 | 0 | 0 | 0 |
| voice-inbox | 2 | 2 | 2 | 2 | 2 |
| voice-proxy | 6 | 5 | 5 | 2 | 2 |
| work-intents | 1 | 0 | 0 | 0 | 0 |
| workstream-detail | 1 | 1 | 1 | 0 | 0 |
| workstreams | 15 | 5 | 5 | 0 | 0 |
| x-account | 2 | 0 | 0 | 0 | 0 |

The smoke script builds Dockerfile.apid and compares the host and container
JSON byte for byte for both inventories and the read allowlist (every unit with a
mountable route in `testdata/routes.jsonl`), and requires the read-only dump to equal that file.
It runs the image as 65532:65532 with networking disabled and a read-only
root filesystem. To include HTTP admission checks against disposable stores, run

```sh
./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh ./scripts/smoke-apid.sh
```

For a local build proxy, pass
`--secret id=build_ca,src=/etc/ssl/certs/ca-certificates.crt` to the script.
The optional CA bundle is mounted only during module download.

Serving requires an explicit mode and allowlist. Set `REDIS_DB_HOST`,
`REDIS_DB_PORT` and, if needed, `REDIS_DB_PASSWORD`. All units except
desktop also require `FIRESTORE_PROJECT`. For real Firestore in `based-hardware`,
set `FIRESTORE_DATABASE_ID=omi-uc1`. Missing, default or unlisted databases
fail startup. Other projects use the default database. For emulation, use a loopback
`FIRESTORE_EMULATOR_HOST` and demo projects. Set `OMI_FLAGS_FIRESTORE_PROJECT`
to enable live flags and optionally `OMI_FLAGS_FIRESTORE_DATABASE` to select
the database. Desktop refuses provider credentials.

The account-deletion gate reads `account_deletions/{uid}` through Python's
`deletion_marker_cache` entry in that Redis: the same keys, Lua scripts and 30 s cap, with only
an absent marker cached and Python's marker writers fencing it
(`internal/adapters/deletionmarkercache`). `omi_apid_deletion_gate_total{result}` counts
hits, misses, permitting markers confirmed within one Developer API request, writer fences, Redis errors and `off`; `omi_apid_deletion_gate_publish_errors_total`
counts absent answers Redis failed to store. `APID_DELETION_MARKER_CACHE=off` is the
rollback: one Firestore read per gated request and no Redis call. `FSR_DELETION_NEGATIVE_TTL_SECONDS`
is Python's TTL pin (default 30, 1–30): set it to the value `backend` runs, so an entry apid stores
never outlives Python's. The chart accepts both names in `canary.env`.

The request log line is written only for a status of 400 or above, a panic or an
undeclared reason (SCA-3664). The request counter and latency histogram still count every
request. `APID_LOG_SUCCESS_REQUESTS=on` restores a line per request; the chart accepts it in
`canary.env`.

`SHUTDOWN_SECONDS` (5–300, default 8) bounds API and ops shutdown together.
The default leaves two seconds for closing clients within a ten-second stop window.
Readiness turns unavailable first. The ops listener stays up while API requests
finish, then drains for at most two seconds within the same deadline.

Review, chat sessions, conversations, folders, phone calls and screen frames
require an `ENCRYPTION_SECRET` of at least 32 bytes. Use a disposable secret
for local tests. Full mode with any write unit requires the loopback emulator.
Full action-items also requires `APID_DATABASE_URL` for the existing queue.
The server does not migrate it. The live combined test checks readiness and
route admission in both modes using disposable stores.

This proof leaves external OAuth, telephony, search, directory, link validation,
index updates and object storage disconnected. Space routing is inactive.
A mounted route can still refuse an operation that needs one of these ports.
Unsubscribe writes require a valid token and `LIFECYCLE_EMAIL_SIGNING_SECRET`.
The proof does not start workers or change production routing.

```sh
go run ./cmd/apid --mode=read-only --allowlist=edge,updates,appscatalog,desktop
```

The API defaults to `127.0.0.1:8080`. Operations probes (`/healthz`, `/readyz`)
and metrics use `127.0.0.1:9090`. Both `--listen` and `--ops-listen` require
loopback addresses, except `0.0.0.0:<port>` in `--mode=read-only`. No production traffic
is routed here.

For the local parity cohort, use `scripts/parity/run.sh` as described in
[the comparison report](../../docs/ports/parity/parity-2.md). It builds apid
with `-tags apidfixture`; that build accepts `APID_FIREBASE_JWKS_FILE` only with a
loopback Firestore emulator and demo project. Review defaults off unless `REVIEW_SURFACE_MODE=on`.
Spaces defaults off unless `SPACES_SYNC_API_ENABLED=true`. Enabling the
flag does not connect a Spaces directory or cell database. The `spaces` unit
owns snapshot, mutations and cursors. The changes feed stays in `review`.
Run `scripts/parity/record-spaces.sh --check` from backend-go to reproduce
the Python recordings with a private Postgres enrollment and Firestore emulator.
The Go replay supplies an empty enrolled cell for the owner snapshot.

`messaging-links` owns visibility updates and unlink. Select PATCH in routes
mode or use full mode for DELETE. Provider webhooks remain in Python.

## synchttp-receipts-wait

`POST /v2/sync-local-files/receipts/wait` alone, in pure Go
([synchttp.ReceiptsWaitUnit](../../internal/api/synchttp/receipts.go)). None of the other
sync routes are registered. It answers as Python's `wait_for_sync_receipts` (`backend/routers/sync.py`):

| Step | Store | Access |
| --- | --- | --- |
| `receipt_long_poll` for the account (off: 404) | Omi flag store, `edgestore.Flags`, `rules.Evaluate` with the PostHog SHA-1 bucket and no platform | read |
| Poll counter `rl:sync_job_poll:{uid}`, 40 per 20 s, fails open | Redis | `EVAL` (the only write) |
| Completion notes `sync_receipt_done:{uid}:{job}`, and wake channel `sync_receipt_ready:{uid}` through one shared `PSUBSCRIBE` per instance (`syncreceipts.Hub`) | Redis | `MGET`, `PSUBSCRIBE` |
| `bp_go_<64 hex>` wake fallback: for missed hints and older workers, one poller per instance reads every waited session handle in a single `sessionstore.Finished` query every 2 s, and not at all while no wait names one | Postgres `session_chunks`, `sessions`, `queue_tenants` | read |
| `bp_go_<64 hex>` Go Batch session status (workerd's session-status read) | Postgres `session_chunks`, `sessions`, `queue_tenants` under the shared tenant lock | read |
| Other `bp_` handles: `users/{uid}/sync_http_jobs/{job}` | Firestore, deletion-fenced read transaction | read |
| Deletion recheck before naming any job | Firestore `account_deletions/{uid}` | read |

Legacy Python handles (Redis `sync_jobs`, durable batch jobs) are named in `fallback`, so the
phone polls `GET /v2/sync-local-files/{job_id}` on Python; Go never finalizes a stale job or
restarts a durable poll. Python's ledger view for other `bp_go_` handles has no writer, so it
also ends in `fallback`.

Read-only mode admits it as an approved cache read: the poll counter is a derived rate-limit
cache, charged by the unit after the flag check (`RateLimit.Subject=custom`, so the shell does
not charge it twice). Admission is `AuthReadOnly`: Python's `get_current_user_uid` also records
device hints; the same phone's upload and status calls to Python keep recording them.

An open wait holds no Redis or Postgres connection and no goroutine beyond its request's:
one hub entry (about 4 KiB of heap) and, for `bp_go_` handles, a poller entry. Per instance
the unit holds one Redis subscription connection, borrows a pooled connection for one `MGET`
when a wait starts, and makes one Postgres poller query every 2 s while any wait names a
`bp_go_` handle, plus one tenant-scoped status read per handle that finishes. `/readyz`
fails until the hub holds its subscription. The route's connection deadline is its
`default_method` timeout (2 min), so a full 20 s wait answers 200
(`checkFullWindow` in `TestCombinedHTTP`). The 10 s `WriteTimeout` in `main.go` belongs
only to the mode-0 candidate proof server.

The Postgres login needs exactly [`deploy/apid/sql/apid-reader-grants.sql`](../../deploy/apid/sql/apid-reader-grants.sql):
SELECT and read-only function EXECUTE, no DML. `TestReaderGrants` applies it to a fresh
NOSUPERUSER login and runs the startup check, the status read and the poller query as that
login, and checks that a write is refused. It does so twice, the second time for a login named
like the IAM user (`…@based-hardware.iam`), so the file's identifier quoting is proven. In prod
the login is the IAM user ([database login](#go-batch-database-login)).

`omi_apid_receipt_wait_fallback_total{reason}` counts the degraded answers Python records
with `record_fallback`: `transport` (Redis lost, every job sent to the status poll) and
`limiter` (the poll counter failed, the request let through).

Selecting it requires `APID_DATABASE_URL` (the Go Batch session database, opened in either
mode; see [database login](#go-batch-database-login)), `OMI_FLAGS_FIRESTORE_PROJECT` (and `OMI_FLAGS_FIRESTORE_DATABASE` if not default),
`OMI_ENV_STAGE` (`prod`, `dev`, `local` or `offline`; non-prod prefixes the Redis keys),
Redis and `FIRESTORE_PROJECT` / `FIRESTORE_DATABASE_ID`. An open wait answers at once when
shutdown starts.

## synchttp-status-poll

`GET /v2/sync-local-files/{job_id}` for Go Batch session handles only, in pure Go
([synchttp.StatusPollUnit](../../internal/api/synchttp/statuspoll.go)). Design: omi-knowledge-base
`projects/backend-target-architecture/sync-status-poll-go-2026-12-14.md` (revision 2, SCA-9171).
The URL map sends it only `GET` on `^/v2/sync-local-files/bp_go_[a-f0-9]{64}$`; every other
status id (Python `bp_…`, `bp_wh_…`, malformed `bp_go_…`, legacy) stays on Python with its
writers. It answers as Python's `get_sync_job_status` → `read_go_sync_job_status`
(`backend/routers/sync.py`, `backend/utils/sync/go_batch_status.py`):

| Step | Store | Access | Answer |
| --- | --- | --- | --- |
| `surface_open` query validation | — | — | 422, FastAPI's body |
| Id outside `bp_go_[a-f0-9]{64}` (a misroute) | — | none | 503 retrying, `Retry-After: 10`, never a durable 404 |
| Poll counter `rl:[stage:]sync_job_poll:{uid}`, 40 per 20 s, shared with Python, fails open | Redis | `EVAL` (the only write) | 429 `Sync job polling too frequent; retry later`, `Retry-After: 20` |
| Session status (workerd's session-status read) | Postgres `session_chunks`, `sessions`, `queue_tenants` under the shared tenant lock | read | 200 workerd's wire unchanged; 404 `Sync job not found` only when the session is absent or the tenant erased; 503 retrying on any other failure |

No `sync_http_jobs` read: those receipts are `bp_` + HMAC hex and never start with `bp_go_`.
No `held_audio`, `retry_after` or poll-hint rewrite: Python does none on this path.
`synchttp.Result` lists its fields in the order of Python's `SyncLocalFilesResultResponse`.

**Firestore.** The session lookup uses only Postgres. The shell shares Python's Redis
deletion-marker cache. An absent marker costs one read on a miss and none on a hit for
up to 30 seconds. A writer invalidates that entry before changing the marker. A Redis
failure falls back to Firestore. `TestStatusPollHTTP` counts these RPCs through the emulator,
including the first poll after a deletion starts.

**Parity.** `testdata/statuspoll/record.py` runs Python's real route in-process (only the uid,
the limiter's Redis script, workerd's reply and the class-B Firestore client are replaced) and
records [`python.json`](testdata/statuspoll/python.json). `TestStatusPollMatchesPython` serves
each recorded workerd reply (queued, processing, completed with and without
`speech_detected_no_text`, partial failure, failed or owner-cancelled, `allowance_held` queued
and processing, `batch_unit_held`, empty lane) through the unit and compares status, body bytes and `Retry-After`,
plus the 404, 503, 429 and 422 answers and the Redis key. Workerd emits no `frame_outcomes_v1`
or `batch_artifact_missing` for a session, so those class-A rows have no
session form. The class-B answers (malformed `bp_go_` with no row, over 128 characters, a seeded
ledger row with a view, privacy-blocked, authority-blocked, cancelled, without a view, two rows,
Python engine) are recorded as Python serves them today, for the cleanup PR; Python's own pins
are `backend/tests/unit/test_sync_go_batch_status.py`. apid answers each of them, and `bp_…`,
`bp_wh_…` and legacy ids, with the retrying 503 and no read (`TestStatusPollGuardReadsNothing`).

`omi_apid_sync_job_poll_requests_total` and `omi_apid_sync_job_poll_throttled_total` count
what Python's `omi_sync_job_poll_requests_total` and `omi_sync_job_poll_throttled_total` count,
for the handles it serves, and `omi_apid_sync_job_poll_limiter_fallback_total` the polls let
through when the counter fails (Python's `record_fallback` for `redis_ratelimit`). Admission is
`AuthReadOnly`, as for the receipt wait.

**Prerequisites** are those of the receipt wait less the flag store: `APID_DATABASE_URL` with
the same [IAM login](#go-batch-database-login) and the same [`apid-reader-grants.sql`](../../deploy/apid/sql/apid-reader-grants.sql)
(no new grant: `TestReaderGrants` already runs this unit's tenant-scoped status read), Redis,
`OMI_ENV_STAGE`, and `FIRESTORE_PROJECT` / `FIRESTORE_DATABASE_ID` for the deletion gate.
Before traffic, verify the `status-poll` wave allowlist on the serving pods and probe the
GET-only regex as described in the [deployment guide](../../deploy/apid/README.md#status-poll).

## Go Batch database login

In prod apid reaches the Go Batch database (Cloud SQL `prod-jobs`, database `workerd`) as an
IAM service-account database user, `apid-runtime@based-hardware.iam`, over the instance's private
IP: no password and no secret (David, 2026-12-15, SCA-9164). It is configured with two plain
values, which the chart can carry as literals:

| Env | Prod value |
| --- | --- |
| `APID_DATABASE_URL` | `postgres://apid-runtime%40based-hardware.iam@<prod-jobs private IP>:5432/workerd?sslmode=require` |
| `APID_DATABASE_IAM_AUTH` | `true` |

With `APID_DATABASE_IAM_AUTH=true`, every new connection of both pools (queue and session)
logs in with a current OAuth2 access token of apid's own service account as the password
([`dblogin.go`](dblogin.go), pgx `BeforeConnect`). The token comes from Application Default
Credentials (Workload Identity) with the `https://www.googleapis.com/auth/sqlservice.login`
scope. Only new connections authenticate, so a pooled connection outlives its token. The pool
recycles connections hourly (`MaxConnLifetime`), and each new one gets a token that is valid at
that moment. This mirrors Python's `database/jobstore/connection.py` `iam_connector` for the same
instance: the same scope, the same user naming (the service account email without
`.gserviceaccount.com`), and the same `sslmode=require`. That means TLS without checking the
server's certificate, inside the VPC. `sslmode=verify-ca` with `sslrootcert` also works if the
instance CA is supplied. There is no Cloud SQL connector, so `roles/cloudsql.client` is not
needed.

Accepted risk with `sslmode=require` (the same as Python's on this instance): a host inside
the VPC that can answer on the private IP could present any certificate and receive a login
token, which it could replay as `apid-runtime@` until the token expires (at most an hour). To
close this, pass the instance's server CA with `sslmode=verify-ca&sslrootcert=<path>`. The startup
check already accepts that; it is not used yet because no CA file is mounted.

Startup refuses each of these:
- a password in the URL, `PGPASSWORD` or a password file alongside the flag;
- any `sslmode` that allows plaintext (`disable`, `allow`, `prefer`);
- credentials that cannot mint a token.

The error names the cause and never includes a token. `/readyz` adds `postgres-login`, which
fails while no token can be minted. Without the flag, the URL is used as written; tests and
dev use password URLs.

Prod prerequisites (none are made by this code):
- The IAM database user `apid-runtime@based-hardware.iam` on `prod-jobs` (type
  `CLOUD_IAM_SERVICE_ACCOUNT`).
- `roles/cloudsql.instanceUser` for `apid-runtime@based-hardware.iam.gserviceaccount.com`. Its
  `cloudsql.instances.login` permission is what lets the token log in.
- `apid-reader-grants.sql` applied to that login by the migrator, with
  `-v role=apid-runtime@based-hardware.iam`.
- Network reach from the apid pods to the private IP on port 5432.

`TestIAMLoginEndToEnd` proves the wiring with a TLS proxy that, like Cloud SQL, takes the token as
a cleartext password:
- every login uses a distinct, freshly minted token;
- a pooled connection keeps working after its token expires;
- connections made after expiry log in with new tokens;
- a stale token is refused, and the error does not carry it.

## synchttp-upload

To select just the write route, use `--mode=routes --allowlist=synchttp-upload`
with a `--routes` file containing `POST /v2/sync-local-files`. The read-only
selection excludes it. Use the libopus build and the same Firestore project,
Redis, `OMI_ENV_STAGE`, `ENCRYPTION_SECRET`, optional `SYNC_CONTENT_ID_SECRET`,
`GO_BATCH_SESSION_BUCKET` and `GO_BATCH_SESSION_NAMESPACE` as the serving
sync and worker processes. `APID_DATABASE_URL` must point at the migrated
workerd database with session admission and erasure-barrier access. The
read-only status login alone is insufficient.

[Upload intake](../../internal/adapters/syncintake/README.md) requires
`GO_BATCH_SESSION_UID_ALLOWLIST` with exactly one protected owner, and both
`BATCH_PIPELINE_ENABLED` and `BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED` set to
`true` to admit external uploads. A missing ramp, a closed account or an
unsupported upload never transfers custody. The percentage decides only a first
move; an owner already in Go custody stays on Go, and no ramp change starts a
handback. `rollout_cohorts/go-batch-intake` (`open: true`, exact production
document) must be present; absent or malformed means 503 and the device keeps
its audio. A parked `to_python` owner still drains one sealed page per retry.

Add `POST /v1/sync-local-files` for the retired 410 and
`PUT /v2/sync-local-files` for the metadata-only probe. A 204 asks the
client to upload. Only an exact committed Go receipt can return a handle.
Record waits, coverage recovery and legacy receipts still need their existing
authority before traffic can move. No deployment or URL-map change is implied.

## user-migration

Select `--mode=routes --allowlist=user-migration` with only
`POST /v1/users/migration/batch-requests`. It needs the same Firestore
database and `ENCRYPTION_SECRET` as the Python writer. It mounts no other
user-tail actions. Conversation changes include protected fields, photos
and live re-derive undo copies in a fenced transaction. Unsupported pointers
and transactions exceeding Firestore limits fail the group without acknowledging it.
