# e02s01 — DevOps persona model

**type:** feat
**risk:** P0
**context:** domain

## 1. Business narrative

The DevOps engineer edits a local profile and reviews meeting-derived learning before it changes that profile. Guidance and commitment suggestions use the profile without treating it as evidence or guessing task ownership.

## 2. Story identity

e02s01. Epic e02, 5 BCPs. Additive feature. Implementation not started; task ledger remains failing.

## 3. Sources

- `specs/product/SCOPE_LATEST.yaml`, e02s01.
- `specs/planning-context.yaml`.
- `specs/IMPACT_LATEST.md`.

## 4. Existing behavior

Settings configures a local inference provider but no persona. `CoachCardEngine` generates guidance; `CoachCommitmentExtractor` extracts commitments. The stop flow finalizes capture, runs extraction, then recap. All remain usable if learning fails.

## 5. User flow

Settings provides four fields and explicit Save. After a meeting, Settings shows pending field-level updates with before/after text, a source quote, navigable citation, Approve and Dismiss. Nothing saves automatically.

## 6. Scope

Manual profile, prompt conditioning, reviewed transcript-derived learning, and deletion/erase safety. Role, stack, responsibilities and goals are editable. The dialog and window-evidence stories are not prerequisites.

## 7. Module purpose, callers and contracts

`CoachWorkspace` coordinates model selection, sessions and review; `CoachViews` calls it. `CoachStore` owns private GRDB persistence, called by workspace and extraction. `CoachCardEngine` owns live guidance prompts. `CoachCommitmentExtractor` serves meeting extraction and chat watching.

Workspace constructs extractors during stop-finalization, explicit `extract(meetingId:)`, and the observer's `makeExtractor`. Update all paths. Preserve the pinned session provider, untrusted-evidence fencing, source validation, task ownership rules and exact meetingId+turnId citation identity.

## 8. Requirements

#### ADDED: Manual profile

Settings saves role, stack, responsibilities and goals in coach.sqlite. Each field permits at most 512 characters. Empty profile is valid. Invalid input or failed persistence shows an error and retains the editable draft. Relaunch restores saved values.

#### ADDED: Profile-conditioned suggestions

Guidance and every commitment extraction path include non-empty profile text as a labeled, fenced context block. Empty profile preserves existing prompts. Profile is not a citable source, a commitment, or authority to assign an owner.

#### ADDED: Reviewed learning

After capture finalizes and extraction/recap settle, generate proposals with the pinned session model. Handled failures in existing outputs must not suppress learning. Empty transcript skips inference; empty valid output means no proposals. Failure leaves profile and existing outputs intact and shows an error.

Validate each proposed field, limit, exact source quote and meeting-scoped turn before persistence. At most one update per field per learning run. Settings presents pending updates. Approve changes only that field; Dismiss never changes profile.

#### ADDED: Conflict-safe approval

Each proposal records the field's base value at generation. Approval atomically compares it with the current value. A mismatch shows a conflict without overwriting manual edits or another approved proposal. Repeated approval/dismissal is a no-op.

#### ADDED: Source removal and erase

Deleting a meeting scrubs proposal text, base value and quote, leaving a non-actionable Source removed tombstone. Its citation never remaps to a reused turn ID. Approved profile values remain user-owned. Erase Everything removes profile and proposals and blocks late model writes.

## 9. Data shapes

`CoachPersona` is a singleton record containing four strings and updatedAt. Reason for depth: a single durable value serves Settings and inference consistently.

`CoachPersonaProposal` contains id, meetingId, field enum, baseValue, proposedText, quote, meeting-scoped citation and state pending/approved/dismissed/sourceRemoved. Reason for depth: field-level review requires explicit transitions and durable source identity.

Use existing Codable/GRDB record conventions in `CoachModels.swift` and the next numbered migration in `CoachStore.swift`. Do not create a second database, model protocol, task writer or generic profile framework.

## 10. Prompt and lifecycle decisions

Snapshot profile with the model at session start and retain it through stopped-meeting extraction. Settings changes affect the next meeting. Chat watching snapshots current profile per extraction pass. Keep existing source fencing and schema validation.

Generate learning after extraction and recap complete, including handled failures, without delaying their published results. Use bounded transcript batches and the existing structured `CoachModel.generate(_:prompt:schema:)` seam. No recap persona conditioning.

Retain task handles and invalidate generation authority before meeting deletion or store close. Check authority after await and at synchronous commit. Cancellation alone cannot protect against a non-cooperative model.

## 11. Dependencies and packages

Reuse e01 local-provider and citation contracts. GRDB and existing on-device/loopback adapters [OK]. No new dependency or remote endpoint. Speaker attribution remains deferred pending the meeting-app probe.

## 12. Impact and risk

