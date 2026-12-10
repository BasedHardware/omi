# updates: what is verified, and by what

Python read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551`.

**The parity corpus is unrecorded.** The swarm's harness (`backend-go/docs/port-lane.md`, `cmd/parityd`, `make parity*`, `backend/testing/port_goldens`) is not on `origin/go-port/integration` (checked at `911abdbeb42` and again at `72203ffa5ca`, 2026-12-10; the second adds the `cmd/apid` skeleton, not the harness). The 76 cases under `backend-go/parity/corpus/updates/` are `given` and `when` only, with `"then": null` and `expect_go` null. No PARITY line exists for this unit. Nothing below is an oracle comparison in the harness's sense; each claim names its own layer.

## Layers

| Layer | What it compares | Where | Result on 2026-12-10 |
| --- | --- | --- | --- |
| Vector parity (pure rules) | Go rules against values recorded from the Python functions | `internal/api/updates/rules/*_test.go`, `rules/testdata/vectors.json` | pass |
| Route replay (handlers) | every request recorded from the Python route functions, through the Go route's `Handle` (decode, handler, encode): status, detail, body, page bytes, cache headers | `internal/api/updates/handlers_test.go` | pass: 67 firmware, 93 desktop, 228 policy requests |
| Adapter on real Redis | the release-list plan and the pointer cache on a real server, with keys and values in Python's shape | `internal/adapters/updatesstore/*_test.go` (`scripts/with-redis.sh`) | pass: 23 tests, `-race` |
| GitHub client on a recorded page | pagination, failure classes, breaker | `internal/adapters/githubreleases/client_test.go` | pass: 8 tests, `-race` |
| Parity harness | Go against recorded Python responses, documents, effects and cost | `parity/corpus/updates/` | **not run: unrecorded** |

Not covered by any layer: the `apix` shell around the handlers (authentication, body bound, error mapping, the 422 wire shape), because `apix.Server.Mount` and `apitest.Handler` are stubs on integration; every Firestore read and write, because no adapter exists (`requests/docstore-global.md`).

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

`make parity-mutate UNIT=updates` has not run (no harness).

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

Sixteen of the cases exercise the nine routes that are not built in Go; they are the oracle those routes will be built against. Three inputs in the cases are this lane's reading of the spec and need the harness's answer before recording: `requests/parity-harness-inputs.md`.

## Cost per request (from the code, not measured)

"GH" is one GitHub API call. Python columns are read from the Python source; no production metric was fetched.

| Request | Python | Go as built |
| --- | --- | --- |
| firmware, list cached | 1 Redis GET | 1 GET |
| firmware, list cold, GitHub answers | 1 GET, 1 to 20 GH, 2 SET | 1 GET, 1 to 20 GH, 3 SET (the third is the last-good time) |
| firmware, GitHub failing | 2 GET, 1 to 20 GH, 1 SET | 2 to 3 GET (live, last good, its time), at most 1 GH and 0 while the breaker is open, 0 to 1 SET |
| desktop macOS, both pointers cached | 2 GET; with probability 0.01 also the legacy list | 2 GET |
| desktop macOS, pointers cold | 2 GET, 4 Firestore reads, 4 SET | not built (no Firestore adapter); designed the same |
| desktop Windows or Linux | 4 GET that cannot hit, plus the legacy list | the legacy list only (U7) |
| update-policy | 1 Firestore read per process per 60 s | the port is asked on every request; the 60 s cache belongs to the adapter, which is not built |
| clear-cache | 7 DEL | 7 DEL |

## What would change these claims

- A change to any path in `sources.yaml`: regenerate the vectors and rerun the rule and route tests.
- The `apix` shell landing: rerun the handler tests through `apitest.Handler` and add `apitest.CheckPolicies`, `CheckSeries` and `CheckDepartures`. The two registration files wait for the document-store adapters: `WIRING.md`.
- The harness landing: `make parity-record UNIT=updates`, then `make parity UNIT=updates`, `parity-selftest`, `parity-mutate`.
