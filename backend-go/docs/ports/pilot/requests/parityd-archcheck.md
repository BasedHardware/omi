# Request to the captain: classify `cmd/parityd` in `tools/archcheck`

From: `wave0-cloud-harness`. Path: `backend-go/tools/archcheck/**` (captain's).

The harness brief asks that archcheck "classify `cmd/parityd` so no other binary may import
it". Go already refuses to import a `main` package, and `roleOf` gives `cmd/parityd` the
binary role, so nothing can import the kit today. What is not enforced is the reverse
direction the kit depends on:

1. `cmd/parityd` imports `internal/platform/apix/apitest` outside a test. `callMisuse` allows
   that for every binary (`roleOf(s.dir) != roleRoot`). Suggested rule: only `cmd/parityd`
   may, so `cmd/apid` can never mint a test `Call` or accept the test admin key.
2. `cmd/parityd` imports `tools/parity/kit` (seeded ids, fault schedule, loopback check: the
   kit's standard-library half, placed under a frozen harness path). A binary may import
   anything today. Suggested rule: no package but `cmd/parityd` imports `tools/parity/kit`.

Neither blocks the harness; both are one `case` in `forbiddenInternal` or `callMisuse`.
