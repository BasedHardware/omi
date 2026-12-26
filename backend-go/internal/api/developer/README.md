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

The registry includes developer-cards, developer-goals, developer-keys, developer-read and developer-write.
Cards requires routed-write mode because a cold credential stamps last_used_at.
Keep the Python routing guards in place. TestDeveloperCardParity covers the
mounted reader including filtered and transcript requests. See the store README
for measured costs and limitations.

TestDeveloperReads mounts the key introspection, profile, people, folders,
screen activity, action item and daily summary handlers in the emulator replay.
The action item cases set OMI_EXTERNAL_LIST_CACHE_ENABLED=false. The Python
cache stores encrypted binary values and the parity recorder expects text.
Keep cached traffic on Python. Source checks follow the ranked page. When
tasks tie, explicit open tasks precede legacy tasks.

TestDeveloperGoals compares the CLI goal operations, including the event,
history and goal writes. Edits and deletes rotate the shared task version.
Only the version nonce is opaque. Its format, owner and TTL are checked.
Read calls and mutations both require routed-write mode for developer auth.
Re-record from backend/ with the loopback emulator running.

```sh
PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit developer-read --dir ../backend-go/cmd/apidreplay/testdata/developer-read
PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit developer-goals --dir ../backend-go/cmd/apidreplay/testdata/developer-goals
cd ../backend-go
go test ./cmd/apidreplay -run 'TestDeveloper(Reads|Goals)'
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
