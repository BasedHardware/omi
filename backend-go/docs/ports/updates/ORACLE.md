# updates: what is verified, and by what

Parity activation is based on `origin/go-port/integration` at `cb8d679e2d48`. The selected Python route and registry sources match `origin/main` at `decc2bd6a7542adc69d1123900840e8931dd338f`.

The parity factory wires the 12 implemented routes to `apitest.Handler` with the GitHub provider stub, real Redis and Firestore emulator. Firmware latest mounts with the shell’s optional Firebase audience policy. The mounted route verifies only when the candidate releases need a UID and treats absent, invalid and unavailable credentials as anonymous. Policy, preview and channel-pointer reads use `updatesstore.Documents`. The maintenance-notice flag is off in these fixtures. The other nine routes still need their Go handlers and adapters. The factory is registered in `cmd/parityd/main.go`.

## Layers

| Layer | What it compares | Where | Result on 2026-12-10 |
| --- | --- | --- | --- |
| Vector parity (pure rules) | Go rules against values recorded from the Python functions | `internal/api/updates/rules/*_test.go`, `rules/testdata/vectors.json` | pass |
| Route replay (handlers) | every request recorded from the Python route functions, through the Go route's `Handle` (decode, handler, encode): status, detail, body, page bytes, cache headers | `internal/api/updates/handlers_test.go` | pass: 67 firmware, 93 desktop, 228 policy requests |
| Adapter on real Redis | the release-list plan and the pointer cache on a real server, with keys and values in Python's shape | `internal/adapters/updatesstore/*_test.go` (`scripts/with-redis.sh`) | pass: 23 tests, `-race` |
| GitHub client on a recorded page | pagination, failure classes, breaker | `internal/adapters/githubreleases/client_test.go` | pass: 8 tests, `-race` |
| Parity harness | Go against recorded Python responses, documents, effects and cost | `parity/corpus/updates/` | see the activation run below |

## Round 8 replay (2026-12-11)

`make parity UNIT=updates` replayed all 76 cases. The authenticated firmware case now
passes. The earlier recording used Python source `4fa9fbde6652`.

```text
PARITY unit=updates score=0.72 passed=55 total=76 failed=21 errors=0 unexplained=107 cost_over=1 rules_uncovered=0 stale=0 executed=76 comparisons=789 python=4fa9fbde6652 harness=72628dd696db
```

Build, vet, architecture checks, lint (zero issues), and the focused race tests with
Postgres, Firestore and Redis passed. The shared mandatory-auth outage control passed.
`make parity-selftest UNIT=updates` detected all 305 comparator mutations.
`make parity-mutate UNIT=updates` requires a passing baseline.

Five cases on implemented routes exercise deliberate Go behavior from [DESIGN.md](DESIGN.md).
They need Captain-approved expectations under [the lane guide](../../port-lane.md).

| Case | Recorded Python | Go |
| --- | --- | --- |
| `updates-u1-appcast-upstream-down-no-lkg` | 404 | 503 with `Retry-After: 60` |
| `updates-u1-firmware-latest-upstream-down-no-lkg` | 404 | 503 with `Retry-After: 60` |
| `updates-u2-firmware-non-list-page-not-cached` | 404 | 503 with `Retry-After: 60` |
| `updates-u4-clear-cache-missing-header` | 422 | 403 at authentication |
| `updates-u10-appcast-pointer-without-published-at` | 500 after two Firestore reads | 200 XML using `created_at`; four reads to resolve both channels |

The 16 cases for the nine missing routes still fail. They cover release registration
and lookup, channel promotion, beta reservation, promotion, admission and break-glass,
and preview publish and delist. They need implementations to pass. Keep their Python
observations and leave `expect_go` null.

## Vector parity

`vectors/gen_vectors.py` runs inside the Python unit-test stubs (no credentials, no network) and calls the real functions of `routers/firmware.py`, `routers/updates.py` and the database modules with synthetic releases and documents. Regenerate with:

