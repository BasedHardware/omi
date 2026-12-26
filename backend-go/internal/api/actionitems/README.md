# Action items (API unit)

The 18 action-items routes owned by this unit. Conversations Write owns the description-based conversation DELETE.
The apid action-items unit uses this package. See `docs/ports/actionitems/DESIGN.md` for the audit and intentional departures.
The standalone request corpus is in `internal/adapters/actionitemstore/testdata/`.
Preview and acceptance recheck the Redis token before reading the granted tasks under the owner's deletion fence.

- `rules/` holds every decision as a pure function, each with a table test beside it.
- This package decodes requests, calls ports, maps refusals to Python's responses and encodes.
- `internal/adapters/actionitemstore` implements the storage ports. `Search`, `Directory`,
  `Throttle` and `Links` require adapters at composition time.

A decision that depends on a stored row is made by a rule the adapter runs inside the write's
transaction (`Decide`, `Screen` in `ports.go`), never on a read made before it.

| Rule | Test |
| --- | --- |
| The unit mounts the 18 owned routes with full policies and body bounds. | `TestTheUnitMountsThePythonRoutesEachWithAFullPolicy` |
| Only `GET /v1/action-items` is rate limited (`action_items:list`, 12/min per uid, fail open); only the share preview is public; the count route is filed under conversations. | `TestOnlyTheListIsRateLimitedAndOnlyTheSharePreviewIsPublic` |
| Each reason is listed once and none is the shell's. | `TestEveryReasonIsListedOnceAndNoneIsTheShells` |
| Each port refusal has one response; any other error, the deletion fence's refusal included, passes through unchanged for the shell to answer. | `TestKnownMapsEachPortRefusalToItsResponse` |
| The entity tag is Python's for the same page. | `TestEntityTagsMatchThePythonRuntime` |
| Instants are `…Z` with six fractional digits only when non-zero; floats keep `.0`. | `TestInstantsAndFloatsAreWrittenAsPythonWritesThem` |
| An item carries all 30 contract fields, null for no value; a malformed row fails a single read and is left out of a list. | `TestAnItemIsWrittenWithEveryContractFieldAndNullForNoValue` |
| A batch receipt is `{status, updated_count}` unless an id was missing, a no-op or locked. | `TestABatchReceiptIsShortUnlessItCarriesDetail` |
| Query parameters: last value wins, defaults, FastAPI's validation types and locations. | `TestQueryDecodingReportsFastAPIsValidationTypes` |
| Body violations become FastAPI's 422 list; an index in a location is a number; `Idempotency-Key` is at most 256 characters; a batch create is at most 400. | `TestBodyViolationsBecomeFastAPIs422` |
| The share base URL is normalized as `backend/utils/share_links.py` does. | `TestTheShareBaseURLIsNormalizedAsPythonDoes` |
| A unit with a missing port or configuration does not mount. | `TestUnitRefusesAMissingPortOrConfiguration` |

The handlers themselves are tested against the real store on the Firestore emulator, Redis and
Postgres in `internal/adapters/actionitemstore/http_test.go` (an API unit's tests may not import
an adapter); that package's README lists them.

## What a caller of this unit should know

- `PATCH /v1/action-items/batch` and `PATCH /v1/action-items/sync-batch` are one transaction
  each: all entries or none.
- An update or completion answers with the row its own transaction left.
- A task with a goal or workstream answers 503 (`links_unavailable`) until a `Links` adapter
  exists; tasks with neither are unaffected.

## Search parity

The offline Python path ranks the last year by term overlap, with open rows first on ties.
The apid provider uses the same ranking as MCP and shares a three-second, 2,200-document
budget across both scans. Ranked rows and source markers are read again for visibility.
The live parity run and recorded replay use offline search. Keep vector-enabled requests
on Python until separately compared.
