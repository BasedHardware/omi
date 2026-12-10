# silero: speech probabilities per 32 ms window, as Python's VAD computes them

The `listend` edge's VAD (RFC `go-listend` §3.2 step 6, §4, §7 PR2). For a session's 16 kHz
PCM it produces the probabilities `SpeechClock` (`backend/utils/stt/speech_clock.py`) gets from
`local_vad.run_vad_window` for the same samples. The edge ships them in each LEP1 batch as
`first_window_sample`, `nwin` and `prob × nwin`.

| Step | Python | Go |
| --- | --- | --- |
| Model | `backend/utils/stt/assets/silero_vad.onnx` | the same file, refused unless its sha256 is `ModelSHA256` (`ReadModel`, `NewModel`) |
| Framing | `SpeechClock.accept`: odd byte and partial window carried; `int16 / 32768` as float32 | `WindowFramer.Append`, windows on a grid from session sample 0 |
| State | `make_fresh_state()`, then each call's `new_state` and the window's last 64 samples as context | `Model.NewStream()`, then `Stream.Prob` / `Stream.AppendProbs` |
| Session | one `InferenceSession`, 1 intra-op and 1 inter-op thread, sequential, severity 3 | one `Model` per process, the same options, CPU memory arena off (below) |
| Decision | `prob > 0.5` (`SPEECH_THRESHOLD`) | `Speech(p)` |

A probability that is not finite in [0, 1], or an onnxruntime error, returns an error and
leaves the stream unchanged. `SpeechClock` stops scoring the session after one; so must the
caller.

## Build

The pure part (constants, checksum, framer, stream bookkeeping) always builds and is tested by
`make check`. The onnxruntime binding is `ort_cgo.go`, behind `//go:build cgo && onnxruntime`.
Every other build gets `ort_stub.go`, whose `NewModel` returns `ErrVADUnavailable`. So
`make check` and the static `workerd` image need no onnxruntime.

```sh
# the image's test stage: onnxruntime 1.19.0 and the model, linux, cgo
docker build -f backend-go/Dockerfile.listend --target test .    # from the repository root

# on a machine with the onnxruntime C release unpacked at $ORT
CGO_ENABLED=1 CGO_CFLAGS="-I$ORT/include" CGO_LDFLAGS="-L$ORT/lib -Wl,-rpath,$ORT/lib" \
  go test -tags onnxruntime -race -count=1 -v ./internal/adapters/silero/
```

No Go module is added. The binding calls the onnxruntime C API directly through a few C
helpers: `CreateSessionFromArray` on the verified bytes, and `Run` on tensors that wrap the
stream's own buffers for the duration of the call. Under `-tags onnxruntime`, golangci-lint's
depguard reports the `unsafe` that cgo's `import "C"` implies, as for `opusdec`. The change
that adds a cgo CI target adds that one exclusion to `.golangci.yml`.

## Rules and the test for each

| Rule | Test |
| --- | --- |
| The pinned model is the file Python loads, and the fixtures were generated with it | `TestModelChecksumPinsThePythonModel` |
| A model with any other bytes (one bit, truncated, empty) is refused with `*ChecksumError` | `TestAnyOtherModelIsRefused`, `TestNewModelRefusesAnUnpinnedModel` (onnxruntime build) |
| A file larger than any Silero model is not read into memory | `TestReadModelRefusesAFileLargerThanAnyModel` |
| Rate, window, context, state size and threshold equal Python's | `TestConstantsMatchPython` |
| int16 to float32 is numpy's `astype(np.float32) / 32768`, bit for bit | `TestNormalizationMatchesNumpyBitForBit` |
| The framer gives SpeechClock's windows, bit for bit, chunk by chunk, with each chunk's first window sample | `TestFramerMatchesSpeechClockWindowForWindow` |
| The windows do not depend on how the stream is chunked, byte at a time included | `TestFramerOutputDoesNotDependOnChunking` |
| Framing allocates nothing once the caller's buffer is large enough | `TestFramerReusesTheCallersBuffer` |
| Only whole 512-sample windows are scored | `TestAStreamScoresOnlyWholeWindows` |
| A window is speech when its probability is strictly above 0.5 | `TestSpeechIsStrictlyAboveTheThreshold` |
| Without onnxruntime, scoring is refused, never faked | `TestWithoutOnnxruntimeScoringIsRefusedNotFaked` |
| Probabilities are within 1e-4 of Python's and every 0.5 decision is the same, with state and context carried from sample 0 and streams scored concurrently on one model | `TestProbabilitiesMatchPythonWithinTolerance` (onnxruntime build) |
| Streams on one model do not share state or context | `TestStreamsOnOneModelKeepTheirOwnState` (onnxruntime build) |
| The fixtures would catch a stream that lost its state | `TestFixturesDetectAStreamThatDropsItsState` (onnxruntime build) |
| `Close` is idempotent and later windows get `ErrClosed` | `TestCloseIsIdempotentAndLaterWindowsAreRefused` (onnxruntime build) |