```sh
cd backend && UPDATES_VECTORS_COMMIT=<40 hex> UPDATES_VECTORS_OUT=<abs>/vectors.json \
  ~/workspace/omi/bin/omi-heavy run -- .venv/bin/python -m pytest -p tests.unit.conftest \
  -p no:cacheprovider -p no:langsmith_plugin -q <abs>/backend-go/docs/ports/updates/vectors/gen_vectors.py
```

| Vector set | Count | Pins |
| --- | --- | --- |
| `versions`, `version_comparisons` | 46, 900 | firmware version parsing (Python `int()` text forms, `v` prefix, `+build`) and ordering |
| `key_values`, `bootloader_declarations` | 19, 18 | the release-body metadata parser and the strict bootloader declaration |
| `eligibility` | 1,960 rows over 34 bodies | blocked, bootloader gate, audience, rollout cohort |
| `firmware` | 67 requests | the three firmware routes' answers, every "nothing" branch |
| `tags` | 36 | firmware and desktop tag grammars |
| `desktop` | 93 requests | appcast, download pages, Windows feed, by platform, channel, identity, pointer state and mode |
| `landing`, `changes` | 24, 6 | both landing pages byte for byte; changelog to typed changes |
| `manifests`, `canonical` | 64, 7 | the v1 manifest contract and the canonical digest form |
| `pointers` | 756 transitions | promote, repoint and break-glass moves over 7 current states and 4 targets |
| `previews`, `policies` | 30, 228 | preview normalisation and page; update policy by document, platform, build |

## Mutation runs (by hand, 2026-12-10)

Each mutant was applied with `go test -overlay` from a scratch copy; the working tree was not changed.

| Mutant | File | Killed by |
| --- | --- | --- |
| Invert the "strictly newer" version comparison (`Compare(current) <= 0` to `>= 0`) | `rules/firmware.go` | `TestFirmwareRoutesAnswerAsPythonForEveryDeviceVersionAndCaller` (rules), `TestFirmwareRoutesAnswerAsThePythonRoutesForEveryRecordedRequest` (handlers) |
| Answer "nothing" when the release list is unknown (drop the U1 branch of `live.nothing`) | `desktop.go` | `TestWhenTheReleaseListIsUnavailableEveryRouteSaysAskAgainAndNeverNothing`, `TestAChannelServedFromItsPointerIsAnsweredWhileGitHubIsDownAndTheOtherChannelSaysAskAgain` |
| Treat an absent or empty last-known-good list as good | `adapters/updatesstore/releases.go` | `TestAFailedRefreshWithNoLastGoodListIsUnavailableNotEmpty`, `TestAnEmptyRefreshWithNoLastGoodListIsAnAnswerCachedForAMinute`, `TestWithRedisDownTheListStillComesFromGitHubAndAFailedRefreshIsUnavailable`, `TestTheUnitServesFirmwareThroughTheRealCacheAndSaysAskAgainWhenItCannot` |

## The corpus

`corpus/gen_cases.py` writes the cases from the same synthetic release sets and manifests the vectors use; it never writes a `then` and leaves a recorded case untouched. 76 cases (floor in `parity/units.json`: 30).

| Group | Cases | Rules |
| --- | --- | --- |
| Firmware candidate table | 22 (`updates-firmware-*`) | device, version parse, candidate filter and order, eligibility and cohort, audience, asset, explicit version, decode |
| Release list: hit, miss, failure | 6 (`updates-firmware-latest-cache-hit-no-github-call`, `…-rate-limited-serves-lkg`, the U1 and U2 cases) | `release-list`, U1, U2 |
| Desktop live releases, appcast, downloads, Windows | 20 (`updates-appcast-*`, `updates-download-*`, `updates-windows-feed-*`, U6, U7, U10, U11) | pointer first, legacy per channel, strict and fallback channels, decode |
| Update policy and previews | 9 (`updates-update-policy-*`, `updates-preview-*`) | policy, preview |
| Admin routes with and without the key | 19 (`updates-clear-cache-*`, `updates-register-*`, `updates-get-release-*`, `updates-promote-*`, `updates-beta-*`, `updates-breakglass-*`, `updates-preview-publish-*`, U4, U5, U8) | admin key, manifest, pointer transition, admission, tokens |

