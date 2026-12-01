# SCA-6042 paired R7 replay

The adapter runs the serving gateway application from each pinned source tree
against private Firestore and Postgres emulators. A deterministic loopback
upstream supplies the responses. Use Python 3.11 from the backend lock, Go,
Postgres 16, Firebase CLI and Java 21. The runner clears inherited credentials
and proxies. The closed-assignment control uses an empty allowlist. The
continuous Go measurement uses an in-process rollout decision scoped to the
single synthetic owner and a private Workerd test HTTP listener.

1. Obtain the frozen Python bundle from SCA-6042 comment `01a22f74-6ba2`
   (SHA-256 `3adca41d6055b4b157087ee88dca634923e62a719c4529d76dbf0b19e51bf3b1`).
   Verify and load it if the frozen revision is missing.

   ```sh
   git bundle verify /absolute/path/b6f42614-frozen-python.bundle
   git bundle unbundle /absolute/path/b6f42614-frozen-python.bundle
   ```

2. Extract `prior/pinned-corpus.json` from `5f6e0234-diagnostic-evidence.zip`
   in SCA-6042 comment `01a230a7-57ae`. The adapter checks its SHA-256
   `283a521f0dda1c16dc250bf57650ae222773f5f5453d7d4d941ff461907b1318`.

3. Run from the candidate checkout with a new output directory.

   ```sh
   /Users/david/workspace/omi-workspace/bin/omi-heavy run --timeout 3000 -- \
     env PATH="/opt/homebrew/opt/openjdk@21/bin:$PATH" \
     backend-go/tools/replay/r7-adapter.sh \
     --corpus /absolute/path/pinned-corpus.json \
     --output /absolute/path/r7-fixture-report
   ```

## Entrypoint amendment

[`r7-manifest-entrypoint.patch`](r7-manifest-entrypoint.patch) applies the
Platform ruling in SCA-6042 to the archived manifest. This is one label
replacement in the expected Go entrypoint, at the default and the four
overrides. The corpus digest, Python labels, erasure tails and shortcut
approvals retain their frozen definitions.

```diff
- go_seeded_sync_dispatch
+ go_serving_sync_admission_from_fresh_held_assignment
```

The Go case starts with an absent source. Serving ingestion creates a held
source without a pending owner and enrolls an enrichment obligation. After
the quiet window the original delivery releases the hold and makes the
authenticated serving admission POST. The adapter drops the successful
response, re-delivers the same wake to park the obligation, and repeats the
POST to verify the same Workerd binding. After terminal success, the regular
sweep rotates the wake token and the new delivery acknowledges the same
obligation. The missing-row and unreadable-ciphertext cases inject their
faults after admission. The two erase cases capture the settled, pre-wipe
state before the Go queue erase endpoint and the approved Firestore purge
tail. The queued callback checks the live stored BYOK heartbeat without
request keys. Active BYOK refuses Go and acknowledges on the Python path
with zero Workerd admission POSTs.

The audit still compares the complete ordered entrypoint lists for exact
equality. It additionally requires evidence of source absence before
assignment, hold and owner state at assignment, and the appropriate
admission or refusal.

## Reading the reports

- `assignment.json` records the independent closed hold-ON assignment
  control. It checks case-wise parity and the archived total of 217 reads,
  257 writes, zero deletes and zero provider calls on each side.
- `gateway-r7.json` records per-case operations, request statuses, upstream
  calls, entrypoints and deltas. Serving totals add the frozen Python
  assignment control to its separately measured frozen lifecycle and
  gateway. Go totals include assignment, outbox, settlement and gateway
  from one continuous case. The Go test build overlay adds Firestore RPC
  call-site metadata to the emulator connection.
- `observations.json` retains the paired fixture observations, including
  the batch-privacy document's read, write and delete call sites and the
  pre-wipe snapshot. Harness setup and snapshot reads are outside the
  meter. Producer, consumer, Workerd, and purge operations remain metered.
- Child logs contain synthetic service diagnostics. JSON reports carry the
  source revisions, corpus digest and replay instrumentation hashes.

The CLI exits 2 for failed assignment parity, incomplete lifecycle pairs or
a failed entrypoint audit. It retains cost and attribution findings in the
report. Fixture runs have `qualifying: false`.

## Qualifying run and stock comparator

The frozen harness calls its local serving gateway the “real gateway”
(`ordinary_sync_diag.py` at `b6f42614`). Its `gateway_bridge.py` substitutes
an upstream at `127.0.0.1` and uses fixture credentials. The SCA-6042
qualification gate additionally requires approved pinned gateway evidence
and closure of every stock comparator row. The issue and harness specify
no external non-production gateway URL or credential contract. Obtain
Platform approval for that evidence before assigning R7 credit.

The stock CLI accepts two digest-pinned synthetic corpora in
`tools/replay/corpus/`. The archived 42-case corpus is external to that
list. `paths.go` requires the external corpus, key and report paths outside
Git, `m5-mbp` outside CI, and a value-free report. The owner corpus option
additionally accepts only 15–25 cases. The stock `-observations` importer
rejects external test keys in `main.go`, so moving to the authorized host
alone leaves the archived observation import blocked. The stock external
`-jobd` command below demonstrates the authorized host, path and key
contract and runs the conformance driver. The 42-case serving comparison
requires its own reviewed provenance and importer support.

```sh
# On m5-mbp, outside CI, from backend-go with authorized synthetic inputs.
# All supplied paths must be outside Git worktrees.
/Users/david/workspace/omi-workspace/bin/omi-heavy run --timeout 3000 -- \
   ./scripts/with-postgres.sh ./scripts/with-firestore.sh \
   /absolute/path/replay -backend "$PWD/../backend" -jobd /absolute/path/jobd \
   -corpus /absolute/path/pinned-corpus.json -test-key-file /absolute/path/replay.key \
   -commit "$(git rev-parse HEAD)" -output /absolute/path/stock-report.json
```
