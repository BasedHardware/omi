# e02s04 — Live suggestion dialog

**type:** feat
**risk:** P1
**context:** ui

## Context

During meetings the coach has no ambient surface — Review is post-meeting. This story adds a non-modal floating dialog rendering rolling bullet suggestions while a meeting runs: DevOps guidance plus commitment candidates, each citing transcript or window (e02s02) evidence. Commitment bullets expose Accept/Edit/Dismiss and feed the existing Review pipeline — dedupe, citations, `task_source`. Guidance stays dialog-only. The dialog never steals focus and closes when the meeting ends.

**Zoom-out.** Module: `CoachViews` + `CoachWorkspace` — new floating panel owned by the session lifecycle, consuming `CoachEvidence`/transcript turns through the loopback-bound `CoachModel`. Commitments reuse `CoachCommitmentExtractor` output shape and `CoachStore` candidate queue.

## Requirements

#### ADDED: Non-modal floating dialog
Visible during an active meeting; never steals focus; closes on meeting end.

#### ADDED: Rolling bullet generation
New bullets append at a throttled cadence as turns/evidence arrive; list scrolls; bullets persist until dismissed.

#### ADDED: Two bullet kinds
Guidance bullets (DevOps hints) cite evidence and never create tasks. Commitment bullets show Accept/Edit/Dismiss; Accept enqueues a deduped Review candidate with citations and `task_source` provenance.

#### ADDED: Evidence-backed ownership
Commitments with uncertain owners render Unassigned with source quote; no owner is inferred from screen names.

#### ADDED: Fail-closed inference
Generation uses on-device or the user's loopback server only; unavailable model renders a visible dialog error — no cloud fallback.

## Steps

1. Floating panel lifecycle bound to active meeting; non-modal, focus-safe → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachSuggestionTests'`
2. Rolling generation loop consuming transcript turns + window evidence; bullet model + append/scroll/dismiss → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachSuggestionTests'`
3. Commitment Accept/Edit/Dismiss → Review candidate queue (dedupe, citations, task_source); Unassigned with source quote when owner uncertain → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachSuggestionTests|PrivateCoachValidationTests'`
4. Model-unavailable visible error; no fallback path → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachSuggestionTests|LocalServerInferenceAdapterTests'`
5. Live flow per Verification Script below → verify-script.

Automated coverage for these behaviors must be added or extended during implementation. UI rendering also requires the Verification Script below.

## Verification Script (Step-by-Step)

### dialog-flow

Manual in the running `omi-coach` bundle, driven via AX (`e2e/flows/private-meeting-coach.yaml`, tier:manual):

1. Run a synthetic meeting with the dialog open and another app focused; assert bullets accumulate without stealing focus.
2. Assert guidance bullets cite a transcript/window source.
3. Accept one commitment bullet: assert a deduped candidate lands in Review with citation labels; dismiss one: it drops without effect.
4. Stop the model server mid-meeting: assert a visible error in the dialog and no further bullets.
5. Record observed results below; procedure text alone is not evidence.

**Run log:** _(empty — filled during execution)_

## Out of scope

- Attention-stealing behaviors (bounce, focus grab, priority alerts)
- General meeting coaching (pacing, communication) — DevOps guidance plus commitments only
- On-demand-only mode — rolling live updates chosen

## Risks

- Dialog churn distracting mid-meeting → throttle cadence; accumulate, don't replace.
- Accept racing dedupe with chat-derived candidates → reuse existing dedupe key path from e01 Review pipeline.
