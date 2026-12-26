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

The registry includes developer-cards, developer-keys and developer-write.
Cards requires routed-write mode because a cold credential stamps last_used_at.
The existing registry series limit leaves no room for additional declarations.
Keep the Python routing guards in place. TestDeveloperCardParity covers the
mounted reader including filtered and transcript requests. See the store README
for measured costs and limitations.

TestDeveloperReads mounts the key introspection, profile, people, folders,
screen activity and daily summary handlers only in the emulator replay.
Re-record from backend/ with the loopback emulator running.

```sh
PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit developer-read --dir ../backend-go/cmd/apidreplay/testdata/developer-read
cd ../backend-go
go test ./cmd/apidreplay -run TestDeveloperReads
```

## Key inventory

The developer-keys unit uses Firebase bearer verification and the deletion gate.
The FastAPI dependency skips activity recording. The scope response uses the
generated MCP connector defaults. The inventory queries use the credential
document creation time when the stored timestamp cannot be parsed.

From backend/ with a loopback Firestore emulator, record the synthetic Firebase
cases with the provider verifier stubbed at the SDK boundary.

```sh
PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit developer-keys --dir ../backend-go/cmd/apidreplay/testdata/developer-keys
cd ../backend-go
./scripts/with-firestore.sh ./scripts/with-redis.sh go test ./cmd/apidreplay -run TestDeveloperKeys
```
