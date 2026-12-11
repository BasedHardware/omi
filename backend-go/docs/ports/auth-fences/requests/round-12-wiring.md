# Captain Round 12 wiring

1. Add `(*docstore.Store).ReadTenantRoot(ctx, live, mask, dst)` with the [one-read masked contract](docstore-user-root-read.md).
   The adapter takes it through `authfences.TenantRootReader`, requesting only `byok`. The emulator suite uses a test bridge through
   `FencedRead`; the serving path requires the wire-level field mask.
2. Read `BYOK_FINGERPRINT_PEPPER` untrimmed through `builder.Env` in `cmd/apid`'s `readRaw` and carry it into `cfg.byokPepper`.
   Verify that `-print-env` lists the key.
3. Build `authfences.Fences(cfg.byokPepper, b.Docs, b.Clock, b.Metrics)` in `newServer` before `apix.New` and assign the result to
   `cfg.shell.Fences`. Return a build error from `newServer` so startup fails before listening. Keep `-print-env` and `-print-routes`
   on the print-only path, which skips fence construction. Verify print mode with nil dependencies and serving mode with an invalid
   pepper.
