# batchunit/shadow: Go batch decisions beside Python, for comparison only

Status: contracts only (C0). The lanes fill in `unit.go`, `service.go` and `rules/`.

The shadow watches a small internal cohort's batch units. It reads Python's batch state through
`PythonState`, runs Go's batch decisions through `batchunit.Service` with shadow adapters, and
records both sides in its own Postgres database through `Sink`, for comparison.

Guarantees the slice must keep, each enforced by a test in `cmd/batchshadowd` or the adapters:

- It reads Python's state and never writes it: `PythonState` has no write method, and the
  Firestore reader it is built on has none either.
- It makes no paid call. The binary has no vendor key, bucket or encryption secret, and the
  speech port returns a digest of Python's already-paid result, never transcript text.
- It writes nothing a user can see. Its only store is the `batch_shadow` database.
- It holds no transcript text or result URI. Rows expire, and erasing an owner removes them.

## Ports

| Port | Implemented by |
| --- | --- |
| `PythonState` | `internal/adapters/pythonbatch` |
| `Sink` | `internal/adapters/shadowsink` |
| `Admit` | `batchunit.Service.Admit` |

## Rules and the test for each

Filled in by the lanes.
