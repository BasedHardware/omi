# Phone calls parity

The Go parity factory mounts all six routes with the real Firestore adapter,
Redis counter, and Twilio client. Both runtimes use a local Twilio stub with
synthetic credentials. [Captain registration](requests/parityd-registration.md)

## Round 9 recording and replay

The manifest contains the 33 admitted outcomes and 45 new recordings at Python source commit
`e0f8225cff5ab0e60249b5b471bf5064a2af8f61`.
Two successful token cases await [recorder-side token redaction](requests/token-recording.md).

Signed requests use `when.text` and the original content type.
Twilio rows match method, path, and provided query parameters. Both runtimes use
`given.clock` for token claims. D1 counts the actual deletion fence reads
separately from ordinary Firestore reads. The replay has no ordinary read
overruns. Generated UUIDs on successful verification checks use the existing
`generated-id` rule.

`make parity UNIT=phone-calls` reports 41/78 (0.53) with all 78 cases executed,
zero run errors, 146 unexplained differences, and 10 cost overruns. The cost
overruns are intent writes and deletes on verification. The verification check
now returns Python's plain-text 500 when Twilio's caller ID lookup fails.

| Failing cases | Observed result |
| ---: | --- |
| 20 | Valid signed callbacks return 403 with `Invalid Twilio signature`. The apix verifier receives no form body. [Signed form admission request](requests/signed-form-admission.md) |
| 1 | D5 list returns 500 and omits the unreadable value. The Python recording contains the stored value. |
| 5 | Successful checks use one provider lookup. Enhanced records store a null friendly name and a newly sealed number. |
| 10 | Verification writes a durable intent before calling Twilio. Accepted intents carry `uid` and a sealed result. Known refusals withdraw the intent. An unknown provider outcome leaves a row with `claimant` and `operation`. |
| 1 | P2 refuses to call Twilio while another owner's claim is live. |

The Captain owns exact Go expectations for approved departures. Stable
comparison of freshly sealed fields needs a rule that verifies the decrypted
value. The mutation command requires a passing unmutated baseline.

SECURITY-FINDING: count=0 (redacted — see private tracker SCA-8351)

## Corpus

The 78 recorded fixtures cover the routes and rules below. The runner requires at least
25 recorded cases and refuses replay if any checked-in fixture has an empty outcome.

| Rule id | Cases | What it covers |
| --- | --- | --- |
| `phone-calls.verify` | 12 | start a validation; number trimmed; not E.164; already verified (plain and protected owner); own and another user's expired claim |
| `phone-calls.provider` | 7 | Twilio answers 21450 with and without a caller id on file, 5xx on validate, 5xx on lookup, 404 and 5xx on delete, caller id gone at dial time |
| `phone-calls.check` | 13 | verified and recorded; second number is not primary; not yet entered; already stored; no claim; another user's claim |
| `phone-calls.claim` | 9 | claim age 300 s and 301 s; a `created_at` that is not a time; one without a zone |
| `phone-calls.list`, `phone-calls.tenant` | 5, 2 | empty, two records, protected owner; another owner's records are neither listed nor removable |
| `phone-calls.remove` | 6 | with and without a Twilio id; missing; Twilio already gone; Twilio refuses |
| `phone-calls.token` | 1 | token request without a verified number |
| `phone-calls.twiml` | 16 | dial for a paid and a free plan; identity with and without `client:`; no destination; no caller id; destination not E.164 or punctuated; primary among two |
| `phone-calls.signature` | 6 | valid; missing; wrong; valid for other fields; valid under another token; multipart |
| `phone-calls.access` | 13 | free plan off (catalog default), free plan with quota, quota used up, paid plan past its period end, on every route |
| `phone-calls.usage`, `phone-calls.destination` | 3, 2 | first call of the month, a counted call, the allowlist |
| `phone-calls.protected` | 7 | sealed number on list, check, verify and TwiML; friendly name |
| `phone-calls.number`, `phone-calls.validation`, `phone-calls.auth` | 5, 3, 1 | E.164 and cleaning; 422 location and type; no credentials |
| `D1` | 4 | verify, check, remove and TwiML for an owner being deleted |
| `D5` | 2 | a sealed number that does not open, on list and on TwiML |
| `D7`, `P6` | 2 | the same `Idempotency-Key` again after a lost response, and after a crash before the answer was recorded |
| `P2`..`P5`, `P7` | 1 each | named in `DESIGN.md` "Departures from Python" |

Cases where Go is designed to differ from Python, for the integrator's `expect_go`:
`phone-calls-d1-twiml-while-deleting`, `phone-calls-d5-list-unreadable`,
`phone-calls-d5-twiml-unreadable`, `phone-calls-d7-verify-retry-same-key`,
`phone-calls-d7-verify-retry-no-result`, `phone-calls-p2-verify-other-claim-live`,
`phone-calls-p3-twiml-repeated-callsid`, `phone-calls-p4-check-enhanced-friendly-name`,
`phone-calls-check-verified-standard` (one provider call fewer; the response is the same),
`phone-calls-twiml-multipart-refused`. Verification intent rows and write costs also differ as measured above.

Departures with no corpus case, and the Go test that holds them: P1 (the sixth verify in an
hour needs the shell's limiter state; `TestRoutesAreThePythonRoutesEachWithAFullPolicy`),
D9 (500 documents; `TestAListThatFillsThePageIsRefusedNotCutShort`), P8
(same status on both sides; `TestEffectiveRefusesAnOverrideOfTheWrongType`), two concurrent
polls (`TestTwoConcurrentPollsMakeOneRecord`).

## Designed costs and prior signature mutation

See [DESIGN.md](DESIGN.md) for per-route Firestore and provider costs. Go reads the
operator override within each fenced request. Python caches it for 60 seconds. Go also
avoids a second caller ID lookup on check (P5) and a second validation call on retry (D7).

The original draft killed both manual signature mutants with Go tests. Removing
the route check failed the signed callback handler and store tests. Making the Twilio
adapter accept every signature failed its validator test.
