# Request: the two registration files, once the binaries exist

To: `gp-00-captain`, `wave0-cloud-harness`. From: `gp-19-folders`.

When this lane finished, this branch had merged `origin/go-port/integration` at
`911abdbeb42`, which has the `apix` type stubs and the archcheck API-unit role. The unit is
built on them: `folders.Unit(Ports) apix.Unit`, nine `apix.Route` values made with
`apix.Typed`, a full `apix.Policy` per route, `*apix.Error` for every refusal, and
`apix.Call` in every port. `make arch` is clean.

The integration branch had **no `cmd/apid`, no `cmd/parityd` and no harness**
(`docs/port-lane.md` absent). So these two owned files were **not created**: a
`package main` file with no `main` and no `builder` type would break `go build ./...`.

## `cmd/apid/mount_folders.go` (needs `builder` with `Docs *docstore.Store` and `Clock`)

```go
func mountFolders(b *builder) (apix.Unit, error) {
    store := folderstore.New(b.Docs, folderstore.UUID4)
    return folders.Unit(folders.Ports{Folders: store, Membership: store,
        Views: folderstore.UnportedViews{}, Clock: b.Clock}), nil
}
```

The unit reads no environment key. `Views` changes to the conversations unit's adapter when
`requests/conversation-views.md` lands.

## `cmd/parityd/unit_folders.go`

Registers the same `folders.Unit` through `apitest.Handler`, with the harness's seeded id
source in place of `folderstore.UUID4` so a created folder's id is reproducible
(`folderstore.New` takes the id source as an argument for this).

## For the shell's owner

- A port error the unit does not map is returned unchanged. `docstore.ErrOwnerDeleting`
  must reach the shell to become the gate response (contracts §4); the unit's tests assert
  only that it is passed through.
- `apix.BadJSON` takes the byte offset of the syntax error. This unit passes 0: its
  validation rules do not compute Python's offset. If the oracle compares `loc[1]`, the
  shell should decode the body before the unit's `decode` runs, or expose a helper.
- Policy first stated here for all nine routes (none has a manifest entry): `Auth`
  `AuthFirebaseUser`, `AuthAdminKeyUID`; `Deletion` `GateEnforced`; `RateLimit`
  `NoRateLimit()`; `Timeout` `TimeoutDefault`; `Surface` `SurfaceFirstPartyApp`;
  `DataDomain` `DomainConversations`; `MaxBodyBytes` 65536 with a body, `BodyNone` without.
  `apitest.CheckPolicies` was not run: these routes are on the legacy-missing baseline.
