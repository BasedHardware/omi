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

## Cutover inventory

Run `go run ./cmd/apid --dump-routes --mode=read-only` without credentials,
stores or a listener. Omit `--allowlist` for every registered unit, or supply
comma-separated unit names. The local Candidate proof and probes are outside
the deployable registry, so an empty registry prints `[]`.

Rows sort by unit, method and path. The default `read-only` mode marks only
pure reads in read-only units with `auth_activity` set to `read_only` as mountable.
A handler with `with_activity_hooks` requires full admission and a configured hook. Full-only wiring, cache writes and
mutations (including GETs) stay visible with `mountable_in_mode` false.
`--mode=all` reports eligibility for full wiring. Neither mode builds handlers
or checks runtime dependencies.
