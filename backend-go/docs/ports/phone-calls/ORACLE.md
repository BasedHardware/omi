# phone-calls: oracle

Status when this was written (2026-12-10, lane `gp-20-phonecalls`): **the corpus is
unrecorded.** This branch has merged `origin/go-port/integration` at `d65a463fd8c`. That
commit has `cmd/apid`, `parity/units.json` and the folders corpus. It has no harness:
`tools/parity`, `cmd/parityd`, `docs/port-lane.md`, the `make parity*` targets and
`backend/testing/port_goldens` do not exist there, and the shell's `Mount` and `Serve` are
not written. No `PARITY` line exists for this unit. Nothing below claims a comparison with
Python, and no case was run against the Go unit either: there is nothing to run one with.

## What was verified, by layer

| Layer | What | Result |
| --- | --- | --- |
| Compiled | `go build ./...`; `go vet` on the four packages | clean |
| Lint | `make lint` (whole module) | 18 findings. One is this unit's: `internal/adapters/twilio/signature.go:5` G505, the `crypto/sha1` import Twilio's signature needs (`requests/lint-twilio-signature-sha1.md`). The other 17 are in files this lane does not own: `internal/api/edge/rules` (8), `internal/platform/apix/rules` (7), `internal/platform/apix/policy.go` (1), `internal/platform/apix/apitest/apitest.go` (1) |
| Structure | `make arch` | clean |
| Unit | `internal/api/phonecalls/rules` (23 tests), `internal/api/phonecalls` (19 tests on scripted ports) | pass, `-race` |
| Adapter | `internal/adapters/twilio` (10 tests against a loopback stub serving the hand-written fixtures in `testdata/`) | pass, `-race` |
| Emulator | `internal/adapters/phonecallstore` (25 tests on the Firestore emulator and a real Redis, including the six routes driven through `Route.Handle` over the real store) | pass, `-race`; 0 skipped |
| Oracle | none | not run: no harness |

Command, with a JDK and `firebase` on `PATH` (without a JDK `with-firestore.sh` skips the
emulator tests and still prints `ok`; the count of skips was read from `-v`):

```
bin/omi-heavy run -- ./scripts/with-firestore.sh ./scripts/with-redis.sh \
  go test -race -count=1 -v ./internal/adapters/phonecallstore/ ./internal/adapters/twilio/ ./internal/api/phonecalls/...
```

77 tests ran, 77 passed, 0 skipped.

Known-answer checks that do not depend on the harness: the request signature, the access
token and the TwiML documents are compared with values the Twilio SDK (9.5.0) produced for
the same inputs; a number sealed by the Python codec opens in `phonecallstore`. No Twilio
endpoint was called and no Twilio credential was read: every fixture and key is synthetic.

## Corpus

80 `parity-case/v1` files in `parity/corpus/phone-calls/`, each `given` + `when` with
`"then": null`, `"expect_go": null` and `"python": null` (floor: 25). All data is synthetic:
`uid-test-1`, `uid-test-2`, numbers `+15550100001`..`+15550100003` and `+445550100004`,
Twilio ids of the form `ACtest…`, `PNtest…`, `CA0000…`. Twilio is a `given.providers` stub
row in every case that reaches it.

| Rule id | Cases | What it covers |
| --- | --- | --- |
| `phone-calls.verify` | 12 | start a validation; number trimmed; not E.164; already verified (plain and protected owner); own and another user's expired claim |
| `phone-calls.provider` | 7 | Twilio answers 21450 with and without a caller id on file, 5xx on validate, 5xx on lookup, 404 and 5xx on delete, caller id gone at dial time |
| `phone-calls.check` | 13 | verified and recorded; second number is not primary; not yet entered; already stored; no claim; another user's claim |
| `phone-calls.claim` | 9 | claim age 300 s and 301 s; a `created_at` that is not a time; one without a zone |
| `phone-calls.list`, `phone-calls.tenant` | 5, 2 | empty, two records, protected owner; another owner's records are neither listed nor removable |
| `phone-calls.remove` | 6 | with and without a Twilio id; missing; Twilio already gone; Twilio refuses |
| `phone-calls.token` | 3 | token for an owner with a number; no number; free plan with quota |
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
`phone-calls-twiml-multipart-refused`. Every verify case also differs in one stored field:
Go's pending row carries `claimant` and `operation` beside the three fields Python writes.

