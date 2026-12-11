# pilot: the parity harness's fixture unit

Not a port. It is the smallest Go draft of the Python v3 memories list and create routes
(`backend/routers/memories.py`) that the parity runner can drive, and it exists to prove the
harness ([docs/port-lane.md](../../../docs/port-lane.md)): a faithful draft scores 1.00 against
the recorded cases in `parity/corpus/pilot`, and a broken one scores less. The memories port
owns this package from here on and deletes it when the real unit lands.

Every decision is a pure function. `internal/adapters/pilotstore` does the I/O and
`cmd/parityd/unit_pilot.go` is the HTTP glue. It was written before the shared shell could
serve a unit, so it does not mount on `apix`; a real unit does
([DESIGN](../../../docs/ports/pilot/DESIGN.md)).

## Rules and the test for each

| Rule | Test |
| --- | --- |
| Any deletion marker blocks the request with Python's 403 unless its status restores access | `TestGateBlocksEveryMarkerUnlessItsStatusRestoresAccess` |
| The list query is validated in Python's order: integers, device scope, cursor; limit is clamped to 1..500 | `TestDecodeListBoundsLimitAndOffsetAndRefusesWhatPythonRefuses` |
| A page is offset, then limit | `TestPageAppliesOffsetThenLimit` |
| The list reply is a bare array with the capability headers and Python's timestamp form | `TestListReplyIsABareArrayWithCapabilityHeadersAndPythonTimestamps` |
| A create body without content is refused with FastAPI's 422; the fixture persists nothing | `TestDecodeCreateRefusesABodyWithoutContentAndPersistsNothingItself` |
| A client device needs a known platform and an eight-digit hex hash | `TestDeviceIdentityNeedsAKnownPlatformAndAnEightDigitHexHash` |
| The sign-up platform is set once; platforms used is a union | `TestPlatformFieldsSetSignupOnceAndUnionThePlatformsUsed` |
| The Python recorder accepts the same synthetic admin key as the shell's test kit, so one case's headers authenticate on both runtimes | `TestThePythonRecorderUsesTheShellsTestAdminKey` |
