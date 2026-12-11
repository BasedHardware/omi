# Updates verification

Round 12 integration base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`. Python
observations were recorded from `4fa9fbde6652` on a loopback Firestore emulator
with Redis and provider fixtures. All 21 Go routes mount through `apix` in parityd.

## Round 12 baseline

Measured on 2026-12-11 after merging the integration base. The two Captain
expectations cover U4 authentication refusals before body validation.

```text
PARITY unit=updates score=1.00 passed=91 total=91 failed=0 errors=0 unexplained=0 cost_over=0 rules_uncovered=0 stale=0 executed=91 comparisons=1103 python=4fa9fbde6652 harness=58981b0b233a mutants_killed=12/20
SELFTEST unit=updates mutations=11 cases=94 applied=376 detected=376 missed=0
```

The official Go mutation run used seed 1 and reported zero must-kill survivors.

## Round 12 added coverage

The Python recorder captured a macOS Beta appcast that resolves the Beta Sparkle
asset from GitHub after both channel pointers resolve, and a stable CV1 firmware
response from a two-component release tag.

The adapter tests cover Redis behavior during Beta admission and pointer lookup.
A successful admission or exact retry evicts the live release list and retains
the last-known-good list. A rejected admission leaves the live list in place.
When Redis is unavailable, pointer lookup serves the stored release and reports
one failed cache refresh.

```text
PARITY unit=updates score=1.00 passed=93 total=93 failed=0 errors=0 unexplained=0 cost_over=0 rules_uncovered=0 stale=0 executed=93 comparisons=1130 python=4fa9fbde6652 harness=58981b0b233a mutants_killed=16/20
SELFTEST unit=updates mutations=11 cases=96 applied=385 detected=385 missed=0
```

Seed 1 passed the official 80% gate with 11 replay kills, 5 package-test kills,
and zero must-kill survivors. The four survivors duplicate a committed pointer
cache refresh or a guarded release-list load, invert the candidate channel check,
or remove the signature field name from a candidate manifest.

## Verification layers

| Layer | Command or evidence |
| --- | --- |
| Build, vet, architecture, lint | `go build ./...`, `go vet ./...`, `make arch`, and `make lint` passed. Lint reported zero issues. |
| Race tests with Firestore, Redis and Postgres | `go test -race -count=1 ./internal/api/updates/... ./internal/adapters/updatesstore ./internal/adapters/githubreleases ./cmd/parityd ./cmd/apid` with local service wrappers. |
| Python replay | `make parity UNIT=updates`. Reverse recording matched all 91 existing cases byte for byte. The two added cases matched after omitting the recorder's default null `expect_go` field. The raw reverse check reports those two files and their manifest hashes. |
| Comparator mutation selftest | `make parity-selftest UNIT=updates` |
| Go mutation gate | `make parity-mutate UNIT=updates` |
| Lane ownership | `go run ./tools/parity lanecheck -base 1961f51dd592 -head HEAD -unit updates` |

## Coverage beyond wire replay

- The Firestore emulator test advances the admission generation across pause and
  resume, checks that stale evidence writes neither a manifest nor a pointer, then
  verifies the new commit and exact retry through the registry and pointer resolver.
- The Go GitHub adapter tests signed and emergency evidence with HTTP fixtures. They
  verify source ancestry, notification evidence, and downloaded smoke and installer
  digests. The Python recorder covers GitHub API calls. Successful asset-backed
  replay needs the [recorder extension](requests/round11-wiring-and-evidence.md).
- Redis tests verify atomic write-through of the live and last-known-good pointer,
  rejection of late Go writes, and refusal to serve below a generation already seen
  locally even if an older Python writer overwrites the cache.
- The policy port is tested with a notice. The parity factory supplies the off state.
  Flag-store and serving registration are tracked in
  [the wiring request](requests/round11-wiring-and-evidence.md).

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
