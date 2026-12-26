# Sync storage

- `TestMonotonicEnd` rejects stale and duplicate capture decisions and preserves the end time on equal timestamps.
- The [wiring fixture](../../api/synchttp/testdata/wiring/integration_test.go) covers upload custody, concurrent admission, capture and playback against the emulators. Run it explicitly as described in the [sync README](../../api/synchttp/README.md).

The receipt reader lists up to 512 objects and verifies up to 16 matching
manifests before returning half-open ranges. It never downloads media for
a probe. TestCaptureReceipts in cmd/apidreplay checks the object request
sequence against Python using the local Storage JSON API fixture.
