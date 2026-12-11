# updatesstore: Redis caches and the Firestore registry

Implements the release-list cache and the channel pointer cache that
`backend/utils/github_releases.py` and `backend/utils/desktop_update_resolver.py` keep through
`database/redis_db.py`'s generic cache. Both runtimes read and write the same keys
(`cache:` + base64 of the path), so the values stay in Python's shape: a release list is the
JSON list of releases exactly as GitHub sent them, and a pointer is
`{"pointer": …, "manifest": …, "cached_at": …}`.

Nothing here is a record. A release list is a copy of GitHub's and a pointer is a copy of
Firestore's; an absent or failed cache sends the caller to the source, and no cache value is ever
evidence for a write. What a refresh means is decided by `rules.PlanReleaseList`
(`internal/api/updates/rules/releaselist.go`); this package only carries it out.

Go adds one key Python does not have: `<list path>:lkg:at`, the time the last good list was
fetched. It is a sibling key because the list's own value must stay a bare list for Python.

`ReleaseLists` implements the unit's `updates.Releases` port and `Pointers` its
`updates.Pointers` port (live cache, then the document store through `PointerSource`, then the
last-known-good copy).

`Documents` reads channel pointers, release manifests, previews and update policy through
`docstore.Store.ReadGlobal`. `Registry` uses `docstore.Store.Global` for release registration,
pointer changes, previews and admission. Normal Beta admission checks the captured control
generation in the transaction that stores the manifest and pointer. Break-glass writes its
audit and pauses admission in the same transaction as the pointer move.

Tests run on the Firestore emulator and a real Redis server. Redis tests use distinct key namespaces.

| Rule | Test |
| --- | --- |
| A missing Firestore pointer is distinct from a pointer to a missing manifest. A valid pointer resolves its recorded generation and timestamp. | `TestDesktopChannelRegistryDistinguishesMissingPointerFromMissingManifest` |
| The keys are Python's: `cache:` + base64 of `github_releases_omi`, `github_releases_desktop`, `desktop_update_pointer:<platform>:<channel>`. | `TestTheKeysAreTheOnesPythonUses` |
| A cached list, as Python writes it, is served without asking GitHub. | `TestACachedListIsServedWithoutAskingGitHub` |
| A miss refreshes with the feed's own tag filter; a complete list is recorded, exactly as GitHub sent it, as live (300 s) and last good (24 h) with its time. | `TestAMissRefreshesFromGitHubAndRecordsTheListAsLiveAndLastGood`, `TestTheFirmwareFeedKeepsFirmwareTags` |
| A refresh that fails or finds nothing serves the last good list with its age, caches it for 60 s, and never rewrites or extends the last good copy. | `TestAFailedRefreshServesTheLastGoodListWithItsAgeAndNeverOverwritesIt`, `TestALastGoodListWithoutARecordedTimeIsServedWithUnknownAge` |
| A failed refresh with no last good list (absent, empty or not a list) is `ErrUnavailable`, never an empty list, and nothing is cached. | `TestAFailedRefreshWithNoLastGoodListIsUnavailableNotEmpty` |
| A complete refresh with nothing matching, and no last good list, is an empty answer cached for 60 s and is not recorded as good. | `TestAnEmptyRefreshWithNoLastGoodListIsAnAnswerCachedForAMinute` |
| A refresh that stopped at the page cap is served, recorded and counted. | `TestACappedRefreshIsServedRecordedAndCounted` |
| A cached value that is not a list is a miss and is counted; a list item that is not a release is left out and counted. | `TestACachedValueThatIsNotAListIsAMissAndIsCounted`, `TestACachedItemThatIsNotAReleaseIsLeftOutAndCounted` |
| With Redis down a list still comes from GitHub, and a failed refresh is `ErrUnavailable`. | `TestWithRedisDownTheListStillComesFromGitHubAndAFailedRefreshIsUnavailable` |
| A load or a clear for a request that ended touches nothing. | `TestALoadForARequestThatEndedTouchesNothing` |
| Clearing the desktop cache removes the live list and the six live pointers and keeps every last good copy. | `TestClearDesktopRemovesTheLiveCopiesAndKeepsEveryLastGoodCopy` |
| A pointer cached by Python (`json.dumps(default=str)`, so `updated_at` is `str(datetime)`) is served, and its last good age is read from `cached_at`. | `TestAPointerCachedByPythonIsServed` |
| Remembering a pointer writes the live (300 s) and last good (30 d) copies in the shape Python validates, with times `datetime.fromisoformat` reads. | `TestRememberWritesBothCopiesInTheShapePythonReads` |
| After a pointer move the last good copy names the release the channel moved to. | `TestRememberReplacesTheLastGoodCopyOfTheReleaseTheChannelLeft` |
| A cached pointer for another platform or channel, naming another manifest, with a manifest that breaks the contract, or that is not a pointer, is not served and is counted. | `TestACachedPointerThatFailsValidationIsNotServedAndIsCounted` |
| An absent pointer is a miss, not corruption; a last good copy without a time has unknown age; a request that ended reads and writes nothing. | `TestAMissingPointerIsAMissAndALastGoodCopyWithoutATimeHasUnknownAge` |
| A pointer is resolved from the live cache, then the store (and remembered), then the last good copy; an unreadable store with no last good copy is "invalid", not "absent". | `TestAPointerIsResolvedFromTheCacheThenTheStoreThenTheLastGoodCopy` |
| A cached pointer older than one this process already read from the store is read again, not served. | `TestACachedPointerOlderThanOneThisProcessReadIsReadAgainNotServed` |
| A late Go publisher cannot replace a newer live or last-known-good pointer. | `TestLateGoCacheWriterCannotReplaceEitherNewerCopy` |
| A pause and resume invalidate evidence captured under the previous generation. An exact retry of the committed move leaves the generation unchanged. | `TestBetaCandidateCannotCommitAcrossAPauseAndResume` |
| A committed pointer move replaces the live and the last good copy (U5). | `TestACommittedMoveReplacesBothCachedCopiesAndRaisesTheFloor` |
| The unit, on the real cache, serves a list cached by Python without asking GitHub, answers 503 when GitHub is down and nothing is cached, and clears only the desktop copies. | `TestTheUnitServesFirmwareThroughTheRealCacheAndSaysAskAgainWhenItCannot` |