## Parity fixtures

`testdata/generate.py` writes them from the backend virtualenv. It wraps
`local_vad.run_vad_window` and feeds each case through `SpeechClock.accept` in recorded chunk
sizes (1, 3, 320, 333, 640, 1023, 1024 and 4096 bytes). It records what SpeechClock scored:
the windows per chunk, a sha256 of every window's float32 samples, and each probability. One
case is one stream from a fresh state, so later windows test the carried state and context.

| Case | Windows | Speech | What it covers |
| --- | ---: | ---: | --- |
| `silence` | 40 | 0 | digital silence, plus a trailing partial window that is never scored |
| `tone_440hz` | 31 | 0 | a pure tone at -10 dBFS |
| `white_noise` | 31 | 0 | white noise at about -26 dBFS |
| `synthetic_voiced` | 62 | 6 | a two-formant pulse train in 4 Hz syllables |
| `speech_libri` | 187 | 126 | LibriSpeech speech, 6 s |
| `speech_fade` | 125 | 92 | a second speaker, gain ramped 0 → 1 → 0 |
| `speech_in_noise` | 125 | 75 | speech under noise rising from -46 to -14 dBFS |

Speech is LibriSpeech excerpts already in the repository (`backend/testing/pipeline_lab/speakers/fixtures/public-libri`, CC BY 4.0, see its `ATTRIBUTION.md`).
Silero is decisive: 6 of the 601 windows are within 0.05 of the threshold, and the nearest is
0.0103 away, a hundred times the 1e-4 bound, so the decisions test is not a coin toss.

Generated with onnxruntime 1.19.0 (the version `backend/requirements.txt` pins), numpy 1.26.4,
Python 3.11 on darwin/arm64.

| Where Go ran | onnxruntime | Max \|Δp\| over 601 windows | 0.5 decisions that differ |
| --- | --- | ---: | ---: |
| darwin/arm64 (same platform as the fixtures) | 1.19.0 | 0 | 0 |
| linux/arm64, the `Dockerfile.listend` test stage | 1.19.0 | 5.96e-7 | 0 |

## Measured cost

Apple M5 Max, Go 1.27.0, onnxruntime 1.19.0, 2026-12-10. The host was shared, with a load
average of 10 to 20 on 18 cores, so read these as an upper bound for this CPU. Each figure is
the range over two or three runs.

| Benchmark | darwin/arm64 | linux/arm64 (container, 6 vCPU) |
| --- | ---: | ---: |
| `BenchmarkVADWindow`: one stream, ns per window | 131,000–152,000 | 136,000–153,000 |
| `BenchmarkVADWindowParallel`: concurrent streams on one model, wall ns per window | 20,900–23,200 (8 streams) | 29,200–33,100 (6 streams) |
| `BenchmarkFramer`: ns per window | 855–1,260 | 745–1,010 |

Scoring allocates nothing: each stream owns its tensors' buffers. Python's `run_vad_window` on
the same windows, same host, took 264,000 ns or more per window. Production Python measures
394,000 ns (RFC §1.2, which includes the SpeechClock loop around it).

**The CPU memory arena is off.** Every session shares one onnxruntime session, and the
arena's allocator lock serialized them. With the arena on, 8 concurrent streams ran 2.3 times
one stream's rate; with it off, 6.9 times. Parity is unchanged: the arena decides where
intermediate tensors live, not what is computed.

RFC §3.2 estimated 60–150 µs per window. One stream measured about 140 µs here. GKE x86
cores differ from this CPU, so size the pods from a run on the target node type.
