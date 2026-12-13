# Retire the paid spillover budget for router promotions

`STT_PAID_SPILLOVER_BUDGET_ENABLED` (default off) made a router-on live session that met a Parakeet capacity
refusal take a fleet-wide, per-minute Redis admission before promoting a paid provider; denial restored the
configured order. It was never set in any environment. With the shared GPU fleet off, the streaming chain holds
no Parakeet route, so the capacity refusal it budgets cannot happen.

Removed: `utils/stt/paid_admission.py` (the Redis Lua budget), the `omi_stt_paid_spillover_admissions_total`
counter, the capacity-refusal scope and configured-order restore inside `connect_configured_chain`, and the three
caps `STT_PAID_SPILLOVER_{SONIOX,MODULATE,DEEPGRAM}_PER_MINUTE`, which only the budget read. The cost router
(`STT_ROUTING_MODE`, `STT_ROUTING_ON_PERCENT`, targets, health gate, recovery) is unchanged; a router-on session
still promotes in cost order after a capacity refusal, as it did with the budget off.

`ListenSessionPolicy` keeps the four `paid_spillover_*` fields at their old defaults and nothing reads them, so
policies recorded in Redis before this change keep their content hash. No deployment sets these keys, so no
Helm or runtime-env change is needed. Contract: the router-on readiness paragraph of the
[pipeline contract](../../listen_pusher_pipeline.mdx).
