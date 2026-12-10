# Request: the HTTP shell, the API-family archcheck role, and what this unit does when they land

To: `gp-00-captain`, `gp-01-apix`. From: `gp-19-folders`.

When this lane finished, `origin/go-port/integration` (at `24cf205c307`) held
`parity/units.json` and the captain's archcheck changes (the API-unit role, `apix.Call` as a
capability, the `Reasons()` and DESIGN-note checks), and this branch has merged it. It had no
`internal/platform/apix`, no `cmd/apid` builder, no `cmd/parityd` and no harness. So the unit
is written shell-independent and these files were **not created**:
`internal/api/folders/unit.go`, `cmd/apid/mount_folders.go`, `cmd/parityd/unit_folders.go`.
A `package main` file with no `main` and no `builder` type would break `go build ./...`.

## What is needed from the owners

1. `internal/platform/apix` with `Call`, `Input`, `Output`, `Route`, `Policy`, `Error`,
   `Reason`, `Unit`, the 422 helpers, and `apitest` (`gp-01-apix`).
2. Nothing more from `tools/archcheck`: with the integration branch merged, `make arch`
   reports 12 findings in `internal/api/folders`, all "takes a context but no apix.Call"
   (11 port methods and the route handler field). They clear when `folders.Call` is replaced
   by `apix.Call` (the table below).
3. `cmd/apid/builder.go` with `b.Docs` (`*docstore.Store`), `b.Clock` and `b.Env`.

## The switch, file by file (mechanical; no behaviour changes)

| Stand-in today (each marked `CLEANUP-NOTE`) | Becomes |
| --- | --- |
| `folders.Call` (`types.go`) | `apix.Call` in every port and adapter signature |
| `folders.Input`, `folders.Output`, `folders.Route` (`wire.go`, `routes.go`) | `apix.Input`, `apix.Output`, `apix.Route` with a `Policy` |
| `folders.Reason`, `folders.ResponseError` (`reasons.go`) | `apix.Reason`, `*apix.Error`; `ReasonInvalidRequest` is dropped in favour of the shell's, and `invalid()` uses the shell's 422 helpers so `msg` and `input` are filled |
| status and method constants in `reasons.go`, `routes.go` | unchanged (a family may not import `net/http`) |

Policy for all nine routes (none has a manifest entry; first stated in Go): `Auth`
`AuthFirebaseUser` and `AuthAdminKeyUID` (Python `get_current_user_uid`), `Deletion`
`GateEnforced`, `RateLimit` `apix.NoRateLimit` (the Python routes declare none), `Timeout`
default, `Surface` app, `MaxBodyBytes` 65536 on the five routes with a body and
`apix.BodyNone` on the four without.

Then add:

```go
// internal/api/folders/unit.go
func Unit(p Ports) apix.Unit { return apix.Unit{Name: "folders", Routes: New(p).Routes(), Reasons: Reasons()} }

// cmd/apid/mount_folders.go
func mountFolders(b *builder) (apix.Unit, error) {
    store := folderstore.New(b.Docs, folderstore.UUID4)
    return folders.Unit(folders.Ports{Folders: store, Membership: store,
        Views: folderstore.UnportedViews{}, Clock: b.Clock}), nil
}
```

The unit reads no environment key. `cmd/parityd/unit_folders.go` registers the same
`folders.Unit` through `apitest.Handler`, with the harness's seeded id source in place of
`folderstore.UUID4` so a created folder's id is reproducible.

An adapter error the unit does not map is returned unchanged: `docstore.ErrOwnerDeleting`
must reach the shell to become the gate response (contracts §4).
