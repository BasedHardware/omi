# phone-calls: the phone calls API unit

Six routes of `backend/routers/phone_calls.py`: start verifying a number as a Twilio caller
id, poll the verification, list and remove verified numbers, mint a call token, and answer
Twilio's TwiML callback. Design, crash and race table, departures:
`docs/ports/phone-calls/DESIGN.md`. Oracle state: `docs/ports/phone-calls/ORACLE.md`.

| File | Holds |
| --- | --- |
| `unit.go` | `Unit(Ports) apix.Unit` |
| `types.go` | the domain types and the refusals a port returns |
| `ports.go` | `Numbers`, `Claims`, `Provider`, `Usage`, `Entitlements`, `Overrides`, `Signer`; every method that takes a context takes `apix.Call` |
| `handlers.go` | `Service`: the access gate and the five user routes |
| `twiml.go` | the signed callback: its verifier and its handler |
| `wire.go` | wire structs, the decode and encode functions |
| `routes.go` | the six `apix.Route` values with their policy |
| `reasons.go` | the closed reason set and the status and detail of each refusal |
| `rules/` | pure decisions; see its README |

The unit does no I/O. `internal/adapters/phonecallstore` fills `Numbers`, `Claims`,
`Overrides` and `Usage`; `internal/adapters/twilio` fills `Provider` and `Signer`.
`Entitlements` belongs to the billing unit and is not ported
(`docs/ports/phone-calls/requests/entitlements-port.md`).

The paid call is the validation call in `Verify`. Its custody is three steps the handler
orders: `Claims.Begin` writes the intent, `Provider.StartValidation` pays, `Claims.Placed`
records the answer. A retry of the same operation never reaches the second step.

Not registered yet: `cmd/apid/mount_phonecalls.go` and `cmd/parityd/unit_phone-calls.go`
(`docs/ports/phone-calls/requests/registration.md`). The TwiML route cannot be served by the
shell as it stands (`requests/apix-signed-body-and-raw-output.md`).

## Rules and the test for each

| Rule | Test |
| --- | --- |
| The unit is Python's six methods and patterns, each with a full policy; only the TwiML route is signed; the paid route is limited per account and refuses when the limiter is down | `TestRoutesAreThePythonRoutesEachWithAFullPolicy` |
| Every reason is declared once and none is the shell's | `TestReasonsAreDeclaredOnce` |
| Every user route passes the access gate before anything else: 403 for a free plan with no calls, 402 with the quota for a used-up month | `TestEveryUserRoutePassesTheAccessGateFirst` |
| The gate reads an unreachable counter as zero, gives a declared reason to unported plans and a malformed override, and passes an unknown error to the shell unchanged | `TestTheGateReadsAnUnreachableCounterAsZeroAndRefusesOnAnyOtherFailure` |
| A verify records its intent, then places one call, then records the answer | `TestVerifyRecordsItsIntentThenPlacesOneCallThenRecordsTheAnswer` |
| A verify places no call when the owner has the number, when the claim is held, or when the operation's answer is on record | `TestVerifyPlacesNoCallUnlessTheClaimRuleSaysStart` |
| A number that is not E.164 is refused before anything is written | `TestVerifyRefusesANumberThatIsNotE164BeforeAnythingIsWritten` |
| The intent is withdrawn only when Twilio definitely did not act; error 21450 is one of Python's two 409s | `TestVerifyWithdrawsItsIntentOnlyWhenTwilioDefinitelyDidNotAct` |
| A poll asks Twilio only for the user whose call was accepted, once, and an expired row is dropped | `TestCheckAsksTwilioOnlyForTheUserWhoseCallWasAccepted` |
| A caller id whose record the store refuses is released; a lost claim is simply not verified; a failed lookup is never read as "not verified" | `TestCheckReleasesTheCallerIDWhenTheRecordIsRefused` |
| The list is the Python wire model; every store refusal has a reason | `TestListServesTheWireModelAndEveryStoreRefusalHasAReason` |
| A removal deletes at Twilio first and keeps the record when that fails | `TestRemoveDeletesAtTwilioFirstAndKeepsTheRecordWhenThatFails` |
| A token needs a verified number and names the caller as its identity | `TestTokenNeedsAVerifiedNumberAndNamesTheCallerAsIdentity` |
| A refused request body is 422 with its location and type, before any port is called | `TestARefusedRequestBodyIs422WithItsLocationAndType` |
| The TwiML route serves only a request Twilio signed, for the caller Twilio names | `TestTheTwiMLRouteServesOnlyARequestTwilioSignedAndActsForTheCallerTwilioNames` |
| The TwiML dials the cleaned destination showing the caller's number; only a free plan reserves and is time limited | `TestTheTwiMLDialsTheDestinationShowingTheCallersVerifiedNumber` |
| The TwiML says why it does not dial, in Python's order, and stops at the first reason | `TestTheTwiMLSaysWhyItDoesNotDialAndStopsAtTheFirstReason` |
| Twilio asking again about a call that holds a slot is answered as before | `TestTwilioAskingAgainAboutACallThatHoldsASlotIsAnsweredAsBefore` |
| An unreadable caller id or a failed lookup is an error, never a dial; an unreachable counter does not block the call | `TestTheTwiMLFailsLoudlyWhenItCannotDecide` |

The same routes are driven over the real store and counter in
`internal/adapters/phonecallstore/routes_test.go`.
