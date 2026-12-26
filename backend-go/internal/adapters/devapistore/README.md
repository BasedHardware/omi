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

## Card read cost

From backend/ run `PYTHONPATH=.:../backend-go .venv/bin/python ../backend-go/cmd/apid/testdata/developercards/record.py`
against a loopback emulator. The recorder starts the hermetic Python app and
measures the same window twice. The Go replay in cmd/apid counts gRPC payloads.
On six matching documents, including an empty folder lookup, cold reads/writes
are 12/1 versus Python 15/1 and warm reads/writes are 9/0 versus 14/0.
A miss stamps last_used_at. Keep both deletion checks. The gate can cache
its decision but the snapshot checks the marker again. The marker query
checks 30 IDs at once. Larger sets probe for any markers first.
There is no batching benefit on an empty page or singleton.

TestDeveloperKeyCost measures a cold gate and a single credential. Inventory
uses three reads versus Python's two. The scope contract uses one in both.
Revocation with a grant document uses four reads and two writes including
the delete. Python uses three reads for Developer and two for MCP with the
same write count. The Go transaction reads the grant and deletion marker.

Offsets above 500 exceed the shared scan bound. Keep the Python guards
until the list budget and response caches, full speaker name lookup
(Firebase, profile and Redis), and legacy credential repairs are available.
The transcript path uses the shared codec and needs ENCRYPTION_SECRET.

## From segments

Keep both uploads on Python. The Firebase route conditionally uses
request_finalization with Cloud Tasks, then polls for the finished
conversation, retries and tombstones. BYOK or disabled dispatch uses an
inline fallback. The Developer route processes inline. Admission alone
cannot reproduce either response (backend/routers/developer.py, 2573–2774).
