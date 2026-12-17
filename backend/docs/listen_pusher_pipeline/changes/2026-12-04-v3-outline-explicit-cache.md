# v3 outline lane gets an explicit gateway cache policy

`omi:auto:conversation-v3-outline` moves from `implicit` to `explicit` in
`backend/llm_gateway/config/cache_policies.yaml`.

## What changes

For OpenAI attempts on models that support explicit caching, the gateway now
fills the cache fields the caller left out: explicit cache options, and a
breakpoint plus an owner-scoped cache key when the shared prefix is at least
about 1024 tokens. Callers that send their own options, key or breakpoint keep
them. Other providers and models are unaffected.

## Why

The outline prompt repeats a long instruction prefix on every conversation.
An explicit breakpoint lets the provider reuse it, which should lower input
cost on the lane. David approved this on 2026-12-04.

## Rollout and flags

Ships on with the gateway deploy behind the kill switch
`LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE` (default on). Rollback: set it `off` in
the gateway, and the lane returns to implicit caching. `OMI_OUTLINE_CACHE_PREFIX`
is unchanged and still controls only the backend's stable outline prompt.

## Evidence

- Unit: `tests/unit/test_gateway_cache_policy.py` pins the lane at `explicit` and
  checks that the kill switch returns it to implicit caching.
- Production readback after serving: the outline lane's cached-input token
  share in gateway accounting, against the 24 hours before the deploy.
