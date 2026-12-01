# SCA-6042 paired R7 replay

Run from the candidate checkout after `make setup`. Use Python 3.11 from the
backend lock, Go, Postgres 16, Firebase CLI and Java 21 on PATH. The adapter
starts private loopback emulators, builds the candidate Workerd test binary,
and exports the frozen Python source into a temporary tree. Each side runs
in a separate interpreter with only its own backend on the import path.
Both serving gateways call a local deterministic provider. The fixture inputs
are synthetic and the runner clears inherited credentials and proxy settings.

1. Obtain the frozen Python bundle from SCA-6042 comment `01a22f74-6ba2`
   (SHA-256 `3adca41d6055b4b157087ee88dca634923e62a719c4529d76dbf0b19e51bf3b1`).
   Verify and load it if the frozen revision is missing:

   ```sh
   git bundle verify /absolute/path/b6f42614-frozen-python.bundle
   git bundle unbundle /absolute/path/b6f42614-frozen-python.bundle
   ```

2. Extract `prior/pinned-corpus.json` from `5f6e0234-diagnostic-evidence.zip`
   in SCA-6042 comment `01a230a7-57ae`. The runner verifies its SHA-256
   `283a521f0dda1c16dc250bf57650ae222773f5f5453d7d4d941ff461907b1318`.

3. Run with a new output directory:

   ```sh
   /Users/david/workspace/omi-workspace/bin/omi-heavy run --timeout 3000 -- \
     env PATH="/opt/homebrew/opt/openjdk@21/bin:$PATH" \
     backend-go/tools/replay/r7-adapter.sh \
     --corpus /absolute/path/pinned-corpus.json \
     --output /absolute/path/r7-fixture-report
   ```

The output directory contains:

- `assignment.json` records fresh serving sync ingestion with processing hold
  ON, Go admission closed and an empty allowlist. It checks both sides per case
  and against the archived totals of 217 reads, 257 writes, 0 deletes and 0
  provider calls.
- `gateway-r7.json` records W2's separate per-case finalization and gateway
  reads, writes, deletes, request statuses, upstream provider calls, entrypoints
  and budget deltas. The candidate lifecycle uses Workerd's existing seeded
  pending-owner test to call the serving sync-admission handler and run the
  worker after assignment has been measured separately. The frozen lifecycle
  keeps its original serving enrichment and fixture gateway protocol. The
  candidate gateway uses its native v2 notes operation store. A Go test build
  overlay adds Firestore call-site metadata to the replay emulator connection.
  No fixture run earns R7 credit.
- `observations.json` retains the paired lifecycle evidence envelope. The
  stock candidate comparator has its own corpus provenance and observation
  schema requirements. Use `gateway-r7.json` for these R7 cost rows.
- The child logs contain setup and service diagnostics for the synthetic run.

Each JSON file records the frozen Python SHA, candidate SHA and corpus digest.
The CLI exits 2 if assignment parity fails or a lifecycle pair fails to execute
or drain accounting. The report also exposes budget, entrypoint and attribution
failures even when the adapter finishes collecting measurements. No real
provider or gateway credential is needed by this command.
