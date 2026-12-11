# Updates verification

Round 11 integration base `f310f4d4638fcf73928501fa81200e942e4993c4`. Python
observations were recorded from `4fa9fbde6652` on a loopback Firestore emulator
with Redis and provider fixtures. All 21 Go routes mount through `apix` in parityd.

## Parity

The unmodified Round 11 draft passed 60/76. With the nine registry routes wired, the
original corpus passed 74/76. The lane added 15 Python-recorded cases for preview
writes, Beta reservations and admission, break-glass rollback, and Stable repoint.

Run on 2026-12-11.

```text
PARITY unit=updates score=0.98 passed=89 total=91 failed=2 errors=0 unexplained=4 cost_over=0 rules_uncovered=0 stale=0 executed=91 comparisons=1103 python=4fa9fbde6652 harness=150508ba082e
SELFTEST unit=updates mutations=11 cases=94 applied=376 detected=376 missed=0
RERECORD unit=updates files=92 identical=92 differing=0
```

The two differences are U4 authentication refusals. The shell refuses before body
validation, producing 401 for a missing Beta token and 403 for a missing admin key.
The recorded Python replies are 422. The [Captain request](requests/round11-u4-expectations.md)
specifies the full Go expectations. The Go mutation gate requires a 1.00 baseline.

## Verification layers

| Layer | Command or evidence |
| --- | --- |
| Build, vet, architecture, lint | `go build ./...`, `go vet ./...`, `make arch`, and `make lint` passed. Lint reported zero issues. |
| Race tests with Firestore, Redis and Postgres | `go test -race -count=1 ./internal/api/updates/... ./internal/adapters/updatesstore ./internal/adapters/githubreleases ./cmd/parityd` with local service wrappers passed. |
| Python replay | `make parity UNIT=updates` plus reverse-order `make parity-rerecord UNIT=updates` |
| Comparator mutation selftest | `make parity-selftest UNIT=updates` |
| Lane ownership | `go run ./tools/parity lanecheck -base f310f4d4638f -head HEAD -unit updates` reported zero violations. |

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
