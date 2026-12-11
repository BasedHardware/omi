# Slice 1 oracle

Pass 4 records all 52 candidates on the Python app and Firestore emulator.
Parityd mounts R3–R5 with fixture dependencies. R1 and R2 await the
committed-row renderer. The production factory holds Slice 1 on Python.
R7–R12 remain held on Python under the lane design.

| Departure | Evidence |
| --- | --- |
| D1 | Deleting-owner cases for all five routes and an emulator fence refusal |
| CW-1 | Emulator stale-snapshot precondition after a second writer commits |
| CW-2 | Tombstone cases for all five routes and an emulator refusal |
| CW-5 | Index intent and app-summary cases. The emulator verifies the intent commits with the edit, `requested_at` is Firestore server time, and `due_at` is request time |
| CW-9 | Emulator Dream fixture commit and rollback. Parityd currently provides a no-op fixture |
| CW-10 | Deferred cases for all five routes and handler tests for recovery outcomes |

An earlier emulator mutation run removed the tombstone refusal and replaced
the versioned write with an existence-only update. Both custody tests caught
the changes.

The Python oracle includes Home invalidation on successful edits. Go parity
requires resolving that contract with the Home owner. The captain owns any `expect_go` entries for approved
departures.

## Replay

Python source `02637f6a4fba`, harness `199c96a6807e`. Go passed 19 of 52
cases (0.37), with 33 failures and zero execution errors or cost overruns.
The comparator self-test detected all 241 injected differences. Go mutation
testing is gated on parity reaching 1.00.

The remaining differences include the held R1/R2 mounts, Home invalidation,
intent and fence departures, and the opaque R5 event revision. The frozen
generated-ID rule accepts hyphenated UUIDs. R5 persists a 32-hex revision.
