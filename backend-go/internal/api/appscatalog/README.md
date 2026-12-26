# appscatalog: apps marketplace

Unit `appscatalog`. Fifteen `GET` routes of `backend/routers/apps.py`: the catalog lists,
the grouped catalog, search, app detail, reviews, the tester check and the static option
lists. Design, cost and the crash and race table:
[`docs/ports/appscatalog/DESIGN.md`](../../../docs/ports/appscatalog/DESIGN.md).

The unit does no I/O. `ports.go` declares four ports (`Catalog`, `Viewer`, `Signals`,
`Creators`); `internal/adapters/appsstore` implements them. Visibility is decided in one
place, `rules.Decide`, for every surface.

| Rule | Test |
| --- | --- |
| One function decides visibility per surface; a private app is listed to no stranger on any surface. | `TestDecideListsByTheSurfaceRule`, `TestDecideNeverShowsAPrivateAppToAStranger`, `TestDecidePopularNeverListsAPrivateApp` |
| Detail checks availability before loading reviews and returns the app or a 404. | `TestDecideDetailAnswersNotFoundOrListed`, `TestDetailNeedsTesterOnlyForAnotherUsersPrivatePlainApp`, `TestDetailRefusals`, `TestDetailOfAPrivateAppHasNoUsageAndNeedsItsOwner` |
| A record from a cache is decided again by the same rule. | `TestCatalogDecidesAgainOnEveryCachedRecord`, `TestMineNeverShowsAnotherUsersPrivateApp` |
| An app belongs to one section by priority; popular apps lead the grouped catalog. | `TestSectionPicksOneSectionByPriority`, `TestGroupBySectionPutsPopularFirstAndKeepsNotificationAppsInBoth`, `TestInSectionKeepsPopularAppsOnTheirOwnPage` |
| A capability page groups by master category. | `TestMasterCategoryMapsEveryCategoryAndDefaultsTheRest`, `TestGroupByMasterCategoryFollowsThePageOrderAndSkipsEmptyGroups`, `TestGroupedListsACapabilityByMasterCategory` |
| Ranking: score, weighted rating, stable sorts, ties by installs. | `TestScoreIsRatingSquaredTimesLogReviewsTimesRootLogInstalls`, `TestWeightedRatingPullsFewRatingsTowardsThree`, `TestSortsAreStableAndHighestFirst`, `TestScoreTiesBreakByInstalls` |
| Search: the candidate set per flag, name-or-description match, name matches first, five named sorts. | `TestSearchSurfacePrefersMineThenCountsEnabled`, `TestNormalizeQueryTrimsAndLowercases`, `TestMatchesNameOrDescriptionIgnoringCase`, `TestDefaultSearchOrderRanksNameMatchesBeforeInstalls`, `TestSearchSortsByTheNamedOrder`, `TestParseSortKnowsFiveNamesAndDefaultsTheRest`, `TestMeetsRatingTreatsUnratedAsZero` |
| Search filters candidates before reading creator markers. | `TestSearchMatchesNameOrDescriptionAndRanksNameMatchesFirst`, `TestSearchFiltersByCategoryCapabilityAndRating`, `TestSearchMyAppsStartsFromTheViewersOwnApps`, `TestSearchInstalledLooksUpEnabledAppsById`, `TestSearchInstalledAboveTheIdLimitStartsFromThePublicSetAndOwnApps`, `TestSearchPagesItsResults`, `TestSearchChecksOnlyCreatorsOfMatchingCandidates` |
| Pages count themselves and link to their neighbours. | `TestPaginateCountsThePageAndItsNeighbours`, `TestPaginateLinksNameTheFilterAsCategory`, `TestCatalogPagesOneCategoryWithLinks` |
| Ratings are the mean of clamped scores over every review; only reviews with text are listed; a review the wire model refuses is not served. | `TestClampScoreKeepsZeroToFiveAndCountsGarbageAsZero`, `TestRatingAveragesEveryReviewIncludingThoseWithoutText`, `TestBuildReviewRequiresTheWireModelsFields`, `TestReviewsListsOnlyReviewsWithText` |
| A stored document is accepted or refused as the Python model does; credentials and detail fields never reach a list or the shared cache. | `TestBuildAppFillsTheModelsDefaults`, `TestBuildAppKeepsAStoredNullOnAnOptionalField`, `TestBuildAppSortsSetsAndReadsNestedModels`, `TestBuildAppRefusesWhatTheModelRefuses`, `TestBuildAppDropsToolParametersThatAreNotJSON`, `TestReduceRemovesCredentialsAtAnyDepthAndDetailFields`, `TestRedactLeavesOutAnUnusedPersonaPrompt`, `TestListFieldsAreTheListModelsFields` |
| The wire writes Python's forms: float literals, ISO timestamps, title-cased fallbacks. | `TestFloatJSONAlwaysWritesAFloatLiteral`, `TestStampReadsStoredFormsAndWritesISO`, `TestTitleCapitalisesEachRunOfLetters`, `TestCatalogGroupsThePublicSetAndWritesPythonsNumberForms` |
| The user list is the public set plus the viewer's own and granted apps, marked enabled; reviews change the order. | `TestMineShowsOwnPrivateAndGrantedAppsAndMarksEnabled`, `TestMineSortsByWeightedRatingWhenReviewsAreIncluded`, `TestPopularListsApprovedPopularAppsMostInstalledFirst` |
| Detail carries the viewer's facts; a Google Play build gets no Stripe link. | `TestDetailServesAPublicAppWithItsSignals`, `TestDetailTreatsAMarketplaceReviewerAsPaidAndHidesTheLinkFromPlay`, `TestHidesPaymentLinksOnlyForAQualifyingAndroidBuild`, `TestPaymentLinkCarriesTheViewerOrIsHidden`, `TestListsHideThePaymentLinkFromAGooglePlayBuild` |
| A refusal has a declared reason; an unclassified fault is left to the shell. | `TestAnUnreachableCacheOrCounterIsAFiveHundredWithItsReason`, `TestAStoreFaultPassesThroughForTheShellToMap`, `TestUnitDeclaresEveryReasonOnce` |
| Query parameters are parsed and refused as FastAPI does. | `TestQueryIntParsesAndBounds`, `TestQueryFloatParsesAndBounds`, `TestQueryBoolAcceptsPydanticsSpellings`, `TestQueryParametersAreRefusedInFastAPIsShape` |
| Every route has a full policy; public routes have no tenant. | `TestEveryRouteHasAFullPolicy` |
| Static lists, plans, enabled ids and the tester check. | `TestStaticListsAndPlans`, `TestEnabledAndTesterCheck` |
| Configuration is parsed as Python parses it; a plugin transport registration and Play billing by cohort refuse the mount. | `TestConfigFromParsesAsPythonDoesAndRefusesWhatIsNotBuilt` |

