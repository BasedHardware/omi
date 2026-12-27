# Developer API reads

`Unit` declares the 17 Slice 1 GET routes. See [design](../../../docs/ports/developer/DESIGN.md) and [Cutover notes](../../../docs/ports/developer/SLICE-1.md).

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

## Cutover dependencies

Only `Cards` is registered in apid, under `developer-cards`. It mounts the exact
conversation list GET in routed-write mode because cold credentials stamp
`last_used_at`. The other 16 reads and full conversation queries stay on Python.
See the [wave contract](../../../deploy/apid/README.md#developer-conversation-cards)
for the query guards and read budget. The [oracle](../../../docs/ports/developer/ORACLE.md)
covers the staged unit. `TestDeveloperCardParity` replays the mounted reader.
