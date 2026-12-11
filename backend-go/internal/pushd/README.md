# pushd session engine

The listen→pusher protocol of `backend/routers/pusher.py` (`/v1/trigger/listen`) as a pure
state machine. `cmd/pushd` owns the socket, the clock, the consumers and every adapter; this
package parses frames, keeps one session's state and bounded queues, and returns what the
binary must do next (`Action`). It does no I/O and declares no ports.

Frames are a little-endian `uint32` opcode then a payload. Inbound: `100` heartbeat, `101`
audio (`float64` LE start timestamp then PCM16), `102` transcript JSON, `103` conversation id
(UTF-8), `104` process/close-control JSON, `105` speaker-sample JSON. Outbound: `201`
finalization result, `202` audio-timeline v2 ack, `206` record-close result. `203` (custody
ACK) is built here byte for byte, but no session sends it until the custody window engine
lands; pushd never sends `204` (record-close capability), so listen keeps the legacy close
path for a pushd socket.

`custody.go` holds the pure half of private-cloud custody (`audio_outbox.commit_pcm_window`):
the window's object name, capture metadata, GCS provenance metadata, manifest bytes and the
receipt. `pyjson.go` encodes values the way Python's `json.dumps` does, including `repr`
floats. `testdata/custody/golden.json` is written by `generate.py` from the real Python
functions, so these tests compare against Python's own output.

| Rule | Test |
| --- | --- |
| Only opcodes 100–105 parse. Audio needs 12 bytes. JSON payloads must be UTF-8 objects. Field types follow the Python checks, including `None` handling and list element types. | `TestParseFrameRejectsWhatPythonRejects`, `TestParseFrameDecodesEveryInboundOpcode` |
| Opcode 104 validates control and job field types before ignoring an empty conversation ID. Only the presence of BYOK keys is counted. A close control needs a 1–64 rune request id, a known phase and a watermark in `[0, 2^63)`. | `TestProcessFrameValidatesLikePython` |
| Outbound frames are byte-identical to Python's `json.dumps` output (`, `/`: ` separators, ASCII escapes). | `TestOutboundFramesMatchPythonBytes` |
| A missing `uid` or a non-integer parameter is refused before the upgrade. After accept, the checks run in Python's order: sample rate, custody version, timeline version (then the `202` ack), then drain (`1001`). | `TestParamsAndAdmissionFollowFastAPIAndPythonOrder` |
| A transcript routes by its own `memory_id`, falling back to the session's conversation, and never rebinds the session (#6952). The transcript queue keeps 50 items and drops the oldest. | `TestTranscriptsRouteByOwnMemoryIDWithoutRebindingAndDropOldest` |
| Optional audio batches at `optional_flush_bytes`: 4 s for apps, and the webhook interval capped at 2 MiB. Apps queue before the webhook. The 8 MiB budget and the 20-item queue evict the oldest item and never block or close capture. | `TestOptionalAudioBatchesAtPythonThresholdsAndNeverBlocksCapture`, `TestOptionalAudioDropsNewBytesOnlyWhenNothingIsQueued` |
| A user with no audio app and no audio webhook buffers nothing. Private-cloud audio returns `ActCustody`. | `TestUsersWithoutAudioConsumersBufferNothing` |
| A private-cloud session returns each accepted run as `ActCustody` with its `CustodyRun`: the conversation it arrived under, the v2 start after overlap trimming, and pusher.py's `gap_before` (> 2 ms) and discontinuity (> 1 ms) flags. Each 103 returns `ActConversation` naming the conversation being left. The binary's custody session consumes both. | `TestPrivateCloudRunsCarryContinuityAndConversationSwitches` |
| Audio-timeline v2 ignores an exact replay, trims an overlap to its new tail at an even byte offset, and resets continuity at each conversation boundary. | `TestTimelineV2IgnoresReplaysAndTrimsOverlapToTheNewTail` |
| Opcode 104 signals close for external and legacy requests. External notices are silent. A legacy request gets a Python-formatted 201, and a close control still answers `unsupported` at watermark 0. | `TestProcessSignalsCloseOrAnswersCloseControlUnsupported`, `TestLegacyFinalizationReplyMatchesPython` |
| Speaker-sample requests wait 120 s, except at shutdown, when all of them run. | `TestSpeakerSamplesWaitTheMinimumAgeUnlessShuttingDown` |
| A session's outcome is `success` for 1000/1001, `failure` for 1011 or an application failure, and otherwise `cancelled`. | `TestSessionOutcomeClassifiesCloseCodes` |
| The `203` custody ACK is byte-identical to `audio_custody_ack_frame`, including `None` fields, non-ASCII escapes and `repr` floats; NaN is refused like `allow_nan=False`. | `TestAudioCustodyAckIsByteIdenticalToPython` |
| Floats print as Python's `repr`, and the hour bucket uses CPython's float floor division. | `TestFloatReprAndFloorDivisionMatchPython` |
| A window's name (`{conversation or unlinked}/{start // 3600}/0/{root}/{first sequence}`), capture metadata, provenance metadata and sorted compact manifest match `commit_pcm_window` and `provenance`. pushd keeps PCM16 and never transcodes to FLAC, which Python also skips whenever its optional encoder is off or busy. | `TestCustodyNameCaptureManifestAndProvenanceMatchPython` |
| An empty, odd-length or frameless window, an odd PCM run, and a conversation id or root that could leave its object prefix are refused before any write. | `TestCustodyWindowRefusesWhatPythonRefusesAndPathEscapes` |

Known differences from Python, all at the edges of the contract: JSON `NaN`/`Infinity` and
integers outside `int64` are rejected (Python accepts them), and the overlap of a v2 replay
is trimmed without the custody-buffer conflict check, which needs custody state pushd does
not hold. That check only adds a metric and a log line.
