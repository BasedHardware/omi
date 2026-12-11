# phone-calls: oracle

Parity activation is staged on `ca5edc7eeac4d2d2ad29eff23ad0cc6d903e95be`.
The named factory mounts all six routes through the test shell with the real Go store,
Redis counter and Twilio adapter. It resolves only the explicit subscription fixtures in
this corpus. Twilio traffic is confined to the loopback stub, with synthetic credentials.
The captain's map entry is in [parityd-registration.md](requests/parityd-registration.md).

The case clock, related timestamps, subscription expiries and Redis month moved from
December 2026 to December 2025. The recorder requires the fixture clock to be at least
one day from wall time. Relative ages and the December-to-January rollover are preserved.
The corpus uses the harness test principal, exact provider query matching, and the hermetic e2e key for
readable protected seeds.

Open harness dependencies:

- The Python recorder and Go runner send only `when.json`. Cases containing `when.text`
  need byte-for-byte form or multipart delivery before their outcomes are admissible.
- The Python recorder's loopback provider wiring omits Twilio.
- The Twilio token SDK uses `time.time()`; the recorder freezes `datetime` only.

SECURITY-FINDING: count=0 (redacted — see private tracker SCA-8351)

## Verification

`go build ./...`, `go vet ./...`, `make arch` and `make lint` passed with the temporary
factory entry (0 lint issues). The phone-calls API, rules and store packages passed
`go test -race -count=1` with local Postgres, Firestore and Redis wrappers.

`make parity-record UNIT=phone-calls` attempted 80 cases. The recorder blocked 21
outbound Twilio calls. Of its 59 outcomes, 24 belonged to requests with omitted form
bodies and two contained wall-clock-dependent tokens. The manifest retains the 33
admissible Python outcomes and the corpus retains all 80 cases.

Full corpus gate (`make parity UNIT=phone-calls`):

```text
PARITY unit=phone-calls score=0.00 passed=0 total=33 failed=0 errors=0 unexplained=0 cost_over=0 rules_uncovered=0 stale=0 executed=0 comparisons=0 python=e0f8225cff5a harness=0029e1218112
```

The 47 pending cases block execution at the full gate. The recorded-subset diagnostic
ran all 33 admitted cases with the temporary factory entry:

```text
PARITY unit=phone-calls score=0.61 passed=20 total=33 failed=13 errors=0 unexplained=3 cost_over=13 rules_uncovered=0 stale=0 executed=33 comparisons=271 python=e0f8225cff5a harness=0029e1218112
```

The existing `validation-message` rule covers the echoed input and message on three
422 cases. Status, location and error type still match exactly. The remaining response
difference is the existing D5 departure. The 13 cost failures each measured one or two
additional Firestore reads. No departure was accepted via `expect_go`.

Comparator self-test (`make parity-selftest UNIT=phone-calls`):

```text
SELFTEST unit=phone-calls mutations=8 cases=35 applied=143 detected=143 missed=0
```

The full-corpus baseline has not reached 1.00, so the Go mutation suite remains pending.

## Corpus

The 80 synthetic fixtures cover the routes and rules below. The runner requires at least
25 recorded cases and refuses replay if any checked-in fixture has an empty outcome.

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

## Designed costs and prior signature mutation

See [DESIGN.md](DESIGN.md) for per-route Firestore and provider costs. Go reads the
operator override within each fenced request. Python caches it for 60 seconds. Go also
avoids a second caller ID lookup on check (P5) and a second validation call on retry (D7).

The original draft killed both manual signature mutants with Go tests. Removing
the route check failed the signed callback handler and store tests. Making the Twilio
adapter accept every signature failed its validator test.
