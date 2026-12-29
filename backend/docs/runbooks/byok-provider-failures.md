# BYOK provider failures: what they look like in logs

A BYOK (bring-your-own-key) user's own provider account running out of credit,
hitting its usage limits, carrying a rejected key, or lacking a servable endpoint is **user account state,
not an Omi server fault**. Every conversation-processing boundary answers these
as a typed 429 (`code: byok_quota` / `byok_rate_limit` / `byok_invalid_key` / `byok_route_unavailable`)
instead of the generic 500, and logs them at **WARNING**, never ERROR.

## Log shape

One structured line per failure, no traceback, no uid/key material beyond what
neighbouring lines already carry:

```
byok provider failure is user account state, not a server fault: byok=true failure_class=byok_quota provider=anthropic route=conversation_processing
```

- `failure_class` — `byok_quota` (credit/usage-limit/insufficient-quota, incl.
  Anthropic 400 "credit balance is too low" / "reached your specified API usage
  limits", OpenRouter 402 `openrouter_credits` and 403 `openrouter_key_limit`,
  OpenAI 429 `insufficient_quota`),
  `byok_rate_limit` (the account's own rate limits, incl. OpenRouter 402
  `openrouter_in_flight_budget` and 429 `requester_rates` / `free-tier_rates` /
  `provider_rates`), `byok_invalid_key` (rejected key, incl. the gateway's
  `byok_auth`, Gemini 403 free-tier unavailable, and other recognized OpenRouter
  account restrictions), or `byok_route_unavailable` (OpenRouter account policy
  or BYOK capacity excludes every endpoint).
- `provider` — `anthropic`, `gemini`, `openai`, `openrouter`, or `gateway` (the failure
  was classified by the Omi gateway's own failure-class envelope).
- `route` — where the boundary saw it: `conversation_processing`,
  `conversation_processing/app_result`, `conversation_topic` (provisional title
  generation), `llm/<feature>` (LangChain error callback), `background_task/<name>`
  (executor failure funnel).

These are classified **only when the failing request ran on the user's own
validated key**. The same provider error on Omi's server-paid key stays a loud
ERROR and a generic 500 — that is a real server fault.

## Cloud Logging filter

Exclude them from severity>=ERROR investigations:

```
severity>=ERROR AND NOT textPayload:"byok=true"
```

(Backend serves in text mode today; once `OMI_LOG_FORMAT=json` is enabled for a
service, use `NOT jsonPayload.message:"byok=true"` there.)

For SCA-5512, count typed responses over the 24 hours after the fix starts serving.
Filter Cloud Logging to the serving backend and to
`textPayload=~"failure_class=byok_route_unavailable provider=openrouter route=conversation_processing$"`.
This counts boundary responses and excludes the provider callback's `route=llm/…` entries.
Compare with Error Reporting group `CLvrkayEu_qnKA` and the count of generic
processing 500s from `_get_structured` in the same window.

Set `OMI_BYOK_ROUTE_TYPED_ERRORS=0` to restore the existing OpenRouter account
restriction mapping. Recognized account restrictions still return a typed 429.
Other terminal route exclusions return the generic 500. Notes can still recover
through their one-shot reroute.

## Uploaded transcripts without notes

`POST /v1/conversations/from-segments` with own keys runs the notes in the request. When the provider refuses the
key, also after the response wait has ended, the route:

1. shows the conversation with its text: `completed`, the first words as title, no summary, and the reason in
   `own_key_refusal`. `terminal_no_derived_effects` keeps memories, tasks, notifications, merges and server summary
   repair away from it, and `POST /v1/conversations/merge` refuses it. Lists keep that title. The neutral "Recording · time" title would also hide the card on Home,
   which takes such a row without a coming summary for noise;
2. pauses the account (`database/own_key_pause.py`). Uploads that arrive meanwhile are shown the same way without a run.
   All of them are answered with the same typed 429, plus `Retry-After`, so the client keeps its copy and sends again;
3. lets one upload try after 1, 2, 4 … 60 minutes. Notes written ends the pause, and so do different keys. A discard
   does not, because it can be decided without the provider.

The notes come with a later upload of the same transcript, on the same conversation, which stays readable meanwhile.
Nothing queues a job for them. A repeat or a "Generate Summary" without the person's keys gets the typed 429 until seven
days after the last signal from the person's computer (`byok.last_seen_at` on the user). After that it is an ordinary Omi
account: the request runs on Omi's keys, within the limits of its Omi plan.

If the person deletes the recording while the provider refuses the key, the row is removed and the answer is `deleted`.

The pause is one Redis record per account that expires after seven days. Its key fingerprint includes the account, so
two people with the same keys have different ones. Without Redis every upload runs, as before.
To end a pause by hand, delete `own_key_pause:v1:<uid>`.

## Metrics

`omi_capture_finalization_failures_total{reason="byok_provider"}` carries these
failures separately from `reason="provider"`/"processing"; dashboards and alerts
on server-fault counts should exclude that reason.

## Where the classifier lives

`utils/llm/gateway_error_contract.py` — `classify_byok_provider_failure` (the
single classifier) and `conversation_processing_http_exception` (the
conversation-processing composition boundary). New provider spellings are added
there, never as a parallel classifier.
