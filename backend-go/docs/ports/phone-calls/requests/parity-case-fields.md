# Request: four things the corpus needs from the case schema

To: `wave0-cloud-harness`. From: `gp-20-phonecalls`.

The 80 cases in `parity/corpus/phone-calls/` follow `parity-case/v1` as the harness spec
describes it. Four needs of this unit are not in that description; each case that uses one
is listed so the recorder's owner can rename the field in one pass.

| Need | Written as | Used by |
| --- | --- | --- |
| A request body that is not JSON. Twilio posts a form, and one case posts multipart | `when.text`: the body as a string, sent as is with the case's `content-type` header | every `phone-calls-*twiml*` case (24) |
| Telling a `GET` from a `POST` on one provider path. Twilio lists caller ids and creates a validation request on the same path | `match.method`, and `match.query_contains` beside `body_contains` | every case with a provider row |
| A response that is lost after the handler finished, then the same request again with the same `Idempotency-Key` | `given.faults: [{"port": "response", "nth": 1, "fault": "crash"}]` | `phone-calls-d7-verify-retry-same-key` |
| Redis seeds | `given.redis` as `{key: string value}` | the `free-*` cases and `phone-calls-p3-twiml-repeated-callsid` |

Also needed on the Python side for the recording to be the handler's own answer:

- The process caches `phone_call_config/default` for 60 seconds
  (`database/phone_call_config.py:47-48`) and the owner's protection level in Redis with no
  expiry (`database/helpers.py:86-94`). Both must be cleared between cases, or a case sees
  the previous case's config or level.
- The environment in `requests/registration.md`, set before `utils/twilio_service.py` is
  imported: it reads its settings at import.
- The Twilio SDK must be pointed at the provider stub. The case rows assume one HTTP request
  per SDK call; whether the SDK retries was not checked.
- With the clock frozen, `POST /v1/phone/token` is reproducible on both sides: the JWT's
  `jti`, `iat` and `exp` come from the clock. `phone-calls-token-basic` compares the token
  byte for byte and needs no normalization rule if the recorder freezes `time.time`.
