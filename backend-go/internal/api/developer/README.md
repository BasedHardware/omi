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

All routes remain unmounted. The future wiring must supply a query-name enumerator
from the decoded request, the shared admission fences and the sibling read ports.
The merged shell exposes individual query values only. See the [design](../../../docs/ports/developer/DESIGN.md)
for effects and the [oracle](../../../docs/ports/developer/ORACLE.md) for fixture provenance.
