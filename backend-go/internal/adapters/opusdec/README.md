# opusdec: listen client frames to PCM16, as Python decodes them

The `listend` edge's frame decoder (RFC `go-listend` §3.2 step 4, §7 PR2). For each client
frame it produces exactly the bytes `ListenReceiver` (`backend/routers/listen/receiver.py`)
produces for that frame, so the PCM in an LEP1 batch is Python's own.

| Codec (after `NormalizeCodecFrame`) | Python | Go |
| --- | --- | --- |
| `opus`, `opus_fs320` | one `opuslib.Decoder(rate, 1)` per session; `decode(frame, frame_size=opus_decode_capacity(rate))` | `Opus` (cgo, libopus): one per session, output buffer of `DecodeCapacity(rate)` samples |
| `pcm8` | `audioop.lin2lin(audioop.bias(frame, 1, -128), 1, 2)` | `AppendPCM8`: high byte `b ^ 0x80`, low byte 0 |
| `pcm16` | the frame, unchanged (odd lengths too) | `AppendPCM16`; `ValidatePCM16` only reports odd length |

## Build

The pure part always builds. The libopus binding is `opus_cgo.go`, behind
`//go:build cgo && libopus`; every other build gets `opus_stub.go`, whose `NewOpus` returns
`ErrOpusUnavailable`. So `make check` and the static `workerd` image need no libopus.

```sh
# with libopus installed (pkg-config opus)
CGO_ENABLED=1 go test -tags libopus -race -count=1 ./internal/adapters/opusdec/
CGO_ENABLED=1 go test -tags libopus -run '^$' -bench . -benchmem ./internal/adapters/opusdec/
```

No Go module is added: the binding calls `opus_decoder_create`, `opus_decode` and
`opus_decoder_destroy` directly. Under `-tags libopus`, golangci-lint's depguard reports the
`unsafe` that cgo's `import "C"` implies; the image PR that adds a cgo CI target also adds
that one exclusion to `.golangci.yml`.

## Rules and the test for each

| Rule | Test |
| --- | --- |
| pcm8 output equals Python's `audioop` for every byte value and the edges 0x00, 0x7f, 0x80, 0xff | `TestPCM8MatchesPythonAudioopByteForByte`, `TestPCM8EdgeValues` |
| pcm8 writes every output byte, so a reused buffer leaks nothing | `TestPCM8OverwritesReusedCapacity` |
| pcm16 passes through unchanged, odd length included; alignment is only reported | `TestPCM16PassesBytesThroughAndOnlyReportsOddLength` |
| `opus_fs320` builds the `opus` decoder; codec normalisation equals `normalize_codec_frame` | `TestNormalizeCodecFrameMatchesPython` |
| The output capacity equals `opus_decode_capacity` (rate // 1000 × 120 ms) | `TestDecodeCapacityMatchesPython` |
| Codecs the edge does not decode (aac, lc3, unknown) are refused, never passed through | `TestNewRefusesCodecsTheEdgeDoesNotDecode` |
| A libopus status keeps its code, which Python's `OpusError.code` carries | `TestOpusErrorNamesTheLibopusStatus` |
| Without libopus, Opus is refused, never faked | `TestOpusWithoutLibopusIsRefusedNotFaked` |
| Opus output equals Python's `opuslib` byte for byte, frame by frame, with state carried across the session | `TestOpusMatchesPythonOpuslibByteForByte` (libopus build) |
| A rejected packet returns `*OpusError`, leaves `dst` unchanged and does not reset the decoder | `TestOpusRejectedFrameKeepsDstAndDecoderState` (libopus build) |
| No frame decodes past `DecodeCapacity`; a 120 ms packet fills it exactly | `TestOpusOutputIsBoundedByDecodeCapacity` (libopus build) |
| `Close` is idempotent and later frames get `ErrClosed` | `TestOpusCloseIsIdempotentAndRefusesLaterFrames` (libopus build) |
| A rate libopus refuses fails construction, as `opuslib.Decoder` raises | `TestNewOpusRefusesARateLibopusDoesNotSupport` (libopus build) |
| A closed decoder is not freed again by the collector; an unclosed one is freed by its cleanup | `TestCollectorFreesOnlyDecodersNobodyClosed` (libopus build) |

## Parity fixtures

`testdata/generate.py` writes them from the backend virtualenv, using the receiver's exact
decode expressions. It reads `opus_decode_capacity` out of `receiver.py`'s source and
imports `normalize_codec_frame`, so neither is copied by hand. The inputs are synthesized
deterministically, and a rerun on the same libopus writes the same bytes.

| Case | What it covers |
| --- | --- |
| `pcm8_edges` | 0x00, 0x7f, 0x80, 0xff, all 256 values, and random frames of 3 and 160 bytes |
| `silence_16k_20ms` | digital silence |
| `speech_16k_10ms`, `speech_16k_fs320` | synthetic voiced speech in 10 ms frames, and as `opus_fs320` (20 ms) |
| `music_16k_mixed_durations` | 2.5, 10, 20, 40, 60 and 120 ms packets in one stream |
| `speech_16k_packet_loss` | every seventh packet missing; Python does no concealment, and neither does Go |
| `corrupt_then_valid_16k` | four packets libopus rejects (`-4`), and one noise packet it accepts, in the middle of a stream |
| `speech_8k_20ms`, `speech_48k_20ms` | other Opus rates |

Generated with libopus 1.6.1 on arm64 (opuslib 3.0.1, Python 3.11.15). Decoder output is
promised identical only for the same libopus build, so the libopus parity test fails, with
instructions to regenerate, when the linked version or architecture differs. The image PR must
ship the libopus that Python's listen image loads, and regenerate the fixtures against it.

## Measured cost

Apple M5 Max, darwin/arm64, Go 1.27.0, libopus 1.6.1, 2026-12-10. The host was shared, with
a load average of about 21, so read these as an upper bound for this CPU. Each figure is the
range over three runs. Python was timed on the same host, decoding the same frames.

| Benchmark | Go ns/frame | Go allocs/op | Python ns/frame |
| --- | ---: | ---: | ---: |
| `BenchmarkDecodeOpus/speech_16k_10ms` (160 samples) | 6,580–7,750 | 0 | 14,900 |
| `BenchmarkDecodeOpus/speech_16k_fs320` (320 samples) | 10,600–12,900 | 0 | 23,800 |
| `BenchmarkDecodeOpus/speech_48k_20ms` (960 samples) | 35,100–38,900 | 0 | — |
| `BenchmarkDecodeOpus/music_16k_mixed_durations` (638 samples on average) | 29,100–31,800 | 0 | — |
| `BenchmarkDecodePCM8` (160 bytes) | 120–131 | 0 | 540 |

RFC §3.2 estimated about 35 µs per frame. At 16 kHz, a 20 ms frame took 11–13 µs here. GKE
x86 cores are slower than this CPU, so size the pods from a run on the target node type. The
decode itself allocates nothing: the caller passes `dst` back in, and the decoder reuses one
output buffer per session.
