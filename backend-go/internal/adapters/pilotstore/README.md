# pilotstore: the parity fixture's Firestore and Redis side

Implements what the pilot unit (`internal/api/pilot`) needs from outside, on
`internal/platform/docstore` and `internal/platform/redisx`, writing the same documents the
Python v3 memories routes write so the parity runner can compare them. It is a fixture for the
parity harness ([docs/port-lane.md](../../../docs/port-lane.md)), not a reference adapter: the
memories port deletes it with the pilot. The tests need the Firestore emulator and Redis
(`make check` starts both).

## Rules and the test for each

| Rule | Test |
| --- | --- |
| The platform goes on an existing `users/{uid}` and the device on `users/{uid}/client_devices/{id}` in one fenced transaction; a user with no document is refused and nothing is written; a later request keeps the first sighting and the sign-up platform | `TestRegisterWritesThePlatformAndTheDeviceInOneFencedTransaction` |
| Headers that name no known platform or device write nothing | `TestRegisterWritesNothingForHeadersThatNameNoDevice` |
| A write is skipped while its Redis throttle key is held, as Python's ten-minute lock does | `TestRegisterSkipsAWriteWhileItsThrottleKeyIsHeld` |
| An owner being deleted gets nothing written and nothing listed; the marker's raw status is returned for the gate | `TestAnOwnerBeingDeletedGetsNothingWrittenAndNothingRead` |
| A list returns only the owner's rows, newest first, and refuses a window past 500 rows instead of guessing | `TestListReturnsOnlyTheOwnersRowsNewestFirstInsideTheWindow` |
