# folders: oracle

Status when this was written (2026-12-10, lane `gp-19-folders`): **the corpus is unrecorded.**
This branch has merged `origin/go-port/integration` at `911abdbeb42`, which holds
`parity/units.json`, the captain's archcheck changes and the `apix` type stubs. It holds no
harness (`make parity`, `parity-record`, `parity-selftest`, `parity-mutate` and
`docs/port-lane.md` do not exist there), no `backend/testing/port_goldens`, and no
`cmd/apid` or `cmd/parityd`. No `PARITY` line exists for this unit. Nothing below claims a
comparison with Python.

## What was verified, by layer

| Layer | What | Result |
| --- | --- | --- |
| Compiled | `go build ./...`, `go vet` on both packages | clean |
| Lint | `make lint` (whole module) | 0 issues before merging the integration branch. After it, 10 findings, none in this unit: `tools/mountgen/main.go`, `tools/mountgen/main_test.go`, `tools/archcheck/api.go`, `internal/platform/apix/policy.go`, `internal/platform/apix/apitest/apitest.go`, all files that merge brought in. Nothing in `internal/api/folders` or `internal/adapters/folderstore` |
| Structure | `make arch` (the captain's API-unit role, `apix.Call` capability, `Reasons()` and DESIGN-note checks) | clean: 0 problems |
| Unit | `internal/api/folders/rules` (19 tests), `internal/api/folders` (10 tests on scripted ports) | pass, `-race` |
| Emulator | `internal/adapters/folderstore` (26 tests on the Firestore emulator, `-race`), including the routes driven over the real adapter | pass |
| Oracle | none | not run: no harness |

Command: `bin/omi-heavy run -- ./scripts/with-firestore.sh go test -race -count=1 ./internal/adapters/folderstore/... ./internal/api/folders/...`
(with a JDK and `firebase` on `PATH`).

## Corpus

65 `parity-case/v1` files in `parity/corpus/folders/`, each `given` + `when` with
`"then": null` and `"expect_go": null` (floor: 25). They are synthetic (`uid-test-1`,
`folder-*`, `conv-*`). The conversation seed was checked against
`models.conversation.Conversation.model_validate` in the lane's `backend/.venv`; nothing
else about the cases was run against Python.

| Rule id | Cases | What it covers |
| --- | --- | --- |
| `folders.list` | 4 | order by `order` then id; malformed rows dropped |
| `folders.defaults` | 3 | first list creates three system folders; any folder document blocks it |
| `folders.old-shape` | 6 | minimal old document, no `order`, no `revision`, lax-typed fields, malformed by id |
| `folders.create`, `folders.limit` | 6, 2 | defaults, order, 50-folder limit with and without system folders |
| `folders.get` | 3 | found, missing, malformed |
| `folders.update`, `folders.revision` | 7, 4 | sent fields only, null name ignored, null description clears, empty body, missing, first stamp of an old document |
| `folders.delete` | 8 | empty, with contents (named target, no target, old default folder), system, missing, into itself, missing target |
| `folders.reorder` | 4 | index as order, unknown ids, duplicates, empty |
| `folders.conversations` | 4 | page, include discarded with offset, missing folder, bad limit |
| `folders.move`, `folders.count` | 11, 5 | move, to none (null and empty), within one folder, discarded, stale count, dangling old folder, missing, deleted, locked, check order, missing folder |
| `folders.bulk` | 7 | move, empty, repeated ids, missing, locked, missing folder, bad body |
| `folders.validation` | 8 | 422 location and type |
| `D1` | 4 | move, create, first list and delete for an owner being deleted |
| `F1`..`F5` | 6 | `folders-move-basic`, `folders-f2-bulk-over-limit`, `folders-f3-bulk-unrenderable`, `folders-delete-with-contents*`, `folders-reorder-unknown` |

Open points the first recording will settle:

- The test principal header is written as `Bearer <test admin key>uid-test-1`, the form in
  the harness spec; the harness guide may want another placeholder.
- `folders-bulk-repeated-ids`: Go returns the number of ids sent (3). Python's
  non-transactional branch counts the documents its batch read returned; if that read
  collapses repeats, Python answers 2 and the Go rule changes to "distinct ids".
- `folders-list-old-shape-lax-types` and `folders-get-malformed`: Go's old-shape acceptance
  is narrower than pydantic's lax mode for timestamps (see `rules/README.md`).
- `folders-f3-bulk-unrenderable`: the seed is a guess at an unrenderable protected row
  (`data_protection_level: enhanced` with a non-ciphertext transcript). If Python renders
  it, the case needs a different seed.
- A body that is not JSON: Go answers the shell's `bad_json` 422 with offset 0; Python's
  `loc` carries the real offset (`requests/apix-and-registration.md`).
- Timestamps: Go serves `…Z` with six fractional digits only when non-zero, as pydantic
  does for a Firestore timestamp.

## Cost table

Measured: none (no harness). Designed costs are in `DESIGN.md` "Cost per unit". Known to
exceed Python today: every recount reads one projected document per kept member
(`requests/docstore-count-children.md`), so `cost_over` will be non-zero for any move case
whose folders hold more than one kept conversation until that request lands.

## Mutation run (by hand, 2026-12-10)

Mutation: make the move a blind write. In a temporary copy of `folderstore/move.go`, `Move`
read and decided in a `FencedRead` and then wrote `folder_id`, `folder_user_set` and the
folder counts in a separate `Fenced` transaction with no version precondition. The
working file was restored afterwards.

| Test | Unmutated | Mutated |
| --- | --- | --- |
| `TestMoveAndFinalizationWriteNeitherLosesTheOther` | pass (12 rounds) | **fail**, round 0: `counts must match membership: chosen=1 assigned=1` |
| `TestDeleteAndMoveIntoTheFolderLeaveNoMemberBehind` | pass (8 rounds) | **fail**, round 0: the move wrote into a folder the delete had removed (`document missing`) |

Both race tests are real concurrency against the emulator, not a forced interleaving: the
unmutated code must pass every round, and the mutant happened to fail on the first.
A weaker mutation, dropping only the `UpdateAtVersion` precondition while keeping the read
in the same transaction, is **not** detected by any test: Firestore's own transaction
isolation still aborts the conflicting commit, so the explicit version is a second fence,
not the only one.

`make parity-selftest` and `make parity-mutate` were not run: they do not exist yet.
