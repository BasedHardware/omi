# Request: normalisation for values that are signed at request time

To: `wave0-cloud-harness`. From: `gp-15-authsession`.

**What.** Two named rules in `parity/normalize.json`:

1. `es256-client-secret`: in an outbound form effect on lane `oauth.apple.token`, compare the
   `client_secret` field by its JWT header and claims (decoded), not by bytes, and check on
   each side that the signature is 64 bytes.
2. `firebase-custom-token`: in the response body of `POST /v1/auth/token`, compare
   `custom_token` by header and claims when the two sides sign with different keys. Not needed
   if the recorder and the kit are given the same synthetic service-account key: RS256 is
   deterministic and the Go signer writes `firebase_admin`'s exact bytes
   (`TestCustomTokenIsWhatFirebaseAdminSigns`).

**Why.** An ECDSA signature uses a fresh random value every time, in Python and in Go, so
`body_sha256` of the Apple exchange can never match between two runs of even one runtime.

**Also.** The stub must be reachable from both sides under the three endpoints this unit
calls. In Go they are `oauthproviders.Endpoints` (`GoogleToken`, `AppleToken`, `Identity`),
set by `cmd/parityd/unit_authsession.go`; Python hard-codes the three URLs
(`backend/routers/auth.py:919`, `1019`, `1107`), so the recorder has to intercept them.
