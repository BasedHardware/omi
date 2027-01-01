# Batch session log rules

| Rule | Test |
| --- | --- |
| A chunk key binds authenticated owner, exact capture start and audio hash. | `TestKeyScopesContentToOwnerAndCapture` |
| Select a nearby capture interval deterministically and rebuild by capture time, breaking ties by chunk key. | `TestCaptureOrder` |
| Publish at ten seconds of result quiet or sixty seconds since the first unflushed result. | `TestFlushDebounce` |
| A finished, drained session publishes without the quiet debounce. A recording whose Finish promotion published summarizes without the idle wait. | `TestFinishedSessionPublishesWithoutDebounce` |
| Record ranges stay in capture order without duplicates. Ranges of one revision never overlap. A unit must lie inside one range. | `TestMergeRangesOrdersAndRefusesOverlapWithinARevision`, `TestCoveredNeedsOneRangeToHoldTheUnit` |

## Native Finish

A port of Python `database/batch_pipeline_native_finish.py` and
`database/native_finish_transcript.py`, with the row checks they call
(`capture_end.seal_barrier`, `policy.native_manual_binding`, `live.active`).
Adapters fill `RecordRow`, `FinishUnit` and `ProjectionEntry` from documents:
integer fields keep how they were stored (`IntOf`), block fields use `Truthy`,
and literal-boolean fields are set only by an exact `true`. A boolean revision
never equals an integer revision here, where Python's `True == 1` would.

| Rule | Test |
| --- | --- |
| A unit's upload revision comes from admission fields, never the current row. | `TestUploadRevisionUsesAdmissionFieldsNotCurrentRow` |
| Every sibling unit landed from the same seal, owner and privacy generation, with complete parts. | `TestUnitMatchesSameSealOwnerAndParts` |
| Promotion needs every original destination receipt ready on the target. | `TestReceiptsMatchOriginalDestinations` |
| A ready promotion binds to the current seal and intent and keeps an existing pending clock. | `TestReadyPatchBindsToTheCurrentSealAndIntent`, `TestSealBarrierOrder` |
| A requested Finish is promoted, withdrawn or left alone by the recording, its redirect and its live window. | `TestRequestedFinishPromotesWholeRecordProjection`, `TestRequestedFinishSilentWindow` |
| The transcript receipt names the current finalization, one closed seal, one supported lane and a valid priority. | `TestTranscriptIdentityNamesTheCurrentFinalization`, `TestMatchesSealRequiresOneClosedUpload`, `TestLane`, `TestTranscriptTargetFencesIdentityAndRecord`, `TestSettleTranscript` |
| Document identities match Python's hashes. | `TestRecordAndOwnerIdentityMatchPython` |

## Finish a sealed recording after every result lands

For recordings admitted to the existing Go native lane, an empty answer now publishes too. It never removes live words already shown: unlike Python's empty result, it comes from one provider. Such a recording finishes as one with speech. The final publication can commit a manual Finish in the same write. A failed, withheld or unfinished sibling cannot prove completion. A silent window request also checks the live window in that transaction.

The existing v3 builder consumes the pending mark and can show “No speech detected”. Intake rules and rollout settings stay unchanged. See `TestSealedRecordingPublishesFinish`, `TestFinishRequiresEverySibling` and `TestFinishMatchesPython` in backend-go.

## Refresh notes when recording words arrive late

Native recordings now use the upload quiet period and request limit when newly published words arrive after a summary request. Python handles the quiet rebuild, including edited tasks and the v3 recording wake. The v3 builder still applies its own rewrite thresholds. Empty results and replays request nothing. A recording without any words settles its request without notes, so it doesn't hold up a handover to Python.

No rollout settings change. See `TestLateRecordingWordsReopenNotes` and `TestLateRecordingUsesQuietPythonRebuild` in backend-go.
