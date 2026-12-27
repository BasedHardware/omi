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

`Cards` is registered in apid, under `developer-cards`. It mounts the exact
conversation list GET in routed-write mode because cold credentials stamp
`last_used_at`. Full conversation queries stay on Python.
See the [wave contract](../../../deploy/apid/README.md#developer-conversation-cards)
for the query guards and read budget. The [oracle](../../../docs/ports/developer/ORACLE.md)
covers the staged unit. `TestDeveloperCardParity` replays the mounted reader.

## Local key inventory

`developer-keys` groups the two Firebase inventory GETs and the MCP scope
contract. Python still serves all three. This slice excludes key mutations
and developer-key-authenticated operations, which have separate write,
revocation and usage effects.

`TestDeveloperInventoryAdmission` checks the combined server's bearer
challenge. `TestDeveloperKeys` replays the Python responses, checks store
changes and caps Firestore reads. Neither runtime uses Postgres here.
The only deletion check is the shell gate, as in `get_current_user_id`.
For a cold gate, both implementations read one marker and one document per
matching key (minimum one document for an empty query). The scope contract
only reads the marker. Rejected credentials cost zero. The lists ignore
query parameters and sort the entire owner inventory by creation time
descending, then document ID ascending. They require single-field
`user_id` indexes on `dev_api_keys` and `mcp_api_keys`.

To verify the recording from `backend-go` with the backend virtualenv installed:

```sh
cases=$(mktemp -d)
tar -xzf cmd/apidreplay/testdata/developer-keys.tar.gz -C "$cases"
(cd ../backend && ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit developer-keys --dir "$cases" --jobs 2 --check)
./scripts/with-firestore.sh ./scripts/with-redis.sh go test -v ./cmd/apidreplay -run TestDeveloperKeys
```

Rollout requires a separate allowlist decision, Firebase verification,
Firestore read access and the existing marker cache configuration.
Keep account cutover and directory routing off until those checks are wired.
