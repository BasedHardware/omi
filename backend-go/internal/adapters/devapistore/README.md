# Developer API stores

`Authenticator` reads the shared Redis fence and credential cache, with Firestore as the durable authority. `Store` reads Developer projections behind the deletion gate.

| Rule | Test |
| --- | --- |
| Reject malformed bearer keys without invoking either store. | `TestMalformedKeysNeverReachEitherStore` |
| Preserve scope states through Firestore and Redis and measure the cache-hit and cache-miss costs. | `TestScopesFromFirestoreAndRedis` |
| A late marker or unreadable final marker refuses auth. Atomic fill never writes through an existing marker. | `TestRevocationAtAtomicFillAndFinalCheckpoint`, `TestRevocationBetweenWarmCacheReadAndAdmission` |
| Missing credentials cannot be recreated by the authentication update. | `TestDisappearingCredentialCannotCompleteLookup` |
| Key inventory never reveals stored secrets or another owner's credentials. | `TestCredentialMetadataDoesNotDiscloseSecretsOrOtherOwners` |
| Firebase refusal shapes match the inventory dependency. | `TestFirebaseInventoryBearerRefusals` |
| Screen cursors match Python, preserve keyset order and bind the owner and filters. | `TestScreenCursorBindsOwnerAndFilterAndKeepsTheTieBreak` |
| Memory grants require the matching Developer key. | `TestMemoryGrantIsPerKeyAndRequiresDefaultRead` |
| Recaps page over readable rows, and people reads hide dismissed entries and audio links. | `TestRecapPagingUsesReadableRowsAndPeopleDropsDismissedProfiles` |
