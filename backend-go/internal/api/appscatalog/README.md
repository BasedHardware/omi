# appscatalog: the read side of the apps marketplace

Unit `apps-catalog`. Fifteen `GET` routes of `backend/routers/apps.py`: the catalog lists,
the grouped catalog, search, app detail, reviews, the tester check and the static option
lists. Design, cost and the crash and race table:
[`docs/ports/appscatalog/DESIGN.md`](../../../docs/ports/appscatalog/DESIGN.md).

The unit does no I/O. `ports.go` declares four ports (`Catalog`, `Viewer`, `Signals`,
`Creators`); `internal/adapters/appsstore` implements them. Visibility is decided in one
place, `rules.Decide`, for every surface.

| Rule | Test |
| --- | --- |
| One function decides visibility per surface; a private app is listed to no stranger on any surface. | `TestDecideListsByTheSurfaceRule`, `TestDecideNeverShowsAPrivateAppToAStranger`, `TestDecidePopularNeverListsAPrivateApp` |
| Detail answers the app, not found or forbidden; the tester document is read only when the answer depends on it. | `TestDecideDetailAnswersNotFoundForbiddenOrListed`, `TestDetailNeedsTesterOnlyForAnotherUsersPrivatePlainApp`, `TestDetailRefusals`, `TestDetailOfAPrivateAppHasNoUsageAndNeedsItsOwner` |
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
| A refusal has a declared reason; an unclassified fault is left to the shell. | `TestAnUnreachableCacheOrCounterIsAFiveHundredWithItsReason`, `TestDetailNeedsCountedUsageForAPublicApp`, `TestAStoreFaultPassesThroughForTheShellToMap`, `TestUnitDeclaresEveryReasonOnce` |
| Query parameters are parsed and refused as FastAPI does. | `TestQueryIntParsesAndBounds`, `TestQueryFloatParsesAndBounds`, `TestQueryBoolAcceptsPydanticsSpellings`, `TestQueryParametersAreRefusedInFastAPIsShape` |
| Every route has a full policy; public routes have no tenant. | `TestEveryRouteHasAFullPolicy` |
| Static lists, plans, enabled ids and the tester check. | `TestStaticListsAndPlans`, `TestEnabledAndTesterCheck` |
| Configuration is parsed as Python parses it; a plugin transport registration and Play billing by cohort refuse the mount. | `TestConfigFromParsesAsPythonDoesAndRefusesWhatIsNotBuilt` |

Public detail refreshes missing or zero usage counters through Firestore aggregations.
`ConfigFrom` refuses plugin transport registrations and cohort-based Play billing
because those configurations need signed setup links or cohort membership.

## Summary app IDs

`app-summary` is a separate admin unit. Python stores opaque IDs in the
global Redis set `conversation_summary_app_ids`. There is no pagination,
owner filter, app lookup, account gate or activity write. Set order is
unspecified. Path decoding replaces malformed UTF-8 before writing or
removing an ID. Both implementations use one SMEMBERS, SADD or SREM after
authentication and no Firestore or Postgres operations. Redis errors give
an empty list, an already-present reply or a not-found reply respectively.

TestAppSummaryPython compares recorded responses and changes to the set
and emulator documents. The retry cases start with the result of the
previous write. TestAppSummaryAfterIdleDisconnect checks the raw members
after Redis closes the pooled connection. Use an isolated test Redis with the
global key absent.
TestAppSummaryRegistryAuth checks the required secret-key header verifier.
TestAppSummaryOutsideProduction checks the rollout files. The unit stays
out of deployed allowlists. Other app units await separate parity proof.

To refresh the fixtures, start a loopback Firestore emulator, export
FIRESTORE_EMULATOR_HOST and run from backend-go. The fixed hash seed makes
the Python set iteration repeatable for the recorded integer IDs.

```bash
cases=$(mktemp -d)
archive=cmd/apidreplay/testdata/app-summary.tar.gz
tar -xzf "$archive" -C "$cases"
(cd ../backend && PYTHONHASHSEED=0 PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit app-summary --dir "$cases" --jobs 3)
(cd "$cases" && tar --sort=name --mtime=@0 --owner=0 --group=0 -cf - app-summary-*.json) | gzip -n -9 >"$archive"
./scripts/with-redis.sh go test -count=1 -v ./cmd/apidreplay -run TestAppSummaryPython
```

## Owner routes

TestAppManagementOutsideProduction checks the unit and route lists. These
units need full wiring for Python's activity hooks. No deploy selects them.
TestAppPersonasPython covers the two owner queries, their order, source
choices, prompt locks, malformed documents and the first matching detail.
Source choices use category rows first, then capability rows. Repeated IDs
retain the first position and last value. Neither handler pages by request.
The detail projection reuses the declared App fields. Source choices use
only the eight PersonaSources fields. Unknown document fields stay out.

Refresh a unit using the summary commands above with its own unit name
in the archive path, recorder argument and tar glob. For these cases the
replay also checks JSON number types and rejects a Firestore read count
above Python's. The recorder supplies a rejected external token for the
wrong-login case because local development otherwise signs it in.

### App owner routes

