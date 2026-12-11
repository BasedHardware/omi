# Developer API reads

`Unit` declares the 17 Slice 1 GET routes. See [design](../../../docs/ports/developer-api/DESIGN.md) and [Captain handoff](../../../docs/ports/developer-api/SLICE-1.md).

| Rule | Test |
| --- | --- |
| Lookup and deletion gate precede G1, G2, the daily cap, scope and ordered fail-closed buckets. Introspection has its own key subject. | `TestAdmissionOrderAndKeySubjects` |
| All 17 GET routes reach their read ports, including Firebase credential inventory and the static MCP scope contract. | `TestSliceOneGetsReachTheirReadPorts` |
| Query validation and the memory window refuse out-of-range reads. | `TestQueryAndMemoryReadRefusals` |
| Writes and search endpoints do not reach a Developer read port. | `TestWritesAndSubtractedReadsCannotReachContent` |
| Absent and null grants permit legacy reads. An empty grant permits no scoped reads. | `TestScopeGrantDistinguishesLegacyFromAnExplicitEmptyGrant` |
| Strict reads reject unknown names after admission. Compatibility reads count distinct extras and exempt cache busters. | `TestDeveloperQueryNames` |
| A scan cursor takes precedence over offset. Filtered rows cannot establish exhaustion. | `TestConversationScanProgress` |
| Memory lookahead stays within 5,000 rows, never appears in the body and preserves budget truncation. | `TestMemoryLookaheadWindow` |

## Remaining integration work

The [oracle](../../../docs/ports/developer-api/ORACLE.md) uses
`cmd/internal/staging/developer.go`. The four cases require the following changes
outside this unit.

* **gp-01 and staging** — Add `QueryNames func() []string` to `apix.Input`.
  Populate it in `internal/platform/apix/pipeline.go` from the same lazily parsed
  URL query used by `Input.Query`, including keys with empty values. Set
  `QueryNames: func(in apix.Input) []string { return in.QueryNames() }` in the
  staging `developer.Ports` literal. Until wired, arbitrary names are invisible
  and the profile case spends two extra reads.
* **gp-21 and staging** — Forward `q.Cursor` and `q.Categories` to the card
  reader. Return authoritative lookahead, consumed count excluding the probe,
  budget truncation and the signed card resume token. In
  `stagedReads.ConversationPage`, return `developer.Page{Rows: rows,
  Truncated: page.Truncated, Progress: &developer.PageProgress{Consumed:
  page.Consumed, HasMore: page.HasMore, NextCursor: page.NextCursor}}`.
  Supply a non-nil zero progress value for a confirmed exhausted scan. The
  current archive reader sets `More` when its scan fills exactly and may drop
  candidates before staging, so neither that flag nor row count is sufficient.
* **gp-23 and staging** — Replace the 503 in `stagedReads.MemoryPage` with a
  call to the canonical default-visible reader using the same context and call.
  Pass `q.Offset`, `q.Limit` (already includes lookahead) and `q.Categories`.
  Include pending processing, filter categories before paging and use the
  versioned cache. Return `developer.Page{Rows: validated, Truncated: truncated}`
  and propagate errors. Developer checks the grant before this call.
* **gp-21** — In `internal/adapters/conversationviews/detail.go`, move the
  existing `hasTombstone` call and both result checks in `readOwnerRow` below
  the `GetVersion` and missing/merged/deleted checks, immediately before
  returning the row in the same transaction. Missing IDs then cost two reads
  instead of three. Keep suppression and error propagation for existing rows.
