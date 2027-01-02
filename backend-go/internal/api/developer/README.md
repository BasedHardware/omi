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

## Local developer goals

The full-mode `developer-goals` registration covers list, item, history, edit
and progress. Even a GET can stamp a developer credential. No deployed
allowlist includes this unit. Keep all traffic on Python.

From backend-go, run
`scripts/with-firestore.sh scripts/with-redis.sh go test -count=1 -v ./cmd/apidreplay -run TestDeveloperGoals`.
The replay checks 99 requests in `cmd/apidreplay/testdata/developer-goals.tar.gz`.
Each archive contains recorder inputs, Python answers and the source manifest.
To record again, unpack into a fresh directory, then follow
[port_goldens](../../../parity/port_goldens/README.md) with unit
`developer-goals` and that directory. The retry fixtures include the first
call's committed goal, event and history where applicable. The edit ticket
has a random 16-byte value, checked for shape before comparing the remaining
Redis state. Neither side uses PostgreSQL.

* Active goals use the is_active index, exclude ended statuses and sort
  oldest first. Inclusive and item reads scan all goals newest first. Limit
  follows sorting and precedes response validation. History uses the descending
  date index even without a parent goal. The released endpoints ignore the
  hidden, locked and deleted fields.
* With a cached credential and a cold deletion gate both sides read one
  marker plus the returned Firestore query rows (at least one). Edits cost
  three reads and progress six, with two for an absent goal. Edits require
  the observed version at commit. TestDeveloperEditCommitGuards covers
  concurrent edits and deletion after lookup. The Python router emits a
  plain 500 for contradictory merged bounds and malformed stored criteria.
* Six more requests are in `developer-goals-blocked.tar.gz`. To reproduce,
  substitute that archive for the normal archive in a disposable checkout
  and run the same strict test. All five cold credentials read the marker once more in
  the replay, which has no marker cache to share the gate's read (apid does).
  The shared JSON check also rejects malformed input without Content-Type
  before the rate bucket, whereas Python charges it and reports a model
  error. That blocks rollout.
* Keep polling negative caching, daily caps, directory routing and cutover
  enforcement off for this comparison. Credential lookup needs the hashed_key
  index. Grant only the existing credential lookup and stamp, marker and user
  reads, goal reads and edits, event creation and history reads and writes.
  The limiter and external task list tickets use the existing Redis settings.
  Creation needs a generation read and deletion needs a preflight lookup
  before rotating the ticket. Both would exceed Python's two reads with
  the required commit fence, so neither route is registered.

## Dark developer reads

`developer-reads` groups `GET /v1/dev/key` with the people, profile and
screen-activity GETs under `/v1/dev/user/`. Introspection needs no data scope.
The other three require their respective read scopes and share the conversations
read bucket. A cold credential stamps `last_used_at`, so all four require
routed-write mode. Python continues to serve them.

`TestDeveloperReads` in cmd/apidreplay retains the recorded owner for cursor
comparisons and includes the credential cache in Redis comparisons. The
conversation and memory searches stay out of this unit because they use
external search and similarity ranking.
