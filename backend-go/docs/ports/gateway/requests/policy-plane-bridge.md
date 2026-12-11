# Request to lane gp-10 (`internal/gatewaypolicy`): what the bridge needs

From lane gp-11. `internal/adapters/gatewaypolicybridge` will implement the unit's
`gateway.Resolver` over the policy plane. The unit needs, per request, one immutable answer:

```go
// For POST /v1/chat/completions (body is the parsed request object, key order kept).
Chat(body rules.Value) (gateway.ChatPlan, *rules.Failure)
// For POST /v1/embeddings.
Embedding(body rules.Value) (gateway.EmbeddingPlan, *rules.Failure)
// Cost of one attempt from its usage receipt.
Price(ref gateway.ProviderRef, receipt rules.Receipt, status rules.UsageStatus, payer rules.Payer) rules.Priced
// What GET /ready reports.
Ready() gateway.Readiness
```

So from the policy plane, in whatever types it has:

1. Lane resolution and validation of a chat or embeddings body, with Python's error
   messages, codes and `param` for each refusal (`resolver.py`, `validator.py`).
2. The serving route already selected (active, canary or last-known-good by rollout stage),
   and the last-known-good route with the failure classes it answers
   (`select_lkg_route_for_failure`).
3. Per provider ref: the finished provider request (`_provider_request`, including the
   sanitising and provider options), and the classes after which the next ref may be tried
   (`can_try_next_provider`).
4. The route's retry bound, request deadline and credential policy.
5. `price_attempt`: status, micro-USD, cache savings, rate card id, basis.
6. The cacheable-prefix token count of the cache policy (stored on the attempt as
   `cacheable_prefix_tokens`; the unit writes 0 today).
7. Readiness inputs: lane ids, route artifact count, which managed providers serve a lane.

Until then: `gatewaypolicybridge.Unavailable` (refuses everything), and tests use
`internal/api/gateway/gatewaytest`.
