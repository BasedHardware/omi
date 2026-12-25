# Listen edge protocol, version 1 (LEP1)

`listend` (Go) sits in front of the Python `/v4/listen` handler. In **passthrough** mode it
relays bytes both ways and never parses audio. In **edge** mode it decodes the client's audio
and sends Python one binary WebSocket message per batch of frames, in the format below, plus
the client's text messages unchanged. Python answers on the same socket: its own messages go to
the client unchanged, and one message type, `edge_control`, is for the edge alone.

This file is normative. The golden vectors in
[`testdata/listen-edge-v1/`](testdata/listen-edge-v1/) are part of it: an implementation in any
language decodes every `valid_*` vector to its `batch` and encodes that batch back to the
exact `hex`, and rejects every `invalid_*` vector with the named `error`. The Go codec is
`internal/stream/listen/lep`; its tests load these files.

Python reference: `backend/routers/transcribe.py:listen_handler`,
`backend/routers/listen/receiver.py:receive_data` and `_handle_text`,
`backend/utils/transcribe_decisions.py:normalize_codec_frame` and `validate_audio_format`.

## Which sessions use the edge

A session is in edge mode only when **all** hold; otherwise it is passthrough. Python's
defaults apply to absent keys (`codec=pcm8`, `sample_rate=8000`, `channels=1`,
`custom_stt=disabled`), and the last value of a repeated key wins, as in Starlette.

