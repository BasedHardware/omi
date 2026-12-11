# apix: the oracle

The shell's oracle is **vector parity**, as its brief names: Go tests replay what the real
Python functions returned, and each test names the Python line it reproduces. `apix` has no
route of its own, so it has no parity corpus; the swarm's harness exercises the shell through
every unit that mounts on it.

## What was recorded, and how

`internal/platform/apix/testdata/python_vectors.py` imports the serving Python modules and
calls their functions. `python_vectors.json` beside it is the output. Nothing in the JSON was
typed by hand: every value under a `python` key, and every status and body, is what Python
returned.

```
cd backend
../backend-go/scripts/with-redis.sh .venv/bin/python \
    ../backend-go/internal/platform/apix/testdata/python_vectors.py \
    > ../backend-go/internal/platform/apix/testdata/python_vectors.json
```

The recorder refuses to run with Google credentials configured, points Application Default
Credentials at an unusable file, uses only the private loopback Redis `with-redis.sh` starts,
and replaces every function that would reach Firestore or Firebase before it is used. It
makes no network call. Recorded from commit `1cb42baba6d` (the `recorded_from.commit` field).

| Section | Python that ran | Cases | Go tests that replay it |
| --- | --- | --- | --- |
| `gate` | `enforce_account_deletion_http_access`, `_account_deletion_status` (`backend/utils/other/endpoints.py:103-134`) with the marker read replaced by each recorded marker | 16 markers (12 refused, 4 allowed) and the unreadable marker | `TestGateMatchesPythonForEveryRecordedMarker` (rules and shell), `TestGateUnreadableMarkerIs503AndTheHandlerDoesNotRun`, `TestGateUnavailableIsPythons503`, `TestStatusAndDecisionMatchPythonForEveryRecordedMarker` (Firestore emulator) |
| `bearer` | `get_current_user_uid` (`endpoints.py:339-409`) with `verify_id_token` refusing every token | 14 `Authorization` headers | `TestBearerMatchesPythonForEveryRecordedHeader`, `TestUserAuthMatchesPythonForEveryRecordedHeader` |
| `admin` | `has_valid_admin_key` (`backend/utils/admin_key.py:7-14`) | 7 candidates | `TestAdminKeyMatchesPythonForEveryRecordedCandidate` |
| `oidc` | `verify_configured_cloud_tasks_oidc` (`backend/utils/cloud_tasks.py:745-776`) with the Google verifier replaced by recorded claims | 9 cases | `TestOIDCRefusalsMatchPython`, `TestInternalOIDCMatchesPythonForEveryRecordedCase` |
| `rate_limit.sequences` | `_enforce_rate_limit` and `check_rate_limit` (`endpoints.py:754-791`, `backend/database/redis_db.py:1210-1231`) against a real Redis; time passes as the key's remaining lifetime | 4 sequences, 32 steps | `TestWindowAndDecideMatchPythonForEveryRecordedSequence` (the pure model), `TestTakeMatchesPythonForEveryRecordedSequence` (real Redis) |
| `rate_limit.script` | the text of `_RATE_LIMIT_LUA` read from the running module | 1 | `TestScriptIsPythonsScript` (also compares the Python source file) |
| `rate_limit.outage`, `.shadow`, `.subjects` | `_enforce_rate_limit` with Redis failing, with shadow mode on; `rate_limit_key_for_context` (`endpoints.py:794-805`) | 2, 7 and 5 | `TestLimiterOutageAndMissingSubjectMatchPython`, `TestLimiterOutageIsAllowedOrRefusedByPolicy`, `TestLimiterShadowModeCountsAndAllows` |
| `effective_limit` | `get_effective_limit` (`backend/utils/rate_limit_config.py:342-353`) | 32 | `TestEffectiveMaxMatchesPython`, `TestBoostAndExemptionMatchPython` (real Redis) |
| `timeout.skew` | `TimeoutMiddleware` (`backend/utils/other/timeout.py:102-161`) in a FastAPI app with the clock fixed | 20 headers | `TestClockSkewMatchesPythonForEveryRecordedHeader`, `TestClockSkewMatchesPythonThroughTheShell` |
| `timeout.deadline` | the same middleware with a handler slower than the timeout | 1 | `TestDeadlineExceededIsPythonsBare504`, `TestA1DeadlineErrorIs504AndLateSuccessIsServed` |
| `fastapi` | FastAPI 0.121 and Starlette as installed in `backend/.venv`: 404, 405, HEAD on a GET route, the three 422 shapes, an unhandled exception | 8 | `TestRoutingResponsesMatchFastAPI`, `TestNoRouteAndWrongMethodMatchStarlette`, `TestA7HeadOnAGetRouteIs405`, `TestA8AllowListsEveryMethodThePathAccepts`, `TestInvalidMatchesFastAPIsValidationErrors`, `TestA9BadJSONIsFastAPIs422WithoutTheDecoderText`, `TestD3InjectedAdapterFaultIsUnknownCountedOnce` |
| `cors` | Starlette's `CORSMiddleware` with the arguments `backend/main.py:138-166` passes | 8 | `TestCORSMatchesStarletteForEveryRecordedCase`, `TestCORSMatchesStarletteThroughTheShell` |
| `manifest` | `yaml.safe_load` of `backend/route_policy_manifest.yaml`, as a digest | 345 routes | `TestManifestParsesLikePyYAML` |
| `rate_policies` | the imported `RATE_POLICIES` table | 101 policies | `TestRatePoliciesParseLikePython` |

