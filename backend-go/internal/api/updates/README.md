# updates: firmware and desktop update routes

The Go port of `backend/routers/firmware.py` and `backend/routers/updates.py` (21 routes). Design,
departures from Python and the crash and race table: [`docs/ports/updates/DESIGN.md`](../../../docs/ports/updates/DESIGN.md).
What is verified and how: [`docs/ports/updates/ORACLE.md`](../../../docs/ports/updates/ORACLE.md).

State of this directory: `rules/` is complete and tested. Twelve of the 21 routes are built on
`internal/platform/apix`: the three firmware routes, the eight public desktop routes and
`POST /v2/desktop/clear-cache`. The nine routes that write or read release documents (register,
get, promote, admission, break-glass, promote-candidate, reserve, preview publish and delist)
are not built: their rules are in `rules/`, their store needs a non-tenant document API
(`docs/ports/updates/requests/docstore-global.md`).

`apix` is type stubs on `origin/go-port/integration` today (`Server.Mount` and `apitest.Handler`
answer "not built yet"), so the tests here call each route's `Handle` with an `apix.Input` and an
`apix.CallForTest` call: decode, handler and encode run for real; authentication, the body
bound and the error mapping are the shell's and are not exercised.

## Routes and handlers

`unit.go` is the route table (`Unit(Ports)`), `ports.go` what the unit needs from outside,
`reasons.go` its closed reasons, `decode.go` the query rules, and `firmware.go`, `desktop.go`,
`misc.go` the handlers: load facts through a port, call a rule, encode.

| Rule | Test |
| --- | --- |
| The three firmware routes answer every recorded request as the Python routes do: status, detail and body. | `TestFirmwareRoutesAnswerAsThePythonRoutesForEveryRecordedRequest` |
| The appcast, the download pages and the Windows feed answer every recorded request as the Python routes do, byte for byte, with Python's cache headers; the rollback mode reads no pointer. | `TestDesktopRoutesAnswerAsThePythonRoutesForEveryRecordedRequest`, `TestPagesAreServedWithPythonsContentTypes` |
| When the release list cannot be read, every route that depends on it answers 503 with `Retry-After: 60` and reason `releases_unavailable`; it never answers "nothing" (U1). | `TestWhenTheReleaseListIsUnavailableEveryRouteSaysAskAgainAndNeverNothing` |
| When GitHub answers and has nothing, the answer is Python's 404 with its own reason (U3). | `TestWhenTheReleaseListIsEmptyTheAnswerIsPythonsNothing` |
| A channel with a pointer is served while GitHub is down; a channel whose answer would rest on the unreadable list says ask again, never an empty feed. | `TestAChannelServedFromItsPointerIsAnsweredWhileGitHubIsDownAndTheOtherChannelSaysAskAgain` |
| With a pointer for both channels no release list is read (U6); only macOS reads pointers (U7); one request loads a list at most once. | `TestWhenBothChannelsHaveAPointerTheStableFeedReadsNoReleaseList`, `TestOnlyMacOSReadsPointers`, `TestOneRequestLoadsAReleaseListAtMostOnce` |
| A request that ended is left to the shell; it is not answered as "unavailable". | `TestARequestThatEndedIsLeftToTheShellNotAnsweredAsUnavailable` |
| A missing required parameter is a 422 naming each one in order, before anything is read. | `TestARequestMissingARequiredParameterIsRefusedBeforeAnythingIsRead` |
| A parameter outside its closed set is a 422; a repeated parameter's last value wins; a value with a final newline is outside the set (U11). | `TestAParameterOutsideItsSetIsRefusedAndTheLastValueWins`, `TestAValueWithAFinalNewlineIsOutsideTheSetAndRefused` |
| A preview route serves Python's landing page with `no-store`; an unknown or malformed name is 404 and a malformed one never reaches the store; a digest matches in any case. | `TestPreviewRoutesServeTheLandingPageOrNotFound` |
| The update policy answers every recorded document, platform and build as Python; an unreadable policy is the default one, and the maintenance notice overlays macOS only. | `TestUpdatePolicyRouteAnswersAsPythonForEveryRecordedDocumentPlatformAndBuild`, `TestAnUnreadablePolicyIsTheDefaultPolicyAndTheNoticeStillOverlaysIt` |
| Clearing the cache clears once and reports a failure with its own reason. | `TestClearCacheClearsOnceAndReportsAFailure` |
| Every route is declared once with a full policy; the newest-firmware check accepts an account or none and reads only the app channel header; reasons are declared once and are not the shell's; the unit does not build without every port. | `TestEveryRouteIsDeclaredOnceWithAFullPolicy`, `TestTheNewestFirmwareCheckAcceptsAnAccountOrNoneAndReadsOnlyTheChannelHeader`, `TestReasonsAreDeclaredOnceAndNeverReuseAShellReason`, `TestTheUnitDoesNotBuildWithoutEveryPortAndAMode` |