| Condition | Why |
| --- | --- |
| `codec` is exactly `opus`, `opus_fs320`, `pcm16` or `pcm8` | the codecs the edge decodes; `opus_fs320` uses the `opus` decoder (`normalize_codec_frame`) |
| `channels` is exactly 1 | multi-channel sessions mix per-channel prefixes in Python |
| `validate_audio_format(codec, sample_rate)` accepts | otherwise Python closes 1003 itself, so the edge must not front-run it |
| the rate is one LEP1 carries: 16000 for `opus`, `opus_fs320` and `pcm16`; 8000 or 16000 for `pcm8` | the VAD grid and batch timing are defined for these rates only |
| `custom_stt` is not exactly `enabled` | a custom-STT client sends its own transcripts |
| `sample_rate` and `channels` are plain decimal integers | anything Python might parse differently stays Python's decision |
| the user is in the cohort: `bucket(uid, "listend_edge_v1") < percent` | rollout; see [Cohort](#cohort) |

The edge forwards the client's raw query string unchanged, including absent keys: a missing
`language` stays missing.

## AudioBatch

All integers are little-endian. One binary WebSocket message is one batch.

| Offset | Field | Type | Meaning |
| --- | --- | --- | --- |
| 0 | magic | 4 bytes | ASCII `LEP1` |
| 4 | type | u8 | `0x01` AudioBatch; no other type exists in v1 |
| 5 | flags | u8 | bit 0 `tiny`, bit 1 `decode_failed`, bit 2 `vad_present`, bit 3 `flush_reason_gap`; bits 4–7 are zero |
| 6 | seq | u32 | per-session batch sequence: the first batch is 0 and each next one is the previous plus 1 |
| 10 | n | u16 | frame count, at least 1 |
| 12 | rate | u32 | sample rate of the decoded PCM: 16000 or 8000 |
| 16 | frames | n × 16 bytes | per frame: `recv_unix_ns` i64, `raw_len` u16, `pcm_len` u32, `claim_len` u16 |
| | raw | Σ raw_len | each frame's bytes exactly as the client sent them, concatenated in frame order |
| | claims | Σ claim_len | each frame's claim, concatenated in frame order; `claim_len` 0 means none |
| | pcm | Σ pcm_len | each frame's decoded PCM16LE mono, concatenated in frame order |
| | vad | 10 + 4·nwin | only when `vad_present`: `first_window_sample` u64, `nwin` u16, then `nwin` × f32 probability |

- **Frame.** `recv_unix_ns` is the wall-clock time the edge received the client's message.
  Python processes the frames in order, using each frame's own `recv_unix_ns` as `now`.
- **Raw.** Archived by Python exactly as received. A frame is at most 65535 bytes.
- **PCM.** Exactly the bytes Python's own decoder would have produced for the frame: the Opus
  decoder's output for `opus`/`opus_fs320`; for `pcm8`, each unsigned byte `b` becomes the
  signed sample `(b − 128) << 8` (`audioop.lin2lin(audioop.bias(data, 1, -128), 1, 2)`); for
  `pcm16`, the raw bytes themselves, so an odd length is possible. `pcm_len` 0 in an ordinary
  frame means the decoder returned nothing without an error; Python archives that frame raw.
- **Claim.** A client text message that is a JSON object with `"type": "capture_evidence_frame"`
  is a claim on the next binary message. The edge folds it, byte for byte, into that frame
  instead of forwarding it as text. A newer claim replaces an unpaired one, and the next binary
  message consumes it whatever it turns out to be (tiny, failed, or audio), as in Python. A claim
  over 65535 bytes is forwarded as text instead (a barrier), and Python pairs it with the next
  frame that carries no claim of its own, which is what it does today.
- **Kinds.** A batch is exactly one of:
  - *audio*: neither `tiny` nor `decode_failed`. Every frame has `raw_len` ≥ 3.
  - *tiny*: one frame of 0–2 bytes with `pcm_len` 0. Python archives it raw if non-empty.
  - *decode_failed*: one frame of ≥ 3 bytes that the decoder rejected, with `pcm_len` 0.
- **VAD.** Silero probabilities on the session's 16 kHz grid: 512-sample windows, a 64-sample
  context, LSTM state kept for the whole session and fresh at session sample 0. Window `i` of
  the block covers session samples `first_window_sample + 512·i` to `+512`. The block is only
  present in an *audio* batch at 16000 Hz, with `nwin` ≥ 1 and every probability finite and in
  [0, 1]. Known deviation: Python creates its `SpeechClock` lazily (`receiver.py`), while the edge
  grid starts at session sample 0; the shift is under 32 ms.
- **flush_reason_gap.** Set only on an *audio* batch that was flushed because more than 100 ms
  passed after its last frame was received. It is informative; Python reads timing from
  `recv_unix_ns`.

### Validation order

A receiver checks in this order and reports the first failure. Each failure is one of the
error classes the vectors name.

1. Fewer than 16 bytes: `truncated`.
2. Magic is not `LEP1`: `bad_magic`.
3. Type is not `0x01`: `unknown_type`.
4. Any of flag bits 4–7 set: `unknown_flags`.
5. `tiny` with `decode_failed`, or either of them with `vad_present` or `flush_reason_gap`:
   `flag_conflict`.
6. `n` is 0: `empty_batch`.
7. `tiny` or `decode_failed` with `n` ≠ 1: `flag_conflict`.
8. `rate` is not 16000 or 8000: `bad_rate`. `vad_present` with `rate` ≠ 16000: `bad_vad`.
9. The frame table does not fit: `truncated`.
10. A frame's lengths contradict its kind (a tiny frame over 2 bytes or with PCM, a non-tiny
    frame of 2 bytes or fewer, a failed frame with PCM): `length_mismatch`.
11. The raw, claim and PCM sections do not fit: `truncated`.
12. With `vad_present`: the block header does not fit, or the probabilities do not: `truncated`;
    `nwin` is 0, or a probability is not finite or outside [0, 1]: `bad_vad`.
13. Bytes remain: `trailing_bytes`.

A sender never produces an invalid batch: the Go encoder applies the same checks and adds
`too_large` for a frame or batch whose lengths do not fit their fields.

### Receiver behaviour

- Python closes the socket **1011** on a malformed batch and on any `seq` other than the
  previous plus 1 (the first is 0). Loss is never silent; a closed session is reconnected by
  the client.
- Batches and text share one socket, so their order is the order the client sent them in.

## Flushing

The edge appends each decoded frame to a pending batch and sends the batch when the first of
these holds. A flush with nothing pending sends nothing.

