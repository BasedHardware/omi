# Sync storage

- `TestMonotonicEnd` rejects stale and duplicate capture decisions and preserves the end time on equal timestamps.
- The [wiring fixture](../../api/synchttp/testdata/wiring/integration_test.go) covers upload custody, concurrent admission, capture and playback against the emulators. Run it explicitly as described in the [sync README](../../api/synchttp/README.md).
