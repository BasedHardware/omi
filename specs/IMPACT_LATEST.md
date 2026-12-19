# Impact — e02s01 persona model

## Target

New `CoachPersona`/`CoachPersonaProposal` records, prompt conditioning, proposal review surface in `desktop/macos/Desktop/Sources/MeetingCoach/`.

## Dependents

- `CoachWorkspace.swift`: owns `modelSettings`/`resolveModel`, session pinning, extraction/recap finalization, meeting deletion and Erase Everything; gains persona state and proposal lifecycle.
- `CoachCardEngine.swift`: live guidance prompts; second conditioning point.
- `CoachCommitmentExtractor.swift`: commitment prompts; conditioned at construction.
- `CoachChatWindowObserver.swift`: rebuilds extractors; must pass the persona snapshot.
- `CoachStore.swift`: new `persona`/`persona_proposal` tables via next migration; erase path extended.
- `CoachModels.swift`: new Codable/GRDB records following `CoachTaskSource`.
- `CoachViews.swift`: `CoachSettingsTab` (~line 829) gains persona fields and proposal review rows.

## Affected Stories

- e02s04 consumes conditioned prompts (compatible; empty profile is a no-op).
- e01 deletion semantics (`resolveCitation`, Source removed tombstones) apply to proposal citations.

## Test Coverage

- New `PrivateCoachPersonaTests`; existing `PrivateCoachValidationTests`, `PrivateCoachModelSelectionTests`, `PrivateCoachRecapTests`, `PrivateCoachCitationNavigationTests`, `PrivateCoachCardEngineTests`, `PrivateCoachChatWindowTests` guard callers.
- Gap: no existing persona surface; all persona coverage is new.

## Risk: High

P0 boundaries touched: whole-profile erase, per-meeting deletion of proposal evidence, and in-flight model generation fenced against late writes. Prompt shape change is smaller but shares the shared builder; empty-persona equivalence is the regression guard.

## Recommended action

Proceed. Keep untrusted-evidence fencing (`CoachPrompt.fenced`, `untrustedRule`) around persona text; profile is context, never a citable source.
