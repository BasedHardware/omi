# Conversation read oracle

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
