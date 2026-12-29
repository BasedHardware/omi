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

## Desktop preview publishing

The full-mode `desktop-control` routes for publish and delist use
`DESKTOP_PREVIEW_PUBLISH_KEY`. Grant Firestore read and create on
`desktop_preview_manifests` and read, write and delete on
`desktop_preview_pointers`. Each transaction reads at most two documents
for publish and one for delist in both implementations. A retry of the
same artifact preserves the timestamp and generation. Delisting removes
only the slug pointer. No SQL, cache or secondary index is needed.

TestDesktopPublishersPython replays the Python responses and store changes.
Unpack `cmd/apidreplay/testdata/desktop-control.tar.gz`, refresh with the
[recorder](../../../parity/port_goldens/README.md) using
`--unit desktop-control --dir <directory>`, then repack the JSON files
including MANIFEST.json at the archive root. The credentials in the archive
are the recorder's synthetic test values. These are global release records
with no account, user visibility filters or paging.

## Beta candidate publishing

The same full-mode unit binds reservation and candidate promotion to
`BETA_PROMOTION_TOKEN`. Grant access to read and update
`desktop_beta_admission/control`, create and read `desktop_release_manifests`
and read and update `desktop_update_channels/macos-beta`. Initial reservation
creates the control document with promotion paused. An existing operator
workflow must enable it.

Candidate promotion requires `GITHUB_TOKEN` for release and source evidence
and access to GitHub release assets. `BETA_CANDIDATE_MAX_AGE_SECONDS` defaults
to 604800. Grant Redis DEL on the namespaced `github_releases_desktop` and
`desktop_update_pointer:macos:beta` cache entries. An exact retry repeats
both invalidations. Neither operation needs SQL or a composite index.

In both implementations reservation reads one document and successful
promotion reads four, including a second admission check inside the commit.
Rejected authorization and invalid bodies use no Firestore reads.
TestDesktopPublishersPython includes reservation. To refresh the compressed
TestDesktopPublisherValidation and TestDesktopBeta fixtures, use disposable
local stores from backend-go. The Python recorder checks provider calls
against loopback stubs and measures Firestore operations per request.

```sh
scripts/with-firestore.sh scripts/with-redis.sh env PYTHONPATH="$PWD" \
  ../backend/.venv/bin/python internal/api/updates/rules/testdata/record_control.py
scripts/with-firestore.sh scripts/with-redis.sh go test ./cmd/apidreplay -run TestDesktop
```

## Desktop release operators

The full-mode `desktop-control` unit also accepts the `Secret-Key` header
for `ADMIN_KEY` operators. Keep the unit out of deployed allowlists.
The operations are global and have no account scope, list or paging options.

The admin authenticator accepts only Secret-Key on these routes. The shell
combines required header and body validation before the key check, like FastAPI.

Both runtimes read BETA_CANDIDATE_MAX_AGE_SECONDS as a positive freshness
interval (default 604800 seconds). This duration is outside the feature flag registry.
Installer downloads allow 15 seconds per read, 10 minutes and 1 GiB per file,
and 25 minutes for the whole breakglass request. Post-commit cache deletions
are best effort. Rollback still requires the pending fence and publication,
and a concurrent pending marker cannot replace the published generation.

Use the same GitHub token, age setting, control and manifest grants as
candidate promotion. Emergency rollout also downloads the two installers
and verifies each digest. Grant Firestore read and create on
`desktop_beta_breakglass_audits` and read, create and update on both
`desktop_update_channels/macos-stable` and `desktop_update_channels/macos-beta`.
No SQL grants or composite indexes are needed.

Both servers read at most one document for admission, two for stable
promotion and four for breakglass per transaction attempt. Invalid input
can fail before the first read. Stable promotion and emergency rollout
delete only the live pointer for the affected channel. Grant Redis DEL
and, for rollback, EVAL with GET and SET on both live and last-good Beta
keys. Rollback marks publication pending before commit. Retry with the
same request ID and identical fields to refresh the cache from the audit.
Stable retries return only declared pointer and backend observation fields.

Refresh the three compressed fixtures from backend-go. The recorder uses
the existing pointer vectors and a loopback GitHub stub.

```sh
scripts/with-firestore.sh scripts/with-redis.sh env PYTHONPATH="$PWD" \
  ../backend/.venv/bin/python internal/api/updates/rules/testdata/record_operators.py
scripts/with-firestore.sh scripts/with-redis.sh go test ./cmd/apidreplay -run 'Desktop(Stable|Incidents|Operator)'
```
