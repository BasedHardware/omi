# Generated GET comparisons

Run `./scripts/parity/run.sh --cohort 4` from backend-go, separately from the
other cohorts. It uses the same closed network, synthetic users, fixed ports and
disposable stores as cohort 3. The workerd migration runs on the test database.
The sweep is opt-in because known gaps still make the command fail.

The manifest includes all mounted GETs in `cmd/apid/testdata/routes.jsonl`
plus reads available in all mode. Mutation routes stay excluded. For every
matching FastAPI GET, change one parameter at a time around a seeded example.
An empty path segment cannot target the same route. Only headers and queries
can repeat. FastAPI's schema omits some parameters read directly from Request,
so the conversation probes also exercise polling, Home headers and continuation
with a cursor returned by Python. The comparison covers HTTP responses.
It does not compare activity writes or provider effects.

In the printed output directory, case N in `api.json` corresponds to entry N
(one-based) in `inputs.json`. Labels contain paths, queries and header names.
The list header check also verifies the signed continuation payload and issuance
window. A matching throttle response fails the sweep. Clock and runtime fields
are rechecked. Missing Python routes are classified against the graduated route
inventory. Session status uses a loopback TLS workerd test server with a synthetic service identity, real owner proof verification and the same Postgres database.
Keep offset pages and translation opens
on Python pending separate review.

To refresh the compact corpus, inspect the output directory's `reads.json`
and copy it beside `read_goldens.py`. The recorder calls the live Python app
with a separate fixture and keeps one validation example per route and error
signature. Reproduce with real local stores using

```sh
./scripts/with-postgres.sh ./scripts/with-redis.sh ./scripts/with-firestore.sh go test ./cmd/apid -run '^TestRecordedReads$' -v
```

Conversation responses include the server revision as `updated_at`. The
recorder checks it against the emulator snapshot before writing an
`@revision/<id>` marker. The Go replay resolves that marker from its own
write receipt. This keeps timestamps under comparison across fresh databases.

## Generated write comparisons

Use `./scripts/parity/run.sh --cohort 5` for the seven priority units.
Cohort 6 adds the rest of the all-mode write inventory and a separate probe
for each OpenAPI header, query and path variation. Run it outside CI.
A route absent from the schema still gets the three basic requests. Uploads
exercise missing files and metadata only. The fixture build directs object
storage to a closed loopback port. Neither provider delivery nor worker jobs run.

Each pair uses the same request bytes and an isolated fixture rebuilt before
each side. The runner clears the disposable Firestore default database and
test Redis database and restores empty Postgres tables changed by a call.
It checks Postgres against its initial rows before the next request. The
extended server clears the in-process Python IP window between requests.
Run only through run.sh, which starts fresh stores in a clean environment.

The local writes.jsonl records responses, selected headers, all reachable
default Firestore documents, Postgres row changes and Redis DUMP and PTTL
for every key. Only the final snapshots are checked. Sequences, transient
writes, provider state and the separate read-only flag database are outside
the comparison. Any difference exits 1, including generated IDs, timestamps,
TTL drift, Go deletion-marker caching and queue records. Inspect these
separately from response differences. Never commit the full observations.

Refresh writes.json from cohort 5 and creates.json and extended.json from
cohort 6. TestRecordedWriteValidation replays selected FastAPI responses.
TestRecordedCreates checks response and stored document together for new
folders, chat sessions, advice and goals, binding generated IDs and times to the actual reply.
