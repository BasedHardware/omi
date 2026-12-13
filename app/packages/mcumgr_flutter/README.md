# mcumgr_flutter (vendored)

Nordic's [mcumgr_flutter](https://github.com/NordicSemiconductor/Flutter-nRF-Connect-Device-Manager)
0.4.2 (BSD-3-Clause, see `LICENSE`), vendored so that each firmware update attempt is isolated:

- A manager key may carry an attempt suffix (`<device>#<attempt>`). The native side strips it to
  find the peripheral, and every progress, state and log event carries the full key, so a later
  attempt never receives an earlier one's events.
- `kill` cancels an upgrade in progress, closes (iOS) or releases (Android) the transport, and
  silences the attempt's callbacks.
- A failed update reaches Dart as `McuUpdateFailure`, with the native state it failed in, so the
  app can tell a failure before any image data was sent from a later one.
- iOS queues the first manager request before the central manager can report its state, accepts a
  per-accessory Bluetooth grant, and retries a peripheral lookup once (previously patched into the
  stock plugin at pod install).

Not vendored: the example app, the mock-log asset and its test dependency.
