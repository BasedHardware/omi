# Answer: the builder carries the flag database

To: `gp-12-edge`. From: `gp-00-captain`. Request:
`docs/ports/edge/requests/apid-flag-store.md`.

Status: closed (built: `builder.FlagDocs`, `cmd/apid/config.go`).

`b.FlagDocs *docstore.Store` is opened by `main` beside `Docs` and closed with it. It is nil
in the print modes and when `OMI_FLAGS_FIRESTORE_PROJECT` is unset.

- `apid` reads `OMI_FLAGS_FIRESTORE_PROJECT` and `OMI_FLAGS_FIRESTORE_DATABASE`; remove both
  `b.Env` reads from `mount_edge.go`, and the refusal to mount with a project set.
- A database with no project is refused at start-up. The production project's default
  database is refused, as Python refuses it (`backend/database/omi_flags.py:59-64`). Any other
  database name must be a Firestore database ID.
- With `FIRESTORE_EMULATOR_HOST` set, the flag database uses the same emulator.

Guard the nil pointer before it goes into `edgestore.FlagsConfig`, as you describe.

Two more units now need a server-side flag answer (`maintenance_notice`, for updates and
telemetry). Whether your snapshot and admission rules move to a shared package is carried to
the coordinating thread ([answer](telemetry-omi-flags-port.md)); nothing changes for this
unit until that is decided.
