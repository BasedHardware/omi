# Session conversation encoding

`SessionWriter` initializes a processing row or binds an overlapping owner
conversation. It applies the P-ASSIGN transcript builder and preserves live
text edits and speaker names during capture-span replacement. Publication uses
the conversation's existing data protection, a session binding and an
update-existing fence. Empty terminal sessions discard only their generated
processing placeholder.

`TestSessionPublicationCountsAndDeletionFence` verifies the Firestore write
fence and measured operations. `TestSessionLiveReplaceKeepsTextAndSpeakerEdits`
verifies replacement against an edited live row on the emulator.

For a new external upload, both the explicit conversation and the device
lookup must pass `rules.BatchTargetContains`. A native batch recording has a
fixed start and a fixed end once closed. An out-of-bounds session gets its
own processing placeholder with the full range. `TestSessionNativeBounds`
and `TestSessionNativeAssignment` cover selection, publication and replay.
Before the first publication, `Flush` rechecks the full interval in its
transaction. If the recording closed or more chunks arrived, an overflow
leaves SQL dirty and switches back to witnessed recovery. Firestore moves
the unpublished binding and creates its locked or unlocked placeholder in
one transaction. A retry finds that same row. Missing or deleted bindings
stay deleted. The SQL row lock spans recovery. Only the publication
destination changes. Device matches keep their empty admission key,
so an adjacent upload still finds the session or its deletion marker.
See `TestSessionClosesDuringRecognition` in workerd.

External intake must stay off until growth **after** a published revision
can be routed without repeating words, metering, or a summary.

## Provisional-record replacement

`ReplaceRecord` is an additive mode for the native-record lane. Session and
external-upload publication do not call it and their behavior is unchanged. It
ports `live_projection.py:27-175` through the common assignment body
(`assignment.py:346-405`). The pure decision is `rules.PlanAssignment` with a
replacement span; this adapter adds the binding, reads and encoding.

| Rule | Python source | Test |
| --- | --- | --- |
| Span from the frozen binding: partial preservation, whole-native-record flag (one non-partial native unit only), terminal-empty outcome | `projection.py:989-1005,1176-1183` | `TestRecordSpanExternalCallersUnchanged`, `TestRecordReplacementPythonParity` |
| Live-target requirement and the reads that witness it: incoming anchor, target and both tombstones, nothing else | `assignment.py:268-345` | `TestRecordReplacementPythonParity`, `TestReplaceRecordWritesOnceUnderTheFence` |
| Restore obligation reread only for a discarded target; only a `restore` registration keeps the discard | `conversations.py:6208-6212`, `record_audio.py:17-19` | `TestRecordReplacementPythonParity`, `TestReplaceRecordWritesOnceUnderTheFence` |
| Provisional replacement, manual-End cut, partial preservation, held sibling, automatic-discard revival, terminal-empty receipt, summary-debt provenance | `live_projection.py:27-175`, `empty_transcription.py:15-44` | `TestRecordReplacementPythonParity` |
| One protected update of the changed fields that also clears `client_processing`. A rollover or extra row refuses with `ErrRecordRollover` and writes nothing | `assignment.py:371-405`, `conversations.py:4883-4894` | `TestReplaceRecordWritesOnceUnderTheFence` |

Python's record oracle is `internal/batchcompare/testdata/record/golden.json`.
`TestRecordReplacementPythonParity` replays every case and compares with
`batchcompare.CompareRecordReplacement`. The comparison is field for field and
allows at most 1.05x Python's Firestore reads and writes per part. The
generator's `_batch_idle_marker` contribution (`assignment_policy.py:29-56`) is
not ported. No native-record unit carries that marker today.
