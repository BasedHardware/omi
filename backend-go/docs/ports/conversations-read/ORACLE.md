# Conversation read oracle

## Round 12

Measured on `1961f51dd5922cf59c8846f17ddfb2c3e11849f0` on 2026-12-11
UTC with Python `02637f6a4fba` and parity harness `58981b0b233a`. The
[approved read budgets](../integration/answers/conversations-read-round-11-read-cost.md)
are six reads for archive count and three for the anonymous private share.

| Check | Result |
| --- | --- |
| `make parity UNIT=conversations-read` | 53/53, score 1.00, 0 errors, 0 unexplained differences, 0 cost overruns |
| `make parity-selftest UNIT=conversations-read` | Comparator 227/227 (100%), token checks 8/8 |
| `make parity-mutate UNIT=conversations-read SEED=1` | 16/20 killed (80%), 4 survivors, 0 must-kill survivors, 0 unbuilt |
| `go build ./...`, `go vet ./...`, `make arch`, `make lint` | Passed, 0 lint issues |
| Firestore and Redis race tests | 5 packages passed across the conversation API, conversation views, `apid`, and `parityd` |

The Round 12 runner used the recorded HTTP cases and adapter or mount
package tests. Replay accounted for all 16 kills. Seed 1 selected zero
must-kill mutants for this unit.

## Round 11

Base `f310f4d4638fcf73928501fa81200e942e4993c4`. The archive
count and hidden-noise walks use one empty-collection tombstone probe
per Firestore snapshot for multi-row scans. If the collection has any
markers, the walk checks each candidate by document ID. The emulator
test covers both paths and refusal during account deletion.

The pinned replay reproduced two read-cost overruns and zero response
or effect differences. The archive case now takes six reads, down from
eight, against Python's four. The private-share case takes three against
Python's one. The [Captain request](requests/round-11-read-cost.md)
specifies the two budgets and the corresponding HTTP outcomes.

The Python recorder added a detail with an explicit note emoji and a
diagnostic transcript with out-of-order and tied provider timestamps.
Both cases pass against the Go draft.

| Check | Result |
| --- | --- |
| Reverse-order Python re-record | 53 cases and manifest reproduced byte-for-byte |
| Go replay | 51/53, score 0.96, all 53 executed, 0 errors, 0 unexplained differences, 2 cost overruns, 0 uncovered rules |
| Comparator self-test | 227 detected, 0 missed |
| Official Go mutation run | Baseline gate stopped replay on the two cost failures |
| Diagnostic Go mutation replay | 16/20 detected (80%, up from 14/20), zero must-kill survivors, seed 1 |
| Build, vet, architecture, lint | Passed, 0 lint issues |
| Postgres, Firestore and Redis race tests | 11 packages passed, including the conversation views, folders, and conversation writes |
| H9 replay | Folders 65/65, conversations write 52/52 |
| Lanecheck against Round 11 | 0 violations |

The diagnostic replay ran the frozen runner's compiled overlays and
credited only new differences or increases above the unmutated Go
read measurements on the two known budget failures. The provider
case detected the unstable tie order. The detail case detected the
lost emoji field.

Replay measured 2026-12-11 at 08:38 UTC with Python `02637f6a4fba`
and harness `150508ba082e`.

## Pass 4

Round 6 base `ca5edc7eeac4`. List and folder pages use the projected
fields and update time from the same fenced scan. A one-document
tombstone probe covers multi-row pages when the collection is empty.
Otherwise the page checks each candidate's marker in the same snapshot.
The emulator test covers a concurrent update, a tombstone without an
`id` field, and a protected candidate.

Owner detail keeps the note metadata and returns an empty transcript
for the recorded malformed legacy enhanced string. Other protected
forms still require their own decoder and projection coverage.

| Check | Result |
| --- | --- |
| Build, vet, architecture, lint | Passed, 0 lint issues |
| Conversation API and adapter race tests | Passed with local Postgres, Firestore and Redis |
| Lanecheck | 0 violations against Round 6 |
| Go replay | 49/51, score 0.96, all 51 executed, 0 response or effect differences |
| Comparator self-test | 213 detected, 0 missed |
| Mutation run | Baseline below 1.00 |

All ten list read-budget overruns cleared. Two cost gates remain:

| Case | Python reads | Go reads | Promotion gate |
| --- | ---: | ---: | --- |
| `conversations-read-count-archive` | 4 | 8 | Keep count on Python pending a visibility-safe aggregate that excludes separately stored tombstones. |
| `conversations-read-shared-private` | 1 | 3 | Keep shared reads on Python. The Go draft already uses one fenced snapshot. Batching the document fetches would reduce RPCs while the three document reads would still exceed the budget. |

The recorded corpus and budgets are unchanged.

## Pass 3

Round 5 base `3f7f2769fede`. Legacy owner detail now renders stored
`processing` and `in_progress` rows with no transcript, batch owner or
deferred enrichment. The emulator tests cover both states and keep batch
projection outside this slice.

| Check | Result |
| --- | --- |
| Build, vet, architecture, lint | Passed, 0 lint issues |
| Conversation API and adapter race tests | Passed with local Postgres, Firestore and Redis |
| Lanecheck | 0 violations against Round 5 |
| Go replay | 38/51, score 0.75, 12 cost overruns, 1 detail projection failure |
| Comparator self-test | 213 detected, 0 missed |
| Mutation run | Baseline below 1.00 |

List needs the storage owner's fenced scan to return the snapshot update
time along with the projected fields. Count remains on Python while the
storage owner works out a visibility-safe aggregate. Shared reads still
exceed the recorded budget. Protected detail still needs an agreed
metadata projection for unreadable transcripts. See the
[Round 5 storage answer](../integration/answers/conversations-read-pass-2-integration.md).

## Pass 2

Python `02637f6a4fba` recorded 51 cases on the Firestore emulator.
The corpus includes owner detail, list, count, hidden-noise day buckets,
public shares, and empty and missing media. The comparator self-test
detected 213 of 213 injected differences.

The Go draft keeps the owner deletion fence and uses the conversation's
current visibility for public shares. Standard multipart detail hydrates
the manifest and immutable parts in one read-only transaction. The
emulator race test replaces the parent and retires a part during the
read. The in-flight read returns the old revision and the next read
returns the new revision.

| Check | Result |
| --- | --- |
| Python recording | 51 recorded, 0 failed |
| Comparator self-test | 213 detected, 0 missed |
| Go replay | 36 passed, 15 failed, all 51 executed |
| Mutation run | 20 mutants generated. The baseline gate stopped replay before running them. |

The remaining replay failures cover list, archive count and shared read
budgets, plus detail projections outside the supported standard slice.
List pages hydrate the projected candidates to recover Firestore's
server update timestamp and check tombstones. The draft count uses a
bounded scan with per-row visibility checks. The shared route checks the
owner's marker and the current conversation even when the Redis entry is
stale. The Python cost limits remain in the corpus.

SECURITY-FINDING: count=1 (redacted — see private tracker SCA-8351)

The recorder could not run the successful recipient fixture because its
identity lookup requires outbound Firebase access. Two synthetic missing
media cases filled the corpus after substituting the unrecorded inputs.
The corpus has no successful recording-presence case. Its Go storage port
checks object metadata and rechecks the conversation fence before returning
a positive result.

The folder adapter's one-view and paged-view tests run on Firestore. The
actual folder unit registration and its mounted list and move replay remain
with the integration owner. Search and richer Home/admission projections
remain on Python.
