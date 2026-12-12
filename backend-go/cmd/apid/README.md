# Read-only API server

From `backend-go`, inspect the deployable inventory without credentials, stores or listeners.

```sh
go run ./cmd/apid --dump-routes --mode=read-only --units=edge,updates,appscatalog,desktop
```

Rows sort by unit, method and path. Batch 1 contains 33 pure reads and 17
cache reads approved by exact unit, GET method and pattern. Read-only boot
rejects the entire selection on an unapproved effect, including a mutation
on a GET. Some retired POSTs only return a fixed response. The inventory
excludes probes and the separate Candidate proof.

Omit `--units` only for a dump of the whole registry. `--allowlist` is an
alias. A dump defaults to read-only and accepts `--mode=all` to inspect
full-mode eligibility. Serving requires an explicit read-only selection.
Unknown, repeated or empty unit names fail before opening clients.

```sh
go run ./cmd/apid --mode=read-only --units=edge,updates,appscatalog,desktop \
  --listen=127.0.0.1:8090 --ops-listen=127.0.0.1:9090
```

Both listeners require literal loopback addresses. The API defaults to port
8080. The ops listener defaults to 9090 and serves `/healthz`, `/readyz`
and internal metrics. Readiness probes Redis and the selected primary
Firestore store. The public edge `/metrics` requires `METRICS_SECRET`.

Set `REDIS_DB_HOST` and `REDIS_DB_PORT`, plus `REDIS_DB_PASSWORD` when
required. Every unit except desktop needs `FIRESTORE_PROJECT`. A configured
`FIRESTORE_EMULATOR_HOST` requires loopback and a demo project. Edge and
updates optionally share the flag store configured by
`OMI_FLAGS_FIRESTORE_PROJECT` and `OMI_FLAGS_FIRESTORE_DATABASE`.
Desktop rejects provider credentials even when their variables are empty.

Firebase uses the configured project and Google's signing keys. Admin
access requires `ADMIN_KEY`, with UID impersonation separately enabled by
`ADMIN_KEY_AUTH_ENABLED=true`. GitHub release reads use the public API.
For isolated HTTP verification with a local release stub, run

```sh
./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh \
  go test -race -count=1 -run TestBatchHTTP ./cmd/apid
```

# Candidate control proof

Run from `backend-go` with a loopback Firestore emulator and an RSA public JWKS
for test Firebase tokens. The Firestore project and the token audience must be
the same `demo-*` project.

```sh
FIRESTORE_PROJECT=demo-apid \
FIRESTORE_EMULATOR_HOST=127.0.0.1:8085 \
APID_FIREBASE_JWKS_FILE=/path/to/local-public-jwks.json \
go run ./cmd/apid --allowlist candidatescontrol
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
and numeric ports. Port zero is allowed only for the listener. Each flag may
appear once. Startup validates and snapshots the public JWKS (64 KiB maximum,
unique key IDs, RSA keys of at least 2048 bits). Restart to pick up key changes.
The bound address is printed on stdout and JSON logs go to stderr. An unavailable
emulator returns 503 on readiness while health stays live. SIGTERM and SIGINT
allow up to ten seconds for HTTP requests to drain.