Detail returns null usage counters without reading usage history.
`ConfigFrom` refuses plugin transport registrations and cohort-based Play billing
because those configurations need signed setup links or cohort membership.

## Additional reads

`app-personas` serves the current user's persona and source choices in full mode.
The source list queries category first and capability second. A repeated ID
keeps its position and takes the last value. Both queries filter by creator.
The capability query needs a composite index on `plugins_data` for `uid`
and array membership in `capabilities`.

`app-oauth` serves the initial consent page. The Firebase web settings come
from `FIREBASE_API_KEY`, `FIREBASE_AUTH_DOMAIN` and `FIREBASE_PROJECT_ID`.
The separate `app-token` unit verifies the grant. Keep authorize.html in sync with the Python
consent template and its shared style include.

Record from backend with a local Firestore emulator launcher and run one unit
at a time.

```sh
for unit in marketplace app-oauth; do
  ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit "$unit" --dir "../backend-go/parity/port_goldens/$unit"
done
```

`TestMarketplace` and `TestAppOAuth` in cmd/apidreplay check responses,
Firestore changes and cache entries. Use an isolated test Redis with database
13 empty. The page comparison hashes the complete rendered HTML after checking
the cookie token and replacing it and the emulator project ID on both sides.

The marketplace recorder keeps Python's original capability arrays. Python
models an app's capabilities as a set. The replay first compares the ordered
JSON and reports when sorting only that set makes the response match. All
catalog groups, results and reviews retain their recorded order. Number
comparisons preserve the distinction between integer and decimal bounds.

With Firestore and Redis test instances running, replay the lane with

```sh
go test -v ./cmd/apidreplay -run '^Test(Marketplace|App(Installs|Keys|Notification|OAuth|Pending|Reauthorize|Removal|Reviews|Summary|Tasks|Thumbnails|Token)|Integration(Callback|State|URL))$'
```

### App management

The full registry selects `app-keys`, `app-installs` and `app-reauthorize` separately.
The emulator replays in cmd/apidreplay are TestAppKeys, TestAppInstalls and
TestAppReauthorize. Run the marketplace recorder with the corresponding unit and
directory. The fixtures fix the ULID and random bytes. Setup and discovery calls
go to a local HTTP server and the replay checks their sequence and JSON digests.

