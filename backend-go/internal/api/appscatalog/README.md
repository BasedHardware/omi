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
