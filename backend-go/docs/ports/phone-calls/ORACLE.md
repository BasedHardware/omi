# Phone calls parity

The Go parity factory mounts all six routes with the real Firestore adapter,
Redis counter, and Twilio client. Both runtimes use a local Twilio stub with
synthetic credentials. [Captain registration](requests/parityd-registration.md)

## Round 11 recording and replay

The 80 recorded outcomes use Python source commit
`e0f8225cff5ab0e60249b5b471bf5064a2af8f61`. Round 11 integration is
`f310f4d4638fcf73928501fa81200e942e4993c4`.
Two successful token cases await [recorder-side token redaction](requests/token-recording.md).

Apix passes the bounded form body to the TwiML signature verifier.
`entitlementstore.Plans` resolves plans from emulator data.
The signed dial uses a limit-one primary query and falls back to the first
legacy record. Two seeded D7 cases now exercise accepted and unresolved
operations on retry. Both were re-recorded with identical Python outcomes.
The Austria and Belgium cases record successful calls under their respective
country-only allowlists.

The checked-in replay still requires the
[Captain's expectations and sealed-field comparison](requests/round-11-go-expectations.md).
The proposed changes preserve deletion admission, protection of enhanced
records, verification intent custody, and the ceiling for each observed cost.

```text
PARITY unit=phone-calls score=0.59 passed=47 total=80 failed=33 errors=0 unexplained=76 cost_over=21 rules_uncovered=0 stale=0 executed=80 comparisons=760 python=e0f8225cff5a harness=150508ba082e
SELFTEST unit=phone-calls mutations=11 cases=83 applied=383 detected=383 missed=0
```

Round 11 initially replayed 46/78 with 22 cost overruns. The primary lookup
reduces ordinary reads in the two-number case from two to one. When the
caller has no numbers, the marked-primary and legacy queries together
match Python's two reads. Go's separate admission marker moves that case
over the Python budget.

## Verification

The checked-in mutation gate stops at the 33 failing baseline cases. A
scratch copy applied the 33 proposed expectations and compared freshly sealed
fields by digest after authenticated decryption. The diagnostic kept the Go
draft, all 80 recorded Python outcomes, and the seed-1 mutation plan.

```text
PARITY unit=phone-calls score=1.00 passed=80 total=80 failed=0 errors=0 unexplained=0 cost_over=0 rules_uncovered=0 stale=0 executed=80 comparisons=739 python=e0f8225cff5a harness=f3e94133adec mutants_killed=16/20
```

All 20 mutants built and no must-kill mutant survived. The Belgium case killed
the mutation that made the Austria prefix match all later destinations.
Module build, vet, architecture and lint passed with zero lint issues. The
phone-calls API, Firestore and Redis adapter, and Twilio client passed
`go test -race -count=1` with the emulators required. Lanecheck used the
Round 11 integration base and reported zero violations.

SECURITY-FINDING: count=0 (redacted — see private tracker SCA-8351)

## Corpus

The 80 recorded fixtures cover the routes and rules below. The runner requires at least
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
| `phone-calls.twiml` | 18 | dial for a paid and a free plan; identity with and without `client:`; no destination; no caller id; destination not E.164 or punctuated; primary among two |
| `phone-calls.signature` | 6 | valid; missing; wrong; valid for other fields; valid under another token; multipart |
| `phone-calls.access` | 12 | free plan off (catalog default), free plan with quota, quota used up, paid plan past its period end |
| `phone-calls.usage`, `phone-calls.destination` | 3, 4 | first call of the month, a counted call, allowed and refused destinations, Austrian and Belgian dial prefixes |
| `phone-calls.protected` | 7 | sealed number on list, check, verify and TwiML; friendly name |
| `phone-calls.number`, `phone-calls.validation`, `phone-calls.auth` | 5, 3, 1 | E.164 and cleaning; 422 location and type; no credentials |
| `D1` | 4 deletion cases | verify, check, remove and TwiML for an owner being deleted |
| `D5` | 2 | a sealed number that does not open, on list and on TwiML |
| `D7`, `P6` | 2 | the same `Idempotency-Key` again after a lost response, and after a crash before the answer was recorded |
| `P2`..`P5`, `P7` | 1 each | named in `DESIGN.md` "Departures from Python" |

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
