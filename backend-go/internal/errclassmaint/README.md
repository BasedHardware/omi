# Error-class sentinel

`error_class_sweep` evaluates the delayed Cloud Logging window for one 15-minute tick.
The queue stores a system receipt with counts and sanitized firings. Redis holds the existing
Python-compatible baseline and dedupe markers. This job has no tenant store or destructive
operation and takes no legal-hold gate.

| Contract | Verification |
| --- | --- |
| A tick admits one ordered queue job, including concurrent admission and workers | `TestTwoRunnersOneTickSweepOnce` |
| Both passes are bounded by entries, pages and a deadline | `TestBudget`, `TestLoggingBudget` |
| A truncated or failed read leaves Redis untouched and supplies the dead-man outcome | `TestTruncatedReadNeverOpensBaseline`, `TestPythonGoldenVectors` |
| Fingerprints, thresholds, smoothing, bucket pruning, max merge and firing gauges follow Python | `TestPythonGoldenVectors` |
| Redis keys, record shape and expiration match Python. A stale snapshot cannot clobber a newer one | `TestRedisPythonKeyspaceAndTTLs`, `TestRedisConcurrentSnapshotRejectsLostUpdate`, `TestRedisMultiBatch` |
| Redis failure produces a retry with a closed cause and no firings in the receipt | `TestStoreFailuresMapToDeclaredCauses` |

Run from `backend-go` with `./scripts/with-postgres.sh ./scripts/with-redis.sh go test -race -count=1 -v ./internal/errclassmaint/...`.
The Python oracle uses the checked-out sentinel, baseline and fingerprint modules with local
test doubles. It needs Python 3 and makes no network requests.