## rules/

Every decision of the unit, as pure functions. `rules/testdata/vectors.json` is recorded from
the Python functions these replace (`docs/ports/updates/vectors/gen_vectors.py`); no expected
value in it is typed by hand.

| Rule | Test |
| --- | --- |
| A firmware version parses and orders exactly as Python's tuple of integers; an unreadable version is unknown, never 0.0.0. | `TestFirmwareVersionParsesEveryInputAsPythonDoes`, `TestFirmwareVersionsOrderAsPythonTuples` |
| Release metadata is read from the first key-value block with the Python parser's leniency. | `TestKeyValuesAreReadFromAReleaseBodyAsPythonReadsThem` |
| A bootloader gate that the lenient parser would drop or change makes the release unavailable. | `TestBootloaderDeclarationIsRefusedWhenTheLenientParserWouldDropOrChangeIt` |
| A release is offered by blocked, bootloader, audience and rollout cohort, failing closed on a malformed policy. | `TestReleaseEligibilityMatchesPythonForEveryPolicyCallerAndDevice` |
| Each firmware route answers as Python for every device, version and caller, including each "nothing to offer" branch. | `TestFirmwareRoutesAnswerAsPythonForEveryDeviceVersionAndCaller` |
| Firmware and desktop tags are recognised as Python's patterns recognise them. | `TestTagsAreRecognisedAsPythonsPatternsRecogniseThem` |
| Live desktop releases resolve pointer first, then the same channel's legacy release; stable never serves beta; each route answers as Python. | `TestDesktopRoutesAnswerAsPythonForEveryPlatformChannelAndIdentity` |
| A changelog becomes typed changes; the landing pages are Python's pages byte for byte. | `TestChangelogBecomesTypedChangesAsPython`, `TestDownloadLandingPageIsPythonsPageByteForByte`, `TestPreviewManifestsNormaliseAndRenderAsPython` |
| A release list is recorded as good only when complete; a failed refresh serves the last good list or is unavailable, never empty or partial. | `TestReleaseListPlanNeverRecordsOrServesAnIncompleteList`, `TestAPageThatFailsMakesTheWholeRefreshFailed` |
| The age of a served last-known-good list is unknown when its time was not recorded, never zero. | `TestLastGoodAgeIsUnknownWithoutARecordedTimeNeverZero` |
| A cached pointer older than one this replica already served is re-read. | `TestACachedPointerOlderThanOneAlreadyServedIsNotAccepted` |
| A pointer manifest without a publication time is served by its creation time. | `TestAPointerManifestWithoutAPublicationTimeIsServedByItsCreationTime` |
| The manifest contract refuses what Python refuses, with the same wire detail, and digests the same bytes. | `TestManifestContractRefusesWhatPythonRefusesWithTheSameDetail`, `TestCanonicalJSONIsPythonsSortedCompactEncoding` |
| A pointer moves only under its transition's policy: forward-only promotion, compare-and-swap repoint, exact retry is a no-op. | `TestPointerTransitionsMatchPythonForEveryPolicyCurrentPointerAndExpectation` |
| The generic promotion reaches only the macOS stable pointer. | `TestStablePromotionReachesOnlyTheMacOSStablePointer` |
| A beta reservation only rolls forward and never enables promotion; resuming needs a reservation; a candidate is admitted only under the control that was captured; absence of the control is not permission. | `TestReservationOnlyRollsForwardAndNeverEnablesPromotion`, `TestAdmissionResumesOnlyWithAReservationAndEveryChangeAdvancesTheGeneration`, `TestACandidateIsAdmittedOnlyUnderTheControlThatWasCaptured`, `TestStoredControlIsReadExactlyAndAnUnknownSchemaFailsClosed` |
| Break-glass binds an incident and one Actions attempt, pauses admission in the same decision and can be used once; a rollout needs a higher build on emergency evidence. | `TestBreakglassRequestMustBindAnIncidentAndOneActionsAttempt`, `TestBreakglassRollbackMovesBetaPausesAdmissionAndIsUsableOnce`, `TestBreakglassRolloutNeedsAHigherBuildOnEmergencyEvidence` |
| A preview pointer advances by generation and is delisted by compare-and-delete. | `TestPreviewPointerAdvancesByGenerationAndDelistIsCompareAndDelete` |
| The update policy is decided as Python for every document, platform and build; a maintenance notice replaces the macOS banner unless an update is required; a malformed notice payload is no notice. | `TestUpdatePolicyIsDecidedAsPythonForEveryDocumentPlatformAndBuild`, `TestMaintenanceNoticeReplacesTheMacOSBannerUnlessAnUpdateIsRequired`, `TestNoticePayloadMustCarryItsOwnStopAndAMalformedOneIsNoNotice` |
| Closed sets list each value once; each refusal has its own wire detail. | `TestEveryClosedSetListsEachOfItsValuesOnce` |
