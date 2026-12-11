# Signed form admission for TwiML

Round 9 delivers `when.text` to the Go HTTP server. The shell reads that body under
`MaxBodyBytes`, but `exchange.authenticate` calls every verifier with `authInput()`,
whose `Body` is nil. The registered TwiML verifier needs the form fields to verify
Twilio's signature and derives the deletion-gate tenant from the signed `From`.
In the full replay, `phone-calls-twiml-paid-dial` and every other valid form return
403 with `Invalid Twilio signature` before the handler. The direct verifier tests
supply an `Input.Body` and cannot catch this integration failure.

The apix lane should give the bounded request body to a body-signing
`AuthSignedToken` verifier before the deletion gate. Keep the other authenticators'
input header-only. Verify through the mounted routes with the paid dial, wrong
signature, deleting caller, and unreadable protected number cases. A deleting caller
must produce the gate refusal with no Twilio request. An unreadable protected number
must produce 500 with no Twilio request.

The Captain also owns `expect_go` in lanecheck. The replay needs pins for approved
D1/D5 and intentional phone-call differences. Exact pins for documents with sealed
fields need a stable representation that checks the decrypted value and rejects
unreadable envelopes. Both runtimes use fresh AES-GCM nonces. This affects the sealed
Go validation result and enhanced phone numbers written in either runtime.
