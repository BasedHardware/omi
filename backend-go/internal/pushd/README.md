# pushd session engine

The listen→pusher protocol of `backend/routers/pusher.py` (`/v1/trigger/listen`) as a pure
state machine. `cmd/pushd` owns the socket, the clock, the consumers and every adapter; this
package parses frames, keeps one session's state and bounded queues, and returns what the
binary must do next (`Action`). It does no I/O and declares no ports.

Frames are a little-endian `uint32` opcode then a payload. Inbound: `100` heartbeat, `101`
audio (`float64` LE start timestamp then PCM16), `102` transcript JSON, `103` conversation id
(UTF-8), `104` process/close-control JSON, `105` speaker-sample JSON. Outbound: `201`
finalization result, `202` audio-timeline v2 ack, `203` durable custody receipt,
`204` record-close capability and `206` record-close result. The socket driver owns
the producer barrier. `CloseState` tracks wire bytes and separate commit and abort
histories, each retaining the last 128 replies after release.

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
| A missing `uid` or an invalid integer parameter is refused before the upgrade. Zero fractional parts and underscores between digits are valid. After accept, the checks run in Python's order: sample rate, custody version, timeline version (then the `202` ack), then drain (`1001`). | `TestParamsAndAdmissionFollowFastAPIAndPythonOrder` |
| A transcript routes by its own `memory_id`, falling back to the session's conversation, and never rebinds the session (#6952). Each dispatch gets the binary-provided session ID plus a monotonic per-session sequence; the transcript queue keeps 50 items and drops the oldest. | `TestTranscriptsRouteByOwnMemoryIDWithoutRebindingAndDropOldest` |
| Optional audio batches at `optional_flush_bytes`: 4 s for apps, and the webhook interval capped at 2 MiB. Apps queue before the webhook. The 8 MiB budget and the 20-item queue evict the oldest item and never block or close capture. The end of a recording is queued when the socket stops receiving. | `TestOptionalAudioBatchesAtPythonThresholdsAndNeverBlocksCapture`, `TestOptionalAudioDropsNewBytesOnlyWhenNothingIsQueued`, `TestFlushAudioQueuesTheEndOfTheRecordingOnce` |
| A user with no audio app and no audio webhook buffers nothing. Private-cloud audio returns `ActCustody`. | `TestUsersWithoutAudioConsumersBufferNothing` |
| A private-cloud session returns each accepted run as `ActCustody{Run}` (F3): after v2 continuity, with the overlap trimmed, `gap_before` past 2 ms and a discontinuity past 1 ms; on v1, the frame as sent with no flags. Each 103 returns `ActConversation` naming the conversation left. | `TestPrivateCloudRunsCarryContinuityAndConversationSwitches` |
| `Seal` (F4) checks every window's frames against its PCM: what `commit_pcm_window`'s framed check refuses (byte offset, frame digest, sample count, frame coverage, sequence order; `testdata/window/golden.json` `seal`, from Python with storage stubbed), plus a sequence hole, a first sequence that is not the window's, and `bytes != 2 * samples`. Python's production unframed path checks none of them. Frame wall-clock positions (overlap, `gap_before`) are not checked, as the unframed path does not. | `TestSealRefusesWhatPythonsFrameCheckRefuses`, `TestSealBoundsTheFrameCount` |
| A `SealedWindow` records the digests of the PCM and frames it checked: `Verify` refuses one whose PCM or frames changed after `Seal`, and the zero value. | `TestVerifyRefusesAWindowMutatedAfterSealAndTheZeroValue` |
| Audio-timeline v2 ignores an exact replay, trims an overlap to its new tail at an even byte offset, and resets continuity at each conversation boundary. | `TestTimelineV2IgnoresReplaysAndTrimsOverlapToTheNewTail` |
| Opcode 104 signals close for external and legacy requests. External notices are silent. A legacy request gets a Python-formatted 201, and an unnegotiated close control answers `unsupported` at watermark 0. | `TestProcessSignalsCloseOrAnswersCloseControlUnsupported`, `TestLegacyFinalizationReplyMatchesPython` |
| Speaker-sample frames wake the dispatcher immediately. The live adapter sets the 120 s learning delay on each Cloud Task. | `TestSpeakerSampleWakesConsumerImmediately`, `TestEach105CreatesAnUnnamedTask` |
| A session's outcome is `success` for 1000/1001, `failure` for 1011 or an application failure, and otherwise `cancelled`. | `TestSessionOutcomeClassifiesCloseCodes` |
| The `203` custody ACK is byte-identical to `audio_custody_ack_frame`, including `None` fields, non-ASCII escapes and `repr` floats; NaN is refused like `allow_nan=False`. | `TestAudioCustodyAckIsByteIdenticalToPython` |
| Floats print as Python's `repr`, and the hour bucket uses CPython's float floor division. | `TestFloatReprAndFloorDivisionMatchPython` |
| A window's name (`{conversation or unlinked}/{start // 3600}/0/{root}/{first sequence}`), capture metadata, provenance metadata and sorted compact manifest match `commit_pcm_window` and `provenance`. Original PCM hashes remain independent of lossless compression. | `TestCustodyNameCaptureManifestAndProvenanceMatchPython` |
| An empty, odd-length or frameless window, an odd PCM run, and a conversation id or root that could leave its object prefix are refused before any write. | `TestCustodyWindowRefusesWhatPythonRefusesAndPathEscapes` |
| Every window the buffer hands back is sealed. A custody window flushes after the run that reaches 60 s of audio (`sample_rate * 2 * 60` bytes), and before a run that changes the conversation or carries a discontinuity. The run that reaches the threshold stays in the closed window, as the pusher's unframed flush does. | `TestWindowBufferPythonBoundaries` |
| The frame table caps a window at 4096 checkpoints: the run after the cap starts a new window with sequence preserved. | `TestWindowBufferBoundsTinyRuns` |
| The open window plus the run being appended is bounded by 20 MiB. A run that would cross the bound, a NaN/Inf start, or an odd PCM run is refused and leaves the open window untouched. | `TestWindowBufferTransferAndValidation` |

JSON `NaN`/`Infinity` and integers outside `int64` are rejected. Python accepts
them. Overlap verification uses the open PCM window. Earlier audio has no
in-process derived chunk ledger, so a replay crossing the start of the current
buffer can increment the conflict counter even if a Python upload completed.
Both paths retain only the new tail.

The unframed 60 s cut runs after the whole run. For 16 kHz v2 sockets in the
`AUDIO_CUSTODY_FRAMED_PERCENT` cohort a gap stays in the same frame table.
A new run starts another window if the previous window is 60 seconds old or
the combined samples would exceed 60 seconds. `TestFramedWindowAgeLimit` checks
the time boundary. The socket recorder compares receipt and manifest digests.
