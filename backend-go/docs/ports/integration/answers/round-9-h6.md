# Round 9 parity rulings

Keep the Python recording in `then`. Pin full case-specific Go outcomes after replay measures the body, headers, state, effects and cost. Round 9 pins F2 and the five Updates cases. It also applies A3/A4 to the recorded catalog subset. The remaining approvals below set the contract for downstream replay.

| Unit | Approved departure |
| --- | --- |
| Folders | F2 returns 422 above 200 IDs before a write. At or below the cap the move is atomic. D1 keeps the deletion marker in the same transaction as each owner mutation. |
| Updates | Three no-last-known-good cases return 503 and `Retry-After: 60`: appcast upstream outage, firmware latest upstream outage, and firmware upstream response with a non-list page. Missing clear-cache authentication returns 403. An appcast pointer lacking `published_at` uses `created_at` and produces 200 XML with the observed four reads. The 16 cases for unimplemented routes retain their Python expectations. |
| Action items | D1 checks deletion in the write transaction. Conversations Write owns `DELETE /v1/conversations/{conversation_id}/action-items` and preserves its description-based contract. Keep bulk task deletion out of that mount. Wire vector routing through the durable effects job and replay with the worker drained. Keep any missing routing writes and effects visible in parity. |
| Apps catalog | A3 permits scoped `set-order` on capabilities and proactive notification scopes. A4 permits an exact case-specific `X-Omi-Catalog-Age` through `go_only_headers` on snapshot responses. Compare the remaining headers normally. The 40 recorded cases pass with these rules. Another 39 cases need Redis fixture migration and Python recording. |
| Conversations write | D1 fences writes. CW-1 uses a versioned update in the same transaction as validation. CW-2 returns 404 for a tombstoned conversation. CW-5 commits the search-index intent with the edit and requires the serving Python consumer before the route takes traffic. CW-10 heals outside the transaction, then runs a fresh fenced edit, and returns 503 on recovery unavailability. |
| Telemetry | T3 reads the roster for the distinct voice-row actors. T10 returns the enrollment receipt as 200 with an ISO timestamp. T11 authenticates before validating and denies missing or invalid keys with 403. T12 returns 503 on announcement store faults and rejects blank create IDs with 422. T14 treats any roster document as the seeded marker. Keep route-specific read budgets in comparison. |
| Phone calls | D1 also gates the signed TwiML caller and prevents dial effects during deletion. D5 returns 500 on unreadable ciphertext and emits no ciphertext or dial effect. Permit `claimant` and `operation` on the durable pre-call intent. A pending intent acquires `uid` only after provider acceptance. Account deletion must locate rows by either owner field. |

H8 approves moving the edge reader to `internal/platform/omiflags` in Round 10 for edge, updates and telemetry. Preserve the flag store's evaluation behavior and defaults.

H7 (`docstore.InTree`) is deferred to Round 10.
