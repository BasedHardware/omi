# e01s01 — Verify WIP diff end-to-end

**type:** refactor (verify-and-fix; new code only if a gap is found)
**risk:** P1
**context:** domain

## Context

The uncommitted diff on `feat/private-meeting-coach` adds dedupe grouping, editable review drafts, bulk accept/dismiss, and `task_source` tracking across seven files under `desktop/macos/Desktop/{Sources/MeetingCoach,Tests}`. `PrivateCoach*Tests` pass (25/0). `CoachWorkspace.swift` was audited and reads fully wired; the other six files are uninspected and the manual review flow is unexercised. This story closes that evidence gap before downstream stories build on the diff.

**Zoom-out.** Module: `MeetingCoach` — purpose: private on-device meeting capture, review queue, tasks, chat. Callers: `PrivateCoachApp` entry point, e2e flow `private-meeting-coach.yaml`. Contracts: owner-only GRDB storage under the bundle's Private directory; no automation bridge on the coach bundle; pending→accepted/dismissed candidate lifecycle.

## Requirements

#### MODIFIED: Review queue supports dedupe grouping, drafts, and bulk actions
**Before:** candidates listed individually; accept/dismiss one at a time.
**After:** `reviewGroups` dedupe grouping, per-candidate editable drafts, Select-all bulk accept/dismiss, and `task_source` provenance on accepted tasks. Uncommitted; this story verifies it.

## Steps

1. Audit the six uninspected WIP files for stubs, unfinished branches, and error-path gaps → verify: `git diff --stat main...feat/private-meeting-coach -- desktop/macos/Desktop/Sources/MeetingCoach desktop/macos/Desktop/Tests && grep -rn 'TODO\|FIXME\|fatalError\|preconditionFailure\|assertionFailure' desktop/macos/Desktop/Sources/MeetingCoach || true`
2. Run adapter test suites → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'LocalServerInferenceAdapterTests'`
3. Fix any failures found; keep PrivateCoach tests green → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests'`
4. Exercise the manual review flow (see § Verification Script) → verify: follow `### review-flow` below and record results

## Verification Script (Step-by-Step)

### review-flow

Manual end-to-end in the `omi-coach` bundle (coach has no automation bridge; drive via agent-swift/AX per `desktop/macos/e2e/flows/private-meeting-coach.yaml`, tier:manual):

1. `cd desktop/macos && OMI_APP_NAME=omi-coach ./run.sh`
2. Start a session. Speak: "We decided to ship Friday." / "Sam will send the invoice." / "The weather is nice."
3. Assert the invoice commitment appears in Review and the unrelated line produces no candidate. Record the proposed title, owner, and evidence.
4. Select all, then Accept. Assert one task per accepted commitment, retaining its source evidence. Do not require a decision-only statement to become a task.
5. Speak another commitment; Dismiss the candidate: no task created.
6. Record observed results below; procedure text alone is not evidence.

**Run log:** _(empty — filled during execution)_

## Out of scope

- New coach features beyond verifying the existing diff
- Loopback model settings (e01s02), recap (e01s03), citations (e01s04)

## Risks

- Six unaudited files may hide unfinished work → t01 grep + reading each file's diff in full.
- Manual flow is AX-driven and slow → run once, record evidence, do not repeat.
