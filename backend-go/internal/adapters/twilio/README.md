# twilio

The phone-calls unit's `Provider` and `Signer`: three REST calls on Twilio's 2010-04-01
`OutgoingCallerIds` resource, the `X-Twilio-Signature` check, and the access token the client
SDK presents to Twilio.

- Credentials arrive in `Config` from the binary. None is in the repository, a log, an error
  or a metric. Tests use synthetic values.
- Tests talk to a loopback stub that serves the hand-written fixtures in `testdata/`. Nothing
  here calls Twilio.
- The client never retries. `StartValidation` is a paid call; the unit decides on its own
  record of intent whether it may be made.
- A failure is one of the unit's three outcomes: `ErrProviderAlreadyValidating` (error
  21450), `ErrProviderRefused` (a 4xx: Twilio did not act), `ErrProviderUnavailable` (no
  answer, a 5xx, an unreadable success: Twilio may have acted).
- It uses `net/http` with an injected transport, not `platform/httpx`: Twilio takes form
  bodies and answers 201 and 204 (`docs/ports/phone-calls/requests/httpx-form-bodies.md`).

| Rule | Test |
| --- | --- |
| A validation request posts the form the Python SDK posts, with basic auth, and returns the call and its code | `TestStartValidationPostsTheFormThePythonSDKPostsAndReturnsTheCallAndCode` |
| A code sent as a number is still read | `TestAValidationCodeSentAsANumberIsStillRead` |
| Each failure says whether Twilio acted, and quotes neither Twilio nor the number | `TestStartValidationSaysWhetherTwilioActed` |
| No answer leaves the outcome unknown | `TestNoAnswerLeavesTheOutcomeUnknownAndAnEndedCallSendsNothing` |
| A lookup finds the number's caller id; a lookup that fails is never read as "not verified" | `TestCallerIDFindsTheNumbersVerifiedCallerID` |
| A caller id that is already gone counts as deleted | `TestDeleteCallerIDTreatsOneAlreadyGoneAsDeleted` |
| An incomplete or unsafe config is refused | `TestNewRefusesAnIncompleteOrUnsafeConfig` |
| A signature the Twilio SDK computes is accepted, for the URL with or without its port | `TestValidSignatureAcceptsWhatTheTwilioSDKSigns` |
| Any other signature, form or URL is refused | `TestValidSignatureRefusesAnythingElse` |
| The access token is byte for byte the one the Twilio SDK mints for the same second | `TestAccessTokenIsTheTokenTheTwilioSDKMints` |
