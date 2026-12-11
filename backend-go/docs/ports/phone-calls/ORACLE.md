# Phone calls parity

The Go parity factory mounts all six routes with the real Firestore adapter,
Redis counter, and Twilio client. Both runtimes use a local Twilio stub with
synthetic credentials. [Captain registration](requests/parityd-registration.md)

## Round 12 recording and replay

Integration commit `1961f51dd5922cf59c8846f17ddfb2c3e11849f0` supplies the
Captain's expectations for the 33 known differences and the sealed-field comparator.
The 82 recordings use Python source commit `e0f8225cff5ab0e60249b5b471bf5064a2af8f61`.
The [two restored token cases](requests/token-recording.md) cover a paid caller
and a free caller with quota. Each stores only the full JWT's SHA-256 and the
sorted header and claim names at `/body/access_token`.

```text
PARITY unit=phone-calls score=1.00 passed=82 total=82 failed=0 errors=0 unexplained=0 cost_over=0 rules_uncovered=0 stale=0 executed=82 comparisons=775 python=e0f8225cff5a harness=58981b0b233a
TOKEN-SELFTEST applied=8 detected=8 missed=0
SELFTEST unit=phone-calls mutations=11 cases=85 applied=385 detected=385 missed=0
```

The official dual-oracle gate (`make parity-mutate UNIT=phone-calls SEED=1`)
killed **17/20 mutants (85%)**. All 20 built, and all three must-kill mutants
were killed. The paid token case caught a change to the signer through the
JWT digest comparison.

Go build, vet, architecture, and lint passed with zero lint issues. The
phone-calls API, rules, Firestore and Redis adapter, and Twilio client passed
`go test -race -count=1` with local Firestore and Redis required. Lanecheck
reported zero violations against Round 12. A scan of the lane's files found
zero raw JWT literals.

SECURITY-FINDING: count=0 (redacted — see private tracker SCA-8351)

## Corpus

The 82 recorded fixtures cover the routes and rules below. The runner requires at least
25 recorded cases and refuses replay if any checked-in fixture has an empty outcome.

| Rule id | Cases | What it covers |
| --- | --- | --- |
| `phone-calls.verify` | 12 | start a validation; number trimmed; not E.164; already verified (plain and protected owner); own and another user's expired claim |
| `phone-calls.provider` | 7 | Twilio answers 21450 with and without a caller id on file, 5xx on validate, 5xx on lookup, 404 and 5xx on delete, caller id gone at dial time |
| `phone-calls.check` | 13 | verified and recorded; second number is not primary; not yet entered; already stored; no claim; another user's claim |
| `phone-calls.claim` | 9 | claim age 300 s and 301 s; a `created_at` that is not a time; one without a zone |
| `phone-calls.list`, `phone-calls.tenant` | 5, 2 | empty, two records, protected owner; another owner's records are neither listed nor removable |
| `phone-calls.remove` | 6 | with and without a Twilio id; missing; Twilio already gone; Twilio refuses |
| `phone-calls.token` | 3 | paid and free-with-quota token issuance, and a request without a verified number |
| `phone-calls.twiml` | 18 | dial for a paid and a free plan; identity with and without `client:`; no destination; no caller id; destination not E.164 or punctuated; primary among two |
| `phone-calls.signature` | 6 | valid; missing; wrong; valid for other fields; valid under another token; multipart |
| `phone-calls.access` | 13 | free plan off (catalog default), free plan with quota, quota used up, paid plan past its period end |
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
