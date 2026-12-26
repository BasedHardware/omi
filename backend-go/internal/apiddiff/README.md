# Local read-only parity

Run from `backend-go` with two isolated local servers and synthetic data.

```sh
go build -o /tmp/apiddiff ./cmd/apiddiff
go run ./cmd/apid --dump-routes --mode=read-only > /tmp/routes.json
/tmp/apiddiff --manifest /tmp/routes.json --cases cases.jsonl \
  --python-base http://127.0.0.1:8000 --go-base http://127.0.0.1:8080 \
  --concurrency 4 --timeout 5s --json-out /tmp/report.json
```

Omit `--manifest` or use `-` to read the dump from stdin. Supply at least
one case as a JSON array or as objects on separate lines. Paths are decoded
and concrete. Query and header values are strings or nonempty arrays of strings sent in order. For example

```jsonl
{"method":"GET","path":"/v1/apps/example","query":{"lang":"en"},"headers":{"Accept":"application/json"}}
{"method":"HEAD","path":"/v1/health"}
```

- Only explicit loopback HTTP(S) origins are accepted. `localhost` maps to
  `127.0.0.1`. No proxies or redirects. Use local services with local
  dependencies as the tool cannot control what the servers themselves call.
- Every case must match an explicit GET or HEAD entry marked mountable and
  `pure_read` or `read_with_cache`. An excluded literal beats a wildcard.
  The full batch is checked before dispatch (`TestRefusalsBeforeDispatch`).
- Each worker requests Python then Go, with a separate timeout and an 8 MiB
  body limit per request. Concurrency ranges from 1 to 64. Transport errors
  count as failures even when both sides fail (`TestTimeoutAndRedirect`).
- Status, media type and Cache-Control must match. For JSON media types, comparison ignores object
  order and preserves array order, missing keys, nulls and numeric types. Other bodies
  compare byte for byte. Differences include up to 100 JSON pointer entries,
  Python first (`TestCompare`, `TestParity`). Both requests strip `Accept-Encoding`
  and disable automatic compression so servers return uncompressed bodies.
- The table and JSON include every manifest row. Case numbers start at 1
  and route indexes at 0 (`TestCoverageAndOrdering`). The JSON file is
  optional. Ordering is stable for fixed observations (`TestDeterministicJSON`).
  Measured times vary. Deltas subtract Python from Go at each nearest-rank
  percentile over completed pairs (`TestPercentiles`).
- Mountable reads with verbs other than GET or HEAD show `unsupported_method`.
  Other out-of-scope rows show `excluded`. Neither counts toward coverage.
- Exit 0 means all executed cases matched. Exit 1 indicates a difference or
  request failure. With `--require-coverage`, any eligible route without a case
  (`uncovered`) also causes exit 1 after reporting. Exit 2 indicates invalid
  configuration, input or report I/O.

## CI route coverage

`make apiddiff` runs `--require-coverage --coverage-only` on the current
unfiltered read-only dump and the committed `scripts/parity/read-only.jsonl`.
Add a concrete synthetic request with each eligible route. Invalid, excluded
or missing cases fail the gate. This mode accepts no origins or JSON report,
opens no sockets and reports `covered` without claiming a response match.
Use the two-origin command above or `scripts/parity/run.sh` for wire parity.