Installation preserves the first Redis membership change and the separate install
counter. Uninstall removes membership before looking up the app. The account
fence precedes the Redis change, which cannot be retried inside a Firestore
transaction. The HTTP adapter limits setup replies to 1 MiB and uses a 30-second
total deadline. Deployments using plugin transport overrides need a separate
adapter. TestAppInstalls checks the app_enabled counter and its client, build and operation labels.

Reauthorization uses the registration already in Firestore. Discovery is bounded
to 15 seconds and 1 MiB per metadata document. Only the verifier changes in the
token map. The existing Python callback consumes the ten-minute Redis state.

### App-key notifications

The full registry's `app-notification` unit checks the key against the app named
in the path. The signed-in developer's own API routes keep their authenticator.
TestAppNotification compares the Python responses, hourly Redis reservations and
FCM body digests against a loopback server. The Firestore emulator configuration
has no outbound Firebase identity. Delivery in a service requires the Firestore
project's Firebase messaging permission. Rejected sends still consume a slot.

### Reviews

TestAppReviews replays creation, replacement and developer replies. It checks
review documents (including the original rating time), Redis content and TTL,
and FCM requests. Fixtures supply the same reviewer name in both runtimes.
Service identity needs user lookup as well as messaging. Writes check the
acting user's deletion marker and replies also check the reviewer. A late
Redis failure cannot roll back a committed review.

### Integration tasks

TestAppTasks checks query validation, app installation and read_tasks consent,
task visibility, source tombstones and the response model. The route reuses
the action-item list adapter and its existing indexes. Both task and notification
requests consult the target marker before installed membership. The app-key
authenticator only handles their exact methods and paths.

### Removal and review administration

TestAppRemoval compares the parent document, surviving subcollections,
cache keys and ordered Redis publications. A missing approved field gives
a 500 after deletion in Python (routers/apps.py lines 1574–1576). The same
case exercises that order in RemovalUnit. The fenced transaction reads
the app again to confirm ownership before deleting it.

The `app-summary` and `app-pending` units use Secret-Key and ADMIN_KEY.
TestAppSummary compares add, duplicate, remove and list. A Redis set has
no stable order. The raw recording is kept and the test reports differences
in array order. A request costs one Redis command and no Firestore reads.

TestAppPending checks the review_versions option and the version header.
Each version is checked against that emulator's actual document update time
before comparison. The scan reads the owner projection for every matching
submission, then a marker and document per owned submission. Python reads
the matching documents and filters creators in batches. Allow for the extra
document read when sizing the admin queue.

### Work remaining in Python

Line numbers here refer to the base revision of backend/routers/apps.py.

| Routes | Dependency |
| --- | --- |
| MCP registration, callback and refresh (2400, 2557, 2712) | Discovery and storage of app tools belong to the tool port. Reauthorization only updates an existing registration. |
| Create, edit and refresh manifest (1083, 1447, 1529) | Multipart app images, billing and manifest tool review must commit in Python's order. |
| Persona creation, sources and visibility (1166, 1349, 1840) | Publication and source edits can enqueue a persona rebuild. |
| Owner migration (2280) | Requires revoked-token checks and migration of associated records. |
| App generators (1968–2174) | Require generated-compute admission, chat quota and attributed provider usage. |
| Popular flag (3083) | database/apps.py lines 258–274 also merge missing records. The global write roots exclude plugins_data. |
| Backup audio and Zapier (1615, 1631) | Depend on the signed plugin transport and its capability checks. |

Review config admission and sweep need a dedicated config store.
The global read roots in internal/platform/docstore/global_read.go exclude
app_review_config. The release job also uses store credentials and task OIDC.

### Thumbnails

TestAppThumbnails compares multipart validation, the response, the uploaded
object digest, Content-Type and Cache-Control. The recorder expands the size
markers in memory. The Python limit is 10 MiB per part (utils/multipart.py:177).
ThumbnailUnit also bounds the entire request to 10 MiB plus 64 KiB. Use
BUCKET_APP_THUMBNAILS and grant object creation to the service identity.

For this test start a separate Firebase Storage emulator in a scratch directory.
Its hub and logging ports must differ from those of the Firestore test runner.
The following configuration is for the demo project on loopback only.

