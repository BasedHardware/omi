# e02s03 — Speaker hint attribution (deferred)

**type:** feat
**risk:** P1
**status:** deferred

## Deferral

Blocked on the meeting-app probe, not sliced. `specs/archive/spikes/SPIKE-window-text-extraction.md` answered text extraction for generic apps but did not validate active-speaker detection against a real meeting window (Zoom/Meet/Teams) — no meeting app was running during the probe. Slice and plan this story only after a probe confirms whether meeting windows expose speaker names via AX or CGWindowList metadata.

## Intended scope (from SCOPE_LATEST e02s03)

Observed on-screen speaker names become labeled hint evidence on transcript turns; session view shows an "inferred: name — confirm" control per turn; confirming persists the speaker, dismissing drops the hint; no auto-labeling. Consumes the speaker-hint evidence kind produced by e02s02. e01s04 deletion semantics apply.

## Verification Script (Step-by-Step)

Deferred: no verification script until the meeting-app probe gates this story for slicing. Gate task e02s03-t00 verifies the probe artifact exists.

## Acceptance criteria

- Probe artifact `specs/archive/spikes/SPIKE-meeting-app-speaker-probe.md` records whether a live meeting window exposes speaker names (AX or CGWindowList).
- Only after the probe: sliced tasks with runnable verifies, per e02s03 scope.

