# e01s03 — One saved recap per meeting

**type:** feat
**risk:** P1
**context:** domain

## Context

When a Coach meeting ends, nothing durable is saved: transcript lives in the session, commitments land in Review, but there is no recap artifact. Per the parity doc this is the second parity gap. The recap reuses `CoachModel`/`CoachStore` (coach.sqlite) — no second transcript, vector store, or task writer — and never creates tasks directly.

**Zoom-out.** Module: `CoachStore` — purpose: owner-only GRDB persistence of meetings, transcript turns, candidates, tasks, `task_source`. Callers: `CoachWorkspace`, `CoachViews`, capture/extraction pipeline. Contracts: one record per meeting; hidden from Spotlight under the bundle's Private directory; generation goes through the selected inference provider (e01s02).

## Requirements

#### ADDED: Recap auto-generates on recording stop
Content = short summary + decisions + open questions, each citing transcript turns. Stored as one recap per meeting; regenerate overwrites rather than accumulates.

#### ADDED: Manual regenerate
A Regenerate control re-runs generation on demand against the current transcript.

#### ADDED: Failure-safe generation
A failed generation surfaces an error and leaves transcript and Review fully usable.

## Steps

1. Recap record + store read/write reusing CoachModel/CoachStore; one per meeting; regenerate overwrites → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests'`
2. Auto-generate on recording stop with cited summary/decisions/open questions; recap never creates tasks → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests'`
3. Failure path + Regenerate button → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests'`

Automated coverage for these behaviors must be added or extended during implementation. UI rendering also requires the Verification Script below.

## Verification Script (Step-by-Step)

### recap-flow

Manual in the running `omi-coach` bundle, driven via AX (`e2e/flows/private-meeting-coach.yaml`, tier:manual):

1. Run the synthetic meeting with a decision, commitment, and unrelated line.
2. Press Stop: assert a recap appears with summary, decisions, open questions, and citation labels.
3. Regenerate: assert a fresh single recap replaces the prior one — no duplicates.
4. Stop the model server, press Regenerate: assert an error shows and transcript plus Review remain usable.
5. Record observed results below; procedure text alone is not evidence.

**Run log:** _(empty — filled during execution)_

## Out of scope

- Recap creating tasks — commitments stay in Review only
- Cross-meeting memory, account sync, cloud processing

## Risks

- Recap generation racing a still-finalizing transcript → trigger strictly on recording-stop finalization.
- Regenerate accumulating records → store keyed one-per-meeting (step 1).
