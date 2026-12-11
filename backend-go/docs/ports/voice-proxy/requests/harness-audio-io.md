# Request: parity harness audio I/O for Slice 2

To: `gp-00-captain` (platform). From: `gp-45-stt-tts-proxy`.

Slice 2 of `../DESIGN.md` cannot be recorded with today's case schema. Three of its routes
need things the harness does not yet model:

- **V8 `POST /v1/stt/transcribe`** takes a `multipart/form-data` upload: a `file` part with
  binary audio, a filename and a content type, plus a `diarize` form field. `when.json` cannot
  express that.
- **V8** runs a duration-probe child process (`backend/utils/stt/duration_probe.py`) on the
  uploaded bytes. Cases need either real fixture audio, or a `given.providers` row named
  `stt-duration-probe` that both sides consult, answering an integer or an exit class (2 = 400,
  other = 503).
- **V9 `POST /v2/tts/synthesize`** and **V10 `POST /v1/tts/synthesize`** answer `audio/mpeg`.
  On the Gemini path the response is streamed and produced by `ffmpeg`, so the bytes depend on
  the encoder build. `then` needs a body assertion by kind (status, content type, non-empty,
  MP3 frame sync at offset 0) rather than byte equality.

Ask:

1. A `when.multipart` field (parts with name, filename, content type and base64 body).
2. A provider-row kind for local subprocess probes.
3. A `normalize` rule `binary-audio-mpeg` that compares the body by kind.

Edge's `harness-binary-bodies` request covers (3) in part; this request extends it rather than
duplicating it.

Until then, Slice 2 is covered by Go unit tests only and records no parity cases. Slice 1
needs none of this.
