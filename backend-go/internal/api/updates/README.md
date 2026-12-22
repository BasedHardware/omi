# Firmware and desktop update reads

The unit declares the 12 GET routes in [the design note](../../../docs/ports/updates/DESIGN.md).
The shell checks the admin key for the retained manifest. Only firmware latest
can resolve an optional Firebase audience. The package has no production mount.

## Routes and handlers

`unit.go` is the route table (`Unit(Ports)`), `ports.go` what the unit needs from outside,
`reasons.go` its closed reasons, `decode.go` the query rules, and `firmware.go`, `desktop.go`,
`misc.go` the public read handlers. `registry.go` reads a retained release and returns its canonical digest.

| Rule | Test |
| --- | --- |
| The three firmware routes answer every recorded request as the Python routes do: status, detail and body. | `TestFirmwareRoutesAnswerAsThePythonRoutesForEveryRecordedRequest` |
| The appcast, the download pages and the Windows feed answer every recorded request as the Python routes do, byte for byte, with Python's cache headers; the rollback mode reads no pointer. | `TestDesktopRoutesAnswerAsThePythonRoutesForEveryRecordedRequest`, `TestPagesAreServedWithPythonsContentTypes` |
| When the release list cannot be read and no last-known-good list exists, every route answers from what the refresh read, possibly nothing, as Python does: never a 503 (U1, matched to Python on 2026-12-15; it was a 503 departure). | `TestWhenTheReleaseListIsEmptyTheAnswerIsPythonsNothing`, `TestAChannelServedFromItsPointerIsAnsweredWhileGitHubIsDownAndTheOtherAnswersFromWhatWasRead`, updatesstore `TestAFailedRefreshWithNoLastGoodListServesWhatItReadForAMinuteAsPython` |
| When GitHub answers and has nothing, the answer is Python's 404 with its own reason (U3). | `TestWhenTheReleaseListIsEmptyTheAnswerIsPythonsNothing` |
| A channel with a pointer is served while GitHub is down; a channel whose answer rests on the legacy list answers from what was read, as Python does (U1). | `TestAChannelServedFromItsPointerIsAnsweredWhileGitHubIsDownAndTheOtherAnswersFromWhatWasRead` |
| With a pointer for both channels no release list is read (U6); only macOS reads pointers (U7); one request loads a list at most once. | `TestWhenBothChannelsHaveAPointerTheStableFeedReadsNoReleaseList`, `TestOnlyMacOSReadsPointers`, `TestOneRequestLoadsAReleaseListAtMostOnce` |
| A request that ended is left to the shell; it is not answered as "unavailable". | `TestARequestThatEndedIsLeftToTheShellNotAnsweredAsUnavailable` |
| A missing required parameter is a 422 naming each one in order, before anything is read. | `TestARequestMissingARequiredParameterIsRefusedBeforeAnythingIsRead` |
| A parameter outside its closed set is a 422; a repeated parameter's last value wins; a value with a final newline is outside the set and refused, as in Python: pydantic-core's pattern `$` does not match before a final newline (U11 is not a departure; checked 2026-12-15 against pydantic 2.11.10, FastAPI 0.135.4). | `TestAParameterOutsideItsSetIsRefusedAndTheLastValueWins`, `TestAValueWithAFinalNewlineIsOutsideTheSetAndRefused` |
| A preview route serves Python's landing page with `no-store`; an unknown or malformed name is 404 and a malformed one never reaches the store; a digest matches in any case. | `TestPreviewRoutesServeTheLandingPageOrNotFound` |
| The update policy answers every recorded document, platform and build as Python; an unreadable policy is the default one, and the maintenance notice overlays macOS only. | `TestUpdatePolicyRouteAnswersAsPythonForEveryRecordedDocumentPlatformAndBuild`, `TestAnUnreadablePolicyIsTheDefaultPolicyAndTheNoticeStillOverlaysIt` |
| Every route is declared once with a full policy; the newest-firmware check accepts an account or none and reads only the app channel header; reasons are declared once and are not the shell's; the unit does not build without every port. | `TestEveryRouteIsDeclaredOnceWithAFullPolicy`, `TestTheNewestFirmwareCheckAcceptsAnAccountOrNoneAndReadsOnlyTheChannelHeader`, `TestReasonsAreDeclaredOnceAndNeverReuseAShellReason`, `TestTheUnitDoesNotBuildWithoutEveryPortAndAMode` |

## rules/

Every decision of the unit, as pure functions. `rules/testdata/vectors.json` is recorded from
the Python functions these replace; no expected
value in it is typed by hand.

| Rule | Test |
| --- | --- |
| A firmware version parses and orders exactly as Python's tuple of integers; an unreadable version is unknown, never 0.0.0. | `TestFirmwareVersionParsesEveryInputAsPythonDoes`, `TestFirmwareVersionsOrderAsPythonTuples` |
| Latest and stable firmware take the highest `release_firmware_version`; publish time only breaks ties, so a later backport never wins. A named version still takes the latest published match. | `TestAHigherFirmwareVersionBeatsALaterPublishedBackport`, `TestEqualFirmwareVersionsAreSettledByPublishTime`, `TestFirmwareEqualInVersionAndPublishTimeKeepsTheListOrder` |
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
| The update policy is decided as Python for every document, platform and build; a maintenance notice replaces the macOS banner unless an update is required; a malformed notice payload is no notice. | `TestUpdatePolicyIsDecidedAsPythonForEveryDocumentPlatformAndBuild`, `TestMaintenanceNoticeReplacesTheMacOSBannerUnlessAnUpdateIsRequired`, `TestNoticePayloadMustCarryItsOwnStopAndAMalformedOneIsNoNotice` |
| Closed sets list each value once; each refusal has its own wire detail. | `TestEveryClosedSetListsEachOfItsValuesOnce` |