`app-keys` and `app-removal` are full-mode units with no deployed routes.
The key list projects ID, label and creation time in descending creation order.
Only creation returns the random value. Firestore stores its SHA-256 digest.
Mutations read the current parent under the account fence. Removal deletes the
parent and marketplace draft in the same commit, then clears the relevant
listing caches and the individual projection. Python also returns 500 after
deletion for a missing approval field or an unavailable projection cache.

Replay with `go test ./cmd/apidreplay -run 'TestApp(Keys|Removal)Python' -v`
under the store wrappers. The archives include both request and response.
The creation cases fix the 16 credential bytes and ten ULID bytes. On a
normal owner request the Go/Python Firestore reads are 3/5 for create or
remove, 4/6 for revoke and 3/5 plus the billed key query for list. A draft
lookup adds a read. Removal needs Redis DEL and PUBLISH in addition to the
existing shell permissions. The key query uses the descending single-field
index on created_at under api_keys. Neither unit uses Postgres.

### Installs, consent and MCP

Use the same recorder commands with app-installs, app-oauth or app-reauthorize.
Only provider responses, clock and random inputs are fixed. The consent
recorder sets the web project after emulator initialization. The replay
compares the whole HTML response, the CSRF cookie and the authorization URL.
For reauthorization it also compares the expiring Redis state and the saved
verifier. Use isolated stores with no existing marketplace cache keys.

Run all six units from backend-go with the store wrappers.

```bash
./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh \
  go test -count=1 -v ./cmd/apidreplay -run 'TestApp(Personas|Keys|Removal|OAuth|Installs|Reauthorize)Python$'
```

For ordinary single-result requests, measured Firestore reads in Go/Python
are 3/5 for either persona route, 6/6 for public enable, 2/3 for disable,
2/2 for public consent and 6/7 for MCP renewal. Persona sources pay for both
queries, including the minimum for empty results. A creator or tester check
can change the count. Each fixture enforces its own ceiling. These handlers
have no Postgres dependency.

Before any selection, verify the plugins_data owner indexes on uid with
category and uid with array membership on capabilities, access to tester
and account deletion records, and update rights on the verifier field.
Installs need Redis GET and EVAL with SADD, SREM, INCR and DECR on the
membership and count keys. A counted removal can take a missing counter
negative, as in Python. Renewal needs SETEX and DEL. Allow public DNS and
outbound setup and discovery requests. Set MARKETPLACE_APP_REVIEWERS and
the consent page's FIREBASE_API_KEY, FIREBASE_AUTH_DOMAIN and
FIREBASE_PROJECT_ID to match Python. Keep signed plugin setups on Python.
The install unit refuses OMI_PLUGIN_TRANSPORT_JSON when nonempty. Check
the 1 MiB provider response limits and app_enabled metrics before rollout.

### Integration tasks and notifications

Both units are opt-in and absent from deployment lists. App authentication
applies only to their exact method and path. All other developer requests
keep the existing authenticator. Check the app key, cached creator when
present, current registration, eligibility and installation. Only a successful
viewer fence can satisfy the gate for that request and owner.

For app-tasks, read the page in the viewer transaction after checking
read_tasks. Ten-character dates require YYYY-MM-DD. Other date filters
use the shared Python ISO parser, including week dates and short offsets.
Preserve Firestore stream order on ties, with open items before
legacy items. Follow Python's two aggregation probes for unfiltered legacy
rows. Apply source tombstones after paging, so pages may be short. A locked
numeric description can raise a 500 before Python's per-row validation.
The Go projection includes only TaskItem fields.

For app-notification, validate the registration before checking installation.
Consume the successful viewer write fence once after admission. Keep Redis
outside Firestore retries and check the recipient again on device lookup.
Reserve up to ten sends per app and viewer per UTC hour. Repair a missing
bucket expiry even on a 429. Retry FCM 500 and 503 responses up to four
times per device under one reservation. The reservation stands even if all
attempts fail. Check sequential delivery latency before rollout (ten seconds
per attempt, at most 500 tokens). Replay checks the attempt count, envelopes,
hourly counter and refused-token cleanup against a local server.

Use the archive commands above with app-tasks or app-notification, then run

```bash
./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh go test -count=1 -v ./cmd/apidreplay -run 'TestApp(Notification|Tasks)Python$'
```

Replay fails if any request exceeds Python's measured Firestore reads.
For tasks the read count includes aggregation estimates.
A cold request with one task used 8 and 10, and one device used 7 and 10.
A stale creator plus refused token used 13 in both implementations.

Grant Firestore reads for registrations, hashed api_keys, creator and
viewer markers, testers, drafts, action_items, conversations and tombstones.
Check action_items indexes for completed and conversation_id equality
with due_at ascending or created_at descending. Notifications also require
user and fcm_tokens reads, token lookup and refused device deletion,
FIRESTORE_PROJECT, ADC with cloudmessaging.messages.create and outbound
FCM access. Redis needs GET and SISMEMBER plus EVAL, TTL, INCR and EXPIRE
for the notification counter. Neither route uses Postgres.

### Routes retained by Python

Thumbnail multipart errors require parsing before account admission. Token
exchange would exceed the read budget with the current install fence and
deletion detail lookup. The pending queue model accepts undeclared fields.
Review writes await agreement on reply lifecycle semantics.
