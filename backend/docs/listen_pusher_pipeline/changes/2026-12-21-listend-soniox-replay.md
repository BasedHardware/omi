# Soniox stream replay in Go

The [Go engine](../../../../backend-go/internal/stream/listen/soniox/README.md)
replays synthetic PCM, provider controls and final words. It cannot dial a
provider, accept a client or persist a transcript. The optional typed replay
section accepts only zero. Leave it absent on deployed snapshots.

The differential test runs Python's provider reducer and sends both sets of
callbacks through the existing Python merge, encryption and client projection
using local emulators. No batch authority, runtime writer, new lifecycle
epoch writer, grant, secret, chart or production change is included.
