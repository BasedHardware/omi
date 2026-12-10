DESIGN: one writer (`gp-00-captain`) owns the swarm's integration branch and every file two lanes depend on, and turns the contracts' "enforced mechanically" rows into `tools/archcheck` rules, a generated mount list for `cmd/apid`, and a merge round that refuses what a rule refuses.

# integration: the branch, the shared files, the mechanical rules

Lane `gp-00-captain`, unit `integration`, wave 0 of the Go port swarm (2026-12-10).
Product code read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551`.
Contracts: knowledge base `projects/backend-target-architecture/go-port-swarm/contracts.md`
(§1, §8, §10 and §12 are implemented here).

This lane ports no unit and reviews no unit's product correctness. It keeps
`go-port/integration` green and the structure honest. Nothing here is merged to `main`,
deployed, or opened as a pull request.

## What lanes can rely on now

Read this section if you are another lane; the rest is the reasoning.

- **Branch.** `origin/go-port/integration` is the only shared base. Pick it up with
  `git fetch origin && git merge origin/go-port/integration`. Only this lane pushes it; it
  is never force-pushed and is always an ancestor of `lane/gp-00-captain`.
- **Registry.** `backend-go/parity/units.json` is the unit registry. Only this lane edits it.
- **Mount file.** A unit's only file in `cmd/apid` is `mount_<name>.go`, declaring exactly one
  `func mount<Name>(b *builder) (apix.Unit, error)`. The builder it receives:

  ```go
  type builder struct {
      Docs  *docstore.Store // nil when apid only prints (-print-env, -print-routes)
      Redis *redisx.Client  // nil when apid only prints
      Queue *queue.Store    // nil in wave 0: see "The queue" below
      Clock clock.Clock
      Log   *slog.Logger
  }
  // Env is the only way a mount file reads configuration. It records the key against the
  // unit being mounted; -print-env prints the record.
  func (b *builder) Env(key string) (value string, ok bool)
  ```

  A mount function does no I/O, reads every key it needs **before** it validates any (so a
  missing key does not hide the keys after it from `-print-env`), and must not dereference
  `Docs`, `Redis` or `Queue`: it passes them to adapter constructors, which store them.
- **Never commit `cmd/apid/units_gen.go`.** It is generated here from the mount files present.
- **Docs.** `internal/api/<dir>` needs `docs/ports/<unit>/DESIGN.md` with headings
  `Implicit state` and `Crash and race table`, where `<unit>` is `<dir>` or `<dir>` with
  hyphens (`internal/api/actionitems` is satisfied by `docs/ports/action-items/DESIGN.md`).
- **Reasons.** An API package that declares constants of type `apix.Reason` must declare
  `func Reasons() []apix.Reason` returning one slice literal that names each exactly once.
- **Requests.** One new file `docs/ports/<your unit>/requests/<name>.md`. It is read when your
  branch is merged, and answered by the change itself or by
  `docs/ports/integration/answers/<unit>-<name>.md`.
- **The pilot unit** (`internal/api/pilot`, harness lane) is under the same docs rule: its
  write scope in `units.json` includes `docs/ports/pilot/**` for that reason.

## Python behaviour being replaced

Citations are at `e9e08bd04a0`.

| What | Python today | Go here |
| --- | --- | --- |
| The route table | One tuple, `ROUTER_MOUNTS` (`backend/app_roles.py:187`), included in order by `mount_routers` (`backend/app_roles.py:338-344`), imported by `backend/main.py:49-50`. Every new router edits that one literal | One `mount_<unit>.go` per unit; the list is generated (`cmd/apid/units_gen.go`) |
| Which routers a process mounts | `OMI_ROLE` (`backend/app_roles.py:160-161`, `:317-327`) | Out of scope for wave 0: `apid` mounts every mount file present. Role selection is deploy configuration, decided when a unit ramps |
| Configuration | Read at import and per call, for example `backend/main.py:139` (`CORS_ALLOWED_ORIGINS`) and `:170-172` (per-method timeouts) | Read once: `cmd/apid/config.go` for the process, `b.Env` for a unit; `apid -print-env` lists every key with its unit |
| Firebase user auth | `verify_token` (`backend/utils/other/endpoints.py:157`), `get_current_user_uid` (`:312`), with the `<ADMIN_KEY><uid>` form at `:170-188` | `cmd/apid/auth.go` wires `internal/adapters/firebaseauth.Verifier` behind `apix.Authenticator` |
| Admin key | `has_valid_admin_key` (`backend/utils/admin_key.py:8`) | `apix`'s one constant-time comparer, wired in `auth.go` |
| Internal caller identity | `verify_configured_cloud_tasks_oidc` and its variants (`backend/utils/cloud_tasks.py:745-813`) | `apix`'s OIDC authenticator, wired in `auth.go` |
| Non-tenant Firestore reads | Direct client calls on root collections, for example `backend/database/apps.py:58,70,76,83` | `docstore.Store.ReadGlobal` / `ScanGlobal`, which refuse tenant paths |
| Redis commands | `redis-py` calls, for example `backend/database/redis_db.py:186` (`delete`), `:423` (`incr`), `:521` (`ttl`), `:701` (`expire`), `:833` (`set ... ex, nx`) | Typed methods in `redisx/cmd_keys.go` over the existing `Do` |

What I could not read: production values of `OMI_ROLE` per service and the deployed
`ADMIN_KEY_AUTH_ENABLED`. Neither decides anything in this lane's code: `apid` is not deployed.

**Subtract list.** Nothing in this lane ports Python behaviour, so nothing is dropped as dead.
Deliberately not built: role selection (`OMI_ROLE`), CORS and the per-method timeout map (the
shell's, lane `gp-01-apix`), any admin or debug route in `apid`, and a queue handle with no
unit that enqueues (below).

## Reads

- Firestore, from `docstore/global_read.go` only: one document (`ReadGlobal`) or one bounded,
  projected page of one root collection (`ScanGlobal`) per call, for whatever non-tenant
  collection the calling adapter names. Paths under `users/` and `account_deletions/` are
  refused before any RPC.
- Redis, from `redisx/cmd_keys.go`: whatever key the calling adapter names. The helpers add no
  key of their own.
- `cmd/apid` at start-up: the process environment, once.
- Git: `origin/main`, `origin/lane/*` (merge rounds).

## Writes

- Git: `lane/gp-00-captain` and `go-port/integration`. Nothing else.
- Redis, from `cmd_keys.go`: the caller's key (`SETEX`, `SET NX`, `GETDEL`, `DEL`, `INCR`,
  `EXPIRE`). A Redis value is a cache or a counter, never the record of custody, money or
  deletion (contracts §6).
- Firestore: none. `global_read.go` adds no write.
- Queue, buckets, paid or external calls: none.

## Cost per unit

- `ReadGlobal`: 1 Firestore read per call (1 for an absent document: Firestore bills the
  lookup). `ScanGlobal`: 1 read per returned row, minimum 1 per query. Python today pays the
  same reads for the same queries; the difference is the bound (limit 1 to 500, projection
  required) where Python streams a whole query.
- `cmd_keys.go`: one round trip per command. No paid call anywhere in this lane.
- A merge round costs local CPU only: one `make check` through `omi-heavy`.

## The production number that would prove it

None of this serves. The numbers that will matter once a unit ramps, and that this lane's
structure exists to keep honest, are the shell's `omi_api_requests_total{reason="unknown"}`
(zero) and, for global reads, the Firestore read count per request on catalog routes against
the Python baseline. For the branch itself the number is local: merge rounds whose
`make check` is green over merge rounds run, recorded in `rounds/`.

## Implicit state

| State | Why it is safe, or what makes it explicit |
| --- | --- |
| **The integration branch.** Who may write it is a convention, not a server rule: GitHub does not protect `go-port/integration` | Explicit record: every commit on it is a commit of `lane/gp-00-captain` (ancestor-or-equal), pushed second. A round begins by fetching it and refusing to continue if `origin/go-port/integration` is not an ancestor of the local lane branch: a foreign commit is then visible, named in the round file, and merged or reported, never overwritten (no force) |
| **A half-finished round.** A merge is local until pushed | Nothing is pushed until the round's last step. `origin/go-port/integration` therefore only ever moves from one fully checked state to the next. What a dead round leaves is local: an in-progress merge (`MERGE_HEAD`) or unpushed merge commits on the lane branch. The next round starts with `git status` and `git log origin/lane/gp-00-captain..HEAD`; an in-progress merge is aborted, unpushed commits are re-checked before any push |
| **Each lane's last seen head.** Detecting a rewritten branch needs the previous head | Two records. The remote-tracking ref `refs/remotes/origin/lane/<lane>`, which the round's fetch updates with a non-forcing refspec, so Git itself rejects a non-fast-forward update; and the `seen` column of `docs/ports/README.md`, committed each round, which survives a lost worktree. A lane whose `seen` SHA is not an ancestor of its new head is refused |
| **`units_gen.go` freshness.** A generated file can lag the mount files | `TestMountListIsFresh` runs `mountgen -check` and fails `make check`; the round regenerates after every merge. Lanes never commit the file, so there is one writer |
| **`go.sum` drift against `origin/main`.** Another program can add a dependency on `main` | Every round merges `origin/main` first, then `go build ./...`; a dependency this lane adds is one commit with its reason. `go.mod`/`go.sum` are never hand-merged: on conflict take both requirement sets and run `go mod tidy`, then build |
| **`mount` order.** Units mount in generated order | Sorted by function name; `apix.Server.Mount` refuses duplicate method+pattern, so order cannot change which handler serves a route |
| **`builder.Env` attribution.** The "current unit" is a field set by the mount loop | Mounting is sequential in `main`, before any goroutine starts. The builder is not safe for concurrent use and says so |
| **Process-local caches, globals, background threads** | None in this lane's code. `firebaseauth.Verifier` caches the JWKS (its README); `apid` holds one verifier for the process |

## Crash and race table

No tenant data is written by this lane, so "what a concurrent account deletion sees" is the
same in every row: nothing of this lane's. `ReadGlobal`/`ScanGlobal` cannot address
`users/` or `account_deletions/`.

| Step | Durable at that point | Who finishes | What a retry sees |
| --- | --- | --- | --- |
| I die mid-round, before any push | `origin/go-port/integration` at the previous checked state; lanes' branches untouched | The next round (resumed lane or a new captain session in the same worktree; the lane branch is also in the host's shared object store) | `git status` shows a merge in progress or unpushed commits; abort or re-check, then continue from the first unmerged lane. Merging the same lane head twice is a no-op |
| I die between pushing `lane/gp-00-captain` and `go-port/integration` | The lane branch is ahead of the integration branch by checked commits | The next round's first push | `origin/go-port/integration` is an ancestor of `origin/lane/gp-00-captain`: push the same commit. Lanes saw the older, still green, integration state meanwhile |
| Two lanes push while I merge | Their new commits are on their branches | The next round | This round merged the heads it fetched; the README's `seen` column says which. Nothing is lost: a later head is a fast-forward of a seen head or it is refused |
| `origin/main` moves under me | The round's `git merge origin/main` took the head it fetched | The next round merges the newer `main` | A frozen path changed on `main` and broke swarm code: the round file records it and the swarm side adapts (never a frozen file edited in a merge resolution: take `main`'s side for every frozen path) |
| A lane force-pushes | Its old head is in my `seen` record and tracking ref | The lane's owner | The non-forcing fetch rejects the ref update and `git merge-base --is-ancestor <seen> <new>` fails: the lane is not merged, the round file says "history rewritten" with both SHAs |
| A lane's merge breaks `go build`, `make arch`, its tests or its parity run | Nothing: the merge is aborted or reverted locally before any push | The lane's owner, from the round file | The same head is refused again with the same note until the lane pushes a fix |
| `go-port/integration` push is rejected (someone else wrote it) | Their commit | Me, same round | Fetch, verify what the foreign commit touches, merge it into the lane branch (never force), re-run the checks, push again; name it in the round file |
| `mountgen` dies while writing `units_gen.go` | The old file: it writes a temporary file in the same directory and renames | Re-run | The old list, or the new one; never a torn file |
| `apid` gets SIGTERM with requests in flight | Whatever the handlers' own fenced writes committed | `apix.Server` drains, then `Shutdown` with its own deadline (contracts §2); `apid` only passes the signal context | A client retry; idempotency is the unit's (`call.Operation`) |

## Departures from Python

This lane has no parity corpus: its oracle is structural (below). The contracts' shared
departures that land here:

| Id | Python | Go | Asserted by |
| --- | --- | --- | --- |
| D10 config-read-once | Env read at import and per call (`backend/main.py:139,170-172`) | `b.Env` records every key; `apid -print-env` prints them by unit | `TestPrintEnvListsEveryKeyAUnitReads` (`cmd/apid/main_test.go`) |
| D4 one implementation per mechanism | The admin-key check exists in `utils/admin_key.py:8` and per-router copies | One authenticator per `AuthClass`, wired once in `auth.go` | `TestEveryWiredAuthClassHasOneAuthenticator` (`cmd/apid/auth_test.go`) |
| A1 undecided verifier | A certificate fetch failure inside `verify_token` is not an `InvalidIdTokenError`, so it leaves `_resolve_current_user_uid` unhandled (`backend/utils/other/endpoints.py:356-360`) | The Firebase authenticator answers `503 {"detail":{"code":"auth_unavailable","retryable":true}}` with `Retry-After: 1`, reason `auth_unavailable`; it never accepts and never reports a good token as invalid | `TestFirebaseUserAnswersAsPythonsUserDependencyDoes` (`cmd/apid/auth_test.go`), cases "keys unavailable" and "caller cancelled" |
| registration | One literal every router edits (`backend/app_roles.py:187`) | One file per unit, generated list | `TestMountListIsFresh`; `tools/mountgen` tests |

## Decision

### archcheck (contracts §12 rows assigned to this lane)

Each rule is its own commit with the fixture that motivated it; fixtures use a unit name the
checker has never seen. No existing rule is relaxed.

1. **`roleAPI`** (`roles.go`): `internal/api/<unit>` and its subpackages (a `rules` directory
   stays `roleRules`; bare `internal/api` has no role). It may import its own unit subtree,
   `internal/platform/apix`, `clock` and `crypt`; not the queue, not a job or stream family,
   not another unit, not an adapter, no client library, and none of the family's banned
   standard library (`net` covers `net/http`). Job and stream families may not import an API
   family. Before this rule `internal/api/<unit>` fell through to `roleFamily` with family
   `internal/api`, so every unit would have been one family that may import the queue: the
   new role is a tightening.
2. **Adapters may import API families** (`roles.go`): stated and tested, because an adapter
   implements a unit's ports. An adapter still may not import another adapter.
3. **`apix.Call` is a capability** (`ports.go`, `escape.go`): in an API family, an interface
   method, a named function type and a function-typed field or parameter that take a context
   must take `apix.Call`. Outside `internal/platform/apix` and its subpackages, a `Call` may
   not be stored in a struct or minted with a `...ForTest` constructor in non-test code, and
   the typed escape check (`go` statements, stored or returned closures, bound methods) treats
   `apix.Call` exactly as it treats `queue.Guarded`.
4. **`Reasons()` is a closed list** (`closed.go`): in an API package, `func Reasons()` must
   return one slice literal naming every package constant of its element type exactly once,
   and a package that declares constants of type `apix.Reason` must have it.
5. **Docs** (`docs.go`): the unit root `internal/api/<dir>` needs a README (as a family does)
   and `docs/ports/<unit>/DESIGN.md` containing Markdown headings `Implicit state` and
   `Crash and race table` (case-insensitive). `<unit>` matches `<dir>` ignoring hyphens.

6. **A platform package may import its own `rules` subpackage** (`roles.go`). This is the one
   widening of an existing rule, made when `gp-01-apix`'s stubs were merged: its brief puts the
   shell's pure parts in `internal/platform/apix/rules`, and the platform rule refused every
   `rules` import. The queue already has the same allowance; the `rules` role still holds that
   package to pure standard library, and another platform package's rules stay refused.
   Rollback: revert the commit and have `apix` inline its rules.

`checkReaderUse` is **not** widened: `ReadGlobal` and `ScanGlobal` are methods of
`docstore.Store`, not of the unfenced `Reader`, so no new package needs the reader.

Two shapes for the unit-name mapping in rule 5: (a) read `parity/units.json` and take the
unit whose `go_paths` names the directory; (b) match directory and docs name ignoring
hyphens. Chosen: (b). It keeps the checker's property that a path classifies itself with no
list to edit, and does not make `make arch` depend on a registry another tool also parses.
Its cost is that two units whose names differ only by hyphens would share a note; the
registry has none and `lanecheck` keeps write scopes apart.

Two shapes for rule 4's "which constants": (a) look up a type named `Reason` in the package,
as `States()` looks up `State`; (b) use the function's own result element type. Chosen: (b),
because the type is `apix.Reason`, declared in another package. `States()` and `Terminals()`
keep their existing check unchanged.

### `cmd/apid`

| File | Owner | Holds |
| --- | --- | --- |
| `main.go` | captain | flags `-print-env`, `-print-routes`; open dependencies; mount; serve; drain |
| `config.go` | captain | `lookupEnv`; the process's own keys, read once into a typed `config` |
| `builder.go` | captain | `builder`, `Env`, the `mount` row type |
| `auth.go` | captain | `firebaseauth.Verifier`, the admin-key comparer and internal OIDC into `apix.Authenticators` |
| `units_gen.go` | captain, generated | `func mounts() []mount`, sorted |
| `mount_<unit>.go` | that unit's lane | one `func mount<Name>(b *builder) (apix.Unit, error)` |
| `main_test.go`, `auth_test.go`, `README.md` | captain | |

- `apid` binds `127.0.0.1` unless `APID_LISTEN_ADDR` names another address.
- It serves only what units mount through `apix.Server`, plus the server's own health,
  readiness and metrics. It has no admin, debug or erase route of its own (`cmd/jobd` is not
  a model).
- `-print-env` and `-print-routes` mount every unit with no dependencies opened and print;
  they need no environment. If a mount function fails while printing, `apid` prints what was
  read, says on stderr that the unit's list may be incomplete, and exits 1.

Two shapes for registration: (a) a hand-edited slice in `main.go`; (b) a generated file from
one function per file. Chosen: (b). (a) is the literal five pairs of pull requests collided
on last week; (b) leaves no line two lanes edit.

**The queue.** `queue.Open` validates the kinds it is given and refuses an undeclared kind at
enqueue, so a handle opened before the units are known could enqueue nothing. In wave 0 no
mounted unit declares a job kind, so `apid` opens no queue, reads no `DATABASE_URL`, and
`b.Queue` is nil. Reserved shape for the first unit that asks (by request file): an optional
`func kinds<Name>() []queue.Kind` in the unit's mount file, collected by `mountgen`, so `main`
can open the queue with every unit's kinds before it mounts any. Not built until asked.

### `tools/mountgen`

Standard library only. `go run ./tools/mountgen ./cmd/apid` parses each non-test
`mount_*.go`, requires exactly one top-level `func mount<Name>(b *builder) (apix.Unit, error)`
in it (wrong signature, none, two, or a duplicate name is an error naming the file), and
writes `units_gen.go` sorted by name through a temporary file and a rename. `-check` writes
nothing and exits 1 when the file on disk differs; `TestMountListIsFresh` runs it.

### Shared additions (new files only)

- `docstore/global_read.go`: `Store.ReadGlobal(ctx, ref Ref, dst any) (bool, error)` and
  `Store.ScanGlobal(ctx, scan GroupScan) ([]ScanRow, error)`. Both refuse `users` and
  `account_deletions` (and any path under them) with `ErrPath` before any RPC; `ScanGlobal`
  keeps `ScanCollection`'s bounds (limit 1 to 500, projection required). Emulator tests.
- `redisx/cmd_keys.go`: `SetEX`, `SetNX`, `GetDel`, `Del`, `Incr`, `Expire`, `TTL` over `Do`,
  each mapping an unexpected reply shape to `CallError{KindRejected, "UNEXPECTED"}` as `Get`
  does.

### Merge procedure

A round runs when the coordinating thread asks, and once after the shared additions land.

1. `git status` clean and no merge in progress; `git fetch origin main go-port/integration`;
   `origin/go-port/integration` must be an ancestor of `HEAD`.
2. `git fetch origin 'refs/heads/lane/gp-*:refs/remotes/origin/lane/gp-*'` and the same for
   `lane/wave0-cloud-harness`, without `+`: a rewritten branch is rejected by Git and recorded.
3. `git merge origin/main` (never a rebase). `git diff --name-only origin/main HEAD` must list
   only swarm paths (`docs/ports/integration/lanes.tsv` is the list).
4. For each lane with new commits, in wave-table order: the `seen` SHA must be an ancestor of
   the new head; ownership check (`go run ./tools/parity lanecheck -base HEAD -head
   origin/lane/<lane> -unit <unit>` once the harness is merged, `docs/ports/integration/ownscheck.sh
   <lane>` before that and for lanes with no registry entry); `git merge --no-ff`;
   `go run ./tools/mountgen ./cmd/apid`; `go build ./...`; `make arch`; the lane's package
   tests; `make parity UNIT=<unit>` and `make parity-rerecord UNIT=<unit>` once the harness
   exists, through `omi-heavy`. On any failure: `git merge --abort`, or revert that one merge,
   write `rounds/<UTC timestamp>.md` saying what the owner must change, and go on. A lane is
   never fixed here.
5. Act on new `docs/ports/*/requests/*.md`: make the shared-file change the contracts allow,
   or answer in `answers/<unit>-<name>.md`.
6. Rebuild `docs/port-map.yaml` (append each unit's `sources.yaml` under its unit name; the
   `finalization` and `batch` families stay byte-identical) and `docs/ports/README.md` (one
   row per unit).
7. `omi-heavy run -- make check` once; record the outcome in the round file.
8. Push `lane/gp-00-captain`, then the same commit to `go-port/integration`. Never force.

### Corrections to the contracts found while building

Recorded here because the contracts live in another repository; the coordinating thread
carries them over.

- §1 and §12 say a unit's name "equals the directory name under `internal/api`". The wave
  table gives `internal/api/actionitems` to unit `action-items` (and `appscatalog`,
  `phonecalls`). The docs rule therefore matches ignoring hyphens.
- §12 names `tools/archcheck/docs.go` for the DESIGN rule; the pilot unit has no
  `docs/ports/pilot` in its seed write scope. Added to `units.json`.

## Oracle

Structural, as the brief requires:

- one fixture test per archcheck rule above that fails without the rule (`tools/archcheck`);
- `TestMountListIsFresh` and `tools/mountgen`'s own tests;
- the ownership check run against a scratch commit that strays outside its Owns (below);
- `make check` green on `go-port/integration` with the reference unit `edge` mounted.

### Ownership check, demonstrated (2026-12-10)

The scratch commit `afb82a8a817` was built with Git plumbing on top of
`origin/lane/gp-19-folders` (`28fbc64a417`) and never pushed. It adds one file inside the
lane's Owns (`backend-go/internal/api/folders/extra.go`) and edits two outside it.

```
$ backend-go/docs/ports/integration/ownscheck.sh gp-19-folders afb82a8a817f1083d4120b33e147811b3018924d
REFUSED gp-19-folders: outside its Owns: backend-go/cmd/apid/units_gen.go
REFUSED gp-19-folders: outside its Owns: backend-go/go.mod
exit=1
```

Rewritten history, with `seen.tsv` holding the scratch commit as the lane's last seen head
and the lane's real head offered:

```
$ backend-go/docs/ports/integration/ownscheck.sh gp-19-folders 28fbc64a4179b27198f8a87482f90f9c90d60251
REFUSED gp-19-folders: history rewritten: afb82a8a817f1083d4120b33e147811b3018924d (last seen) is not an ancestor of 28fbc64a4179b27198f8a87482f90f9c90d60251
exit=1
```

The same script accepts the eleven lane branches pushed at that time except
`wave0-cloud-harness`, which carries its own copy of `backend-go/parity/units.json`.

ETA: 7 hours of lane time for steps 1 to 5 (archcheck 2.5, mountgen and `cmd/apid` 2.5 once
`gp-01-apix`'s types are merged, shared additions 1, DESIGN and registry 1), then about 0.75
hour per merge round, most of it `make check` waiting in the host queue.
