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

## D4 read-only composition proof

Run `go test -count=1 ./cmd/apid -run 'Test(RegisteredDeclarations|ReadOnlyInventory)$'`.
The registry uses the API handlers with immutable local read fixtures. It has no
listener, external stores, credentials, or production routing. The Candidate
binary above remains the only serving path.

The full test inventory includes the optional review, user-content, workstream
and candidate routes. Its 23 units declare 258 method and pattern pairs. Only
125 pure reads from 20 units mount. Auth session, pilot and user notifications
have no pure reads. The other 133 routes include 116 mutations and 17 cache
fills. The probe checks the selected pattern for every request, including
retired POSTs and GETs that record activity.

The command applies manifest authentication, domain and limiter declarations
to the selected reads. Two retired routes share the same `memories:modify`
counter and explicitly opt into different outage responses. Every other
counter retains the default requirement for identical outage behavior.