## What is not compared with Python

These are Go-only behaviours, tested by ordinary Go tests and listed as departures or as
shell machinery in `DESIGN.md`. No Python ran for them.

- The departures: A1 (late success is served), A2 (disconnect cancels), A3 (IP subject in the
  shared limiter), A4, A5, A6, A8, A9, and the shared D3, D4, D6, D9, D10.
- `Mount`'s refusals, `Call.Operation`, streaming, the one log line and the metrics,
  `Serve`, readiness, drain and the shutdown grace.
- The adapters' failure paths: an unreachable Firestore or Redis, a key that is not a counter.
- The fenced-write race (`TestGateReadThenDeletionStartsFencedWriteIsRefused`): Go's
  `docstore.Fenced` on the Firestore emulator. Python's equivalent is its per-handler checks.

Two comparisons can go stale without failing. `TestManifestParsesLikePyYAML` and
`TestRatePoliciesParseLikePython` compare with Python only while the file's SHA-256 equals
the recorded one; after the Python file changes they check shape only and log that the
comparison did not run, until the recorder is run again. `TestScriptIsPythonsScript` does
fail when the Python script changes, on purpose: Go and Python must count alike.

## Mutation run

By hand, 2026-12-10, on a scratch copy of the tree at the head that added the pipeline tests.

Change: in `internal/platform/apix/admit.go`, `admit` no longer calls `x.gate(ctx)`.

```
go test -count=1 ./internal/platform/apix/
--- FAIL: TestGateRunsBeforeTheLimiter
--- FAIL: TestGateUnreadableMarkerIs503AndTheHandlerDoesNotRun
--- FAIL: TestA4AuthenticationReceivesNoBodyAndWritesNothing
--- FAIL: TestGateMatchesPythonForEveryRecordedMarker
    (12 subtests: every recorded marker Python refuses)
FAIL
```

The four recorded markers Python allows (no marker, `cancelled`, `billing_failed`, and
`cancelled` with a leading space) stay green, as they should: removing the gate does not
change an allowed request. With the call restored the package passes.

## The parity harness

Checked on `origin/go-port/integration` at `f4964a99740`, 2026-12-11T01:04Z: the harness is
not there (`backend-go/docs/port-lane.md`, `tools/parity` and `cmd/parityd` are absent), and
`backend-go/parity/units.json` has no `apix` entry, so there is no case floor and no corpus
directory that is this lane's. No `parity-case/v1` file was written for `apix`.

When the harness lands, the shell's behaviour is in every unit's run, because
`cmd/parityd/unit_<id>.go` serves `apitest.Handler(unit, deps)`: the real `apix.Server`, with
the `Bearer <test admin key><uid>` principal Python also accepts. A unit whose corpus has a
refused-by-gate case, a rate-limited case or an unknown-error case is comparing the shell
with Python there. The A-departures above (A6, A8 and A9 change a response body or header)
must be declared as departures in the first unit corpus that reaches them; the reference unit
is `edge`.

## Round 8 edge replay

`TestEncodedSlashRoutesBeforeAdmission` reproduced a 403 with one gate read for
the credentialed request and a 401 for the anonymous request before the fix.
Both now return the routing 404 with zero gate reads. The normal and
literal-percent IDs reach the handler and read the gate once.

`./scripts/parity.sh run -unit edge` passed 35 of 36 cases with zero errors and
zero cost overruns. The encoded-slash fixture passed. Only
`edge-static-map-pins-non-ascii-digits` (E4) remains, pending the Captain-owned
expectation described in the integration answer.
