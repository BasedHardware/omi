# Request: what the TwiML route needs from the shell

To: `gp-01-apix`. From: `gp-20-phonecalls`.

`POST /v1/phone/twiml` is the unit's only `AuthSignedToken` route. Twilio signs the URL and
every form field, and answers are XML. Read against `internal/platform/apix` at
`d65a463fd8c`, where `Mount` and `Serve` are not yet written; these are the four things the
serving loop has to do for this route. Each is asserted today through `Route.Handle` and
`Route.Verify` directly.

1. **`SignedVerifier` receives the bounded body.** The type is
   `func(in Input, now time.Time) (Principal, *Error)`, and `Input.Body` is documented as the
   request body bounded by `Policy.MaxBodyBytes`. The verifier reads `in.Body` (the form) and
   `in.Header("X-Twilio-Signature")`. The shell must therefore read and bound the body
   *before* it calls `Route.Verify`, and pass the same bytes to `Decode`. If it calls `Verify`
   with a nil body, every Twilio request is refused 403, reason `signature_invalid`: closed,
   and the route does not work.
2. **A body over `MaxBodyBytes` is refused before `Verify`.** The route declares 64 KiB
   (`MaxTwiMLBodyBytes`). Nothing of an oversized body is hashed.
3. **A response that is not JSON.** `Output.Body` is marshalled with `encoding/json`. The
   route returns `Output{Header: {"Content-Type": "text/xml; charset=utf-8"}, Stream: ...}` and
   writes the document in one `Write`. That works only if the shell does not force
   `application/json` or an event-stream framing on a stream, and applies the route's
   `TimeoutDefault` to it rather than `StreamMax`. A plain `Output.Raw []byte` would say the
   same thing more directly; the unit changes one function (`encodeTwiML`) if it is added.
4. **The deletion gate keys on the verifier's principal.** The tenant is the identity Twilio
   vouches for in `From`. With `GateEnforced`, an owner whose deletion has started gets the
   gate response and no TwiML (`DESIGN.md`, D1). A verified request whose `From` names nobody
   has an empty tenant: the handler answers "no verified caller ID" and reads nothing, so the
   shell must not refuse an empty tenant on a signed route before the handler runs, or must
   refuse it with a reason this unit can declare.

Smaller points, same owner:

- `apix.BadJSON` takes the byte offset where decoding stopped. This unit passes 0 for a body
  that is not JSON; Python's `loc` carries the real offset. Cases
  `phone-calls-verify-body-missing-number` and `phone-calls-verify-number-not-a-string` do
  not depend on it; a non-JSON body is not in the corpus for that reason.
- The two user-route limits are declared as `RateLimit{Name: "phone_verify", Subject:
  SubjectUID, Max: 5, Window: time.Hour, Outage: OutageRefuse}` and `phone_verify_check`,
  30 a minute, `OutageAllow`. They take effect when `internal/adapters/apiratelimit` exists.
- A port error the unit does not map (`docstore.ErrOwnerDeleting`, a cancelled context) is
  returned unchanged for the shell to turn into the gate response or a timeout.
