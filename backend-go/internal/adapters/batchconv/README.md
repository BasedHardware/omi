# Session conversation encoding

`SessionWriter` initializes a processing row or binds an overlapping owner
conversation. It applies the P-ASSIGN transcript builder and preserves live
text edits and speaker names during capture-span replacement. Publication uses
the conversation's existing data protection, a session binding and an
update-existing fence. Empty terminal sessions discard only their generated
placeholder, also after Python's crash sweep closed it, and never one the user
edited.

The first text completes the session's own placeholder, as Python's projection
does, so the crash sweep leaves it alone. The same write records a summary debt
due after the repair sweep's 72-hour window: Home hides a completed row that is
owed nothing, and only the session outbox may start the summary.
`TestFirstTextCompletesThisSessionsPlaceholder` and
`backend/tests/unit/test_go_upload_facts.py` cover both sides.

An owner whom Python admits to v3 (`Metadata.V3`, decided at the edge by
`triggers.admits_new`) gets a hidden, completed source row instead, like
`triggers.mark_new`. Every publication that puts words on a v3 source, including
an upload pinned to a live recording, stores the builder's pending mark in the
same write and then sends one wake. A lost wake waits for Python's sweep. The
row decides at publication, so any worker can publish either kind. A worker
built before this leaves the stamped row hidden, and its idle summary wakes the
builder. The live lookup looks past the uploads' own rows. The tests are in
`session_v3_test.go` and, for the row both languages store and the resulting
card, `backend/tests/unit/test_go_v3_uploads.py`.

A flush whose document would pass 900 KiB, or whose encoded transcript passes
768 KiB, stores the transcript in Python's multipart format
(`internal/platform/transcriptparts`) under the same conversation, in the same
fenced transaction: the parent holds the manifest, `transcript_parts_present`
and the lineage fingerprint, the new parts are written beside it, and a part
the manifest stops naming is queued on the retirement marker for Python's
sweep. Unchanged parts keep their IDs. Below the budget nothing changes. Only an
owner `PartsEnabled` admits is promoted into parts (workerd:
`CONVERSATIONS_V3_MULTIPART_WRITES` with its cohort), and only an `enhanced`
conversation: readers of `standard` rows open the inline field. A conversation already in
parts is always read and keeps taking words in parts with the switch off, Go-
or Python-written. Locked rows, backfill lineage and recurring-voice links
stay inline, as in Python. An empty placeholder with parts is never deleted by
the empty cleanup. Tests: `TestLongSessionSavesInPartsAndTakesLateWords`,
`TestSmallSessionStoredBytesAreUnchanged`, `TestAbortedPartsWriteLeavesNoOrphans`
and `TestSessionWritesIntoAPythonMultipartConversation` in workerd,
`TestPlaceholderWithTranscriptPartsIsNotUntouched` and
`TestPartsEligibilityFollowsPythonExclusions` here.

`TestSessionPublicationCountsAndDeletionFence` verifies the Firestore write
fence and measured operations. `TestSessionLiveReplaceKeepsTextAndSpeakerEdits`
verifies replacement against an edited live row on the emulator.

For a new external upload matching a closed native recording, both named
and device lookups apply `rules.BatchTargetContains`. An overflow gets its
own processing placeholder with the full range. `TestSessionNativeBounds`
and `TestSessionNativeAssignment` cover selection, publication and replay.
`TestSessionOverflowRejectsProtectionDowngrade` covers enhanced protection.
Keep external Go intake off. Closure during recognition and later growth
bypass initial selection. Named uploads can still block native admission
with HTTP 422 (`bind_kind`). Existing rows remain unchanged.

## Repeated empty cleanup

Go removes an empty session's card from Firestore and then records that in SQL. After a
restart between the two, the next pass finds no card. `endLost` in `sessionstore` then
sends the session to recovery, which looks for the records a real deletion leaves. A pass
that cannot read them waits. Tests: `session_lost_discard_test.go` in workerd.

## Provisional-record replacement

A native publish can commit several Firestore replacements before Postgres
acknowledges one revision. Each intermediate replacement sets
`sync_batch_session_progress` on the recording with the session ID, revision
and number of units committed in capture order. A retry of that revision skips
those units. The last replacement removes the marker in the same write that
completes the recording revision. See `TestRecordingModelNative/25`.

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

Fresh phone words clear a previous release stamp even if both writes share a
timestamp. See `TestPhoneWordsAtSameClockAsReleasedWords`.

Session flushes preserve the first server arrival, including when the last
words land later. See `TestLaterWordsKeepFirstArrival`.

A session transcript write invalidates cached Home transcript evidence and
its version together. See `TestLateWordsInvalidateHomeTranscript`.
