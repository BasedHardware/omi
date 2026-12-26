# appsstore: the apps catalog's ports over Redis and Firestore

Implements `appscatalog.Catalog`, `Viewer`, `Signals` and `Creators`. Store names are
Python's: `plugins_data`, `testers`, `account_deletions`, the Redis keys
`cache:public_approved_apps:v3:zlib`, `cache:<base64 popular name>`, `plugins:{id}:installs`, `plugins:{id}:reviews`,
`users:{uid}:enabled_plugins`, `users:{uid}:paid_apps:{id}`. The read paths populate catalog and review caches.
The write units also maintain membership sets, install counts, app projections,
reviews, keys, summary selections and OAuth state.

The catalog is not tenant data. Lists are read with `docstore.Store.ScanGlobal`, projected
to the list fields, a page of 500 at a time, and one app with `Store.ReadGlobal`; neither can
address `users` or `account_deletions`. The viewer's own document (`testers/{uid}`) goes
through `Store.FencedRead`.

| Rule | Test |
| --- | --- |
| A cold load reads each matching document once, drops what the wire model refuses, and writes the reduced list to the shared cache in Python's form with Python's lifetime; a fresh snapshot reads nothing and reports its age. | `TestPublicLoadsTheApprovedPublicSetOnceAndWritesPythonsCache`, `TestPopularLoadsApprovedPopularAppsWithThirtyMinuteCache` |
| A removed app is served for at most the snapshot lifetime after the shared key is deleted, and at most the cache lifetime otherwise. | `TestARemovedAppIsServedForAtMostTheSnapshotAndCacheLifetimes` |
| A cache Python wrote is read with no Firestore read, and its credentials are dropped. | `TestPublicReadsACachePythonWroteAndDropsItsCredentials` |
| Review aggregates are added to a fresh snapshot from Redis alone. | `TestReviewAggregatesAreAddedToAFreshSnapshotWhenFirstAskedFor` |
| An unreachable cache refuses before Firestore is read; a failed per-user Redis read is a counters refusal. | `TestAnUnreachableCacheRefusesBeforeFirestoreIsRead` |
| An ended call reads nothing. | `TestAnEndedCallReadsNothing` |
| A viewer's own apps are every app with their uid and no one else's; a call with no tenant is refused. | `TestOwnAppsReturnsEveryAppTheViewerCreatedAndNoOneElses` |
| The tester document is read inside the viewer's deletion fence. | `TestTesterReadsTheViewersGrantInsideTheDeletionFence` |
| Detail reads the full document; an id list is queried thirty ids at a time. | `TestByIDReadsTheFullDocumentAndByIDsChunksItsQuery` |
| Per-user Redis reads are keyed by the call's tenant. | `TestViewerRedisReadsAreKeyedByTheTenant` |
| Install counters are floored at zero and reviews keep their stored order. | `TestSignalsReadCountersAndReviews` |
| A creator's deletion marker is remembered for thirty seconds; a restored account is not deleting. | `TestDeletingRemembersAMarkerForItsLifetimeAndTreatsRestoredAsNotDeleting` |
| The routes serve over the real stores. | `TestRoutesServeTheCatalogOverTheRealStores` |

Tests that use the shared catalog cache keys or count Firestore reads open the bench with
`openSerial` and do not call `t.Parallel`: the keys are fixed names, and the Firestore SDK
runs the store's read counter only when the emulator variable is unset.

## Cross-process invalidation

The apid catalog subscribes to cache_invalidation. Approved-list events
clear the compressed and legacy Redis keys before evicting the process
snapshot. Popular events drop the process copy after the writer deletes the
shared key. The snapshot TTL bounds the age of a missed local eviction when
the shared key is gone. TestCatalogEvictsOnPythonInvalidation in cmd/apidreplay
warms both lists, changes Firestore and publishes Python's recorded events
from a second connection. The Redis principal needs PUBLISH and SUBSCRIBE.
