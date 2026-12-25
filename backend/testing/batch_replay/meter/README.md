# Batch replay cost meter

Run the driver under `with-metered-postgres.sh` and a loopback Firestore
emulator. The Postgres wrapper starts its own version-16 server with a private
Unix socket and installs `pg_stat_statements` in its observer database. It sets
`BATCH_METER_PYTHON_FROZEN_URL`, `BATCH_METER_PYTHON_BASE_URL` and
`BATCH_METER_GO_URL` for the three separate databases.

For each side and case:

1. Verify the reference checkout and explicit full SHA using
   `PythonReference(side, sha, checkout)`. Use the frozen cost SHA selected by
   Platform and the actual integration base SHA. `run` launches the product
   command with that checkout's backend first on the Python import path.
   The driver supplies the offline environment and reference interpreter.
2. Open `FirestoreMeter(emulator_address, callers)`. Use one client or
   process endpoint per static caller label, for example `admission` or
   `projection`. `endpoint(caller)` gives that caller's proxy address.
   Use the direct emulator address for seed and observation clients.
   Run migrations, fixture seeding and connection initialization before the
   product window. Use a fresh Firestore project or isolated case namespace.
3. Build `PostgresMeter(side)` and seed through its `url` before arming.
   Enter both `window()` context managers at quiescence, immediately before
   the first script step. Exit after the final product drain and after
   closing product SQL sessions so transaction counters have been published.
   Keep SQL observation outside the window or in the observer database.
4. Pass both snapshots and actual workload denominators to `side_report`.
   `case_report` records the two Python readings and optional Go reading,
   with the case policy and corpus digests. Pass `normal_path=False` for
   a fault case so it contributes observations without a normal-path verdict.

Firestore counters use finalization replay's gRPC semantics. A point get
counts once, BatchGet counts each found or missing response, and a query
counts each returned named document. Empty/default query responses and
aggregation results contribute zero document reads. The meter reports
write/delete attempts and a separate failed-commit counter, so its
fault-path figures describe attempted operations rather than cloud billing.
By-caller table labels omit document IDs. Keep caller labels static and
use static collection names.

Postgres counts top-level completed statements including transaction control.
It reports returned/affected rows, transaction counters and the ten highest
volume normalized query fingerprints. The transaction counters include
Postgres session initialization when a client connects during the window. Its observer queries run in a
different database and do not enter the measured counters. A statistics reset
or fingerprint eviction fails the measurement.

Supply the number of committed units, distinct uploads, and unique durable
16 kHz audio samples including durable dropped-silence input. Zero denominators
have null rates. The Firestore gate tests each Go operation count against
the frozen Python count for the same normal-path case. The caller is
responsible for matching policy, case and denominator definitions across sides
and for enforcing the applicable operational budgets.

From `backend/`, once the component's emulator tooling is installed:

```sh
TEST_FIRESTORE_REQUIRED=1 ./testing/batch_replay/with-metered-postgres.sh \
  ../backend-go/scripts/with-firestore.sh .venv/bin/python -m unittest \
  testing.batch_replay.meter.test_meter testing.batch_replay.corpus.test_corpus
```

`test_exact_firestore_callers_and_postgres_window` checks emulator reads,
writes and deletes by caller and table, attempted Postgres operations by
database, exact window totals, exclusion of seed and observer operations,
normalization and JSON shape. `test_reject_non_loopback_firestore` checks
address validation. `test_distinct_pinned_python_sources` executes two
synthetic backend revisions and rejects an incorrect SHA.
