# Slice 1 oracle

Parityd serves R1–R5 with fixture recovery and Dream ports. The production
factory holds Slice 1 until the recovery adapter is available. Indexed edits
also require the Dream adapter and the serving Python search consumer.

| Departure | Evidence |
| --- | --- |
| D1 | All five deleting-owner cases pass. The emulator also exercises refusal by the transaction fence. |
| CW-1 | The emulator rejects a stale write precondition after a second writer commits. |
| CW-2 | All five tombstone cases return 404 with zero writes. Python records 200 and persists the edit with Home invalidation. |
| CW-5 | Ten cases create the durable index intent at four writes versus Python's three. The emulator verifies server `requested_at`, request-clock `due_at`, and rollback with the edit. App-summary edits produce no intent. |
| CW-9 | Emulator Dream fixture commit and rollback coverage. Parityd uses a no-op Dream fixture. |
| CW-10 | All five deferred cases pass. Emulator handler tests cover unavailable, ineligible, and healed outcomes, including a fresh transaction after recovery. |

The edit rotates Home's source version, clears the cached transcript projection,
and dirties the link and feed control in the same transaction. The generated-ID
rule compares the 32-hex Home and event revisions.

## Replay

Python source `02637f6a4fba`, harness `4dc67ce48a18`. Go passed 37 of 52
cases (0.71) with zero execution errors. The comparator detected all 247
injected differences. Go mutation testing requires 1.00 parity.

The ten CW-5 misses are `discarded-events`, `discarded-summary`,
`discarded-title`, `events-out-of-range`, `ok-events`, `ok-summary`,
`ok-title`, `summary-clear-native`, `title-empty`, and `title-index-intent`.
The five CW-2 misses cover title, starred, visibility, summary and events.
Captain-owned expectations for these departures are pending. The Python
recordings remain the comparison baseline.

There were zero timestamp-related misses. R1 and R2 obtain the Firestore
version from a fenced re-read and normalize it within the case execution
window. A later edit can rotate the source version before the read, in which
case the original projection has a null `updated_at`. The
[docstore request](requests/docstore-commit-time.md) describes how to obtain
the committing transaction's timestamp directly and remove the extra read.
