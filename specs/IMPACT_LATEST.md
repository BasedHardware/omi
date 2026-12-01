# IMPACT — e01 Omi Coach parity completion

## Target
`desktop/macos/Desktop/Sources/MeetingCoach/*` (CoachWorkspace, CoachStore, CoachModel, CoachViews, CoachCommitmentExtractor, CoachChatWindowObserver) and `LocalInference/LocalServerInferenceAdapter.swift` / `LocalInferenceLoopback`.

## Dependents
- `CoachStore`: 8 files (highest fan-in — store read/write surface)
- `CoachModel`: 5 files
- `LocalServerInferenceAdapter`: 4 files
- `CoachWorkspace`, `CoachCommitmentExtractor`, `CoachChatWindowObserver`: 3 files each
- `LocalInferenceLoopback`: 2 files
- `CoachViews`: 0 files (view layer; referenced by composition, not symbol name)

## Affected Stories
- e01s01 (audit + fix of the uncommitted diff): touches all six MeetingCoach files
- e01s02: LocalServerInferenceAdapter + a new settings/provider seam consumed by every Coach feature
- e01s03: CoachStore schema (new recap record), CoachWorkspace (stop-hook), CoachViews (recap view)
- e01s04: CoachModels (citation model), CoachViews (navigation), CoachStore (turn-id persistence)

## Test Coverage
- `PrivateCoachTests.swift` — 25 tests green; covers review/dedupe/bulk paths of the WIP diff
- `LocalServerInferenceAdapterTests.swift` — loopback gate, redirect refusal, non-loopback rejection, config fallbacks
- `AFMLocalInferenceAdapterTests.swift` — default on-device adapter
- Gap: no Coach-level test asserting the settings-selected provider is the only transport destination (e01s02-t05)
- Gap: manual AX flow `e2e/flows/private-meeting-coach.yaml` is tier:manual — no automated coverage of end-to-end review flow

## Risk: Medium
3–8 callers per touched symbol; partial automated coverage with a real gap at provider-selection routing; CoachStore schema changes carry migration risk inside the owner's Private directory only (no shared DB).

## Recommended action
Proceed. Add the Coach-level selection test in e01s02-t05 before relying on the boundary claim; treat CoachStore additions as additive-only to keep existing coach.sqlite files valid.
