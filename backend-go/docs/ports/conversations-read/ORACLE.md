# Conversation read oracle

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