Departures with no corpus case, and the Go test that holds them: P1 (the sixth verify in an
hour needs the shell's limiter state; `TestRoutesAreThePythonRoutesEachWithAFullPolicy`),
D9 (500 documents; `TestAListThatFillsThePageIsRefusedNotCutShort`), P8
(same status on both sides; `TestEffectiveRefusesAnOverrideOfTheWrongType`), two concurrent
polls (`TestTwoConcurrentPollsMakeOneRecord`).

Open points the first recording will settle:

- The schema fields this unit needed beyond the spec's example (`when.text`, `match.method`,
  `match.query_contains`, the `response` fault, Redis seeds) and the Python-side cache resets
  are in `requests/parity-case-fields.md`.
- Every user case is refused 500 `plans_unported` on the Go side until the `Entitlements`
  port has an adapter (`requests/entitlements-port.md`). The seeds give every user an explicit
  `subscription` so Python's read provisions nothing.
- Twilio error 21450: Python's comment reads it as "verified by someone, or being validated",
  and the two `verify-twilio-*` cases follow that. Twilio's own definition was not confirmed.
- `phone-calls-check-claim-at-the-limit`: a claim exactly 300 s old is live in Go, as
  `elapsed > 300` is in Python; with an unfrozen Python clock the case turns into the expired
  one.
- `phone-calls-check-claim-without-zone`: Go reads a `created_at` without a zone as UTC.
- `phone-calls-d5-*`: the seed is a guess at a stored value the Python codec does not open
  (`data_protection_level: enhanced`, `phone_number` base64 of plain text).
- `phone-calls-list-two-standard` holds a record with `twilio_sid: null`; whether such
  records exist was not measured, because production data was not read.
- `phone-calls-twiml-free-plan-off`: with the catalog default (0 calls) both sides should say
  the monthly limit is reached.
- The TwiML document is compared as bytes. Go writes what the Twilio SDK 9.5.0 writes for the
  same verbs (`TestTheTwiMLIsWhatTheTwilioSDKWrites`); another SDK version may order
  attributes differently.
- A body that is not JSON on verify or check: Go answers the shell's `bad_json` 422 with
  offset 0. Not in the corpus (`requests/apix-signed-body-and-raw-output.md`).

## Cost table

Measured: none (no harness). Designed costs are in `DESIGN.md` "Cost per unit". Where Go is
designed to read more than Python: `phone_call_config/default` is read in the request's
fenced read on every route, where Python serves it from a 60-second process cache, so
`cost_over` will show one extra document read per request against a warm Python cache.
Where it is designed to call less: check asks Twilio once where Python asks twice (P5), and
a retried verify places no second validation call (D7).

Neither Twilio price (a validation call, a dialled minute) was fetched.

## Mutation run (by hand, 2026-12-10)

The brief's mutation: drop the signature check. Two mutants, each built with
`go test -overlay` from a copy outside the tree, so the working files never changed; the
same command as above without `-v`.

| Mutant | Change | Result |
| --- | --- | --- |
| M1 | `internal/api/phonecalls/twiml.go`, `verifyTwilio`: the `ValidSignature` test and its 403 removed, so any form names its tenant | killed: `TestTheTwiMLRouteServesOnlyARequestTwilioSignedAndActsForTheCallerTwilioNames` (family) and `TestANumberIsVerifiedListedUsedAndRemovedThroughTheRoutes` (emulator) fail |
| M2 | `internal/adapters/twilio/signature.go`, `ValidSignature` returns true | killed: `TestValidSignatureRefusesAnythingElse` fails. The family and store packages pass, as they should: they use a scripted signer |

2 of 2 killed. The corpus could not be used to kill either: it is unrecorded. When it is
recorded, the six `phone-calls.signature` cases are the ones that must kill M1.
