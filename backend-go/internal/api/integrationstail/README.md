# integrationstail

Dark HTTP unit for calendar mutations, Google reads, messaging and X. See [design](../../../docs/ports/integrationstail/DESIGN.md) for the route audit and port contracts.

`TestRouteDifference` mounts the exact audited route set. The store package runs HTTP tests through the same shell, including `TestValidation` and `TestBoundaries` for rejected input.

## X account operations

The x-account unit serves authorization URL creation and disconnect. Python
still owns the callback, provider exchange and sync. Both runtimes must use
the same Redis and X client settings. The authorization URL uses synthetic
settings in replay. Each recorded and replayed verifier must match its own
challenge before comparison of the remaining fields and expiry.

```sh
cd ../backend; ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --jobs 3 --unit x-account --dir ../backend-go/internal/api/integrationstail/testdata/x-account
cd ../backend-go
./scripts/with-firestore.sh ./scripts/with-redis.sh go test ./cmd/apidreplay -run TestXAccount
```

## Import jobs

The separate `import-jobs` unit exposes cancellation and deletion only. Both
use the activity hook and the store's deletion fence. Cancellation rereads
the job after commit so a worker can settle its counters before the response.
Follow [the replay instructions](../memories/README.md) for TestImportJobsPython.
TestImportReadsPython covers fresh jobs and expired unstaged leases.
Staged archive cleanup still requires Python.
