# Silero VAD

The cgo build uses ONNX Runtime 1.19.0 and the SHA-256 pinned Python model.
The adapter shares one single-threaded ORT session across sockets. Each socket
carries its own 512-sample grid, 64-sample context, recurrent state, and odd
PCM byte remainder.

Run the tagged test with the ORT headers and libraries on the C compiler and
dynamic loader search paths.

```sh
CGO_ENABLED=1 go test -race -tags silero ./internal/adapters/silero
```

`TestMatchesPython` checks the Python-generated fixtures at a tolerance of
0.0001 and requires identical decisions at 0.5. Regenerate them with
`testdata/generate.py` using Python's production ONNX Runtime version.
