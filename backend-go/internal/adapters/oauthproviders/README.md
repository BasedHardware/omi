# oauthproviders

The sign-in unit's side of Google, Apple and Firebase Authentication. Implements
`authsession.Providers` and `authsession.Identity` (`Client`), `authsession.Minter` (`Signer`,
`NoSigner`) and `authsession.DevIdentity` (`Emulator`). Design:
[`docs/ports/authsession/DESIGN.md`](../../../docs/ports/authsession/DESIGN.md).

One `net/http` client serves all three hosts: 10 s per call, 2 s to connect, keep-alive off
(the bounds of Python's auth client, `backend/utils/http_client.py:596-615`), no redirects
followed, and `safehttp.PublicDial` unless a test passes its own dialer. `platform/httpx`
sends JSON bodies only and the two token endpoints take forms; request
`docs/ports/authsession/requests/httpx-form-post.md` asks for a form request there.

Every failure is one of the unit's typed errors (`ErrNotConfigured`, `ErrSecret`,
`ErrRefused`, `ErrIncomplete`, `ErrUnreachable`). No error carries a URL, a token or remote
text: the sign-in URL holds the Firebase API key, so the transport error is dropped.

Tests use a loopback stub and the synthetic fixtures in `testdata/`. Keys are generated in
the test; none is committed.

| Rule | Test |
| --- | --- |
| The Google exchange sends Python's form, field for field, and needs both tokens back | `TestGoogleExchangeSendsPythonsFormAndReturnsBothTokens` |
| A refusal, a 200 without the tokens, a body that is not JSON and an oversized body are each typed, with no remote text | `TestExchangeFailuresAreTyped` |
| An unreachable host is `ErrUnreachable` and names no URL or key | `TestUnreachableProviderIsTypedAndNamesNoURL` |
| A provider without its configuration is not called | `TestProviderWithoutConfigurationIsNotCalled` |
| The Apple client secret is an ES256 JWT with PyJWT's header and claims, valid one hour, that verifies with the configured key; Apple's access token is optional | `TestAppleExchangeSignsAClientSecretApplesWay` |
| An Apple key that is not a P-256 key is `ErrSecret`, and Apple is not called | `TestAppleKeyThatCannotSignIsASecretError` |
| The Firebase sign-in body is Python's for tokens in the base64url alphabet | `TestSignInSendsPythonsBodyAndReportsTheAccount` |
| A token with reserved characters is percent-encoded | `TestSignInEncodesReservedCharactersInTokens` |
| An account is reported only for a completed sign-in: an ID token from Firebase and no confirmation asked | `TestSignInThatFirebaseDidNotCompleteMintsNothing` |
| The display-name update carries a bearer, and is not configured without one | `TestSetDisplayNameUpdatesTheAccountWithABearer` |
| An ended call makes no request | `TestEndedCallMakesNoRequest` |
| With no dialer given, a private address is never connected to | `TestProductionDialRefusesAPrivateAddress` |
| A config with no clock or an endpoint with credentials, a query or another scheme is refused | `TestNewRefusesAnUnsafeConfig` |
| A custom token has `firebase_admin`'s header and claims byte for byte and verifies with the service account's key | `TestCustomTokenIsWhatFirebaseAdminSigns`, `TestCustomTokenWithoutAKeyIDHasNoKid` |
| A uid Firebase would refuse is not signed | `TestMintRefusesAUIDFirebaseWouldRefuse` |
| A signer needs a service-account document with an RSA key; its errors quote no key material | `TestSignerNeedsAUsableServiceAccountKey` |
| A deployment with no signer refuses to mint | `TestDeploymentWithoutASignerRefusesToMint` |
| The emulator creates a user only when a lookup finds none | `TestEmulatorCreatesAUserOnlyWhenLookupFindsNone` |
| An emulator token is unsigned, so only an emulator accepts it | `TestEmulatorTokenIsUnsigned` |
| The emulator needs a bare host:port, a project and a dialer | `TestEmulatorNeedsAHostAProjectAndADialer` |
