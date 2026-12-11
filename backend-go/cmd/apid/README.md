# apid

The binary for the `api` runtime profile: it serves the HTTP API units ported from the Python
backend, each mounted on the one shell, `internal/platform/apix`. It is a draft on the Go port
swarm's integration branch. It is not deployed and nothing routes to it.

The server uses the Firestore deletion gate with a five-second read budget and the Redis
rate limiter. Each adapter also provides a readiness check. Action-items serving requires
the queue and its effects job family.

```
apid                 serve
apid -print-env      print every configuration key each unit reads, as unit<TAB>KEY
apid -print-routes   print every mounted route with its policy
```

The two print modes mount every unit with nothing opened and need no environment. If a unit
does not mount, what was read is still printed, the run says which mount file failed and that
the list may be incomplete, and it exits 1.

## Adding a unit

A unit's only file here is `mount_<unit>.go`, owned by that unit's lane:

```go
func mountLedgers(b *builder) (apix.Unit, error) {
    bucket, _ := b.Env("LEDGERS_BUCKET")      // read every key first...
    limit, _ := b.Env("LEDGERS_PAGE_LIMIT")
    cfg, err := ledgersConfig(bucket, limit)   // ...then validate
    if err != nil {
        return apix.Unit{}, err
    }
    return ledgers.Unit(ledgers.Ports{Store: ledgerstore.New(b.Docs)}, cfg), nil
}
```

- Exactly one `func mount<Unit>(b *builder) (apix.Unit, error)` per file, named for the file
  (`mount_ledgers.go` holds `mountLedgers`). Helpers may sit beside it.
- `b.Env` is the only way to read configuration. Read every key before validating any, so a
  missing key does not hide the ones after it from `-print-env`.
- `b.Docs`, `b.FlagDocs`, `b.Redis`, `b.Queue`, `b.Metrics` and `b.Gatherer` are nil in the
  print modes: pass them to adapter constructors, never call them in the mount function, and
  guard the nil before putting one in an interface field. `b.Queue` is nil when serving too
  until a unit declares a job kind (`docs/ports/integration/DESIGN.md`, "The queue").
- `b.FlagDocs` is the flag database (`OMI_FLAGS_FIRESTORE_PROJECT`, read by `apid`, not by a
  unit). It is nil when serving if the deployment configures no flag store.
- `b.Metrics` registers a unit's own series on the registry the operations listener serves;
  `b.Gatherer` reads that registry, for a unit that serves an exposition itself.
- A mount function does no I/O and starts nothing.
- `units_gen.go` is generated from the mount files present
  (`go run ./tools/mountgen ./cmd/apid`). Only the integration lane commits it; a unit lane
  never edits or commits it.

## The process's own configuration

Read once, in `config.go`. Everything else is a unit's, read through `b.Env`.

