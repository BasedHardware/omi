# App (Flutter)

UI: [contract](docs/ux-contract.md).

Speakers: `SpeakerNames`/`DiarizationLabel` (`lib/ui/format/`); `EpisodePresentation.participants` counts names.

## Build Bootstrap

### Toolchain pin
`.fvmrc` pins the Flutter SDK (`3.44.5`, the same version `codemagic.yaml` and CI `flutter-version` use). `fvm install` + `fvm use` inside `app/` materializes the SDK at `.fvm/flutter_sdk` (gitignored); `setup.sh`, `test.sh`, the worktree bootstrap, and the pre-commit formatter prefer it over a bare `flutter` on `PATH`.

### Flavors
- **dev**: Android `com.friend.ios.dev`, iOS `com.friend-app-with-wearable.ios12.development` — uses `.dev.env`, Firebase project `based-hardware-dev`
- **prod**: Android `com.friend.ios`, iOS `com.friend-app-with-wearable.ios12` — uses `.env`, Firebase project `based-hardware-prod`
- **raybanDat**: camera-capable iOS target with the same iOS development identity; `scripts/rayban_dat.sh` excludes mcumgr only for that transaction, then restores the default graph.

### Version string
`pubspec.yaml` (`1.0.543+992`) is the local placeholder. Codemagic uses store history and seeds from pubspec only if empty. Automatic Shorebird builds use even iOS and odd Android numbers. Analytics and Crashlytics use `OMI_BUILD_NUMBER`.

### Release
Check active rollouts every 2h. Allow at least 6h for the iOS phase and 4h per Android step (10% → 50% → 100%). **Never withdraw an iOS version Apple has to ship a newer one.** Dart-only fixes ship OTA (Shorebird, hours, no store review). `.github/agent-docs/mobile-release-process.md`.

### Generated Files (never edit)
envied, json_serializable, pigeon (`lib/pigeon_interfaces.dart` → `lib/gen/` + iOS/Android stubs), and flutter_gen: `flutter pub run build_runner build`. ARB → `flutter gen-l10n` (`lib/l10n/app_localizations*.dart`). Never edit `*.g.dart` / `*.gen.dart`.

For direct prod builds, run `bash scripts/verify_prod_env.sh` from `app/` after code generation and before native build steps, as Codemagic does.
If the generated URL is null, set `API_BASE_URL` in `.env`, run `dart run build_runner clean`, then regenerate. Envied can reuse cached output after `.env` changes.

### Setup Sequence
```bash
bash setup.sh ios    # or: bash setup.sh android
```
This handles: pub get, build_runner, gen-l10n, and flavor configuration.

For physical-device builds, use `setup.sh` (`dev + local_dev` or `prod + mobile_beta`). Never copy another lane's `.env` for a direct `prod` build: run `setup_app_env mobile_beta`, regenerate `*.g.dart` (`build_runner clean && build`), then `scripts/validate_mobile_build_config.sh --flavor prod --profile mobile_beta --check-generated` before `flutter build ios --flavor prod --dart-define=OMI_APP_PROFILE=mobile_beta`. `OMI_MOBILE_BUILD_MODE=profile` installs an untethered AOT build (debug needs `flutter run`).

### Firebase Config
Never run `flutterfire configure` — it overwrites prod credentials. Config files:
- Dev: `android/app/src/dev/`
- Prod: `android/app/src/prod/`
- Local emulator: `lib/firebase_options_local.dart`

## Native Bridge

### Pigeon Interface (bidirectional, iOS ↔ Dart)
- Contract: `lib/pigeon_interfaces.dart` — paired host/Flutter APIs for the watch recorder, BLE, and Ray-Ban Meta
- Dart side: `lib/gen/pigeon_communicator.g.dart`
- iOS side: `ios/Runner/PigeonCommunicator.g.swift`
- Android side: `android/app/src/main/kotlin/com/friend/ios/PigeonCommunicator.g.kt`
- Implementation: `ios/Runner/RecorderHostApiImpl.swift`
- After editing the contract, regenerate: `flutter pub run build_runner build`

### MethodChannel (Phone Calls)
- Channel: `com.omi/phone_calls` + EventChannel `com.omi/phone_calls/events`
- Dart: `lib/services/phone_call_service.dart`
- iOS: `ios/Runner/PhoneCalls/OmiPhoneCallsPlugin.swift`
- Android: `android/app/src/main/kotlin/com/friend/ios/phonecalls/PhoneCallsPlugin.kt`
- Methods: initialize, makeCall, endCall, toggleMute, toggleSpeaker

