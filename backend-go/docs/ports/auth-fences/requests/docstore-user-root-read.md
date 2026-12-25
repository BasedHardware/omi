> Superseded by `Store.ReadTenant` in the main port. This proposal describes the original read budget.

# Request: one-read, field-masked read of a tenant's `users/{uid}` root document

To: `gp-00-captain` (owner of `internal/platform/docstore`). From: `gp-33-auth-fences`. Blocks: Slice 1 (`authfences.BYOK`) at its
1-read-per-miss budget (`auth-fences/DESIGN.md` §4.3).

## What

G3 reads `users/{uid}.byok` on each cache miss. Python reads that one field (`database/users.py:380-413`). No `docstore` method can do it
in one read that `archcheck` allows outside `docstore`:

- `ReadGuarded` addresses only `users/{owner}/{collection}/{id}` (`docstore.go:195-224`), never the root.
- `ReadGlobal` and `ScanGlobal` refuse any `users/` path (`global_read.go:16-19,144-147`).
- `Reader.Lookup` is reserved for `pythonbatch` and `pushdsettings` (`tools/archcheck/roles.go:163-192`).
- `FencedRead` with `Tx.Get` works, but it reads the deletion marker first and then the whole document: 2 reads per miss, with no mask.

## Ask

```go
// ReadTenantRoot reads the fields named in mask from users/{live.Tenant()}: one document
// read. It does not check deletion authority and must never authorize a write or an
// external effect. found is false, with no error, when the document is absent; an RPC
// failure is an error, never "absent".
func (s *Store) ReadTenantRoot(ctx context.Context, live Live, mask []string, dst any) (found bool, err error)
```

- The owner is `live.Tenant()`, with no separate owner argument, so a caller can read only the tenant it was admitted for. An empty
  tenant is `ErrPath`.
- `live.Err()` is checked before and after the call, as in `ReadGuarded`.
- `mask` is required and non-empty (`[]string{"byok"}` for G3). A field outside the mask never reaches `dst`, so the rest of the user
  document (profile, settings) is not transferred or decoded. How it is done is yours: a masked `BatchGetDocuments`, or a single-document
  query with `Select(mask...)`. Either is one read.
- Absence, decode failure and RPC errors are classified as in `ReadGuarded` (`classifyMarkerRead`, `Undecodable`).

The caller (`authfences`) builds `Live` from the fence's `Admit` arguments: `Err()` = `ctx.Err()`, `Tenant()` = `Principal.Tenant`.
The fence runs after the shell's deletion gate (`admit.go:79-95`), which has already read the marker for this request. The fence's result
only selects which BYOK providers count as validated, and it never writes. So the marker read inside `FencedRead` would add a read without
adding protection.

## Why not the fallback

`FencedRead` is the fallback if this is declined: 2 reads per miss, the whole document, and the §4.3 bound doubles. Slice 1 can ship on
it, with the budget restated before ramp.
