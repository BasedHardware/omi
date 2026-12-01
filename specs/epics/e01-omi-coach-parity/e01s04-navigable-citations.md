# e01s04 — Navigable citations

**type:** feat (MODIFIED behavior on existing chat citations)
**risk:** P1
**context:** domain

## Context

Chat answers cite transcript text, but citations are labels — the user cannot navigate to the turn they quote. This is the third parity gap. Citations become resolvable references (session id + turn id), consistent with the existing `task_source` provenance and "Source Removed" semantics for deleted sessions.

**Zoom-out.** Module: `CoachViews`/`CoachModels` citation rendering — purpose: display chat/recap citations and navigate the session view. Callers: chat panel, recap view (e01s03). Contracts: a citation resolves to exactly one transcript turn or reads as removed; never resolves to a different turn after deletion.

## Requirements

#### MODIFIED: Chat citations navigate to the quoted transcript turn
**Before:** citations are non-interactive labels.
**After:** clicking a citation scrolls the session view to and highlights the exact turn.

#### ADDED: Recap citations navigate identically
Same resolution semantics as chat citations.

#### ADDED: Deletion semantics
A citation whose session was deleted reads as removed (consistent with task "Source Removed") and never resolves to a different turn.

## Steps

1. Citation model carries session id + turn id (not text search) → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests'`
2. Click → scroll + highlight in session view (chat and recap) → verify: follow `### citation-navigation` below
3. Deleted-session citations read as removed, never re-resolve → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests'`

## Verification Script (Step-by-Step)

### citation-navigation

Manual in the running `omi-coach` bundle, driven via AX:

1. Record a session, then ask a chat question that cites transcript text.
2. Click the citation label: assert via AX that the targeted transcript turn scrolls into view and is highlighted.
3. Repeat from a recap citation.
4. Delete the session: assert the citation reads removed, never resolves to a different turn, and the accepted task reads Source Removed.
5. Record observed results below; procedure text alone is not evidence.

**Run log:** _(empty — filled during execution)_

## Out of scope

- Citation deep-links into other apps or the Share tab
- Cross-session citation resolution

## Risks

- Turn ids unstable across session reloads → persist turn id in the store, not a computed index.
- Deleted-session dangling references → resolve-or-removed semantics enforced in the citation model (step 3).
