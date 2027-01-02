# Cross-platform parity contracts

Omi ships the same product on Flutter (iOS/Android), macOS, and Windows, backed by one
Python backend. The recurring failure mode is a rule that gets fixed or changed on one
platform and silently diverges on another: local-day grouping was fixed for the app in
#10198 and again for macOS in #10980 and #10984, the Windows task bucketing comment
claims it mirrors the Flutter app while the app actually uses a different model (see
Divergence register below), and #11613 added a desktop route with no backend spec entry,
breaking an inventory guard for every open PR.

This directory holds the shared, platform-neutral fixture set for those rules. Each
platform runs the SAME vectors through its OWN production code in its own test suite.
A behavior change now requires editing a fixture here, which shows up in review as a
cross-platform decision instead of a single-platform drive-by.

## Fixture files

| File                               | Rule under contract                                                                                                          |
| ---------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `proactivity_v2.json` | Generated feed/outcome decode, mentor conversation and follow-up action-item targets, identity-only mentor push |
| `task_due_buckets.json`            | Task due-date bucketing (Today / Tomorrow / Later / No deadline, and the overdue handling models)                            |
| `day_keys.json`                    | Local-calendar-day identity of a UTC instant (conversation day grouping)                                                     |
| `wire_action_item.json`            | Action item wire decode: due_at instant equality across ISO offset forms, and the null / missing / unparseable agreement set |
| `section_labels.json`              | Relative day labels (Today / Yesterday / Tomorrow) as calendar-day relationships, including DST transition days              |
| `conversation_duration.json`       | The one duration a conversation reports: transcript span when segments exist, wall window only for transcript-free records   |
| `capture_group_collapse.json`      | One list row per recorded event: which loaded member represents a capture group, and that a lone loaded member is never hidden |
| `deterministic_title.json`         | The model-free title: first sentence of the joined transcript, 60 code points cut on a word boundary (the clients' last-resort title for an untitled legacy row) |
| `agent_routing.json`               | Which coding agent a spoken task names: alias matching on word boundaries, and clause-scoped negation                        |
| `ble_audio_framing.json`          | BLE audio wire framing per device family (CV1 codec 21 and DevKit codec 20 `[u16 index][u8 fragment][opus]`, Plaud 80-byte, Fieldy 40-byte) and the u32le WAL container with its 65536-byte frame cap. Suites: macOS `BleAudioProcessorTests.swift`, Flutter `app/test/parity/ble_audio_framing_test.dart`, backend `test_parity_contracts.py` |

The [conversation summary contract](conversation-summary.md) and `conversation_summary.json`
define one primary body across backend, Flutter, macOS, and web, including edited overviews,
section projections, and unattributed app results.

## Conformance suites

| Platform                       | Suite                                                                                                                                                                                    | Runs                                                      |
| ------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| Backend/API and standalone MCP | `backend/tests/unit/test_parity_contracts.py`                                                                                                                                             | Backend unit suite and Desktop Backend Contracts CI       |
| Flutter app                    | `app/test/parity/parity_contracts_test.dart`                                                                                                                                             | `app/test.sh`, CI Flutter tests                           |
| pCloud backup plugin           | `plugins/omi-pcloud-app/test_app.py` (`conversation_summary.json` only; the plugin is a standalone service, so `presentation.py` ports the backend selector) | `scripts/run-plugin-pcloud-tests.sh` |
| Windows desktop                | `desktop/windows/src/renderer/src/lib/parityContracts.test.ts`, `desktop/windows/src/shared/knowledgeLedger.test.ts`                                                                     | `npm test` in `desktop/windows`, CI Desktop Windows tests |
| macOS desktop                  | JIT matrix: `desktop/macos/Desktop/Tests/ServerMemoryV17DecodingTests.swift`. Duration: `desktop/macos/Desktop/Tests/ConversationDurationTests.swift`. Task/day adapter and the capture-group collapse adapter (`CaptureGroupPresentationTests.swift` pins the same cases inline) remain pending. | Desktop Swift CI                                          |
| Web app                        | `web/app/src/lib/__tests__/knowledgeLedger.test.ts`                                                                                                                                      | `web/app/test.sh`, CI Web App checks                      |

`agent_routing.json` is a runtime rule rather than a renderer one, so it has its own
per-platform suites alongside the table above:

| Platform | Suite | Runs |
|---|---|---|
| macOS agent runtime | `desktop/macos/agent/tests/parity-agent-routing.test.ts` | `npm test` in `desktop/macos/agent` |
| Windows main process | `desktop/windows/src/main/codingAgent/parityAgentRouting.test.ts` | `npm test` in `desktop/windows` |

Its first run earned the contract: the Windows port compiled its alias table from
`PRODUCTION_ADAPTER_IDS`, which deliberately omits `pi-mono`, so Windows was deaf to
"pi mono" while macOS still heard it. Fixed by iterating the alias table itself —
recognising a spoken name is separate from being allowed to run the task.

The backend suite validates every fixture file structurally (parseable, complete
expectations, self-consistent day-key arithmetic) so a malformed fixture cannot pass
vacuously on all clients at once, and pins the backend serialization side: due_at is
always emitted as an ISO-8601 instant with an explicit offset. Naive datetimes are the
one wire form the clients do NOT agree on (Dart and JS interpret them as local time,
Swift ISO8601 decoding rejects them), so the backend emitting them is the bug the
serialization contract exists to catch.

## Divergence register

Divergences that exist in production today. Each is encoded in the fixtures rather than
papered over; resolving one means changing the losing platform and updating the fixture
in the same PR.

1. Overdue model. The Flutter app (`app/lib/pages/action_items/task_categorization.dart`)
   uses a separate Overdue bucket: past-due tasks go to Overdue, and tasks with no due
   date created more than 7 days ago age into Overdue. macOS (`categoryFor`,
   `desktop/macos/Desktop/Sources/MainWindow/Pages/TasksPage.swift`) and Windows (`lib/taskBuckets.ts`) fold past-due into Today and have
   no aging rule. The Windows comment previously claimed the fold model matched the
   Flutter app; it does not, and `task_due_buckets.json` pins BOTH models per case so the
   difference is explicit until product picks one.
2. Missing created_at. The Windows sync mapper (`taskSyncEngine.ts` `mapBackendItem`)
   fills a missing created_at with the sync timestamp because its local store requires
   one; the Dart wire model keeps it null. Consumers must not treat the Windows value as
   a backend fact.
3. Completed view overdue. The Flutter overdue branches are skipped when viewing
   completed tasks (a completed past-due task shows under Today, a completed stale
   dateless task under No deadline). Bucket fixtures therefore model the open-tasks view.
4. Junk due_at strings (strict vs tolerant decode). A present-but-unparseable
   due_at ("", "not-a-date") makes the Dart generated wire reject the WHOLE item
   with a FormatException (its field reader treats a non-null field that reads to
   null as invalid), while the Windows sync mapper maps it to no-due-date and keeps
   the item. Found by this fixture set's first CI run: one corrupt timestamp in a
   list response breaks the app's decode path but not Windows sync. The backend
   sits on the strict side (it refuses to accept these forms, so it can never
   re-emit them); the `expected_by_model` cases in `wire_action_item.json` pin
   both client behaviors until the platforms converge.
5. JIT proactivity watchlist/ambient parity was retired in the 2026-10-03
   desktop cleanup. The remaining JIT routes and rollout runtime were removed
   on 2026-10-18; they no longer return a static 410. Canonical mirrors and
   export/deletion handling for stored data remain.

6. Malformed duration inputs. `conversation_duration.json` pins only well-formed
   vectors. The backend helper (`backend/utils/conversations/duration.py`) and macOS
   (`ServerConversation.durationInSeconds`) validate each segment — empty text,
   non-finite `start`/`end`, and `end < start` are ignored, and a wall window that
   ends before it starts clamps to 0 — while the Flutter
   `ServerConversation.getDurationInSeconds` takes the raw maximum `end` over every
   segment and returns a negative wall duration unclamped. The losing platform is
   Flutter; converging it means changing `app/lib/backend/schema/conversation.dart`
   and adding the malformed vectors to the fixture in the same PR.

7. BLE packet fragments and gaps. `ble_audio_framing.json` pins fragment-0 packets with
   no index gap, the only form CV1 and DevKit firmware send at a normal MTU. macOS
   (`BlePacketReassembler`) joins fragments 1..n and drops the pending packet on an index
   gap; the Flutter `BleDeviceSource` takes each notification as one packet. A
   fragmented or gapped vector belongs here once both sides agree on it.

## Adding or changing a case

1. Edit the fixture file here. Keep times as local calendar components (or UTC instants
   with per-offset expectations in `day_keys.json`); never bake one zone's epoch values
   into a shared expectation.
2. Run the backend integrity test, then each platform suite. Every adapter loads the
   fixture by relative path from the repo root, so there is nothing to regenerate.
3. If a platform legitimately disagrees, add a model column (as `task_due_buckets.json`
   does) and record it in the Divergence register with the owning files. Do not fork the
   fixture per platform.
