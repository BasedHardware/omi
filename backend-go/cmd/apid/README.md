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

## Local registry and Docker proof

Run these commands from `backend-go`. The inventory requires no credentials,
stores or listeners. Omitting the dump allowlist includes every registered unit.
Rows sort by unit, method and path. The Candidate proof and probes are separate.

```sh
go run ./cmd/apid --dump-routes --mode=all
go run ./cmd/apid --dump-routes --mode=read-only
./scripts/smoke-apid.sh
```

The 23 units declare 258 routes. Read-only serving admits 87 pure reads and
23 cache reads approved by exact unit, method and path. The dump includes
excluded routes with `mountable_in_mode=false`. Mixed units bind their read
subset in read-only mode. A mutation-only unit in a serving allowlist
rejects the whole selection before any client opens.

The smoke script builds Dockerfile.apid and compares the host and container
JSON byte for byte for both inventories and the 18-unit read allowlist.
It runs the image as 65532:65532 with networking disabled and a read-only
root filesystem. For a local build proxy, pass
`--secret id=build_ca,src=/etc/ssl/certs/ca-certificates.crt` to the script.

Serving requires an explicit mode and allowlist. Set `REDIS_DB_HOST`,
`REDIS_DB_PORT` and, if needed, `REDIS_DB_PASSWORD`. All units except
desktop also require `FIRESTORE_PROJECT`. For emulation, use a loopback
`FIRESTORE_EMULATOR_HOST` and demo projects. Set `OMI_FLAGS_FIRESTORE_PROJECT`
to enable live flags and optionally `OMI_FLAGS_FIRESTORE_DATABASE` to select
the database. Desktop refuses provider credentials.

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