On-device speech deadlines and cleanup: [contract](../.github/agent-docs/on-device-speech.md).
Android recording-transfer keep-alive (`com.friend.ios/sync_transfer`): [contract](../.github/agent-docs/android-sync-transfer.md).
Support chat identity: [contract](../.github/agent-docs/support-identity.md).

### MethodChannel (On-device tool surface)
- `com.omi.device_tools` (`lib/services/device_tools/device_tool_surface.dart`, iOS `DeviceToolsService.swift`): `search_contacts`, `propose_message`, `request_permission`. iOS verb is **propose** — the compose sheet is the approval; cancelled ≠ delivered. Rides `device_tools` on `POST /v2/messages` + `tool:` SSE frames, never surfaced to chat UI. Contract: `desktop/macos/docs/device-tool-surface.md`.

## Permission Matrix

| Permission | Android | iOS | Feature |
|-----------|---------|-----|---------|
| Microphone | RECORD_AUDIO | NSMicrophoneUsageDescription | Recording, speech profile |
| Bluetooth | BLUETOOTH_SCAN, BLUETOOTH_CONNECT | NSBluetoothAlwaysUsageDescription | Omi device connection |
| Location | ACCESS_FINE_LOCATION | NSLocationUsageDescription | Background features |
| Contacts | READ_CONTACTS | NSContactsUsageDescription | People recognition |
| Calendar | READ/WRITE_CALENDAR | NSCalendarsUsageDescription | Calendar integration |
| Camera | — | NSCameraUsageDescription | QR/photo features |
| Notifications | POST_NOTIFICATIONS | (automatic) | Push notifications |
| Background | FOREGROUND_SERVICE_* (5 types) | UIBackgroundModes (7 modes) | Continuous capture |

## Test Strategy

### Test Structure
- `test/spine/` — [protected contracts](../scripts/dev-harness/PENDING_CONTRACTS.md); `test/unit/` — auth and utilities
- `test/widgets/` — UI components (shimmer, waveform, transcript)
- `test/providers/` — State management (capture_provider, device_provider)
- `test/utils/` — Utility functions (localization helpers)

### Running Tests
```bash
bash test.sh            # all unit/widget tests (hermetic)
flutter test test/unit/ # specific directory
make mobile-verify ARGS="fast --paths <changed-file>"  # focused product journeys
make mobile-verify ARGS="fast --all"                   # full hermetic journey suite
(cd android && ./gradlew :app:testDevDebugUnitTest)     # Android JVM: JDK 21, SDK 36
```

`test.sh` bootstraps missing inputs with empty `API_BASE_URL`. Journey selection/receipts/CI: `scripts/dev-harness/MOBILE_VERIFY.md`.

Native: `ruby ios/test/batch_audio_energy_test.rb`.

### Performance
UI: `bash app/tool/perf_gate.sh` ([guide](integration_test/perf/README.md)); red blocks shipping.
Heavy: `bash app/tool/perf_device_run.sh` ([never-uninstall guide](tool/perf/README.md)).
Scale (`N=20` vs `6,800`) & main-thread guards: `test/unit/mobile_main_thread_guard_test.dart`.

### Battery
The UI isolate never scans, deletes or hydrates history; persistence, indexing and grouping run in the data isolate and return paged immutable view models; `build()` is pure O(visible). Cost is counted, never timed, at 10 and 6,800 recordings: `test/perf/locked_minute_budget_test.dart` and `foreground_budget_test.dart` fail on overage against their JSON budgets; `mobile-battery-lint` checks isolate closures, UI sync I/O (incl. `services/wals`, `services/capture`), `sqlite3` imports, proxy-hook allowances, unpaused timers and `@hotPath` work. Raise a budget only with a reason in the PR. Rules, updating, five-question checklist: [battery guide](../.github/agent-docs/mobile-battery.md).

