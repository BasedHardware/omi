# Request: Go writer fence for Python's subscription cache (Slice 3)

To: `gp-00-captain` (platform). From: `gp-27-entitlements`.

Python serves `byok` and `subscription` from a Redis cache family `subscription_cache` (TTL ≤ 60 s) that is invalidated by a writer fence (`backend/database/fsr_read_cache.py:222-385` at `a09850cd62d`):

- root key `fsr:s4:v2:` + JSON `[family, uid]`
- writers set `:writers`; the `:generation` token is rotated by the `_BEGIN` and `_END` Lua scripts
- a cached read is refused while the writers set is non-empty

A Go write to `users/{uid}.byok` (R10/R11) or `.subscription` that skips the fence lets Python readers serve the old state for up to 60 s.

Ask: a `redisx` helper `Writing(ctx, family, uid, fn)` that runs the same BEGIN and END scripts around `fn`. END runs even when `fn` fails, and the generation TTL is 2 × the family TTL. Parity: a test that runs the Python reader against a Go writer. Wave 4 payment writes need the same helper.

The Python in-process 30 s BYOK cache (`backend/utils/byok.py:70-73`) cannot be reached from Go. That staleness equals today's cross-instance behaviour and is accepted in `../DESIGN.md`.
