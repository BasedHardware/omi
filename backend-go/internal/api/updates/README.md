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
| The appcast, the download pages and the Windows feed answer every recorded request as the Python routes do, byte for byte, with Python's cache headers; the rollback mode reads no pointer. | `TestDesktopHTTPVectors`, `TestPagesAreServedWithPythonsContentTypes` |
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

## Desktop HTTP replay

From backend, run the recorder with a local Firestore emulator.

```sh
../backend-go/scripts/with-firestore.sh ../backend-go/scripts/with-redis.sh env PYTHONPATH=../backend-go .venv/bin/python ../backend-go/internal/api/updates/rules/testdata/check_desktop.py
```

The recorder sends the desktop vectors to the real FastAPI app with its
release list and live pointers seeded in the parity harness. It checks the
existing body and status vectors and records every Cache-Control value,
including Windows feed errors. It also records complete appcast digests on
both sides of the signing bridge with legacy lookup forced. A listed draft,
unsigned archive or missing asset falls back to the current feed without an
extra tag lookup. The local GitHub stub rejects any unexpected request.
`TestDesktopHTTPVectors` and
`TestBridgeMatchesPythonAppcast` replay them through the apid binding in `cmd/apid`.

TestDesktopResolution uses the same recorder with private Redis and Firestore
to compare the exact appcast and both cache slots on primary and forced
legacy reads. It covers missing, incomplete and mismatched pointers, a
pending rollback and a newer rollback that won publication. A missing Beta
pointer can use legacy only if the fallback manifest also passes validation
or is absent. A cold lookup costs one pointer read per macOS channel and one
manifest read per valid release ID. A warm hit costs neither.

## Desktop registry writes

The full-mode desktop-control unit owns global documents. No account owns
a reservation or preview, so the adapter uses docstore.Global. The Beta
reservation token and the preview publisher key are independent. Secret-Key
on the admission route uses the audited admin authenticator. The release
workflow needs preview delisting as well as publishing (the release process
guard checks both). Keep the unit out of deployment lists.

A reservation or admission change reads desktop_beta_admission/control
once per attempt and writes at most once. A preview publish reads the
manifest and pointer and writes zero to two documents. Delisting reads one
pointer and deletes at most one. No composite indexes are required.

From backend, record with the synthetic credentials in port_goldens.
From backend-go, replay the HTTP requests and document changes.

```sh
../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --jobs 4 --unit desktop-control --dir ../backend-go/internal/api/updates/testdata/control
cd ../backend-go
./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race ./cmd/apidreplay -run TestDesktopControl
```

The same desktop HTTP recorder above checks stable promotion and repoint
using the shared pointer vectors and the operator workflow's serving metadata.
TestDesktopStable expands the deduplicated cases and checks the HTTP reply,
Firestore changes and four Redis keys. Each attempt reads a manifest and
then the current pointer, writes at most one pointer, and deletes only the
live stable cache entry on success (including an exact retry). This requires
ADMIN_KEY and Redis. No publisher may change the Beta pointer through this route.

Beta promotion also needs GITHUB_TOKEN with read access to the public
repository. BETA_CANDIDATE_MAX_AGE_SECONDS defaults to 604800. The binary
passes no GitHub credentials to the public desktop unit. The operator unit
reads the control document, checks both signed smoke reports, then rereads
control, manifest and pointer in a transaction. A retry still resolves all
evidence and invalidates the release list before the live Beta pointer.
The reader caps each evidence response at 8 MiB and checks commit IDs before
building GitHub API paths. TestDesktopBeta uses the same HTTP recorder with
loopback GitHub responses and compares request paths as well as stored changes.

Beta incident recovery uses ADMIN_KEY. It reads the admission, pointer,
audit and target manifest in that order. Rollback places a five-minute
marker in both Redis slots before creating the audit, pausing admission
and moving the pointer. After commit it republishes the target with the
usual live and fallback lifetimes. Only rollback accepts an exact audit
retry. Emergency rollout streams both archives for digest checks and
may create a fourth document, the emergency manifest. The same Beta
recorder runs Python's Lua script against a private Redis server. The
replay compares parsed JSON in those two slots and checks both TTLs.

TestDesktopRefresh checks two consecutive requests for each identity and
GitHub result against the Python appcast, including partial pages and
last-good recovery. The replay checks both caches and the exact GitHub paths.
The by-tag cache is process-local in Python and stored in Redis by Go.
Both retry an absent or malformed tag after one minute. A nonempty release
object lasts one hour. Go also records the last-good fetch time for metrics.

TestDesktopValidation replays missing, null, array, empty-object and
unexpected-field bodies across the seven publisher routes. It includes
missing and incorrect credentials on each signed-token route. FastAPI
reports required preview headers and model errors together. The admin
authenticator receives headers only, so the admin cases use the test
operator key when checking model errors.
