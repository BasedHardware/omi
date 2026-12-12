# Developer API parity corpus

Wave 4 commit `4e488649c7e9` reached 51/51 in the integrated replay.
The [manifest](../../../parity/corpus/developer-api/MANIFEST.json) pins 51
recorded cases and 12 Python source hashes. Fixtures use synthetic identities.
The standalone branch carries the recordings without the staging server,
sibling adapters or parity runner. Checking hashes verifies provenance only.

Run the local route, scope, credential, tenant and cursor tests from backend-go.

```sh
TEST_FIRESTORE_REQUIRED=1 TEST_REDIS_REQUIRED=1 ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 ./internal/api/developer/... ./internal/adapters/devapistore
REDIS_TEST_ADDR="" ./scripts/with-firestore.sh go test -count=1 ./internal/api/... ./internal/adapters/...
```
