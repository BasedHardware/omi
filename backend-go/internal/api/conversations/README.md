# Conversations read HTTP unit

- A detail request enters through the authenticated shell, rejects invalid discard filters, and answers only a status poll (`status_poll=1`) or a source-constrained read without an explicit open or on-open translation; every other shape answers 503 and stays on Python (`TestDetailQuery`).
- The public share payload exposes only declared fields (`TestSharedProjection`).
- Hidden noise groups by the requested local calendar date (`TestDayKeyContractVectors` in the adapter).
- The list answers only the capture poll (`statuses=in_progress`, `limit=1`, offset 0, no cursor, filter or Home header) and refuses every other shape with 503, which stays on Python (`TestCapturePollGate`).
- The list and the detail read are pure reads with no activity record or lock recovery, so they mount read-only (`TestMountReadOnlyEffects`).
