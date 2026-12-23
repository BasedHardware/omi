# rules: listen edge decisions

Pure functions and one state machine. Nothing here reads a clock or does I/O: the session
passes in the query, the times and the lengths, and performs what the rule decides. Python
references are `backend/routers/transcribe.py`, `backend/routers/listen/receiver.py` and
`backend/utils/transcribe_decisions.py`.

## Query and admission

| Rule | Test |
| --- | --- |
| Absent keys take Python's defaults (`pcm8`, 8000, 1 channel, `en`, custom STT off); the raw query is kept untouched for Python | `TestParseQueryTakesPythonsDefaultsAndKeepsTheRawQueryUntouched` |
| The query decodes as Starlette's does: `&` only, `+` is a space, percent escapes as UTF-8 with replacement, a bare key is empty, the last repeated value wins | `TestParseQueryDecodesLikeStarlette` |
| Flags count only for the exact values Python honours (`custom_stt=enabled`, `vad_gate=enabled\|disabled`, `local_preview=enabled`, `conversation_role=meeting`) | `TestParseQueryReadsOnlyTheValuesPythonHonours` |
| `sample_rate` and `channels` count only as plain decimals; anything Python might read differently is left to Python | `TestOnlyAPlainDecimalRateOrChannelCountIsParsed` |
| Edge only for `opus`, `opus_fs320`, `pcm16`, `pcm8`; one channel; a rate Python accepts and LEP1 carries; custom STT off; in the cohort. Otherwise passthrough with a closed reason, eligibility checked before the cohort | `TestAdmitUsesTheEdgeOnlyForSupportedMonoAudioInTheCohort`, `TestEveryAdmissionHasAMetricName` |
| `PythonAcceptsAudioFormat` is `validate_audio_format` branch for branch | `TestPythonAcceptsAudioFormatMirrorsValidateAudioFormat` |

## Client text

| Rule | Test |
| --- | --- |
| A JSON object with `"type": "capture_evidence_frame"` is a claim on the next frame; anything else is a barrier. A claim LEP1 cannot carry, or one only Python's parser reads, is forwarded as text and Python pairs it as it does today | `TestOnlyACaptureEvidenceFrameObjectIsAClaim` |

## Flushing

`Coalescer` holds lengths and times for one session's pending batch. Each call returns why the
batch goes now, or `FlushNone`; the session sends it and tags a `FlushGap` batch
`flush_reason_gap`.

| Rule | Test |
| --- | --- |
| The duration trigger is 40 ms until `edge_control` sets it, then as told | `TestTheDurationTriggerIs40msUntilEdgeControlSetsIt` |
| A new, shorter duration flushes a batch that already meets it | `TestLoweringTheDurationFlushesABatchThatAlreadyMeetsIt` |
| Duration is decoded samples at the session's rate | `TestEightKilohertzAudioIsTimedAtItsOwnRate` |
| A receipt gap over 100 ms flushes the pending batch as a gap, on the next frame or at `Tick` | `TestAReceiptGapOver100msFlushesThePendingBatchAsAGap` |
| The oldest frame waits at most 250 ms, even when a tick was missed | `TestTheOldestFrameIsSentWithin250ms` |
| `Deadline` is the earlier of the gap and the age | `TestDeadlineIsTheEarlierOfTheGapAndTheAge` |
| A batch over 64 KiB (without VAD) goes at once | `TestABatchOver64KiBIsSentAtOnce` |
| Client text and close send what is pending first, as a gap if one was overdue | `TestClientTextIsABarrierAndCloseSendsWhatIsPending` |
| A tiny or failed frame flushes the pending batch and goes alone | `TestTinyAndFailedFramesFlushThePendingBatchAndTravelAlone` |
| Two bytes or fewer is tiny, as in `receive_data` | `TestKindOfFollowsPythonsTinyThreshold` |

## Closing

| Rule | Test |
| --- | --- |
| Python's close is copied even if the [best-effort flush](../../../../docs/contracts/listen-edge-v1.md#flushing) fails. Policy and account deletion closes skip the flush. | `TestPlanCloseCopiesWhatEachPeerSaidAndNamesTheEdgesOwnEndings`, `TestEdgeTailBeforeAbort` |
| Empty closes, drops and handshake refusals are preserved. The client's close is copied to Python after a flush. Unreachable Python is 1013 `retry later`. A drain is 1012 to the client and 1001 to Python. A frame over 65535 bytes is 1009. An edge failure is 1011 both ways. | `TestPlanCloseCopiesWhatEachPeerSaidAndNamesTheEdgesOwnEndings` |

A batch resume needs a supported server policy and a durable producer
claim. The disconnect deadline is bounded by grace, quiet and the recording
boundary. See `TestBatchPolicyIsNarrowerThanARequestHint` and
`TestBatchDisconnectBounds`.
