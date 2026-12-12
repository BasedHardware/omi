# e02s02 — Per-meeting window watching

**type:** feat
**risk:** P1
**context:** platform

## Context

Suggestions today see audio only — no terminals, dashboards, docs, or tickets on screen. This story adds explicit per-meeting window selection plus text extraction into classified evidence, per `specs/archive/spikes/SPIKE-window-text-extraction.md`: AX traversal exposes real text in Chrome, Warp, and Obsidian; some apps (Notion) expose nothing; CGWindowList titles are empty without Screen Recording. Pixels never persist; nothing polls outside an active meeting; selection never carries across meetings.

**Zoom-out.** Module: `MeetingCoach/` — new window-picker surface plus a watcher that polls selected windows and writes `CoachEvidence` rows (`task_source`-style provenance) citing window identity + timestamp. Consumers: e02s03 speaker hints, e02s04 dialog, citations.

## Requirements

#### ADDED: Live window picker
Lists open windows during an active meeting (app + window identity, checkboxes); the meeting window plus chosen work windows persist for that meeting only.

#### ADDED: Bounded polling
Extraction runs only while the meeting is active; stops on meeting end, quit, or selection change.

#### ADDED: Classified text evidence
Extracted text classified into evidence kinds — terminal/log, dashboard/metrics, doc/ticket, chat — stored private-local with source window + timestamp. No screenshots, no pixels stored.

#### ADDED: Unsupported-window state
Windows yielding no text render a visible unsupported state in picker/session — never silent empty captures.

#### ADDED: Citability
Window-derived evidence carries the e01s04 resolvable-reference contract; deleting the meeting marks citations Source removed, never remapped.

## Steps

1. Window inventory + picker UI bound to active meeting → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachWindowWatcherTests'`
2. Watcher lifecycle: poll selected windows during meeting only → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachWindowWatcherTests'`
3. AX text extraction + evidence-kind classification + `CoachEvidence` persistence → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachWindowWatcherTests'`
4. Unsupported-window visible state → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachWindowWatcherTests'`
5. Citation resolution + meeting-deletion Source removed → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoachWindowWatcherTests|PrivateCoachCitationNavigationTests'`
6. Live flow per Verification Script below → verify-script.

Automated coverage for these behaviors must be added or extended during implementation. UI rendering also requires the Verification Script below.

## Verification Script (Step-by-Step)

### watcher-flow

Manual in the running `omi-coach` bundle, driven via AX (`e2e/flows/private-meeting-coach.yaml`, tier:manual):

1. Start a synthetic meeting; open the picker; select the meeting window plus one text-rich window (e.g. a terminal).
2. Assert extracted-text evidence rows appear with kind, source, and timestamp; assert no evidence before selection.
3. End the meeting: assert polling stopped and no new evidence lands.
4. Delete the meeting: window citations read Source removed.
5. Record observed results below; procedure text alone is not evidence.

**Run log:** _(empty — filled during execution)_

## Out of scope

- Screenshot/OCR extraction, whole-screen capture, cross-meeting watchlists
- Speaker attribution (e02s03) — deferred until the meeting-app probe; this story only produces the hint evidence kind it consumes

## Risks

- AX exposure varies per app (spike: Notion empty) → unsupported-state requirement and per-app evidence presence, not a hard error.
