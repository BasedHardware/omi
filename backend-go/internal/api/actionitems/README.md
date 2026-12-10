# Action items (API unit)

The 19 routes of `backend/routers/action_items.py`, as one `apix.Unit` named `action-items`.
Draft: staged on the Go port swarm's branches, mounted nowhere that serves.
Design, cost, crash table and departures: `docs/ports/action-items/DESIGN.md`. Parity cases:
`parity/corpus/action-items/`, described in `docs/ports/action-items/ORACLE.md`.

- `rules/` holds every decision as a pure function (its own README lists rule → test).
- This package decodes requests, calls ports, maps refusals to Python's responses and encodes.
- `internal/adapters/actionitemstore` implements the storage ports. `Search`, `Directory`,
  `Throttle` and `Links` have no adapter yet (`docs/ports/action-items/requests/`).

A decision that depends on a stored row is made by a rule the adapter runs inside the write's
transaction (`Decide`, `Screen` in `ports.go`), never on a read made before it.

| Rule | Test |
| --- | --- |
| The unit mounts exactly Python's 19 routes, each with a full policy and a body bound that fits. | `TestTheUnitMountsThePythonRoutesEachWithAFullPolicy` |
| Only `GET /v1/action-items` is rate limited (`action_items:list`, 12/min per uid, fail open); only the share preview is public; the count route is filed under conversations. | `TestOnlyTheListIsRateLimitedAndOnlyTheSharePreviewIsPublic` |
| Each reason is listed once and none is the shell's; a write the deletion fence refuses answers as the shell's gate does. | `TestEveryReasonIsListedOnceAndNoneIsTheShells` |
| Each port refusal has one response; an unknown error passes through for the shell's 500. | `TestKnownMapsEachPortRefusalToItsResponse` |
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
- `GET /v1/action-items/shared/{token}` and `POST /v1/action-items/accept` answer 503
  (`share_read_unavailable`) until `docstore` offers a grant-scoped read.
- A task with a goal or workstream answers 503 (`links_unavailable`) until a `Links` adapter
  exists; tasks with neither are unaffected.
