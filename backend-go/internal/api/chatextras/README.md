# Chat extras

Nine owner-only routes remain dark. Realtime mounts two separate routes. TestValidation,
TestBuildIdentification, TestJournalSchemas, TestPrice and TestFrameBoundaries cover pure
request decisions. Live route tests live alongside the Firestore and Redis adapter.
See docs/ports/chatextras/DESIGN.md for mounted desktop routes and effects.

## desktop-realtime

Use a full server with activity hooks, customer Firestore in the same project,
the usage-quota reader's supported plan sources and the batch admission lane
disabled as at this revision. Recheck before enabling shared budgets or legacy
overlays. Both operations read quota even with BYOK. The provider keys are
OPENAI_API_KEY and GEMINI_API_KEY. Missing keys disable the corresponding mint.
Use a separate process from the public desktop unit. Provider replies and
requests are bounded at 1 MiB. Counters must fit signed 64-bit integers.

From backend, regenerate with
`../backend-go/scripts/with-firestore.sh ../backend-go/scripts/with-redis.sh env PYTHONPATH=../backend-go .venv/bin/python ../backend-go/internal/api/chatextras/testdata/record_realtime.py`.
TestDesktopRealtime in cmd/apidreplay checks both providers on loopback and
compares Redis limits (360 session requests per UID per hour, fail closed), the user, session, daily usage and deduplication documents. A missing
subscription admits at the Free quota but writes no plan attribution.

## desktop-chat

Keep BYOK traffic on Python. For gateway mode use OMI_LLM_GATEWAY_FEATURE_MODE=gateway,
OMI_LLM_GATEWAY_ALLOW_PROD_FEATURE_MODE=true, OMI_LLM_CHAT_AGENT_ROUTE=gateway,
OMI_LLM_GATEWAY_URL and OMI_LLM_GATEWAY_SERVICE_TOKEN (legacy LLM_GATEWAY_SERVICE_TOKEN).
The client uses the Python defaults of 24 concurrent calls, two transport
failures and 30 seconds of cooldown. Requests, JSON responses and unparsed
stream frames are bounded at 16 MiB. The same admission restrictions as
desktop-realtime apply. Use Redis for the per-minute limit. Each successful
question and each token report read the daily usage document inside a
deletion fence before updating it. Python uses field increments there.
Grant user reads, quota event creation and daily usage writes. Search
eligibility also reads the user's assistant settings.

Run from backend and then backend-go.

```sh
../backend-go/scripts/with-firestore.sh ../backend-go/scripts/with-redis.sh env PYTHONPATH=../backend-go .venv/bin/python ../backend-go/internal/api/chatextras/testdata/record_chat.py
cd ../backend-go
./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race ./cmd/apidreplay -run TestDesktopChat
```

The direct route uses ANTHROPIC_API_KEY with generated compute admission off.
The pin accepts direct, off, 0, false and no. An absent pin inherits feature
mode. Run in a separate process from the public desktop unit. The direct
client retries once, with a fixed 500 ms default delay in place of SDK jitter,
and bounds each call at 120 seconds including the stream. The shell also
bounds the full request at two minutes. Disconnected streams do not schedule
detached usage writes. Recheck before rollout where partial usage is billed.

The recording interns identical upstream calls, responses and state before
gzip compression. The loopback gateway checks translated JSON and headers.
TestDesktopChat checks provider calls, response bodies, SSE bytes,
Redis deltas, activity, quota events and usage documents.

## desktop-gemini

The two desktop proxy paths share the managed gateway URL and service token
above. Keep BYOK, automatic Vertex discovery, reservation overrides, mixed
Stripe ladder pricing, funded admission, alternate pro gates and separate
customer projects on Python. The unit requires an existing OMI_VERTEX_PT_MODEL
pin for gemini-2.5-flash or gemini-3.8-flash. A pin suppresses probes in the
Python reservation tracker. Share its Redis database, project and target
location. The Go reader recomputes state on every reserved request without
the one-second local snapshot. It preserves the two-day Redis TTL on an
unchanged document. The HTTP client allows 75 seconds including body reads.
The shell owns upload limits and cancellation. Test the timeout envelope and
disconnected streams before rollout.

Generation may provision a default subscription or migrate a legacy free
plan. Keep the account fence and privacy invalidation enabled. Plan checks
read the account under the fence. A screen-task cache miss adds a fenced
limit-one query on action_items.completed. A query-only embedding normally
skips the account lookup. Documents and local embedding requests check
vector entitlement, including both checks if both apply. Keep the catalog
and active legacy price bindings aligned.

Run from backend and then backend-go.

```sh
../backend-go/scripts/with-firestore.sh ../backend-go/scripts/with-redis.sh env PYTHONPATH=../backend-go .venv/bin/python ../backend-go/internal/api/chatextras/testdata/record_gemini.py
cd ../backend-go
./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race ./cmd/apidreplay -run TestDesktopGemini
```