```sh
echo '{"storage":{"rules":"storage.rules"},"emulators":{"storage":{"host":"127.0.0.1","port":19199},"hub":{"port":4488},"logging":{"port":4588},"ui":{"enabled":false}}}' > firebase.json
echo "rules_version = '2'; service firebase.storage { match /b/{bucket}/o { match /{allPaths=**} { allow read,write: if bucket == 'demo-app-thumbnails'; } } }" > storage.rules
firebase emulators:start --only storage --project demo-app-thumbnail
```

With the other test stores running, set STORAGE_EMULATOR_HOST to
http://127.0.0.1:19199 and run `go test -v ./cmd/apidreplay -run '^TestAppThumbnails$'`.
Record with app-thumbnails as the unit and directory. Both runtimes remove
their own objects after the comparison.

### Firestore read measurements

On the 426 recorded requests at d4ddb95bb, Go used 1,479 document reads
(3.47 per request) and Python used 1,665 (3.91). Each case starts with its
own seed. These averages include refusals and count every case once.
Traffic mix, cache hit rate and result sizes change the cost. In particular
the 18 search cases averaged 4.39 reads in Go and 6.33 in Python.

| Unit | Cases | Go reads/request | Python reads/request |
| --- | ---: | ---: | ---: |
| app-installs | 35 | 3.91 | 4.86 |
| app-keys | 30 | 3.83 | 4.57 |
| app-notification | 20 | 5.30 | 4.70 |
| app-oauth | 9 | 1.56 | 1.56 |
| app-pending | 18 | 2.61 | 1.78 |
| app-personas | 14 | 2.50 | 3.93 |
| app-reauthorize | 13 | 3.46 | 4.85 |
| app-removal | 13 | 3.69 | 4.15 |
| app-reviews | 52 | 4.67 | 5.67 |
| app-summary | 18 | 0.00 | 0.00 |
| app-tasks | 30 | 7.93 | 6.27 |
| app-thumbnails | 10 | 1.40 | 1.90 |
| app-token | 31 | 3.06 | 2.39 |
| appscatalog | 61 | 3.52 | 4.69 |
| integration status | 17 | 3.12 | 4.00 |
| integration writes | 22 | 1.86 | 3.18 |
| integration-callback | 21 | 0.71 | 0.71 |
| integration-url | 12 | 1.50 | 2.58 |

The Python counts are then.cost.firestore_reads. Go uses docstore.Accounting
on the serving client only. Run the marketplace tests with -v to see the
case counts. Integration state was measured separately using the same
accounting interceptor in a local Go test overlay. The account checks on
task and notification requests and the extra install fence in the token
flow are included.

### Comparison boundaries

Source references below use d4ddb95bb. The Python paths start at backend
and the Go paths at backend-go/internal unless otherwise indicated.

| Comparison | Python | Go |
| --- | --- | --- |
| Capabilities are a set. Four responses use a different array order. | models/app.py:221 | api/appscatalog/model.go:281 |
| Summary ID order follows the Redis server. One response has the same members in a different order. | database/redis_db.py:1257 | adapters/appsstore/summary.go:51 |
| Connection writes require the loopback Firestore emulator in apid. | routers/integrations.py:343–457 | backend-go/cmd/apid/integration_writes.go:24–32 |
| Go caps each connection, review and consent request at 1 MiB. | routers/integrations.py:343,380, routers/apps.py:1695,1734,1775, routers/oauth.py:169 | api/integrations/write.go:26, api/appscatalog/review_write.go:36, api/mcpoauth/unit.go:151 |
| Go also bounds total upload size. | utils/multipart.py:177 | api/appscatalog/thumbnail.go:25 |
| Setup, discovery and exchange each cap provider data at 1 MiB and use total deadlines of 30, 15 and 10 seconds. | routers/apps.py:2930, routers/oauth.py:234, utils/mcp_client.py:110,140, routers/integrations.py:594 | adapters/appsstore/installs.go:82,107, adapters/appsstore/metadata.go:61,123, adapters/integrationsstore/callback.go:68,84 |
| Go checks the target marker during app-key authentication. Python checks installed membership before its explicit open-account check. | routers/integration.py:589–592,669–672 | adapters/appsstore/appauth.go:57 |
| Plugin transport overrides and cohort-only Play billing require additional setup before selection. | utils/plugin_transport.py:226, config/play_billing.py:64 | api/appscatalog/config.go:45–62, backend-go/cmd/apid/app_token.go:23 |

The response comparisons use the actual Python records, with the two set
comparisons above reported separately. The emulator tests do not establish
that a deployed Firebase identity, network policy or composite index is ready.