Departure cases, all with `expect_go` null for the captain:

| Departure | Case |
| --- | --- |
| U1 | `updates-u1-firmware-latest-upstream-down-no-lkg`, `updates-u1-appcast-upstream-down-no-lkg` |
| U2 | `updates-u2-firmware-page2-fails-serves-lkg`, `updates-u2-firmware-non-list-page-not-cached` |
| U3 | wire unchanged; the reason is asserted by `TestWhenTheReleaseListIsEmptyTheAnswerIsPythonsNothing` and by every "nothing" case carrying `U3` in `rules` |
| U4 | `updates-u4-clear-cache-missing-header`, `updates-u4-releases-no-key-bad-body`, `updates-u4-promote-candidate-no-token-bad-body` |
| U5 | `updates-u5-promote-rewrites-lkg`; the Redis value after the request is asserted only by `TestACommittedMoveReplacesBothCachedCopiesAndRaisesTheFloor` until the harness can read Redis back. `updates-u5-breakglass-rollback-rewrites-lkg` (named in the DESIGN note) is not written: recording a break-glass needs the audit and control fixtures of a route that is not built |
| U6 | `updates-u6-appcast-pointer-hit-no-github-call` (no provider row: any GitHub call is a case error) |
| U7 | `updates-u7-windows-feed-no-pointer-reads` (cost) |
| U8 | `updates-u8-register-twice-identical` |
| U9 | `updates-register-release-conflicting-content`, `updates-promote-stale-generation-refused`; the mapping itself is pinned by the `manifests` and `pointers` vectors (there is no separate `refusals.json`) |
| U10 | `updates-u10-appcast-pointer-without-published-at` |
| U11 | `updates-u11-platform-trailing-newline` |

Sixteen of the cases exercise the nine routes that are not built in Go; they are the oracle those routes will be built against. The recorder supports GitHub provider fixtures, query matching and Redis seeds.

## Cost per request (from the code, not measured)

"GH" is one GitHub API call. The Python column comes from source. The parity harness measures Firestore operations through the store’s RPC accounting hooks.

| Request | Python | Go as built |
| --- | --- | --- |
| firmware, list cached | 1 Redis GET | 1 GET |
| firmware, list cold, GitHub answers | 1 GET, 1 to 20 GH, 2 SET | 1 GET, 1 to 20 GH, 3 SET (the third is the last-good time) |
| firmware, GitHub failing | 2 GET, 1 to 20 GH, 1 SET | 2 to 3 GET (live, last good, its time), at most 1 GH and 0 while the breaker is open, 0 to 1 SET |
| desktop macOS, both pointers cached | 2 GET; with probability 0.01 also the legacy list | 2 GET |
| desktop macOS, pointers cold | 2 GET, 4 Firestore reads, 4 SET | 2 GET, up to 4 Firestore reads, 4 SET on valid pointers |
| desktop Windows or Linux | 4 GET that cannot hit, plus the legacy list | the legacy list only (U7) |
| update-policy | 1 Firestore read per process per 60 s | 1 Firestore read per request in the parity adapter |
| clear-cache | 7 DEL | 7 DEL |

## What would change these claims

- A change to any path in `sources.yaml`: regenerate the vectors and rerun the rule and route tests.
- Captain-approved `expect_go` entries for the five intentional departures, and Go implementations for the nine remaining routes, are required to reach 1.00.
- Re-run `make parity UNIT=updates`, `make parity-selftest UNIT=updates` and `make parity-mutate UNIT=updates` after changes.
