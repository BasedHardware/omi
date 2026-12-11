# pilot: the parity harness's fixture unit

Not a port. It is the smallest Go draft of the Python v3 memories list and create routes
(`backend/routers/memories.py`) that the parity runner can drive, and it exists to prove the
harness ([docs/port-lane.md](../../../docs/port-lane.md)): a faithful draft scores 1.00 against
the recorded cases in `parity/corpus/pilot`, and a broken one scores less. The memories port
owns this package from here on and deletes it when the real unit lands.

The fixture exposes both routes through `pilot.Unit`. Both are mutations because
device registration can write before validation, including on the list GET.
The create fixture validates bodies up to 1 MiB and does not persist memories.
See the [design](../../../docs/ports/pilot/DESIGN.md).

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
