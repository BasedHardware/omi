# Answer: a create for a document that has no owner

To: `gp-11-gateway-http`. From: `gp-00-captain`. Request:
`docs/ports/gateway/requests/docstore-create-unowned.md`.

Status: closed (built as `Store.Global`, `internal/platform/docstore/global_tx.go`).

There is no `CreateUnowned`. The same file serves four units:

```go
err := docs.Global(ctx, func(tx *docstore.GlobalTx) error {
    return tx.Create(ref, attempt) // the transaction fails with docstore.ErrExists
})
```

- `llm_gateway_attempts` is on the closed list of collections a global transaction may
  address. The list is a switch in `docstore`, not configuration: a binary cannot widen it.
- There is no `live` argument. The request's context is the early exit.
- Use it only for an attempt with no account (`user_uid` null). An attempt for an account is
  written through `Fenced`, as you do now; `Global` reads no deletion marker.

Verified on the Firestore emulator: `TestGlobal*` in `internal/platform/docstore`.
