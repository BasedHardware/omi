# Omi Device Go SDK (`omidevice`)

Protocol helpers + optional BLE scan/listen for the Omi wearable.

## Default build (no hardware)

```bash
go test ./...
go test -race ./...
```

The race-enabled suite exercises streaming-transcriber readiness with in-memory
WebSocket connections; it needs no device, API credentials, or network service.
Parakeet ignores PCM until its server sends `ready`, while Deepgram accepts PCM
as soon as its connection is established. If the Parakeet server closes the
stream before `ready` (for example 1013 `capacity_full` or `service_not_ready`),
`AppendPCM` and `Stop` return an error wrapping its `*websocket.CloseError`, so
callers can retry or switch engines.

`ParakeetWSURL` overrides an existing `sample_rate`, including percent-encoded
query keys, and emits one rate parameter. Other query parameters retain their
original encoding and relative order.

Exports UUIDs, `StripPacketHeader`, STT helpers. `Scan` / `Listen` / `ListenPayload` / `ReadCodec` return `ErrBLEDisabled`.

## BLE build (`-tags ble`)

Uses [`tinygo.org/x/bluetooth`](https://github.com/tinygo-org/bluetooth) (CoreBluetooth on macOS, BlueZ on Linux). Compiles on desktop darwin/arm64.

```bash
go test -tags ble ./...
go run -tags ble ./examples/...   # if present
```

```go
devices, err := omidevice.Scan(ctx, 5*time.Second)
err = omidevice.ListenPayload(ctx, devices[0].ID, func(payload []byte) {
    // Opus/PCM frames with 3-byte header stripped
})
if errors.Is(err, omidevice.ErrDisconnected) {
    // Linux only: out of range or powered off, call ListenPayload again to reconnect
}
```

Mirrors Python `print_devices` / `listen_to_omi` in `sdks/python/omi/bluetooth.py`.

### Limitations

- Needs Bluetooth permission/adapter; CI and headless hosts stay on default build.
- `Listen` / `ListenPayload` detect a lost connection on Linux only, from BlueZ's `Connected` property or its `UnknownObject` error once it has removed the device. On macOS and Windows they never return `ErrDisconnected` and block until the context is done, so give the context a deadline or watch for packets that stop.
- macOS device IDs are CoreBluetooth identifiers (not always classic MACs).
- `ReadCodec` relies on GATT Read; may fail if characteristic is notify-only on some firmware.
