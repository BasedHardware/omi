# Chat sessions oracle

Round 12 base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`. Code and corpus verified at
`ee23f9a705c83603962df3c0fd7f33c824fdba06` on 2026-12-11. The recorded Python
source pin is `a645d60b0dc025fd8ccf4b6068f199ff3c6a413c` and the parity harness digest is
`58981b0b233a`.

| Command | Result |
| --- | --- |
| `make parity-record UNIT=chat-sessions` | Live FastAPI on the loopback Firestore emulator recorded 31 synthetic cases across all 9 routes. |
| `make parity-rerecord UNIT=chat-sessions` | 32/32 files identical in reverse order, including the manifest. |
| `make parity UNIT=chat-sessions` | 1.00 (31/31), 550 comparisons, zero errors, unexplained differences, cost overruns, uncovered rules, or stale sources. |
| `make parity-selftest UNIT=chat-sessions` | 100% (147/147). The separate token self-test detected 8/8. |
| `make parity-mutate UNIT=chat-sessions` | Official dual-oracle gate passed at 95% (19/20), seed 1. Replay killed both must-kill mutants. Zero must-kill survivors or unbuilt overlays. |
| `go build ./...`, `go vet ./...`, `make arch`, `make lint` | All passed. Lint reported 0 issues. |
| `go run ./tools/parity lanecheck -base 1961f51dd5922cf59c8846f17ddfb2c3e11849f0 -head HEAD -unit chat-sessions` | 0 violations. The lane ownership check also passed. |
| `go test -race -count=1` with loopback Firestore and Redis required | Passed for `./internal/adapters/chatsessionstore`, `./internal/api/chatsessions`, `./cmd/apid`, `./cmd/parityd`, and `./internal/platform/redisx`. |

The original parityd mount returned 503 for the two enhanced-history cases and
passed 29/31 on this corpus. The mount now uses the recorder's synthetic codec
key. The F4 fixtures exercise a sealed Unicode message, an empty enhanced
payload, standard plaintext, and plaintext legacy rows. The emulator tests also
cover failures when a key is absent, an envelope is corrupt, or a thumbnail
requires signing. The standard replay used zero Go-only expectations.

The corpus also covers owner isolation, deletion fences, missing credentials,
validation, session aliases, star filtering, visible offsets, tied cursor
ordering, tail pagination, and scoped clear with context invalidation. The one
surviving mutation at `internal/api/chatsessions/decode.go:197` would reject a
cursor of exactly 200 characters. The corpus covers empty and ordinary-length
cursors.
