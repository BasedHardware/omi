# Keyed notes use background Flex (SCA-4247)

Finalization jobs pinned to notes protocol 2 always ran Standard, because the notes step treated their
single `Idempotency-Key` dispatch as a reason to send no Flex budget. They now qualify under the same rules
as [other background notes](2026-12-17-background-notes-flex.md). Waited, promoted, live recap, user-kept and
request-bounded work still sends no budget.

- The key still claims one gateway operation. Inside it the gateway makes at most one Flex attempt and one
  Standard attempt under the shared 110s deadline, with 40s reserved for Standard. A replay returns the saved
  receipt, or a pending or indeterminate refusal. It never dispatches again.
- A confirmed Flex 429 or a Flex timeout falls back to Standard. A timed-out attempt can also bill. Any other
  Flex failure leaves the operation indeterminate, as a failed Standard attempt already did.
- The claim row settles the final attempt. A Flex attempt that fell back gets its own accounting row.
- The budget is an HTTP header, so the request fingerprint and key do not change.

Deploy the gateway before the backend and pusher. An older gateway accepts the budget but stops after a failed
Flex attempt. Each gateway worker holds one of 8 settlement slots for a whole keyed operation, and Flex runs
longer than Standard: watch `llm_gateway_idempotency_outcomes_total{outcome="idempotency_store_busy"}`.
Remove `omi:auto:conv-structure` from `LLM_GATEWAY_FLEX_FIRST_LANES` to roll back.

The Go gateway port is not updated. Its generated policy table keeps the 10s legacy `memory-l1` cap (Python is now
18s), and it has no keyed Flex fallback or skip counter. The table's exporter
(`testing/go_port_vectors/gateway_policy/export_config.py`) already failed on the Python gateway before this change;
repair it and regenerate before Go serves these lanes.
