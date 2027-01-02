# Local parity

The default mode sends approved reads to two servers and compares the answers. [Shared-state
mode](#shared-state-parity) also allows mutations and compares what each server stored.

## Read-only parity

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
and concrete. Query and header values are strings. For example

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

## Shared-state parity

`--shared-state` stores the same state before each request, sends it to Python, stores the state
again, sends it to Go, and compares the answers and the stored results. Use it for a port that
writes, or whose answer depends on account, row or kill-switch state. Without the flag such cases
and flags are refused before any request (`TestReadOnlyModeRefusesSharedState`).

```sh
# Starts private Postgres, Redis, Firestore, apid and the Python app, then runs the cases.
scripts/parity/shared-state.sh users,conversations,budget-choice scripts/parity/shared-state.jsonl \
  scripts/parity/shared-state.env.json scripts/parity/shared-state.baseline.json
```

To use servers you start yourself, start `apiddiff` first. It waits for them (`--wait-servers`).

```sh
go run ./cmd/apid --dump-routes --mode=all > /tmp/routes.json
apiddiff --shared-state --manifest /tmp/routes.json --cases cases.jsonl \
  --firestore-emulator 127.0.0.1:8085 --firestore-proxy 127.0.0.1:8086 --firestore-project demo-port \
  --python-base http://127.0.0.1:8000 --go-base http://127.0.0.1:8080 [--redis 127.0.0.1:6399]
```

Start both servers with `FIRESTORE_EMULATOR_HOST` set to the **proxy** address. The proxy counts
commits and injects faults. A server that reaches the emulator directly fails every `atomic` and
`after_admission` case.

**The project and the Redis database are erased before every request.** Only loopback addresses, and a
`demo-*` project and a Redis database that both start empty, are accepted
(`TestSharedStateRefusals`, `TestSharedStateRefusesUsedProject`, `TestSharedStateRedis`). A run
leaves its last case behind, so give the next run a new project name.

### Cases

A case is a request as above, with any method the manifest marks mountable, plus:

| Field | Meaning |
| --- | --- |
| `python_status` | Required. The status Python answers. It proves the case reached its behavior: two servers that both answer 401 also agree. |
| `state.owner` | Required. The account acted on. Servers cache account state in memory, so each case needs its own. |
| `state.firestore`, `state.redis` | Documents as `{path: {"fields": ...}}` in the REST `Value` encoding of `parity/port_goldens`, and string keys. |
| `state.redis_observe` | Redis keys to compare after the request. Other keys are compared only by the [oracle gate](#oracle-gate). |
| `state.profile` | A built-in state, below. |
| `body` | One of `{"json": ...}`, `{"base64": "...", "content_type": "..."}` (any bytes, such as an encrypted envelope) or `{"multipart": [{"name", "value"} or {"name", "filename", "content_type", "base64"}]}`. Parts keep their order and the boundary is fixed. |
| `atomic` | Document paths that one logical mutation writes together. A `*` segment matches any id. |
| `volatile` | Difference pointers whose values may differ while their types agree, such as `/id` or `state/firestore/users~1u1/fields/nonce/stringValue`. A `*` segment matches one segment. |

| Profile | State | Catches |
| --- | --- | --- |
| `deleting_account` | The owner's `account_deletions` marker | A missing deletion check |
| `deleting_account` with `after_admission` | The marker lands just after the server first reads it | A check made only on admission |
| `locked_row` | `is_locked` on `document` | A locked row served or changed |
| `hidden_row` | `marker`: `home_hidden_reason` or `pre_pairing_quarantined` | A hidden row served or changed |
| `merged_row` | `marker`: `sync_merged_into`, `v3_owner_deleted`, `deleted_spans` or `send_blocked_spans` | A merged, deleted or cut row served or changed |
| `kill_switch_off` | `switch`: `{"env", "off"}`, or `{"document", "field", "off"}` | A port that ignores the switch |

A row profile sets one marker per case, so a port that misses one of several is caught.

A running server's environment cannot be changed per case. An `env` switch is checked against
`--server-env`, the JSON file `shared-state.sh` starts both servers with, and the case is refused
if they differ. Give a switch something to hold back: if a cohort also denies the request, a port
that ignores the switch still matches. Put such process-cached global documents in `--baseline`,
which is stored before the servers start and under every case.

Python's background jobs write documents of their own at any moment. `--ignore-documents` leaves
named ones out of the comparison, and refuses `users` and `account_deletions`. `shared-state.sh`
ignores the recovery sweeps and the lifecycle alarm scan.

The script accepts `Authorization: Bearer demo-admin-parity-only<owner>` on both servers.

The example cases do not use every marker above.

### What is checked

- **Answer.** As in read-only mode, and `python_status`.
- **Stored state.** After every method, GET and HEAD included, as a read can write too
  (`TestSharedStateComparesWritesOfReads`). Every Firestore document, as `state/firestore/<path>/fields/...`, and the
  observed Redis keys, as `state/redis/...`, Python first. Redis expiries may differ by five seconds.
- **Times.** An instant produced during the request matches one produced during the other. Its
  precision and offset form must still match, except in a `timestampValue`. A time the server failed
  to update does not match, provided the case seeds a fixed time in the past. List a time it computes ahead, such as an expiry, in `volatile`.
- **Atomicity.** Go must write the `atomic` documents in one commit. Python may use more. Then each
  of Go's commits is failed in turn, once for good (`atomic/precondition/N`) and once with a
  retryable abort (`atomic/contention/N`). The documents must be as they were or as the successful
  run left them, and a success answer may not hide a lost write.
- **Deletion after admission.** Go must store nothing and answer 403, or the gate's 503
  `account_deletion_state_unavailable` when its store refused first. This is a rule for Go and not
  a comparison, as some Python reads check the marker only on admission.

`TestSharedState` runs every row of both tables against a correct Go side and against one with that
rule broken.

Limits: an id the server generates differs between runs and is reported, so pass ids in the request
where the route allows. Object storage is not compared. Ciphertext written with a random nonce needs
`volatile`, which hides a plaintext difference. Cases run one at a time.

## Oracle gate

`--shared-state --oracle-gate` decides which routes are `oracle_green`. Matching cases alone are not
enough: the run exits 1 unless every route that has cases meets all of these. The table output and
`routes[].oracle` in the report name each reason (`TestOracleGate`).

```sh
scripts/parity/shared-state.sh --oracle-gate[=exemptions.json] UNITS CASES [SERVER_ENV [BASELINE]]
```

- **Cases.** At least five, all matching, with a success and a 4xx answer such as 400, 403 or 404.
  `--min-cases` can only raise the five. Write cases that differ in behavior: the gate does not
  notice five that differ only in their owner.
- **Writes of reads.** Any method that leaves different Firestore documents or Redis keys fails. The
  gate needs `--redis` and compares every key, not only `redis_observe`. The exception is an
  `after_admission` case, which compares the observed keys only.
- **No stubs.** No provider that does nothing may stand behind the route, such as `NoNotices{}`
  behind `GET /v1/announcements/pending`. Its empty answer matches until Python has something to say.
  `apid --dump-routes --stubs` reports them from `stubWirings` in `cmd/apid/stubs.go`, and a dump
  without that field is refused. `TestStubWiringsMatchConstructors` compares the list with the
  constructors. It knows a stub by its type name (`NoX`, `darkX`, `stubX` and so on) or by a nil
  argument to a listed constructor, so give a new stub such a name.

An exemption relaxes the case rules for one route. It is printed with the verdict, and never covers
a difference or a stub.

```json
[{"method": "GET", "path": "/v1/example", "min_cases": 2, "no_error_case": true, "reason": "takes no input"}]
```

A route without cases is not green and does not fail a run about other routes. The read-only mode
cannot see writes, so it gives no verdict.