| Key | Meaning | Default |
| --- | --- | --- |
| `APID_LISTEN_ADDR` | API listener | `127.0.0.1:8080` |
| `APID_OPS_ADDR` | health, readiness and metrics listener; must differ from the API's | `127.0.0.1:9090` |
| `FIRESTORE_PROJECT` | Google Cloud project | required |
| `FIRESTORE_DATABASE_ID` | named database; required, and only accepted, for the production project | default database |
| `FIRESTORE_EMULATOR_HOST` | emulator `host:port` (loopback only) | none |
| `OMI_FLAGS_FIRESTORE_PROJECT` | project of the flag database (`builder.FlagDocs`); unset means the deployment has no flag store | none |
| `OMI_FLAGS_FIRESTORE_DATABASE` | the flag database; required for the production project | default database |
| `FIREBASE_PROJECT_ID` | project whose ID tokens are accepted | `FIRESTORE_PROJECT` |
| `REDIS_DB_HOST`, `REDIS_DB_PORT`, `REDIS_DB_PASSWORD` | the Redis the Python backend uses | host required, port `6379` |
| `APID_LOG_SALT` | keys the tenant hash in request logs; at least 16 bytes | required |
| `CORS_ALLOWED_ORIGINS` | comma-separated exact origins | none |
| `SHUTDOWN_SECONDS` | time in-flight requests get after the drain delay | `30` |
| `APID_MAX_SERIES` | budget of request-metric series over all units | `5000` |
| `APID_TRUSTED_PROXY_HOPS` | proxies in front that append to `X-Forwarded-For` | `0` |
| `ACCOUNT_CUTOVER_ENFORCEMENT` | refuses startup for tenant-capable routes unless unset, empty, `off`, `0`, `false`, or `no` | unset |
| `DIRECTORY_ROUTING_MODE` | refuses startup for any set value except `off` | unset |
| `APID_TWILIO_WEBHOOK_URL` | exact public TwiML URL used for signature verification | phone-calls has no serving routes when unset |
| `ADMIN_KEY` | shared key for the two admin classes, at least 16 bytes when configured | unset |
| `ADMIN_KEY_AUTH_ENABLED` | permits the key-plus-UID form of Authorization | `true` |
| `RATE_LIMIT_BOOST` | multiplier for non-exempt rate policies | `1` |
| `RATE_LIMIT_BOOST_EXEMPT` | comma-separated exempt policies | Python's default list |
| `RATE_LIMIT_SHADOW_MODE` | count and report rate refusals without enforcing them | `false` |

## Authentication

`auth.go` wires one authenticator per mechanism; a route whose policy names a class with none
does not mount. Firebase user authentication uses `internal/adapters/firebaseauth`.
When configured, both admin classes use the same `apix.NewAdminKey` authenticator.

The Firebase authenticator only identifies the caller. It answers as Python's user dependency
does for a missing header, a malformed header, an API key of another family and a refused token
(`backend/utils/other/endpoints.py:346-360`). One case differs: when the verifier cannot fetch
its signing keys it answers `503` with `{"detail":{"code":"auth_unavailable","retryable":true}}`
and `Retry-After: 1`, reason `auth_unavailable`. It never accepts, and never tells a caller with
a good token that the token is invalid.

## Rules and the tests that hold them

| Rule | Test |
| --- | --- |
| `units_gen.go` lists exactly the mount files present | `TestMountListIsFresh` |
| `-print-env` lists every key a unit reads, once, with its unit, sorted | `TestPrintEnvListsEveryKeyAUnitReads` |
| A key read outside a mount function is the process's own | `TestAKeyReadAfterMountingIsTheProcessesOwn` |
| `-print-routes` lists every route with its policy | `TestPrintRoutesListsEveryMountedRouteWithItsPolicy` |
| The print modes need no environment and open no dependency | `TestAPrintRunNeedsNoEnvironmentAndOpensNothing` |
| A unit that does not mount fails the run, is named by its file, and the others still print | `TestAUnitThatDoesNotMountIsReportedAndTheOthersStillPrint` |
| Two mount files cannot mount one unit name; a unit has a name | `TestUnitsMountOnceEachUnderDistinctNames` |
| Unknown flags and arguments are refused | `TestUsage` |
| The listeners bind loopback unless configured | `TestApidBindsLoopbackUnlessConfigured` |
| A named production database only in the production project; metrics never on the API listener; bounded numbers | `TestConfigRefusesWhatWouldServeWrongly` |
| Each wired auth class has exactly one authenticator; the shell's own classes are not wired | `TestEveryWiredAuthClassHasOneAuthenticator` |
| The Firebase authenticator's refusals match Python's; an undecided verifier is a retryable 503 | `TestFirebaseUserAnswersAsPythonsUserDependencyDoes` |

The phone-calls draft mount also reads the Twilio account SID, auth token,
API key SID and secret, TwiML application SID, and `ENCRYPTION_SECRET`.
Its plan lookup uses `OMI_REFERRAL_CAMPAIGN_ENABLED` and
`LADDER_V1_RETIRE_PRO_ALIAS_ENABLED`, both off by default.
