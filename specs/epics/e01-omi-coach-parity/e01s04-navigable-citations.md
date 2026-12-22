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
2. Deleted-session citations read as removed, never re-resolve → verify: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests'`

Click-to-navigate behavior is manual — see § Verification Script.

## Verification Script (Step-by-Step)

### citation-navigation

Manual in the running `omi-coach` bundle, driven via AX:

1. Record a session, then ask a chat question that cites transcript text.
2. Click the citation label: assert via AX that the targeted transcript turn scrolls into view and is highlighted.
3. Repeat from a recap citation.
4. Delete the session: assert the citation reads removed, never resolves to a different turn, and the accepted task reads Source Removed.
5. Record observed results below; procedure text alone is not evidence.

**Run log (2026-12-01, agent-executed, `omi-coach` bundle built from dirty HEAD `69f448f8d06f6a9541aedb56700b7ab56a518fe1` via `OMI_APP_NAME=omi-coach OMI_SKIP_BACKEND=1 OMI_SKIP_TUNNEL=1 ./run.sh`, PID `45052`):**
1. Recorded synthetic session `Meeting 1 Dec 2026 at 7:35 PM` (`meeting.id = 9D251D05-26D8-4B49-9210-EE732A12A608`) with two TTS-spoken system-audio turns:
   - Turn 1 (`0:00`, `segment.id = 750CA9F4-8A96-4A29-9322-B80FA8A1750C`): `"We decided to ship Friday. Sam will send the invoice. Does legal need to approve the launch?"`
   - Turn 2 (`0:11`, `segment.id = 77077162-B672-4067-9958-CA9A02AEE240`): `"The launch checklist is ready for review, the weather is nice."`
   - A sibling synthetic session `Meeting 1 Dec 2026 at 7:33 PM` (`6523E14F-AD52-441C-A093-F6BC4E7ED938`) with identical turn text (`6DE6ADCD-CF3C-477C-8CD4-A7D0D07C7CC5`) remained in `coach.sqlite` to verify non-remapping on deletion.
   - Accepted the extracted Review candidate `"Send the invoice"` (owner `Sam`) from `Meeting 1 Dec 2026 at 7:35 PM` into `Tasks` (`statictext [ref=e289]: "Meeting 1 Dec 2026 at 7:35 PM · 1 Dec 2026 at 7:36 PM"`, `statictext [ref=e290]: "“Sam will send the invoice.”"`).
   - Expanded `Meeting 1 Dec 2026 at 6:42 PM` so `7:35 PM` was collapsed, switched to `Chat` (`[ref=e7]`), and asked `"Is the launch checklist ready for review?"`. Coach replied `"The launch checklist is ready for review."` with interactive citation `button "Meeting 1 Dec 2026 at 7:35 PM: The launch checklist is ready for review, the weather is nice." [ref=e384]`. SQLite verified `chatMessage.citations` persisted `9D251D05-26D8-4B49-9210-EE732A12A608\t77077162-B672-4067-9958-CA9A02AEE240` (`sessionId\tturnId`).
2. Clicked the chat citation `button [ref=e384]`: AX verified `tabgroup [ref=e3]` switched from `Chat` to `Session` (`radio "Session" [ref=e4]: "1"`), `Meeting 1 Dec 2026 at 7:35 PM` expanded (`[ref=e403]`), `scrollbar [ref=e454]` scrolled from `0` to `0.6945288753799392` centering Turn 2 at `{ x: 487, y: 587, width: 163, height: 14 }` inside `scrollarea [ref=e386]` (`{ x: 465, y: 361, width: 870, height: 486 }`), and Turn 2 rendered highlighted as `statictext [ref=e419]: "System audio · 0:11 · Cited turn"` while Turn 1 remained unhighlighted (`statictext [ref=e417]: "System audio · 0:00"`).
3. Clicked the recap `Decisions` citation `button "Meeting 1 Dec 2026 at 7:35 PM: We decided to ship Friday. Sam will send the invoice. Does legal need to approve the launch?" [ref=e413]` (`recap.id = 7F69EFD8-F7C1-4439-A332-A88D2AB08AF5`, citing `750CA9F4-8A96-4A29-9322-B80FA8A1750C` in `9D251D05-26D8-4B49-9210-EE732A12A608`): AX verified `scrollbar [ref=e454]` scrolled to `0.6337386018237082` centering Turn 1 at `{ x: 487, y: 587, width: 167, height: 14 }`, Turn 1 became highlighted (`statictext [ref=e417]: "System audio · 0:00 · Cited turn"`), and Turn 2 cleared its highlight (`statictext [ref=e419]: "System audio · 0:11"`).
4. Deleted `Meeting 1 Dec 2026 at 7:35 PM` via `button "Delete" [ref=e406]` → `sheet "alert" [ref=e464]` → `button "Delete Session" [ref=e467]`:
   - In `Session`, `Meeting 1 Dec 2026 at 7:35 PM` and its recap were removed; surviving `Meeting 1 Dec 2026 at 7:33 PM` with identical transcript text had no highlighted turn (`statictext [ref=e469]: "System audio · 0:00"`, `statictext [ref=e471]: "System audio · 0:11"`).
   - In `Chat`, the citation under `"The launch checklist is ready for review."` changed from a `button` to non-interactive `statictext [ref=e488]: "Source removed"` and did not resolve to the identical text in `Meeting 1 Dec 2026 at 7:33 PM`.
   - In `Tasks`, the accepted task `"Send the invoice"` (`[ref=e513]`) remained with `statictext [ref=e515]: "Source Removed"` and `statictext [ref=e517]: "Meeting 1 Dec 2026 at 7:35 PM · Source Removed"`, with its source quote cleared.
   - User's pre-existing `Meeting 30 Nov 2026 at 1:22 PM` (`[ref=e450]`) and tasks were preserved untouched.
5. Automated verification: `xcrun swift test --package-path desktop/macos/Desktop --filter 'PrivateCoach.*Tests'` passed (`39` tests, `0` failures, including `PrivateCoachCitationNavigationTests`); `python3 .github/scripts/check_desktop_ux_contract.py` passed (`OK: INV-UI-2 — no hand-rolled UX increase across 10 changed desktop file(s)`).

## Out of scope

- Citation deep-links into other apps or the Share tab
- Cross-session citation resolution

## Risks

- Turn ids unstable across session reloads → persist turn id in the store, not a computed index.
- Deleted-session dangling references → resolve-or-removed semantics enforced in the citation model (step 3).
