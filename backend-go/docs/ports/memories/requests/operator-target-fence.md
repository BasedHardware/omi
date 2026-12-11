# Operator target fence (`TargetState`)

`GET /memory/admin/users/{uid}/non-active-route-report` is authenticated with the shared admin key as a service principal (`AuthAdminKey`, `Surface: SurfaceAdmin`). It reads the account named in the path. The shell's deletion gate keys on `principal.Tenant`, which is empty for a service principal, so the shell does not fence the target.

## Requested primitive

Add a constructor in the memories adapter that gives a `docstore.Live` for an operator acting on a named target:

```go
// TargetState names the account an operator route reads. Tenant is the validated
// path uid; Err reports the request context's end.
func TargetState(ctx context.Context, target string) (docstore.Live, error)
```

**Rules.**

- `target` must pass `docstore.Doc` validation, the same check `validDocumentID` applies in Slice 1. An invalid target is `400` before any read.
- The route reads only through `store.FencedRead(ctx, TargetState(...), target, fn)`. The transaction reads the **target's** deletion marker first. `ErrOwnerDeleting` maps to the shell's gate-refused reply, and a marker that cannot be read maps to the gate-unavailable reply. Neither ever counts as "allowed".
- `TargetState` is accepted only on routes declaring `AuthAdminKey` with `SurfaceAdmin`. A unit test asserts that no user-surface route constructs one.
- The adapter emits one structured log line per call, with no content:
  - `event=memory_admin_report`
  - `target_hash=sha256(target)[:16]`
  - `run_id_present`
  - `rows_scanned`
  - `outcome`

## Read bound

The report scans `users/{target}/non_active_memory_routes`, optionally filtered by `run_id ==`. It runs under a list budget and a document cap. When the budget runs out, the route answers `503` and never returns a partial report. The report's purpose is to prove there was no silent loss, so a truncated report would mislead.

## Tests

| Case | Expected |
| --- | --- |
| no key, or a wrong key, with any query | `403`, no read |
| valid key, invalid target id | `400`, no read |
| valid key, target with deletion marker blocking | gate refusal, no collection read |
| valid key, marker unreadable | gate unavailable |
| valid key, `run_id` filter | only matching rows counted |
| budget exhausted | `503`, no body |
