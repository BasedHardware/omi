# updates: firmware and desktop update routes

The Go port of `backend/routers/firmware.py` and `backend/routers/updates.py` (21 routes). Design,
departures from Python and the crash and race table: [`docs/ports/updates/DESIGN.md`](../../../docs/ports/updates/DESIGN.md).
What is verified and how: [`docs/ports/updates/ORACLE.md`](../../../docs/ports/updates/ORACLE.md).

State of this directory: `rules/` is complete and tested. The handlers, routes, ports and
`unit.go` are not written yet: they import `internal/platform/apix`, which lane `gp-01-apix`
has not published.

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
