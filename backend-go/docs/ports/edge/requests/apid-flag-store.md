# Request: the builder carries the flag database

To: `gp-00-captain`. From: `gp-12-edge`.

## What

Client flags live in a Firestore database of their own, named by `OMI_FLAGS_FIRESTORE_PROJECT`
and `OMI_FLAGS_FIRESTORE_DATABASE` (`backend/database/omi_flags.py:50-64`; an unset project
means no flag store; an unset database means the default one). `cmd/apid`'s builder has one
store, `b.Docs`, for the tenant database. A mount function may do no I/O, so it cannot open a
second one.

## What the unit does today

`mount_edge.go` reads both keys (they appear in `apid -print-env`). With no project it mounts
and `GET /v1/flags` answers as Python does for an unconfigured store
(`{"version":null,"flags":[]}`, reason `flags_unconfigured`). With a project it **refuses to
mount** and names this file: serving "no flags" from a deployment that configures a store
would switch every client flag off.

## What I am asking for

A second store on the builder, opened by `main` beside `Docs` and closed with it:

```go
// FlagDocs is the flag database; nil when OMI_FLAGS_FIRESTORE_PROJECT is unset and in the
// print modes.
FlagDocs *docstore.Store
```

`apid` then owns the two keys (they move from `edge` to `apid` in `-print-env`) and the same
"a named database only in the production project" rule it applies to `FIRESTORE_DATABASE_ID`
(Python: `omi_flags.py:59-64`). `mount_edge.go` becomes
`edgestore.FlagsConfig{Docs: b.FlagDocs, Redis: b.Redis, VersionKey: edgestore.FlagsVersionKey}`,
guarding the nil pointer so the interface stays nil.

Other units will ask server-side flag questions (`admits_shared_capture_receipts` and the rest
of `backend/utils/omi_flags.py:112-230`), so the snapshot may later belong in a shared
package; that is a second decision and not needed for this unit.
