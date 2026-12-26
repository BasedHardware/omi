# Desktop chat, Gemini and realtime

The composition root registers desktop-chat, desktop-gemini and
desktop-realtime separately. The older nine-route Unit constructor is used
only by package tests. The desktop units require authenticated owner
admission, activity hooks and the deletion gate.

* POST /v2/chat/completions checks quota and Redis admission before the
  managed gateway or direct provider call. A successful completion updates
  question and token usage. A stream may already have sent bytes when
  accounting fails.
* POST /v1/proxy/gemini/{path} and /v1/proxy/gemini-stream/{path} resolve
  the subscription, enforce the workload gate and consult the reservation
  state. Generation may provision the basic plan. Embedding skips provisioning.
* POST /v2/realtime/session checks the provider and quota, mints a session
  and stores its digest and expiry. POST /v2/realtime/usage deduplicates
  nonempty turn IDs and updates daily usage in the same transaction.

See internal/api/chatextras/README.md for supported provider configurations,
request limits and the Python recording commands. The replay tests compare
provider calls and persisted changes with local Firestore and Redis.

## Implicit state

Python request context supplies the authenticated account and provider
credentials. Go passes the account through apix.Call and constructs the
provider clients in apid. The clock determines the daily usage document
and the expiration time of a minted session. Redis holds admission windows
and the current reservation choice across requests.

## Crash and race table

| Interruption | Durable result |
| --- | --- |
| After Redis admission, before the provider | The attempt counts until the window expires. |
| After provider success, before Firestore commit | Provider work can persist without a local usage or session record. |
| Concurrent reports for the same nonempty turn ID | Firestore retries conflicting transactions and the existing receipt prevents a second increment. |
| Owner deletion during accounting | The transaction checks the deletion marker before writing. |
