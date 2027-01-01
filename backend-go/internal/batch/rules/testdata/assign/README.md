# Assignment parity fixtures

Run from the product worktree root.

```sh
backend/.venv/bin/python backend-go/internal/batch/rules/testdata/assign/generate.py
```

The generator runs Python's serving result splitter, incoming builder and real
assignment body with synthetic input. The transaction records decoded
`set` and `update` payloads, rejects reads after a write, and has no commit
capability. Each part gets a fresh snapshot, including the previous part's
writes. Clocks and rollout decisions are pinned. Protected storage encoding
and processing-field invalidation belong to the adapter.

| Rule | Python source | Test |
| --- | --- | --- |
| PCM bounds, VAD parts, word alignment, stable segment and part IDs | `projection_parts.py:11-119`, `projection_segments.py:18-62`, `final_pass_assignment.py:15-41` | `TestAssignmentPythonGoldens`, `TestAssignmentSpeakerAllocationAndGapPolicy` |
| Incoming conversation, frozen speaker policy, v3 landing time | `projection.py:293-344,636-640,1187-1195`, `triggers.py:40-55,86-98`, `assignment.py:1128-1134` | `TestAssignmentPythonGoldens` |
| Scoped labels and manual receipt precedence | `speaker_identity.py:74-153`, `manual_speaker_assignments.py:74-161`, `assignment.py:929-980` | `TestAssignmentPythonGoldens`, `TestAssignmentSpeakerAllocationAndGapPolicy` |
| Capture partition, live selection, recorded extent, and manual End cuts | `assignment.py:304-573,591-709`, `live_overlap.py:37-222`, `end_sides.py:14-26` | `TestAssignmentPythonGoldens`, `TestAssignmentBoundaries` |
| Record replacement with remap or abstention | `assignment.py:379-405`, `live_projection.py:27-175`, `final_pass_remap.py:25-67` | `TestAssignmentPythonGoldens` |
| Record terminal-empty receipt, manual End, partial preservation and held sibling | `live_projection.py:146-175`, `empty_transcription.py:15-44` | `TestRecordReplacementPythonParity` (in `internal/adapters/batchconv`) |
| Covered repeats and same-scope exact retries | `assignment.py:821-929`, `live_speech_dedupe.py:260-586`, `capture_repeat_evidence.py:110-152` | `TestAssignmentPythonGoldens`, `TestAssignmentFrameCoverageRequiresFullValidatedLifetime` |
| Canonical, donor, ancestor, rollover, v3 custody and index writes | `assignment.py:1055-1080,1310-1537,1568-1605`, `assignment_index.py:24-53`, `merge_ancestry.py:90-221`, `sync_custody.py:43-151` | `TestAssignmentPythonGoldens`, `TestAssignmentRequestsPointWitnesses` |

The shell calls `SplitAssignmentMedia` before obtaining per-part reads
(except for record-origin inputs), then `BuildAssignmentIncoming` with the
frozen binding. The adapter supplies decoded documents to `PlanAssignment`
with `RequireReadWitnesses` set. A nil value witnesses an absent document.
When the plan returns `PointReads`, fetch those rows under the same guard and
try again before staging writes. Pass the guarded transaction's clock and
arrival time as values. Adapt owner-relative paths and decoded change fields
to `ConversationWriteGroup`, preserving the conversation receipt on no-op
replays. Store no transcript in queue payloads or effect receipts.

The caller supplies deterministic URL-namespace UUIDv5, since the rules
import allowlist excludes SHA-1, and a protected document-size estimator for
pre-write size rollovers. The fixtures exercise a known-full row through
`FullIDs` without depending on storage encoding.