P0 story risk because deletion and whole-profile erase are privacy boundaries. Prompt and persistence callers are listed in `specs/IMPACT_LATEST.md`. Extend existing tests rather than mocking a separate persistence or inference path.

## 13. Throughput checkpoint

- Blocking first steps. Verify migrations and lifecycle hooks before implementation.
- Independent workstreams. Research can be read-only parallel work; production edits stay with one owner.
- Shared mutable state. Workspace session state and the same GRDB store require coordinated edits and synchronous approval transactions.
- Smallest safe decomposition. One implementation owner, five tasks below. Splitting source files between writers would couple unfinished interfaces.

## 14. Steps

1. Deliver manual edit/save/relaunch through `CoachModels`, the next store migration, workspace and Settings. Test empty/migrated stores, limits and failed saves → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachPersonaTests'`
2. Condition `CoachCardEngine` and all extractor construction paths. Test empty-profile equivalence, inclusion, pinning, ownership and source validity → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachPersonaTests|PrivateCoachValidationTests|PrivateCoachModelSelectionTests'`
3. Generate validated proposals and implement Settings review with transactional conflict-safe approval and dismissal. Test empty transcript/output, invalid field/quote/citation, provider failure and persistent transitions → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachPersonaTests|PrivateCoachRecapTests'`
4. Fence late generation and extend meeting-delete/erase paths. Use controlled continuations, not sleeps, for deletion/erase races, reused turn IDs and repeated actions → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachPersonaTests|PrivateCoachCitationNavigationTests'`
5. Run the combined caller regression gate and the persona-flow below. Record UI evidence separately; apply changed-file formatting and documented repository preflight during implementation → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachPersonaTests|PrivateCoachCardEngineTests|PrivateCoachChatWindowTests|PrivateCoachValidationTests|PrivateCoachModelSelectionTests|PrivateCoachRecapTests|PrivateCoachCitationNavigationTests|LocalServerInferenceAdapterTests'`

## 15. Test strategy

Add `PrivateCoachPersonaTests` during implementation, reusing `ScriptedCoachModel` and temporary CoachStore fixtures in `PrivateCoachTests.swift`. Assert consumer-visible saved values, cited outputs and review outcomes. Existing card-engine, chat-window, model-selection, recap, validation and citation suites cover affected callers.

A Swift filter matching no tests is not proof. Confirm persona tests execute before changing a task to passing. No test/build execution is claimed by this plan.

## 16. Verification Script

### persona-flow

Use AX against the named `omi-coach` bundle, never production Omi. Use disposable private storage for destructive checks.

1. Save all four fields, relaunch, and verify restoration. A 513-character value must not replace a valid field; its draft remains editable.
2. Run a synthetic meeting with the controlled loopback model. Verify profile-conditioned guidance. Stop and verify transcript, Review and recap remain usable while cited learning proposals appear in Settings.
3. Approve one proposal, dismiss another, and relaunch. Only approved fields change. Manually edit a field, then approve an older proposal for it; verify a conflict with no overwrite.
4. Change model settings during a meeting and verify stopped-meeting learning uses the pinned provider. Make it unavailable; verify a visible error and no profile mutation or cloud fallback.
5. In an isolated disposable profile, delete the source meeting. Verify Source removed and disabled approval with no retained proposal content. Erase Everything and verify profile/proposals gone. Do not erase the user's working profile.
6. During implementation, record actual AX observations and test counts in `specs/verifications/e02s01-persona-model.md`. Procedure text alone is not passing evidence.

## 17. Acceptance criteria

- Four bounded fields save and survive relaunch; invalid input and failed saves preserve the editable draft.
- Guidance and all commitment paths consume profile context; empty profile preserves behavior and source/owner validation remains unchanged.
- Finalized-meeting learning creates cited pending updates only. Approve/dismiss persists; stale approval cannot overwrite edits.
- Invalid output and provider failure leave profile, transcript, Review and recap intact.
- Deleted sources cannot authorize approval or remap. Erase removes profile/proposals and rejects late responses without touching closed storage.
- Focused persona/caller suites pass and persona-flow has recorded AX evidence.

## 18. Out of scope

No automatic learning approval, remote inference, speaker attribution, window extraction, new suggestion dialog, recap conditioning, cross-meeting retrieval or multi-persona management. A durable user profile is not a cross-meeting transcript memory system.

## 19. Rollback and compatibility

Additive migration preserves existing meetings, tasks and recaps. Older binaries are not a supported downgrade path for this new schema. Empty profile retains existing consumer behavior. No released-client API changes.

## 20. Handoff

Planning only. All task entries remain failing until verified during implementation. Confirm the repository-required task worktree before code changes; branch readiness is not inferred. Next skill: `develop-tdd`.

Preflight context gaps: repository tech-stack/glossary/test-plan artifacts and repository-local planning scripts were not present at the queried paths. Use the installed plan-work validator and report its limitations rather than inventing missing project artifacts.
