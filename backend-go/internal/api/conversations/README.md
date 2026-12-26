# Conversations read HTTP unit

- Detail uses the last `status_poll` and validates both booleans. A translation cursor alone has no effect. Explicit opens outside a poll, translation requests and returned handoffs still refuse (`TestDetailQuery`).
- The public share payload exposes only declared fields (`TestSharedProjection`).
- Hidden noise groups by the requested local calendar date (`TestDayKeyContractVectors` in the adapter).
- The list decodes `get_conversations`' parameters as Python does (statuses default and raw split, raw cursor, Home headers) and marks a query it cannot answer identically (an out-of-range limit, a date with a non-zero UTC offset) for the store to count and leave on Python (`TestListDecode`).
- The list and the detail read are pure reads with no activity record or lock recovery, so they mount read-only (`TestMountReadOnlyEffects`).
