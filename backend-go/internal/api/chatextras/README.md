# Chat extras

Dark owner-only HTTP unit. TestRegistration checks the eleven policies. TestValidation,
TestBuildIdentification, TestJournalSchemas, TestPrice and TestFrameBoundaries cover pure
request decisions. Live route tests live alongside the Firestore and Redis adapter.
See docs/ports/chatextras/DESIGN.md for the effect and retry contracts.

## Desktop realtime usage

Only POST /v2/realtime/usage is registered under desktop-realtime in full
mode. Session minting stays on Python until the gateway supports it.
Use the customer Firestore project with the catalog quota defaults,
generated compute admission off and legacy chat limit overrides unset.
Grant marker and subscription reads, daily llm_usage reads and merges,
chat_quota_events reads and creates, and the usual auth activity grants.
No provider credential, SQL access or custom index is needed.

TestDesktopRealtimeUsage compares 66 Python cases. With one usage day or
none, both implementations normally read five documents for a keyed turn,
four for a legacy report and three at quota. Another usage day adds one.
Go attributes cost from the original subscription projection, then spends
one read on the deletion fence at commit. Python reads the subscription
again. A concurrent plan change can therefore affect attribution differently.
The event and counters share a transaction. Only keyed retries deduplicate.
There is no paging. Use a JSON media type for JSON bodies. The shared shell
checks malformed headerless JSON before authentication, unlike FastAPI.

From backend-go, run against disposable loopback stores with

```sh
scripts/with-firestore.sh scripts/with-redis.sh env PYTHONPATH="$PWD:$PWD/../backend" ../backend/.venv/bin/python internal/api/chatextras/testdata/record_usage.py
```

## Managed desktop completions

POST /v2/chat/completions is a full-mode unit outside deployed allowlists.
Before any chat traffic moves, routing must keep all own-key (BYOK)
headers on Python. Go cannot serve those credentials and returns 503.
Keep direct chat, release probes, funded compute and non-default quota
overlays on Python. The gateway must support both regular and streaming
completions. Serving requires OMI_LLM_GATEWAY_FEATURE_MODE=gateway,
OMI_LLM_GATEWAY_ALLOW_PROD_FEATURE_MODE=true, OMI_LLM_CHAT_AGENT_ROUTE=gateway,
OMI_LLM_GATEWAY_URL and OMI_LLM_GATEWAY_SERVICE_TOKEN (legacy fallback
LLM_GATEWAY_SERVICE_TOKEN). Grant the backend caller access to the internal
gateway. Use the same customer project and grants as realtime, plus assistant
settings reads and Redis rate counters with script execution. No extra index
or SQL access is needed. Keep STT_CAP_DISPATCH_ENFORCEMENT off.

TestDesktopChat compares 128 FastAPI responses, outbound request bytes at
a loopback gateway, Firestore and Redis changes, and per-request read counts.
A typical completion reads five documents in Go and six in Python. A search
reads six and seven respectively. A blocked request at quota reads three in
both. The first request with an app platform reads seven and eight including
activity. Repeating that execution reads seven in both. The question uses an
atomic create precondition and the server execution ID. Token accounting
remains a separate write. Client request IDs correlate retries and do not
deduplicate questions. Streaming relays the gateway bytes and meters the
first complete usage frame. Disconnects stop the stream, while already
accepted charges finish with bounded writes. Non-streaming calls retain
the earlier of the request deadline and 45 seconds, including accounting.
TestDesktopDisconnect checks charges against Python at three disconnect
points. Single replies expose the declared completion fields. A new gateway response extension needs an explicit field and replay.

Regenerate with disposable loopback stores from backend-go.

```sh
scripts/with-firestore.sh scripts/with-redis.sh env PYTHONPATH="$PWD" ../backend/.venv/bin/python internal/api/chatextras/testdata/record_chat.py
```
