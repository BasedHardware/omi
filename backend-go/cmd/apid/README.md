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
