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
inventory. Session status needs workerd identity on Python, absent locally.
Keep non-session polls, offset pages, unsupported limits and translation opens
on Python pending separate review.

To refresh the compact corpus, inspect the output directory's `reads.json`
and copy it beside `read_goldens.py`. The recorder calls the live Python app
with a separate fixture and keeps one validation example per route and error
signature. Reproduce with real local stores using

```sh
./scripts/with-postgres.sh ./scripts/with-redis.sh ./scripts/with-firestore.sh go test ./cmd/apid -run '^TestRecordedReads$' -v
```

The replay marks Python 422 versus Go 503 on out-of-range conversation limits
as skips while the adapter requires counted refusals. The live sweep still
reports those differences.

Conversation responses include the server revision as `updated_at`. The
recorder checks it against the emulator snapshot before writing an
`@revision/<id>` marker. The Go replay resolves that marker from its own
write receipt. This keeps timestamps under comparison across fresh databases.
