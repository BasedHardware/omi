# L1 evidence judgements (opt-in)

`MEMORY_L1_JUDGEMENTS_ENABLED` is off by default and nothing changes while it is off.

On, the single L1 extraction call also returns `owner_voice` (`owner`, `not_owner`, `unclear`) and `support`
(`asserted`, `not_literal`, `unclear`) for each candidate. `MemoryGate` drops a candidate that is not `asserted`
and applies none of the English spec, identity or biography patterns. `owner_voice=not_owner` can withdraw a
`user_spoken` source attribution; it never grants one. A candidate with no judgement (imported text) is kept.
Duplicate rules are unchanged. No extra model call. Offline evaluation: `python -m evals.memory_accuracy.gate`.
