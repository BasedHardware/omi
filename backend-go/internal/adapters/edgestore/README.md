# edgestore: the edge unit's adapter

Everything the [`edge`](../../api/edge/README.md) unit does outside the process: the flag
database, the trends collection, the map render cache and lock in Redis, the map provider and
the metrics registry. It implements the ports in `internal/api/edge/ports.go` and nothing else
imports it but the mount file, `cmd/apid/mount_edge.go`.

| File | Port | Leaves the process by |
| --- | --- | --- |
| `flags.go` | `edge.FlagStore` | `docstore.ReadGlobal` of `omi_flags_meta/state` and `ScanGlobal` of `omi_flags`; one Redis `GET` of the version hint |
| `trends.go` | `edge.TrendStore` | `docstore.ScanGlobal` of `trends`; topics through `ChildScanner` |
| `mapcache.go` | `edge.MapCache` | Redis `GET`, `SETEX`, `SET NX`, `DEL` through `redisx` |
| `maps.go`, `pins.go` | `edge.MapRenderer` | one HTTPS `GET` to the map provider; the pins are drawn in process |
| `metrics.go` | `edge.Exposition` | nothing: it gathers the registry it was given |

## What a reader should know

- **No stored struct has a tag.** `omi_flags` and `trends` documents are written by Python and
  read here field by field (`flagFields`, `Categories`, `Topics`), so a field Python adds is
  not read until someone lists it. The unit only reads these collections.
- **The flags snapshot is refreshed on the request path.** No goroutine: the request that
  finds a check due does it, bounded at 3 s for the store and 250 ms for Redis; every other
  request is served what is held. One refresh runs at a time.
- **The trends copy is refreshed by one shared read** (`singleflight`) that belongs to no
  request: it runs on a detached context with a 15 s deadline, and a request that ends only
  stops its own wait.
- **A cache or lock failure is never an error.** `MapCache` reports a miss or
  `LockUnavailable` and logs one line with a closed `op`; the unit decides what that costs.
- **The pin sprites are embedded PNGs** (`pin_dark.png`, `pin_light.png`), drawn once by
  Python's `_pin_sprite` through `testdata/gen_pins.py`. `paste` blends as Pillow does, so the
  drawn image equals Python's pixel for pixel; the PNG bytes do not (departure E7).
- **An error from `Maps` never carries the request URL**, which holds the provider key.

## Rules and the test for each

| Rule | Test | Runs on |
| --- | --- | --- |
| With no flag database the snapshot is unconfigured and nothing is read | `TestSnapshotIsUnconfiguredWithoutAFlagStore` | no store |
| A cold process loads the version and every rule; a rule with unusable platforms is held disabled | `TestAColdSnapshotLoadsTheVersionAndEveryRule` | Firestore emulator |
| A store with no state document is version zero | `TestAStoreWithNoStateDocumentIsVersionZero` | Firestore emulator |
| Between checks the snapshot is served from memory | `TestTheSnapshotIsServedFromMemoryUntilACheckIsDue` | Firestore emulator |
| The 60 s poll re-reads the rules only when the version changed | `TestTheStorePollReloadsTheRulesOnlyWhenTheVersionChanged` | Firestore emulator |
| An unreadable store keeps the held snapshot and its age grows | `TestAnUnreadableStoreKeepsTheHeldSnapshotAndItsAgeGrows` | Firestore emulator |
| A cold process retries on the next cadence and logs `flag snapshot loaded` with `loaded=true` once, on its first successful load | `TestAColdProcessWithAnUnreadableStoreIsNotLoadedAndTriesAgainOnTheNextCadence` | Firestore emulator |
| Refresh failures distinguish permission denial and deadline expiry without logging server details | `TestRefreshCauseDistinguishesAccessFromDeadline` | no store |
| A rule that cannot be read fails the whole refresh | `TestARuleThatCannotBeReadFailsTheRefreshAndKeepsTheHeldSnapshot` | Firestore emulator |
| A changed Redis hint reloads before the poll is due | `TestTheRedisHintReloadsBeforeTheStorePollIsDue` | Firestore emulator, Redis |
| Concurrent requests on a cold process load the store once | `TestConcurrentRequestsOnAColdProcessLoadTheStoreOnce` | Firestore emulator |
| Categories are every `trends` document with Python's fields and time format | `TestCategoriesReadsEveryTrendsDocumentWithPythonsFields` | Firestore emulator |
| Only known categories are returned, with shaped topics; a failure reading any of them fails the read | `TestTrendsReturnsKnownCategoriesWithShapedTopics`, `TestAFailedTrendsReadIsSharedAndNotKept` | no store |
| One copy serves every caller for 60 s; concurrent callers share one read | `TestTrendsServesOneCopyForSixtySeconds`, `TestConcurrentTrendsCallersShareOneRead` | no store |
| The shared read outlives the request that started it and ends at its own deadline | `TestTheSharedTrendsReadOutlivesTheRequestThatStartedIt`, `TestTheSharedTrendsReadHasItsOwnDeadline` | no store |
| Topics fail when the child reader is absent | `TestTopicsFailsWithoutAChildScanner` | no store |
| Topics are scoped to the requested category | `TestTopicsReadsTheRequestedCategoryChildren` | Firestore emulator |
| Mentions are counted as Python's `len` counts them | `TestMentionsCountsAsPythonLenDoes` | no store |
| A render is cached as bytes for seven days | `TestMapCacheRoundTripsBinaryRendersForSevenDays` | Redis |
| One request holds the render lock; it expires by itself after 30 s | `TestRenderLockIsHeldByOneRequestUntilReleasedAndExpiresOnItsOwn` | Redis |
| An unreachable Redis is a miss and an unavailable lock | `TestAnUnreachableRedisIsAMissAndAnUnavailableLockNeverAnError` | closed port |
| The provider image with the pins drawn equals Python's | `TestRenderFetchesTheProviderImageAndDrawsThePinsAsPythonDoes`, `TestDrawPinsMatchesPythonPixelForPixel` | local HTTP stub |
| Each provider failure is its own error | `TestRenderClassifiesEveryProviderFailure` | local HTTP stub |
| No key fails before any request | `TestRenderWithoutAKeyFailsBeforeAnyRequest` | local HTTP stub |
| An unreachable provider's error never carries the key | `TestAnUnreachableProviderErrorNeverCarriesTheKey` | closed port |
| The origin must be an origin | `TestNewMapsRefusesAnOriginThatIsNotAnOrigin` | nothing |
| A render of another size or format is refused | `TestDrawPinsRefusesARenderOfAnotherSizeOrFormat` | nothing |
| The embedded sprites are the size Python draws | `TestEmbeddedSpritesAreTheSizePythonDraws` | nothing |
| The exposition is the registry's own text format | `TestMetricsExposesTheRegistryInTheTextFormat` | nothing |
| No registry fails; it never serves an empty page | `TestMetricsWithoutARegistryFailsAndNeverServesAnEmptyPage` | nothing |

## Regenerating the Python vectors

`testdata/gen_pins.py` draws the sprites and the expected images with the Python backend's
own functions and Pillow. It reads no store and needs no credentials. The header of the file
has the command.
