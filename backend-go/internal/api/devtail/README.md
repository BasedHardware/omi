# Developer and MCP key management

Only the two Firebase key revocations are registered. Content writes still depend on
Python's ledger, task generation, cleanup and indexing. Keep those on Python.

| Contract | Test |
| --- | --- |
| Explicit scopes are validated and normalized per key family | `TestKeyScopeValidation` |

Record with a loopback emulator from backend/ using the key verifier and seeded
randomness in port_goldens. The replay checks the response, credential, grant
and Redis denial and purge. The production constructor uses independent random
values and the Firebase verifier.

```sh
PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit developer-write --dir ../backend-go/cmd/apidreplay/testdata/developer-write
cd ../backend-go
./scripts/with-firestore.sh ./scripts/with-redis.sh go test ./cmd/apidreplay -run TestDeveloperKeyChanges
```

Firestore commits the key and grant together under the deletion fence. Python
performs separate writes. Keep rollout disabled pending product telemetry for
MCP issuance and invalidation of Python's process-local developer status cache.

The combined registry reaches its existing series ceiling with the inventory
and both revocations. Issuance runs only in the replay. Revisit the registry
capacity before registering the POSTs.