| Trigger | Rule |
| --- | --- |
| Duration | the batch's decoded audio reaches `coalesce_ms`: 40 ms until Python's first `edge_control`, then as told |
| Receipt gap | the next frame arrives more than 100 ms after the batch's last frame, or 100 ms pass with none: flush with `flush_reason_gap` |
| Age | the batch's oldest frame was received 250 ms ago |
| Size | the encoded batch, without its VAD block, exceeds 64 KiB, or it holds 65535 frames |
| Text barrier | the client sends text other than a claim: flush, then forward the text unchanged |
| Tiny frame | a binary message of 2 bytes or fewer: flush, then send it alone as a *tiny* batch |
| Decode failure | flush, then send the frame alone as a *decode_failed* batch |
| Close or drain | the client closes or the edge drains: flush, then close |
| Python closes | Before acknowledgment, the edge takes at most one ready client message without waiting and attempts a final flush. Skip both steps for policy (1008), account deletion (4005), or a failed account deletion check (1013 with `Account deletion state unavailable; retry later`). |

Text is an ordering barrier: `end_checkpoint` drains Python's STT buffer, so every frame the
client sent before it must reach Python before it.

## edge_control

A text message from Python whose JSON object has `"type": "edge_control"` is for the edge: the
edge consumes it and **never** forwards it to the client. Every other message from Python is
forwarded unchanged.

```json
{"type": "edge_control", "version": 1, "coalesce_ms": 200, "vad": true, "vad_from_sample": 0}
```

| Field | Rule |
| --- | --- |
| `version` | integer 1. Any other version is refused. |
| `coalesce_ms` | required integer, 20 to 500: the duration trigger from now on (200 batch lane, 40 vendor lane) |
| `vad` | required boolean: whether batches carry VAD from now on |
| `vad_from_sample` | optional unsigned 64-bit integer, allowed only with `vad: true`: the first session sample whose window Python wants |

No other field is allowed and no field may be `null`. A refused `edge_control` leaves the
session's settings as they were; the edge counts it and does not forward it. The
`edge_control/` vectors list the classes: `unknown_version`, `missing_field`, `bad_field`,
`unknown_field`. Text that is not a JSON object, or whose `type` is anything else, is not an
`edge_control` and is forwarded.

## Closing

| Event | Client | Python |
| --- | --- | --- |
| Python closes | the same close: code and reason copied exactly; an empty close frame stays empty; a dropped connection is dropped | WebSocket close acknowledgment after any best-effort flush. Python may already have stopped reading. |
| Python refuses the WebSocket handshake with an HTTP status | the client's handshake is refused with the same status | — |
| Python cannot be reached (refused, timeout, TLS) | close 1013 `retry later` | — |
| Client closes | WebSocket close acknowledgment after flush | flush, then the same close: code and reason, empty frame, or dropped connection, copied |
| Edge drains (SIGTERM) | flush, then 1012 with no reason, as uvicorn does on shutdown | 1001 |
| A client frame over 65535 bytes | flush, then 1009 `frame too large` | 1001 |
| Edge internal failure | 1011 `edge error` | 1011 |

The edge acknowledges a close frame on the initiating peer's WebSocket by echoing the
code and reason, or an empty frame for an empty close. This acknowledgment is part of
WebSocket framing. A dropped connection receives no acknowledgment.
For a Python 1012, the relay forwards the restart and echoes it upstream immediately
after the existing flush step. Its client reader stays alive until the peer closes,
the relay drains, or two seconds elapse. In-flight data cannot extend this deadline.
A close echo does not confirm audio persistence.

The edge never reconnects to Python on the client's behalf: when Python's side ends, the
client's does too. It dials Python before it accepts the client, so a refusal can be copied.
When Python explicitly refuses LEP1 with HTTP 403 and `X-Omi-Edge-Refused: lep1`, the
edge can retry the handshake once in passthrough before it accepts the client. An ordinary
403 keeps its original meaning.

## Cohort

`bucket(uid, salt)` is the first 4 bytes of SHA-256 of the UTF-8 string `salt + ":" + uid`, read
as a big-endian unsigned integer, divided by 2³² and multiplied by 100: a float in [0, 100). It
is `config.policy.batch.cohort_bucket(uid, salt)` in the backend (32 bits, `fraction`). A user
is in the edge cohort when `bucket(uid, "listend_edge_v1") < percent`. The salt is part of the
contract: renaming it reassigns every user. [`cohort/bucket.json`](testdata/listen-edge-v1/cohort/bucket.json)
has exact values.

## Changing this contract

A change to the bytes, a rule or an error class is a new version (`LEP2`, `version: 2`) with
its own vectors. Existing vectors are never edited. Python accepts both versions before the
edge sends the new one.
