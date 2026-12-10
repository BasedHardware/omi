# pushd session engine

The listen→pusher protocol of `backend/routers/pusher.py` (`/v1/trigger/listen`) as a pure
state machine. `cmd/pushd` owns the socket, the clock, the consumers and every adapter; this
package parses frames, keeps one session's state and bounded queues, and returns what the
binary must do next (`Action`). It does no I/O and declares no ports.

Frames are a little-endian `uint32` opcode then a payload. Inbound: `100` heartbeat, `101`
audio (`float64` LE start timestamp then PCM16), `102` transcript JSON, `103` conversation id
(UTF-8), `104` process/close-control JSON, `105` speaker-sample JSON. Outbound: `201`
finalization result, `202` audio-timeline v2 ack, `206` record-close result. pushd never
sends `203` (custody ACK) or `204` (record-close capability), so listen keeps the legacy
custody and close paths for a pushd socket.

| Rule | Test |
| --- | --- |
| Only opcodes 100–105 parse. Audio needs 12 bytes. JSON payloads must be UTF-8 objects. Field types follow the Python checks, including `None` handling and list element types. | `TestParseFrameRejectsWhatPythonRejects`, `TestParseFrameDecodesEveryInboundOpcode` |
| Opcode 104 validates every field before it looks at `conversation_id`. Falsy `byok_keys` means no keys. Integers refuse booleans and floats. A close control needs a 1–64 rune request id, a known phase and a watermark in `[0, 2^63)`. | `TestProcessFrameValidatesLikePython` |
| Outbound frames are byte-identical to Python's `json.dumps` output (`, `/`: ` separators, ASCII escapes). | `TestOutboundFramesMatchPythonBytes` |
| A missing `uid` or a non-integer parameter is refused before the upgrade. After accept, the checks run in Python's order: sample rate, custody version, timeline version (then the `202` ack), then drain (`1001`). | `TestParamsAndAdmissionFollowFastAPIAndPythonOrder` |
| A transcript routes by its own `memory_id`, falling back to the session's conversation, and never rebinds the session (#6952). The transcript queue keeps 50 items and drops the oldest. | `TestTranscriptsRouteByOwnMemoryIDWithoutRebindingAndDropOldest` |
| Optional audio batches at `optional_flush_bytes`: 4 s for apps, and the webhook interval capped at 2 MiB. Apps queue before the webhook. The 8 MiB budget and the 20-item queue evict the oldest item and never block or close capture. | `TestOptionalAudioBatchesAtPythonThresholdsAndNeverBlocksCapture`, `TestOptionalAudioDropsNewBytesOnlyWhenNothingIsQueued` |
| A user with no audio app and no audio webhook buffers nothing. Private-cloud audio returns `ActCustody`, which marks the unported capability. | `TestUsersWithoutAudioConsumersBufferNothing` |
| Audio-timeline v2 ignores an exact replay, trims an overlap to its new tail at an even byte offset, and resets continuity at each conversation boundary. | `TestTimelineV2IgnoresReplaysAndTrimsOverlapToTheNewTail` |
| Opcode 104 with a conversation id starts a process-scoped finalization. A close control is answered `unsupported` at watermark 0, as Python does with no close protocol. | `TestProcessStartsFinalizationOrAnswersCloseControlUnsupported` |
| Speaker-sample requests wait 120 s, except at shutdown, when all of them run. | `TestSpeakerSamplesWaitTheMinimumAgeUnlessShuttingDown` |
| A session's outcome is `success` for 1000/1001, `failure` for 1011 or an application failure, and otherwise `cancelled`. | `TestSessionOutcomeClassifiesCloseCodes` |

Known differences from Python, all at the edges of the contract: JSON `NaN`/`Infinity` and
integers outside `int64` are rejected (Python accepts them), and the overlap of a v2 replay
is trimmed without the custody-buffer conflict check, which needs custody state pushd does
not hold. That check only adds a metric and a log line.
