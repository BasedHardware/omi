DESIGN: Port the six phone-call routes (verify a number, poll the verification, list, remove, mint a call token, answer Twilio's TwiML callback) to one `apix` unit whose paid Twilio call is made once per operation, behind an intent row written before the call.

Python read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551` (the brief was written at `325ade58b06`; the six routes and their helpers are unchanged between the two for every line cited here).

Unit `phone-calls`, lane `gp-20-phonecalls`. Contracts: `go-port-swarm/contracts.md` in the knowledge base.

## Python behaviour being replaced

Router `backend/routers/phone_calls.py`, mounted on the main API (`backend/app_roles.py:279`). All six routes are on the legacy-missing baseline (`backend/route_policy_legacy_missing_routes.txt:38,174,398-401`), so every policy below is **first stated in Go**.

| Route | Python | What it does |
| --- | --- | --- |
| `POST /v1/phone/numbers/verify` | `routers/phone_calls.py:112-160` | Access gate; strip and match E.164 (`:120-122`, 400); 409 when the owner already has the number (`:125-127`); ask Twilio to place a validation call (`utils/twilio_service.py:90-111`) and then record who asked (`:131`, `database/phone_calls.py:141-153`); Twilio error 21450 becomes one of two 409s after a caller-id lookup (`:136-149`); anything else is 500 (`:154,160`). Answers `verification_sid`, `phone_number`, `validation_code`, `status: "pending"`. |
| `POST /v1/phone/numbers/verify/check` | `:163-205` | Access gate; an existing record answers `verified: true` with its id (`:176-178`); otherwise the pending row must name this user and be younger than 300 s (`:181-183`, `database/phone_calls.py:138,156-187`); Twilio is asked whether the number is a verified caller id (`:185`), then asked again for its sid and friendly name (`:190`); a record is written with a new UUID (`:193-202`) and the pending row deleted (`:203`). |
| `GET /v1/phone/numbers` | `:208-213` | Access gate; every record of the owner, decrypted (`database/phone_calls.py:59-69`). |
| `DELETE /v1/phone/numbers/{phone_number_id}` | `:216-230` | Access gate; 404 when absent; delete the caller id at Twilio when the record has a sid, 503 when that fails (`:225-227`, `utils/twilio_service.py:151-179`, where 404 or code 20404 counts as deleted); delete the record. |
| `POST /v1/phone/token` | `:238-252` | Access gate; 400 without a number; a Twilio access token (HS256 JWT, voice grant for the TwiML app, identity = uid, one hour: `utils/twilio_service.py:53-87`). |
| `POST /v1/phone/twiml` | `:260-364` | No user credentials. Verifies `X-Twilio-Signature` over `BASE_API_URL` + path and the form fields (`:269-280`, `utils/twilio_service.py:244-259`), 403 otherwise. Then answers TwiML: a `<Say>` for each refusal (no destination `:293`, no caller id `:309`, bad destination `:319`, quota `:327,352`, destination not on the plan `:330-334`, caller id not verified at Twilio `:337-345`) or `<Dial callerId=… timeLimit=…><Number>` (`:356-364`). A free-plan call reserves one monthly slot first (`:350-354`). |

Access gate (`utils/phone_calls.py:187-209`): the user's valid subscription decides the phone-call profile, `free` or `paid` (`database/phone_call_config.py:91-103`); the profile's catalog defaults (`backend/config/plan_catalog.json:43-62`: free = 0 calls a month and 300 s a call, paid = unlimited) are overlaid by the Firestore document `phone_call_config/default` (`database/phone_call_config.py:78-88,106-120,194-201`); the month's use is a Redis counter (`database/phone_call_usage.py:39-53`). No access is 403 `Phone calls require a paid subscription` when the free limit is 0 or less, else 402 with `{error, monthly_limit, monthly_used, reset_at}`.

Stored shape, `users/{uid}/phone_numbers/{id}` (`routers/phone_calls.py:194-201`, `database/phone_calls.py:23-56`): `id`, `phone_number`, `friendly_name`, `twilio_sid`, `verified_at` (ISO-8601 string), `is_primary`, `data_protection_level`, and for the `enhanced` level `phone_number_hash` (hex SHA-256 of the number) with `phone_number` sealed by `utils/encryption.py:51-70`. The level is the owner's (`database/helpers.py:29-118`: Redis `user:{uid}:data_protection_level`, else `users/{uid}.data_protection_level`, default `enhanced`). Only the exact level `enhanced` seals (`database/phone_calls.py:26,40`).

Pending row, `pending_verifications/{sha256(number)}` (`database/phone_calls.py:141-193`): `uid`, `phone_number_hash`, `created_at` (ISO-8601 string).

Rate limits: `phone_verify` 5 per hour and `phone_verify_check` 30 per minute (`routers/phone_calls.py:116,168`), through `rate_limit_custom` (`utils/other/endpoints.py:700-739`).

Production configuration: the deploy workflows pass `TWILIO_ACCOUNT_SID`, `TWILIO_API_KEY_SID` and `TWILIO_TWIML_APP_SID` as variables (`.github/workflows/gcp_backend.yml:246-248`). I did not read any secret, the production value of `BASE_API_URL` for this service, the live `phone_call_config/default` document, or which Twilio error codes production actually returns. The meaning of error 21450 is taken from the Python comment at `routers/phone_calls.py:134-135`; it was not confirmed with Twilio.

## Subtract first: not ported

| Python | Why not | Evidence |
| --- | --- | --- |
| `utils/twilio_service.py:209-211` `delete_user_caller_ids`, `:225-241` `list_caller_ids` | no caller | `git grep` at the commit: no importer outside the module and its tests |
| `utils/twilio_service.py:214-222` `delete_user_caller_ids_strict` | belongs to account deletion (`services/users/account_deletion.py:518`), not to a route of this unit | it is that service's only use; the adapter here exports the provider call it needs |
| `database/phone_call_usage.py:80-87` `increment_current_month` | no caller | superseded by `reserve_current_month_slot` (`utils/phone_calls.py:174`) |
| `utils/phone_calls.py:73-83` `country_from_e164`, `database/phone_call_config.py:237-242` `get_free_plan_config`, `get_paid_plan_config` | no caller | `git grep` |
| `database/phone_call_config.py:137-191` overlay telemetry and its 60 s process map | observability of an operator override, not route behaviour | the route result does not depend on it |
| Multipart form parsing on the TwiML route (`routers/phone_calls.py:276`, `utils/multipart.py:169-183`) | Twilio posts `application/x-www-form-urlencoded`; the multipart branch serves no caller | the route has one caller, Twilio |
| `bodySHA256` branch of the signature check (Twilio SDK `request_validator.py`) | only for JSON bodies with a signed query; this route's URL has no query | `routers/phone_calls.py:272-275` |
| The user's quota on the profile screen (`routers/users.py:1835`) | another unit's route; it reuses the same rules | — |
| `routers/mcp.py:354` reading phone numbers for the MCP profile | another unit; it may reuse this unit's adapter | — |

## Reads

| What | Where | Route |
| --- | --- | --- |
| `account_deletions/{uid}` | every fenced transaction | all |
| `phone_call_config/default` | read inside the owner's fenced read | all |
| `users/{uid}/phone_numbers/*` (one projected scan, at most 500) | fenced read or write | all but remove |
| `users/{uid}/phone_numbers/{id}` | fenced read | remove |
| `pending_verifications/{sha256(number)}` | fenced read or write | verify, check |
| `users/{uid}` (`data_protection_level` only) | the transaction that writes a record | check |
| Redis `phone_call_usage:{uid}:{YYYY-MM}` | `GET` | all |
| Redis `phone_call_twiml:{CallSid}` | `GET` after a lost `SET NX` | twiml |
| The user's valid plan | port `Entitlements` (another unit's) | all |
| Twilio `GET /2010-04-01/Accounts/{sid}/OutgoingCallerIds.json?PhoneNumber=` | adapter `twilio` | verify (after 21450), check, twiml |

## Writes

| What | When |
| --- | --- |
| `pending_verifications/{hash}` set (intent), updated (placed), deleted (withdrawn, expired, consumed) | verify, check |
| `users/{uid}/phone_numbers/{id}` created | check |
| `users/{uid}/phone_numbers/{id}` deleted | remove |
| Redis `phone_call_usage:{uid}:{YYYY-MM}` `INCR`, `EXPIRE` 40 days, `DECR` on refusal | twiml, free plan only |
| Redis `phone_call_twiml:{CallSid}` `SET NX EX 3600` | twiml, free plan only |
| Twilio `POST …/OutgoingCallerIds.json` (`PhoneNumber`, `FriendlyName`): Twilio places a phone call | verify |
| Twilio `DELETE …/OutgoingCallerIds/{sid}.json` | remove; check when the record write is refused for a deleting owner |
| The TwiML `<Dial>` answer: Twilio places a PSTN call billed per minute | twiml |

## Cost per unit

Firestore reads count the marker read of each fenced transaction. `N` is the owner's number count (0 to 3 in practice).

| Route | Python today | Go |
| --- | --- | --- |
| every user route, gate | subscription read (its own cache), config 1 read per 60 s per process, 1 Redis `GET` | port call, 2 reads (marker, config), 1 Redis `GET` |
| verify | 2 queries, 1 write, **1 paid validation call** per request, repeated on every client retry | 1 transaction (marker, scan, pending) + 1 write; **1 paid call per operation**; a retry with the same `Idempotency-Key` makes none; + 1 transaction and write to record the result |
| check, while waiting | 2 queries, 1 read | 1 read-only transaction (marker, scan, pending) |
| check, verified | + 2 Twilio lookups, 1 scan, 2 writes | + **1** Twilio lookup, 1 transaction (marker, pending, scan, owner) with 2 writes |
| list | N reads | marker + max(1, N) |
| remove | 1 read, 1 Twilio delete, 1 delete | 2 marker reads, 1 read, 1 Twilio delete, 1 delete |
| token | 1 to 1+N reads | marker + max(1, N) |
| twiml | 1 to 1+N reads, 2 subscription reads, 1 Twilio lookup, 2 to 3 Redis commands | marker + max(1, N), marker + config, 1 port call, 1 Twilio lookup, 1 `GET` + (`SET NX`, `INCR`, `EXPIRE`) |

Paid calls: a validation call is one outbound voice call from Twilio to the number; a dialled call is billed per minute until `timeLimit`. Neither price was fetched.

**The production number that would prove it:** `omi_api_requests_total{unit="phone-calls",route="/v1/phone/numbers/verify"}` against the Twilio usage record count for validation calls over the same window: they must be equal after cutover, where today retries make Twilio's count the larger. For the extra config read: requests per day on `/v1/phone/*`.

## Implicit state

| State | Python | Go |
| --- | --- | --- |
| Who may complete a verification | the pending row's `uid`, written after Twilio accepted | the same row; while the call is not yet accepted it carries `claimant` and no `uid`, so neither runtime reads it as a claim |
| Pending TTL, 300 s | computed on read from `created_at`; an expired row is deleted by whoever reads it | the same rule as a pure function of the row and `now`; the same delete |
| Attempt counters for the code | none here: Twilio's validation call owns the code entry | none; named so nobody assumes one exists |
| Rate of validation calls | 5 an hour (`routers/phone_calls.py:116`, `utils/other/endpoints.py:686-739`) | a declared policy on the shared limiter: 5 an hour per account, refusing when the limiter is unreachable (departure P1) |
| Rate of polls | 30 a minute, same mechanism | declared policy, 30 a minute per account, allowing when the limiter is unreachable |
| Access-token lifetime | default argument `ttl=3600` | constant `rules.TokenTTL`, in the response and the JWT `exp` |
| Free-plan monthly use | Redis only, 40-day TTL, fail-open on a Redis error | the same key, TTL and fail-open posture, stated in `rules` as the outage value; it is a counter, not a record of money |
| Reservation per call | none: each TwiML request increments | Redis `phone_call_twiml:{CallSid}`, value `reserved` or `refused`, one hour (departure P3) |
| `phone_call_config` process cache, 60 s | `database/phone_call_config.py:47-48,86-88` | none: read in the request's fenced read |
| Protection-level Redis cache | `database/helpers.py:86-94`, no expiry | not used: the level is read from `users/{uid}` in the transaction that seals |
| Derived-key cache | `utils/encryption.py:21` | none: `platform/crypt` derives per call |
| Twilio client and credentials | module globals read at import (`utils/twilio_service.py:34-50`) | typed config read once in the mount file through `b.Env`; a missing key fails the mount |
| Executor hops in the TwiML handler | `run_blocking` on two executors (`routers/phone_calls.py:305,326,337,351`); nothing outlives the request | port calls on the request's context; nothing outlives the request |
| Signed URL | `BASE_API_URL` if set, else the request's own URL (`:271-275`) | `BASE_API_URL` is required; the unit never sees the request URL |
| Write order in check | record, then pending delete, as two writes | one transaction |
| Document ids | `uuid.uuid4()` | an injected id source; UUIDv4 in production |

## Crash and race table

| Point | Durable | Who finishes | A retry sees | A concurrent account deletion sees |
| --- | --- | --- | --- | --- |
| verify: after the intent row, before the Twilio call | intent row (`claimant`, `operation`, no `uid`) | nobody needs to: no call was placed | same key: the row with its operation and no result, so 409 "in progress" and no call until the TTL; a new key: a new intent and one call | an intent row naming the uid (see Gaps) and no Twilio resource |
| verify: Twilio accepted, process died before the result was recorded | intent row; Twilio is calling the number | the call ends by itself: the code was only in the lost response, so the number cannot become verified from it | same key: 409 "in progress", **no second call**. The absence of a result is never read as "no call was placed". Twilio offers no lookup of a validation request by our id, so the row is held until its TTL and then replaced | as above |
| verify: Twilio answered 21450 or another 4xx | the intent row is withdrawn if it is still this operation's | the request | a fresh decision | nothing of ours |
| verify: Twilio timed out or answered 5xx | the intent row stays | the TTL | same key: 409 and no call; a new key spends a second call, bounded by P1 | as the first row |
| verify by B while A's claim is live | A's row | A | B is refused 409 without a Twilio call (P2) | — |
| check called twice concurrently | both transactions read the pending row; the first commit deletes it and Firestore retries the second | the second, retried, finds the record and answers its id | one record, one primary | the fenced write is refused; see next row |
| check: Twilio says verified, the record write is refused because the owner is being deleted | a caller id at Twilio and no record | the handler deletes the caller id at Twilio before answering the gate response; if that delete fails the caller id is orphaned (see Gaps) | the gate response | no record to release; the orphan is the named gap |
| check: process died between Twilio's answer and the record write | pending row | the next poll within the TTL writes the record | `verified: true` | pending row only |
| claimant stops polling and returns after the TTL | a caller id at Twilio, no record, an expired pending row | nobody in Python or in this draft (see Gaps) | verify answers 409 "already registered" | no record to release |
| remove: Twilio deleted, process died before the record delete | the record | the retry: Twilio answers 404, which counts as deleted, then the record goes | success | the deletion service's own release also treats 404 as deleted |
| remove while a call is active | — | Twilio keeps the call in progress (not confirmed with Twilio); the next TwiML request finds no verified caller id and refuses | — | — |
| twiml arrives before check finished writing | no record yet | — | `<Say>` no verified caller id; Twilio dials nothing | — |
| twiml delivered twice for one call (Twilio retry, or a replay of a signed request) | `phone_call_twiml:{CallSid}` | — | the second answer reserves nothing (P3); Twilio places one call per CallSid whatever we answer | — |
| twiml with a signature that does not verify | nothing | — | 403, reason `signature_invalid`, nothing read or written | — |
| twiml: slot reserved, process died before the answer | counter is one higher | nobody; one free slot is lost, never an unpaid call gained | the retry for the same CallSid does not reserve again | — |
| twiml: `CallSid` marked, process died before the counter moved | the mark, value `reserved`; counter unchanged | nobody; that one call is dialled on the retry without being counted. The order is mark then count because the other order counts a retried call twice | the retry holds the slot and dials | — |
| twiml for an owner being deleted | — | — | the shell's gate response; nothing dialled (D1) | — |
| account deletion with an owned number | records with `twilio_sid` | Python's deletion service releases every caller id before it wipes the subcollection (`services/users/account_deletion.py:515-518`) | — | — |

### Gaps this draft names and does not close

- A caller id that Twilio holds with no record of ours (claimant never polled after the TTL; or the release after a refused write failed) is found only by comparing Twilio's list with the records. Neither runtime has that sweep. It needs a job kind, which is outside an API unit.
- `pending_verifications` rows are keyed by the number's hash and carry a uid. The account-deletion unit must delete rows where `uid` or `claimant` is the owner; `phonecallstore` is where that query belongs when that unit is ported.
- The account-deletion unit must call the provider release for every record before deleting `phone_numbers`, as Python does. This unit exports the provider call and the listing; it does not own the deletion flow.

## Departures from Python

Shared departures of contracts §11 that this unit instantiates, then its own.

| Id | Python | Go | Why | Oracle case |
| --- | --- | --- | --- | --- |
| D1 | The four mutating routes pass the HTTP gate through `get_current_user_uid`; the TwiML route has no gate (`routers/phone_calls.py:260-261`) | every read and write is fenced; the TwiML route's principal is the signed caller, so it is gated too | an account being deleted places no call and gains no record | `phone-calls-d1-check-while-deleting`, `phone-calls-d1-twiml-while-deleting` |
| D5 | a sealed number that does not open is returned as it is stored (`utils/encryption.py:93-98`) | 500, reason `decrypt_failed`; no response or TwiML carries the stored value | no ciphertext as text, and no call with an unreadable caller id | `phone-calls-d5-list-unreadable`, `phone-calls-d5-twiml-unreadable` |
| D6 | uid and redacted numbers are logged (`:251,289,338`) | the shell's one log line | — | shared |
| D7 | every request places a validation call (`:130`) | one call per `call.Operation("validate")`; the intent row is written first; a retry with the same `Idempotency-Key` replays the recorded result or, with no result, is held | a retried request is charged once | `phone-calls-d7-verify-retry-same-key`, `phone-calls-d7-verify-retry-no-result` |
| D9 | the list is unbounded | one page of 500; a page that comes back full is refused 500, reason `numbers_overflow`, so an owner is served at most 499 records | bounded reads, and never a list cut short | Go test only (`TestAListThatFillsThePageIsRefusedNotCutShort`): the corpus would need 500 documents |
| D10 | Twilio settings are module globals; a missing one is a 500 at request time (`utils/twilio_service.py:47,64-67`) | read once at mount; a missing key fails the mount | — | shared |
| P1 | `routers/phone_calls.py:116,168`, `utils/other/endpoints.py:700-739` | declared `RateLimit{Name: "phone_verify", Subject: uid, 5 per hour, Outage: refuse}` on the shared limiter; `phone_verify_check` likewise with `Outage: allow` | the bound on a paid call is a declared policy on the limiter every other route uses | Go test only (`TestRoutesAreThePythonRoutesEachWithAFullPolicy`): a case is one request, and the sixth request needs the shell's limiter state |
| P2 | `routers/phone_calls.py:130-131` | a verify for a number with another user's unexpired row is refused 409 with the "already in progress" detail and makes no Twilio call | one live claim per number; no second paid call | `phone-calls-p2-verify-other-claim-live` |
| P3 | every TwiML request for a free plan increments the month's counter (`:350-351`) | one reservation per `CallSid`; a repeat answers as the first did, and a call that holds a slot is dialled even when the month has since been used up (`Usage.Holds`) | Twilio's retry does not spend a second slot or turn a placed call away | `phone-calls-p3-twiml-repeated-callsid` |
| P4 | `routers/phone_calls.py:197` | `friendly_name` is stored `null` for an owner at the `enhanced` level | the response's `phone_number` already names the number | `phone-calls-p4-check-enhanced-friendly-name` |
| P5 | check asks Twilio twice for the same list (`:185,190`) | once | one outbound call fewer; the answer cannot change between the two | `phone-calls-check-verified-standard` (the `effects` differ) |
| P6 | the pending row is written after Twilio accepted, and check then writes the record and deletes the row in two steps | the row is written before the call and the record and row change in one transaction | the paid call has a durable identity before it is made; two concurrent polls make one record | `phone-calls-d7-verify-retry-same-key`; Go test `TestTwoConcurrentPollsMakeOneRecord` |
| P7 | the form may be multipart (`:276`) | `application/x-www-form-urlencoded` only; any other body cannot carry a valid signature and is 403 | one bounded parser | `phone-calls-twiml-multipart-refused` |
| P8 | a stored override of the wrong type fails inside the comparison as an unlabelled 500 (`utils/phone_calls.py:122-124`) | 500, reason `config_malformed`; an override number must be a whole number or null | a closed reason | Go test only (`TestEffectiveRefusesAnOverrideOfTheWrongType`): the result is the same status |

Not departures: paths, methods, statuses, `detail` strings, the TwiML text byte for byte, the access-token claims byte for byte for a given clock, field names of both stored documents, the Redis counter key and TTL, and its fail-open reads.

## Decision

Two shapes were considered.

**A (chosen): the family orders the custody steps; three adapters each do one thing.** `internal/api/phonecalls` holds the handlers and `rules/`; ports `Numbers` and `Claims` (Firestore, `phonecallstore`), `Provider` and `Signer` (Twilio, `twilio`), `Usage` (Redis, `phonecallstore`), `Entitlements` (the billing unit's). A verify is three visible steps in the handler: `Claims.Begin` (intent), `Provider.StartValidation` (paid), `Claims.Placed` (result).

**B: one `Verification` port whose adapter talks to Firestore and Twilio.** Fewer ports, but an adapter may not import another adapter, the order intent → call → record would be hidden from the family's tests, and the crash table above could not be read off the handler.

```
internal/api/phonecalls/
  unit.go routes.go ports.go handlers.go twiml.go wire.go types.go reasons.go README.md
  rules/   access.go (quota, refusal)  number.go (strip, E.164, clean, countries)
           claim.go (intent, TTL, replay)  record.go (primary, level, friendly name)
           twiml.go (the document)  time.go (Python's isoformat, month bucket)
internal/adapters/phonecallstore/   numbers.go claims.go config.go usage.go plans.go
internal/adapters/twilio/           client.go (REST)  signature.go  token.go
```

Types: `rules.Quota`, `rules.Claim`, `rules.Decision` (closed: `Start`, `Replay`, `Held`, `Already`), `rules.Standing` (closed: `Mine`, `NotMine`, `Expired`), `rules.Level` (`standard`, `enhanced`, other-as-stored), `phonecalls.Number`.

The TwiML route is `AuthSignedToken`: `Route.Verify` checks the signature and names the tenant from the form's `From`. The shell's `SignedVerifier` receives no body today, and Twilio signs the body, so the route cannot mount until the shell passes it (`requests/apix-signed-body-and-raw-output.md`); until then `Verify` refuses every request, which is the safe direction. The answer is XML, which `apix.Output.Body` cannot carry, so it is written through `Output.Stream` (same request).

Twilio's REST API takes form bodies and answers 201 and 204; `platform/httpx` sends JSON and treats only 200 as success. The adapter therefore uses `net/http` with an injected client, as `devwebhook` does, with the same properties (no redirects, bounded bodies, a typed fault with no remote text, no retries), and dials through `safehttp.PublicDial` in production (`requests/httpx-form-bodies.md`).

`Entitlements` is not implemented here: resolving a valid subscription (provisioning, promotions, the plan catalog) is the billing unit's rule, and a second copy in this unit would decide who gets a paid feature. `phonecallstore.UnportedPlans` refuses with reason `plans_unported` until that adapter exists (`requests/entitlements-port.md`).

ETA: 6 hours.
