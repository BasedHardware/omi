# Oracle: edge

The edge lane uses the live Python recorder and the Go shell in `cmd/parityd/unit_edge.go`.
The Captain owns shared daemon registration. See [the registration request](requests/parityd-registration.md).

## Round 12 verification

Integration base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`, official mutation seed 1.
The two new Python recordings reject a negative feed limit and preserve a listed hardware
topic while dropping an empty topic. Adapter tests check the warning from one failed cache
fill and clipping at the bottom row of a rendered map.

| Check | Baseline | With added coverage |
| --- | --- | --- |
| `make parity UNIT=edge` | 50/50 (1.00), 512 comparisons | 52/52 (1.00), 537 comparisons |
| `make parity-selftest UNIT=edge` | 209/209 detected | 217/217 detected |
| `make parity-mutate UNIT=edge` | 10/20 killed (50%), 5 by package tests | 14/20 killed (70%), 7 by package tests |

Both replay runs had zero errors, unexplained differences, cost overruns, uncovered rules,
and stale cases. Both mutation runs had zero must-kill survivors and zero unbuilt mutants.
The official 16/20 gate remains unmet. The token self-test detected 8/8 in both runs.
Reverse-order re-recording matched all 53 files, including the manifest.
Build, vet, architecture, and lint (0 issues) passed. Race tests passed with Firestore
and Redis required for the edge packages and `cmd/apid`.

### Static-map mutations outside the package-test oracle

Round 12 runs [secondary tests](../../../tools/mutate/main.go) for adapter and production
mount mutants. The static-map handler is under `internal/api/edge`, so the official run
scores it through replay. Replay seeds Redis once, sends one request, and observes final
values. It has no concurrent cache fill schedule or Redis command counts.

Each remaining overlay failed an existing edge test when run directly with
`go test -count=1 -overlay <overlay> -run '^<test>$' ./internal/api/edge`.

| Mutant | Test that detects the regression |
| --- | --- |
| `06` skips the cache poll while waiting for the render | `TestStaticMapWaitsForTheLockHolderAndServesItsRender` |
| `07` reads the cache twice before asking for the lock | `TestStaticMapRendersAtOnceWhenTheLockStoreIsDown` |
| `11` skips the cache recheck after taking the lock | `TestStaticMapRechecksTheCacheAfterTakingTheLock` |
| `15` skips the initial cache read and takes a lock on a hit | `TestStaticMapServesACachedRenderWithoutTheLockOrTheProvider` |
| `16` caches a successful render twice | `TestStaticMapRendersOnceCachesTheResultAndReleasesTheLock` |
| `20` reads the cache twice during each poll | `TestStaticMapRendersItselfWhenTheHolderNeverFinishes` |

## Round 11 baseline

Integration `f310f4d4638f` includes the log-only and equivalent-math filter
(`a9e2ef454dd3`). Against that base the 39 Python recordings still replayed at 1.00,
with zero cost overruns, uncovered rules, and stale cases. Seed 1 killed 5/20,
with zero must-kill survivors. The pre-filter run at `08132ca50cdc` also killed
5/20, with a different sample.

| Baseline survivors | Behavior or replay limit |
| --- | --- |
| `05` | An explicitly empty integer query must return 422 without indexing an empty string. |
| `09` | Invalid negative zoom can reach a render attempt. Without a provider key the replay still returns 502. |
| `01`, `12` | Cache fill and image decoding require a configured, stubbed map provider and binary response fixtures. |
| `02`, `16` | The same Redis write twice produces the same observed value. The harness does not compare command counts or expiry. |
| `06`, `11`, `15`, `20` | The map cache must change between two reads during the request to distinguish these polling and recheck mutations. |
| `07` | A repeated read after the same cache miss returns the same result. |
| `03`, `04`, `17` | A live flag store is required. The build gate also needs a configured minimum. |
| `18` | The mutation is in the production `apid` mount. Replay starts `parityd`. |

The cache case seeds an opaque UTF-8 value to check the shared Redis key, response bytes, and cache headers.

The encoded-slash case needs the apix router to return 404 before authentication and the
deletion gate, with zero Firestore operations and effects. E4 needs the Captain's Go
expectation for the documented ASCII grammar while retaining the recorded Python 502.
See [the Captain's replay decisions](../integration/answers/edge-parity-departures.md).

The Round 8 E4 meter reported Go status 400, `content-type: application/json`,
and body `{"detail":"Invalid static map pin coordinates"}`. The request used
1 Firestore read, 0 writes and 0 deletes. Replay found no changed documents, Redis
state changes or outbound effects. The meter reported no port calls.
The original normalized validation cases still compare field locations and error types.
The new unnormalized cases also compare the echoed input, message, and constraint context.

## Round 11 verification

The 50-case corpus includes 11 new live Python recordings from `9551c1fd617f`.
The original 39 case files matched the Round 11 base byte for byte.

| Check | Result |
| --- | --- |
| `make parity UNIT=edge` | 1.00, 50/50. Zero cost overruns, uncovered rules, or stale cases. |
| `make parity-selftest UNIT=edge` | 209/209 comparator mutations detected. |
| Re-record | The 50-case reverse-order check matched all 51 files including the manifest. The final rounded-pin input and updated manifest matched across two independent recordings. |
| `go build ./...`, `go vet ./...`, `make arch`, `make lint` | Passed. Lint reported zero issues. |
| Firestore and Redis emulator race tests | Passed for `./internal/api/edge/...` and `./internal/adapters/edgestore/...`. |
| `make parity-mutate UNIT=edge` | 7/20 killed (35%), up from 5/20 at the integration base. Zero must-kill survivors. The 16/20 gate remains unmet. |

### Remaining seed 1 coverage gaps

| Mutants | What would distinguish them in replay |
| --- | --- |
| `01`, `17` | A configured map provider, routed to the stub, returning a usable image. The replay can then see a deleted cache fill or a rejected image. |
| `02`, `16` | A repeated cache fill leaves the same Redis value. The comparator observes final values without counting writes. |
| `04` | An HTTP map origin. The parity mount currently constructs the adapter with the HTTPS origin and an empty key. |
| `06`, `07`, `11`, `15`, `20` | A second request publishing a cached render between two reads, or observed Redis calls. The corpus supplies stable Redis fixtures for one request per case. |
| `08` | A configured flag store and a Redis hint that affects a refresh. The parity mount has no configured flag store. |
| `09` | A run of the actual `apid` mount with configured and unconfigured flag projects. The replay launches `parityd`. |
| `13` | A stub image that exercises clipping. The provider stub has JSON response bodies and the comparator has no PNG pixel comparison. |

## Earlier local evidence

| Layer | What | Where |
| --- | --- | --- |
| Python vectors | 681 expected values written by executing the Python this unit ports (pin parsing, sizes, frames and provider queries, float formatting, the rollout hash, flag resolution, FastAPI query and body validation, the valid topic list). None is typed by hand | `internal/api/edge/rules/testdata/*.json`, generated by `gen_vectors.py` |
| Python images | 8 renders drawn by Python's `draw_pins`; Go's drawing equals each pixel for pixel | `internal/adapters/edgestore/testdata/want_*.png`, generated by `gen_pins.py` |
| Unit tests | 60 tests (140 with subtests) over the rules and over every route's `Handle` with in-test ports | `internal/api/edge/...` |
| Adapter tests | 26 tests: flags and trends on the Firestore emulator, the map cache and lock on Redis, the provider on a local HTTP stub | `internal/adapters/edgestore` |
| Mount | `apid -print-routes` lists the 16 routes with their policies and `-print-env` the 5 keys, with a locally generated `units_gen.go` | `cmd/apid/mount_edge.go` |

Runs through the workspace queue (`omi-heavy`), with the race detector:

| Command, from `backend-go/` | Head | Result |
| --- | --- | --- |
| `./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 -v ./internal/adapters/edgestore/...` | `3098475f060`, clean tree, 2026-12-11 00:13 UTC | pass: 26 tests, none skipped |
| the same over `./internal/api/edge/...` | `88de895a7af`, 2026-12-10 23:57 UTC | pass: both packages |
| `make lint arch` | `88de895a7af` | **fails**: 13 findings. 9 are in `internal/platform/apix` (another lane's). 2 are `gosec` G401 and G505 on `internal/api/edge/hash.go` (`requests/lint-sha1-rollout-bucket.md`). 2 are `unused` on `cmd/apid/mount_edge.go`, which nothing calls until the integration lane regenerates `units_gen.go`. `make` stops at `lint`, so `arch` was run by itself: `go run ./tools/archcheck .` exits 0 |

The first emulator run (at `88de895a7af`) passed 25 of 26: one flags test made the
emulator's first request inside the snapshot's 3 s bound and timed out. The test rig now asks
the emulator once first; the bound is unchanged.

## Original cases in the corpus (39)

`backend-go/parity/corpus/edge/`. The floor in `parity/units.json` is 20. Principal:
`uid-test-edge-1` through the test admin key.

| Case | Rules | Request | Note |
| --- | --- | --- | --- |
| `edge-health-get` | `edge.health` | `GET /v1/health` |  |
| `edge-health-head` | `edge.health` | `HEAD /v1/health` |  |
| `edge-retired-prompt-snapshot` | `edge.retired.gone` | `GET /v1/jit/knowledge-ledger/prompt-snapshot` |  |
| `edge-retired-mirror-snapshot` | `edge.retired.gone` | `GET /v1/jit/knowledge-ledger/mirror-snapshot` |  |
| `edge-retired-rollout-decision` | `edge.retired.gone` | `GET /v1/jit/rollout-decision` |  |
| `edge-retired-trigger-snapshot` | `edge.retired.gone` | `GET /v1/jit/trigger-snapshot` |  |
| `edge-retired-trigger-feedback` | `edge.retired.gone` | `POST /v1/jit/trigger-feedback` |  |
| `edge-retired-proactivity-reservations` | `edge.retired.gone` | `POST /v1/jit/proactivity/reservations` |  |
| `edge-retired-memory-use` | `edge.retired.gone` | `POST /v3/memories/old-memory/use` |  |
| `edge-retired-frame-image` | `edge.retired.gone` | `GET /v1/frame-requests/temporary/old-request/image` |  |
| `edge-retired-mirror-snapshot-page-size-not-integer` | `edge.retired.query` | `GET /v1/jit/knowledge-ledger/mirror-snapshot` |  |
| `edge-retired-frame-image-generation-not-integer` | `edge.retired.query` | `GET /v1/frame-requests/temporary/old-request/image` |  |
| `edge-retired-no-authorization` | `edge.auth.required` | `GET /v1/jit/rollout-decision` |  |
| `edge-retired-bad-token-before-bad-query` | `edge.auth.required` | `GET /v1/jit/knowledge-ledger/mirror-snapshot` |  |
| `edge-proactivity-feed` | `edge.feed.stub` | `GET /v1/proactivity/feed` |  |
| `edge-proactivity-feed-defaults` | `edge.feed.stub` | `GET /v1/proactivity/feed` |  |
| `edge-proactivity-feed-limit-and-cursor-invalid` | `edge.feed.query` | `GET /v1/proactivity/feed` |  |
| `edge-proactivity-outcome-braced-uuid` | `edge.outcome.ack` | `POST /v1/proactivity/items/item-1/outcomes` | Braced UUID accepted. |
| `edge-proactivity-outcome` | `edge.outcome.ack` | `POST /v1/proactivity/items/item-1/outcomes` |  |
| `edge-proactivity-outcome-missing-and-extra-fields` | `edge.outcome.body` | `POST /v1/proactivity/items/item-1/outcomes` |  |
| `edge-proactivity-outcome-deleting-owner` | `D1` | `POST /v1/proactivity/items/item-1/outcomes` | D1 for this unit: a mutating request for an account being deleted gets the gate response and firestore_after is empty. |
| `edge-flags-unconfigured-store` | `edge.flags.unconfigured` | `GET /v1/flags` | Recorded with no OMI_FLAGS_FIRESTORE_PROJECT: version null, no flags. |
| `edge-flags-missing-surface` | `edge.flags.surface` | `GET /v1/flags` |  |
| `edge-flags-unknown-surface` | `edge.flags.surface` | `GET /v1/flags` |  |
| `edge-static-map-missing-parameters` | `edge.map.query` | `GET /v1/static-map` |  |
| `edge-static-map-size-out-of-range` | `edge.map.query` | `GET /v1/static-map` |  |
| `edge-static-map-cache-hit-unsorted-pins` | `edge.map.cache` | `GET /v1/static-map` | A light map with reversed pin order and scaled dimensions hits the shared cache. |
| `edge-static-map-invalid-theme` | `edge.map.query` | `GET /v1/static-map` | Checks the validation location and type. |
| `edge-static-map-malformed-pins` | `edge.map.pins` | `GET /v1/static-map` |  |
| `edge-static-map-pins-do-not-fit` | `edge.map.fit` | `GET /v1/static-map` | No provider row: neither runtime may call the provider for pins that do not fit. |
| `edge-static-map-pins-non-ascii-digits` | `E4` | `GET /v1/static-map` | Departure E4: Python reads the Arabic-Indic digits as 85,0 and -85,0, which do not fit, and answers 502 without calling the provider; Go answers the 400 for malformed pins. |
| `edge-trends-empty` | `edge.trends.list` | `GET /v1/trends` |  |
| `edge-trends-populated` | `edge.trends.list` | `GET /v1/trends` |  |
| `edge-trends-category-without-id-skipped` | `edge.trends.skip` | `GET /v1/trends` |  |
| `edge-metrics-no-token` | `edge.metrics.auth` | `GET /metrics` |  |
| `edge-metrics-wrong-token` | `edge.metrics.auth` | `GET /metrics` |  |
| `edge-openapi-flags-windows-surface` | `edge.flags.unconfigured`, `openapi` | `GET /v1/flags` | From operation client_flags_v1_flags_get: surface is a required enum; the response requires version and flags. |
| `edge-openapi-outcome-push-channel` | `edge.outcome.ack`, `openapi` | `POST /v1/proactivity/items/item-from-openapi/outcomes` | From operation record_proactivity_outcome: every request field is a required enum or uuid; the response requires item_id, recorded, acted_24h, negative. |
| `edge-proactivity-outcome-item-id-encoded-slash` | `edge.outcome.path` | `POST /v1/proactivity/items/item%2Fone/outcomes` | An encoded slash in the path parameter. |

The eight retired routes each have a 410 case. Static maps have cache hits in the corpus.
An uncached successful render and authenticated metrics exposition are pending, along with
the empty, populated, and unavailable flag stores.

## Round 11 additions

| Behavior | Live Python cases |
| --- | --- |
| Missing and empty values differ. The last scalar query value wins, including a signed value at the maximum. | `edge-flags-empty-surface`, `edge-proactivity-feed-empty-limit`, `edge-proactivity-feed-last-limit-at-maximum` |
| Invalid bounds and enum values return their full 422 details. | `edge-proactivity-feed-above-maximum`, `edge-static-map-invalid-dimensions-and-theme`, `edge-proactivity-outcome-null-id-and-invalid-channel` |
| A plain-text outcome body is rejected with 422. Malformed JSON on retired feedback still returns 410. | `edge-proactivity-outcome-text-body`, `edge-retired-trigger-feedback-ignores-invalid-json` |
| A valid map at the minimum dimensions uses the default dark theme and deduplicates pins after rounding coordinates. A zoom-zero frame is accepted. | `edge-static-map-default-theme-at-minimum-size`, `edge-static-map-cache-at-zoom-zero` |
| An unavailable cache with no provider configuration returns 502 and leaves the cache unchanged. | `edge-static-map-cache-outage-without-provider` |

## Cases that cannot be recorded yet (16)

`backend-go/docs/ports/edge/pending-cases/`, kept outside the corpus so the manifest does not
count a case no recorder can run. Each needs a field `parity-case/v1` does not define; the two
requests are `requests/harness-binary-bodies.md` (bytes in a provider response, a Redis seed,
a request body, a PNG comparison) and `requests/harness-case-config.md` (`given.config`,
clearing Python's flags snapshot between cases, faults on this unit's own ports). Move each
file into the corpus when its field exists.

| Case | Rules | Request | Waits on / note |
| --- | --- | --- | --- |
| `edge-proactivity-outcome-body-not-json` | `edge.outcome.body`, `E8` | `POST /v1/proactivity/items/item-1/outcomes` | A live recording of a truncated JSON array returned 422 with zero Firestore reads. Go matched the 422 and offset, but read one deletion marker because the shell admits the request before decoding. E8 also needs a policy for differing decoder offsets. |
| `edge-flags-populated-mobile` | `edge.flags.resolve` | `GET /v1/flags` |  |
| `edge-flags-populated-macos` | `edge.flags.resolve` | `GET /v1/flags` |  |
| `edge-flags-ios-build-gate` | `edge.flags.headers` | `GET /v1/flags` |  |
| `edge-flags-platform-header-sent-twice` | `edge.flags.headers` | `GET /v1/flags` |  |
| `edge-flags-empty-store` | `edge.flags.empty` | `GET /v1/flags` |  |
| `edge-flags-unavailable-store` | `edge.flags.unreadable` | `GET /v1/flags` |  |
| `edge-flags-nested-list-element` | `E6` | `GET /v1/flags` | Departure E6: Python builds the rule with the printed map as an allowed uid; Go fails the refresh and answers version null. |
| `edge-static-map-one-pin-dark` | `edge.map.render`, `E7` | `GET /v1/static-map` | Departure E7: the PNG bytes differ by encoder; the decoded pixels are equal. |
| `edge-static-map-repeat-is-cache-hit` | `edge.map.cache`, `D7` | `GET /v1/static-map` | D7 for this unit: with the render cached there is no provider row, so a provider call is a case error on both sides. |
| `edge-static-map-provider-error` | `edge.map.provider` | `GET /v1/static-map` |  |
| `edge-static-map-provider-degraded-render` | `edge.map.provider` | `GET /v1/static-map` |  |
| `edge-static-map-render-of-another-size` | `edge.map.provider` | `GET /v1/static-map` | The stub image is 128x128, the render of a 64x64 request; for a 128x128 request both runtimes refuse it (502) and cache nothing. |
| `edge-static-map-render-is-not-a-png` | `E9` | `GET /v1/static-map` | Departure E9: the provider is asked for a PNG. Python draws on any image Pillow can open and answers 200; Go answers 502 for a render that is not a PNG. |
| `edge-trends-topics-unreadable` | `E5` | `GET /v1/trends` | Departure E5: Python answers 200 without the category; Go answers 500. |
| `edge-metrics-with-the-secret` | `edge.metrics.exposition` | `GET /metrics` | The body is each runtime's own registry: only the status and content type can be compared. |

## Departures and where each is asserted

SECURITY-FINDING: count=2 (redacted — see private tracker SCA-8351)

| Departure | Case | Asserted today by |
| --- | --- | --- |
| D1 | `edge-proactivity-outcome-deleting-owner` | nothing in this unit: the gate is the shell's |
| D7 | pending `edge-static-map-repeat-is-cache-hit` | `TestStaticMapRendersOnceCachesTheResultAndReleasesTheLock`, `TestStaticMapServesACachedRenderWithoutTheLockOrTheProvider` |
| E1 | none: one request cannot hold a snapshot for ten minutes | `TestAnUnreadableStoreKeepsTheHeldSnapshotAndItsAgeGrows`, `TestFlagsAnswersNullVersionAndNoFlagsWhenTheSnapshotMayNotBeServed`, `TestServeSnapshotRules` |
| E4 | `edge-static-map-pins-non-ascii-digits` | `TestParsePinsRules` |
| E5 | pending `edge-trends-topics-unreadable` | `TestTrendsStoreFailureIs500NotAShorterList` |
| E6 | pending `edge-flags-nested-list-element` | `TestRuleFromDocRules`, `TestARuleThatCannotBeReadFailsTheRefreshAndKeepsTheHeldSnapshot` |
| E7 | pending `edge-static-map-one-pin-dark` | `TestDrawPinsMatchesPythonPixelForPixel` |
| E8 | pending `edge-proactivity-outcome-body-not-json` | `TestOutcomeRefusesAnInvalidBodyAsFastAPIDoes` |
| E9 | pending `edge-static-map-render-is-not-a-png` | `TestDrawPinsRefusesARenderOfAnotherSizeOrFormat` |

## Cost table

The source-derived counts below describe the unit’s own work. Recorded case totals also include the shell’s authentication reads for authenticated requests.

| Cases | Firestore reads | Firestore writes | Redis | Paid provider calls |
| --- | --- | --- | --- | --- |
| health, retired, proactivity, every 422 and 400 | 0 | 0 | 0 | 0 |
| flags, unconfigured store | 0 | 0 | 0 | 0 |
| flags, first request of a process (pending) | 1 + N (`omi_flags_meta/state`, then N rules) | 0 | 1 `GET omi_flags:version` | 0 |
| flags, later requests inside 15 s (pending) | 0 | 0 | 0 | 0 |
| static map, pins do not fit | 0 | 0 | Python: `GET`, `SET NX`, `GET`, `DEL`; Go: 0 (the fit is checked before the cache) | 0 |
| static map, cache hit | 0 | 0 | 1 `GET` | 0 |
| static map, miss (pending) | 0 | 0 | `GET`, `SET NX`, `GET`, `SETEX`, `DEL` | 1 |
| static map, provider failure (pending) | 0 | 0 | `GET`, `SET NX`, `GET`, `DEL`; nothing cached | 1 |
| trends, C kept categories with T topics in all | (all `trends` documents) + T | 0 | 0 | 0 |
| metrics | 0 | 0 | 0 | 0 |

One row differs between the runtimes on purpose: for pins that do not fit, Go asks Redis
nothing, because no render can exist for them. The response is the same.
