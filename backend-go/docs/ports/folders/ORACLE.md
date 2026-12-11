# Folders oracle

Recorded 65 synthetic cases on the Firestore emulator. Go replay used local Firestore and Redis at integration base
`ca5edc7eeac4d2d2ad29eff23ad0cc6d903e95be`. The four mapped Python source files match
`origin/main` at `decc2bd6a7542adc69d1123900840e8931dd338f`. The recorder identifies their
last source commit as `012329830a9e`.

```text
PARITY unit=folders score=0.72 passed=47 total=65 failed=18 errors=0 unexplained=107 cost_over=10 rules_uncovered=0 stale=0 executed=65 comparisons=2278 python=012329830a9e harness=6b60f54abd19
SELFTEST unit=folders mutations=8 cases=67 applied=292 detected=292 missed=0
```

`make parity-record UNIT=folders` recorded every case. `make parity UNIT=folders` used a
temporary named-factory registration. The integration lane owns the permanent registrations
([parityd](requests/parityd-registration.md), [apid](requests/apid-registration.md)).
`make parity-mutate UNIT=folders` requires a passing baseline and remains pending.

## Replay differences

| Area | Observation |
| --- | --- |
| CRUD and reorder | The JSON content type on empty 204 replies and early refusal of system-folder deletes now match. `folders-get-malformed` still differs on the 500 response envelope. |
| Bulk move | `folders-bulk-repeated-ids` returns two distinct conversations on both sides. The F2 bulk cap produces Go 422 and Python 404 in `folders-f2-bulk-over-limit`. |
| Home invalidation | Moves and deletes with contents expose pending [shared mutation wiring](requests/home-invalidation.md). |
| Conversation views | The [read adapter](requests/conversation-views.md) owns the remaining response projection differences. `folders-f3-bulk-unrenderable` returned 200 on both sides. |
| Owner-deletion cases | All four matched. |

## Measured reads

| Case | Python | Go |
| --- | ---: | ---: |
| `folders-conversations-basic` | 7 | 13 |
| `folders-conversations-include-discarded-paged` | 7 | 11 |
| `folders-move-folder-missing` | 6 | 7 |

The runner flagged ten cases for read cost. The move and list flows retain the owner fence.
Folder recounts still use projected member scans pending accounted transaction aggregation.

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
