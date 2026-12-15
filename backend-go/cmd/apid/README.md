# Candidate control proof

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
listener to `0.0.0.0:<port>` for the dark canary NEG
([deploy/apid](../../deploy/apid/README.md)); ops stays on loopback.

`--mode=routes --routes=<file> --allowlist=<units>` serves the allowlist as
read-only does, plus the exact `METHOD pattern` lines in the file, writable. A
unit that owns a listed route is built with full wiring and mounts only its
listed routes and its read-only-eligible routes; every other unit is the
read-only selection. Boot refuses a listed route that no allowlisted unit
declares, any `DELETE`, any `pilot` route, a staged-tasks write (no resolution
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
Python's `batch-privacy-write-window:v1` Redis marker. `--metrics-listen=<addr>`
(loopback or `0.0.0.0:<port>`) serves `GET /metrics` alone, for the
`podMonitoring.enabled` scrape in `deploy/apid` on port 9091.
Port zero is allowed only for the loopback listener. Each flag may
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

The registry includes the 23 D4 units and the nine first-party GETs from
integrations plus two full-mode userstail routes, and the receipt long poll
([synchttp-receipts-wait](#synchttp-receipts-wait)). Its 270 routes include 144 read handlers (116 pure and 28 with
cache access). By HTTP method these are **132 GETs**, 11 POSTs and one HEAD.
The other 126 handlers declare mutations, including 22 GETs.

Of the 132 read GETs, 33 declare `auth_activity=with_activity_hooks`.
They require full mode because admission can write. The emulator hook counts
admissions without storing device hints or recovering content. The four
developer-key integrations routes remain outside this proof.

Read-only serving admits 111 routes, including 99 GETs. It permits 87 pure
reads and 24 cache reads approved by exact unit, method and path. The dump
marks excluded routes with `mountable_in_mode=false`. Mixed units bind only
the eligible subset. Selecting a full-only unit rejects the entire read-only
allowlist before any client opens.

| Unit | Routes | Read handlers | Read GETs | Mountable reads | Mountable GETs |
| --- | ---: | ---: | ---: | ---: | ---: |
| action-items | 18 | 8 | 8 | 1 | 1 |
| appscatalog | 15 | 15 | 15 | 15 | 15 |
| authsession | 5 | 0 | 0 | 0 | 0 |
| chat-sessions | 9 | 5 | 5 | 5 | 5 |
| conversations | 8 | 2 | 2 | 2 | 2 |
| desktop | 7 | 7 | 5 | 7 | 5 |
| edge | 16 | 16 | 11 | 16 | 11 |
| entitlements | 6 | 6 | 6 | 6 | 6 |
| folders | 9 | 2 | 2 | 2 | 2 |
| goals | 18 | 9 | 9 | 9 | 9 |
| insights | 9 | 4 | 4 | 4 | 4 |
| integrations | 9 | 9 | 9 | 0 | 0 |
| memories | 1 | 1 | 1 | 1 | 1 |
| phone-calls | 6 | 0 | 0 | 0 | 0 |
| pilot | 2 | 0 | 0 | 0 | 0 |
| review | 4 | 4 | 4 | 4 | 4 |
| screen-frames | 17 | 6 | 6 | 1 | 1 |
| staged-tasks | 10 | 8 | 4 | 8 | 4 |
| synchttp-receipts-wait | 1 | 1 | 0 | 1 | 0 |
| telemetry | 22 | 7 | 7 | 7 | 7 |
| updates | 12 | 12 | 12 | 12 | 12 |
| user-content | 23 | 8 | 8 | 1 | 1 |
| user-notifications | 8 | 0 | 0 | 0 | 0 |
| users | 18 | 9 | 9 | 9 | 9 |
| userstail | 2 | 0 | 0 | 0 | 0 |
| workstreams | 15 | 5 | 5 | 0 | 0 |
| **Total** | 270 | 144 | 132 | 111 | 99 |

The smoke script builds Dockerfile.apid and compares the host and container
JSON byte for byte for both inventories and the 19-unit read allowlist.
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
loopback addresses, including inside the container. No production traffic
is routed here.

For the local parity cohort, use `scripts/parity/run.sh` as described in
[the comparison report](../../docs/ports/parity/parity-2.md). It builds apid
with `-tags apidfixture`; that build accepts `APID_FIREBASE_JWKS_FILE` only with a
loopback Firestore emulator and demo project. Review defaults off unless `REVIEW_SURFACE_MODE=on`.
Spaces defaults off unless `SPACES_SYNC_API_ENABLED=true`. Enabling the
flag does not connect a Spaces directory or cell database.

## synchttp-receipts-wait

`POST /v2/sync-local-files/receipts/wait` alone, in pure Go
([synchttp.ReceiptsWaitUnit](../../internal/api/synchttp/receipts.go)). None of the other
sync routes are registered. It answers as Python's `wait_for_sync_receipts` (`backend/routers/sync.py`):

| Step | Store | Access |
| --- | --- | --- |
| `receipt_long_poll` for the account (off: 404) | Omi flag store, `edgestore.Flags`, `rules.Evaluate` with the PostHog SHA-1 bucket and no platform | read |
| Poll counter `rl:sync_job_poll:{uid}`, 40 per 20 s, fails open | Redis | `EVAL` (the only write) |
| Completion notes `sync_receipt_done:{uid}:{job}`, and wake channel `sync_receipt_ready:{uid}` through one shared `PSUBSCRIBE` per instance (`syncreceipts.Hub`) | Redis | `MGET`, `PSUBSCRIBE` |
| `bp_go_<64 hex>` wake: workerd leaves no Redis note, so one poller per instance reads every waited session handle in a single `sessionstore.Finished` query every 2 s, and not at all while no wait names one | Postgres `session_chunks`, `sessions`, `queue_tenants` | read |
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
login, and checks that a write is refused.

`omi_apid_receipt_wait_fallback_total{reason}` counts the degraded answers Python records
with `record_fallback`: `transport` (Redis lost, every job sent to the status poll) and
`limiter` (the poll counter failed, the request let through).

Selecting it requires `APID_DATABASE_URL` (the Go Batch session database, opened in either
mode), `OMI_FLAGS_FIRESTORE_PROJECT` (and `OMI_FLAGS_FIRESTORE_DATABASE` if not default),
`OMI_ENV_STAGE` (`prod`, `dev`, `local` or `offline`; non-prod prefixes the Redis keys),
Redis and `FIRESTORE_PROJECT` / `FIRESTORE_DATABASE_ID`. An open wait answers at once when
shutdown starts.
