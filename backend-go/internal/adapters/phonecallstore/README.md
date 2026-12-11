# phonecallstore

The phone-calls unit's storage: `Store` (Firestore) fills `phonecalls.Numbers`, `Claims` and
`Overrides`; `Usage` (Redis) fills `phonecalls.Usage`; `UnportedPlans` stands where the
billing unit's `Entitlements` adapter will go and refuses every request.

Documents, with Python's field names:

- `users/{uid}/phone_numbers/{id}`: `id`, `phone_number`, `friendly_name`, `twilio_sid`,
  `verified_at`, `is_primary`, `data_protection_level`; at the `enhanced` level
  `phone_number` is sealed with `platform/crypt` and `phone_number_hash` is stored.
- `pending_verifications/{sha256(number)}`: Python's `uid`, `phone_number_hash`,
  `created_at`; this adapter adds `claimant`, `operation` and `result` (the accepted call's
  answer, sealed). A row with `claimant` and no `uid` is an intent: Python reads it as no
  claim.
- `phone_call_config/default`: read only, inside the owner's fenced read.
- Redis `phone_call_usage:{uid}:{YYYY-MM}` (Python's key, 40 days) and
  `phone_call_twiml:{CallSid}` (this adapter's, one hour).

Every Firestore read is a `docstore.FencedRead` and every write a `docstore.Fenced`
transaction for `call.Tenant()`.

| Rule | Test |
| --- | --- |
| A number sealed by Python's `utils.encryption.encrypt` opens here; one that does not open is `ErrNumberUnreadable`, never text | `TestANumberSealedByPythonOpensAndOneThatDoesNotOpenIsAnErrorNeverText` |
| The list is in document order; a record the wire model would refuse is `ErrNumberMalformed` | `TestListServesRecordsInDocumentOrderAndRefusesOneTheWireModelWould` |
| A page of 500 that comes back full is `ErrNumbersOverflow`, never a list cut short: 499 records are served | `TestAListThatFillsThePageIsRefusedNotCutShort` |
| The first marked primary wins, then the first legacy record. The queries return at most one record each. | `TestPrimaryIsTheFirstRecordMarkedPrimaryElseTheFirst` |
| Get and Delete reach the owner's records only; a record whose number does not open can still be removed | `TestGetAndDeleteActOnTheOwnersRecordOnly` |
| Begin writes the intent before the call; the row becomes a claim only when the answer is recorded; one operation is answered from the record and never paid twice | `TestBeginWritesTheIntentBeforeTheCallAndPaysOncePerOperation` |
| Begin finds a record by its hash or its plain number and writes nothing; an answer that does not open is held | `TestBeginRefusesANumberTheOwnerAlreadyHasAndAnUnreadableAnswerIsHeld` |
| Withdraw deletes only the operation's own intent | `TestWithdrawDeletesOnlyTheOperationsOwnIntent` |
| A row Python wrote is a claim; expiry is judged from `created_at`; Drop deletes only an expired row | `TestStandingReadsARowPythonWroteAndDropDeletesOnlyAnExpiredOne` |
| Save writes Python's document at the owner's level and consumes the claim in the same transaction | `TestSaveRecordsTheNumberAtTheOwnersLevelAndConsumesTheClaim` |
| Save writes nothing without the caller's standing claim | `TestSaveWritesNothingWithoutTheCallersStandingClaim` |
| Concurrent polls make one record | `TestTwoConcurrentPollsMakeOneRecord` |
| An owner being deleted is refused by the store, on reads and writes | `TestAnOwnerBeingDeletedIsRefusedByTheStoreAndNothingIsWritten` |
| The stored override reaches the rule with its types; no document is no override | `TestConfigIsTheStoredOverrideOrNothing` |
| A new record's id is a version-4 UUID | `TestUUID4IsAVersionFourUUID` |
| The counter reads missing and unreadable values as zero, gives back a slot past the limit, and expires in 40 days | `TestTheCounterReadsMissingAndUnreadableValuesAsZeroAndGivesBackASlotPastTheLimit` |

Through the unit's routes, over the real store and counter (`routes_test.go`):

| Rule | Test |
| --- | --- |
| A number is verified, polled, listed, used for a token and a call, and removed | `TestANumberIsVerifiedListedUsedAndRemovedThroughTheRoutes` |
| A retried verify with the same `Idempotency-Key` calls Twilio once; a new key or no key is a new call | `TestARetriedVerifyWithTheSameIdempotencyKeyCallsTwilioOnce` |
| A verify whose outcome at Twilio is unknown is held on retry, and its intent cannot complete a poll | `TestAVerifyWhoseOutcomeAtTwilioIsUnknownIsHeldNotPaidAgain` |
| A verify Twilio refused withdraws its intent, so a number someone else verified cannot be claimed by asking | `TestAVerifyTwilioRefusedWithdrawsItsIntent` |
| Another user's verify is held without calling Twilio until the claim expires | `TestAnotherUsersVerifyIsHeldWithoutCallingTwilio` |
| A poll for an owner whose deletion started mid-request writes no record and releases the caller id | `TestACheckForAnOwnerWhoseDeletionStartedReleasesTheCallerID` |
| The access gate reads the plan, the stored override and the month's counter | `TestTheAccessGateReadsThePlanTheStoredOverrideAndTheMonthsCounter` |
| The TwiML route spends one slot per call however often Twilio asks | `TestTheTwiMLRouteSpendsOneSlotPerCallHoweverOftenTwilioAsks` |
| Until plans are ported every user route is refused with a declared reason | `TestUntilPlansArePortedEveryUserRouteIsRefusedWithADeclaredReason` |
| Concurrent retries cannot observe a provisional grant above quota | `TestConcurrentRetriesOfARefusedCallNeverHoldASlot` |