### Test Patterns
- Mock singletons (SharedPreferencesUtil, AuthService, FirebaseAuth) since they aren't injectable
- Capture seams/ownership: [C1 contract](lib/services/capture/OWNERSHIP.md); inject fakes.
- HTTP result/consumer migration: [C3 contract](lib/backend/http/API_RESULTS.md).
- Mind Map identity: [contract](docs/memory-graph-identity.md).
- Everything under `test/` must be hermetic — no network, live backends, or real devices — because `bash test.sh` (the CI suite) runs all of it.
- Chat transcript layout: pumping only `AIMessage` in a `SingleChildScrollView` misses scroll-extent bugs; chat list changes must keep `test/widgets/chat_scroll_layout_test.dart` green (ListView drag + citation/markdown sizes) — it is the Mobile App Checks contract for this class.
- Tests needing a live service/device/real API go under `integration_test/` (plain `test.sh` skips them); the hermetic seeded journeys there run in CI via `mobile-verify fast --all` with loopback fixtures only. Local-backend tests set `OMI_APP_TEST_API_BASE_URL=http://127.0.0.1:<port>/`.
- Render evidence: use `test/helpers/render_shells.dart` (`setUpAll(loadFonts)`, `pumpHomeShell`, `pumpOnboardingShell`, `pumpSheetOnShell`, `captureRenderFrame`, `--dart-define=OMI_RENDER_OUTPUT=<dir>`) instead of bare `Scaffold`s or hand-written font loaders; before/after galleries use `scripts/visual_audit.sh` (`e2e/SKILL.md`).
- Coverage: root `AGENTS.md` → Testing.

## Localization (l10n)

- All user-facing strings use `context.l10n.keyName`. Template: `lib/l10n/app_en.arb`. Never hardcode a locale count; `python3 scripts/l10n.py template` lists every locale the tree has.
- Add/change/remove a key with `scripts/l10n.py` (`add`/`set`/`remove`). Do not edit ARB files by hand or with `jq`. The caller supplies translations (no network); the tool writes every locale, runs `flutter gen-l10n`, formats generated Dart, and refuses a partial or placeholder-mismatched change.
- `python3 scripts/l10n.py check` is the fast consistency gate (parse, key-set, placeholders, generated freshness). Ready for a pre-push hook; not wired in this package.

## Auth & Security

### Token Lifecycle
1. `getAuthHeader()` in `lib/backend/http/shared.dart` checks token expiry (5-minute buffer)
2. If expired, calls `AuthService.instance.getIdToken()` for Firebase refresh
3. Token stored via SharedPreferencesUtil in flutter_secure_storage (Keychain / EncryptedSharedPreferences); expiration timestamp stays in SharedPreferences. One-time migrateAuthTokenFromPrefs() runs at SharedPreferencesUtil.init() so existing sessions keep their token.
4. 401 responses trigger automatic refresh + retry

### Auth Methods
- Google `google_sign_in`; Apple `sign_in_with_apple` (nonce+SHA256 PKCE).
- Firebase Auth; browser flows: [mobile auth](docs/mobile-browser-auth.md).

### Request Headers
Gated features show read-only on TestFlight by default; never money, entitlements or data: `backend/config/app_channel.py`.

### API Base URLs
- Dev: configured in `.dev.env` → `Env.apiBaseUrl`
- Prod: configured in `.env` → `Env.apiBaseUrl`

## App Flows & E2E

- Flows: `e2e/SKILL.md`. Own-voice enrollment: [guide](../.github/agent-docs/mobile-voice-enrollment.md).
- See `e2e/flows/*.yaml` for individual flow definitions

## Verifying UI Changes (agent-flutter)

After any Flutter UI edit, verify with [agent-flutter](https://github.com/beastoin/agent-flutter) (Marionette is integrated in debug builds). Install once: `npm install -g agent-flutter-cli`.

Edit → Verify → Evidence loop:
1. Edit code, hot restart: `kill -SIGUSR2 $(pgrep -f "flutter run" | head -1)`
2. Connect: `AGENT_FLUTTER_LOG=/tmp/flutter-run.log agent-flutter connect`
3. Verify: `agent-flutter snapshot -i`
4. Interact: `agent-flutter press @e3` / `press 540 1200` / `find type button press` / `fill @e5 "text"` / `dismiss`
5. Evidence: `agent-flutter screenshot /tmp/evidence.png`

Key rules:
- Must reconnect after every hot restart (kills VM Service session).
- Refs go stale frequently — always re-snapshot before every interaction. Use `press x y` as fallback.
- `AGENT_FLUTTER_LOG` must point to flutter run stdout (not logcat).
- Prefer `find type X` / `find key "name"` over hardcoded `@ref`. Add `Key('descriptive_name')` to new interactive widgets.
