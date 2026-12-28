---
name: mobile-app-flows
description: "Understand and explore the Omi Flutter mobile app's UI flows, navigation patterns, and widget architecture. Use when developing features, fixing bugs, or verifying changes in app/lib/ Dart files. Provides agent-flutter commands to explore the live app, understand how screens connect, and verify your work."
allowed-tools: Bash, Read, Glob, Grep
---

# Omi Mobile App — Flows & Exploration

This skill teaches you the Omi Flutter mobile app's navigation structure, screen architecture, and widget patterns. Use it when developing features (to understand how the app works), fixing bugs (to navigate to the affected screen), or verifying changes (to confirm your code works in the live app).

> **Verifying changes (agents and contributors):** this skill drives a *live*
> app on an emulator/device and assumes a manually-authenticated session
> against a real or local backend — it is an exploration and physical-device
> tool. The canonical fast verification path is the seeded local lane with
> synthetic auth: `make mobile-verify ARGS="fast --paths <changed-file>"` —
> no device, no OAuth, loopback fixtures. See
> [`scripts/dev-harness/MOBILE_VERIFY.md`](../../scripts/dev-harness/MOBILE_VERIFY.md)
> and [`MOBILE_SESSIONS.md`](../../scripts/dev-harness/MOBILE_SESSIONS.md).
> Physical-device evidence remains a separately reported lane (SCA-491).

## How to Explore the App

You can interact with the running app via `agent-flutter` — a CLI that taps widgets, reads the widget tree, and captures screenshots through Flutter's Marionette debug protocol.

### Setup
```bash
# 1. Emulator must be running
adb devices                          # should show emulator-5554
# If not: sg kvm -c "$ANDROID_HOME/emulator/emulator -avd omi-dev -no-window -gpu swiftshader_indirect -no-audio -no-boot-anim &"

# 2. Set system language to English (REQUIRED — non-English IME breaks text input)
adb shell "settings put system system_locales en-US"
adb shell "setprop persist.sys.locale en-US"

# 3. App must be running in debug mode with flutter run stdout captured
cd app && flutter run -d emulator-5554 --flavor dev > /tmp/omi-flutter.log 2>&1 &
# Wait for "VM Service" line to appear in the log

# 4. Connect agent-flutter (AGENT_FLUTTER_LOG must point to flutter run stdout, NOT logcat)
AGENT_FLUTTER_LOG=/tmp/omi-flutter.log agent-flutter connect
agent-flutter snapshot -i --json    # see what's on screen
```

**Prerequisites:**
- AVD name: `omi-dev` (check: `$ANDROID_HOME/emulator/emulator -list-avds`)
- KVM access required: user must be in `kvm` group (`sg kvm -c "..."` if not in current session)
- App package: `com.friend.ios.dev` (dev flavor)
- **System language must be English** — non-English IME breaks `fill` commands
- **App must be authenticated and connected to the correct backend** (local, dev, or prod — depends on the task)
- Marionette already integrated: `marionette_flutter: ^0.3.0` in pubspec.yaml

### Setup (iOS physical device)

Full iOS physical-device playbook (setup, driving, verification, troubleshooting): [`IOS_DEVICE_TESTING.md`](./IOS_DEVICE_TESTING.md).

Verified 2026-07-11 on an iPhone XR (iOS 18.7.9), app 1.0.543, prod-flavor debug build, agent-flutter CLI + marionette MCP. iOS Simulator has no BLE — use a physical device for anything beyond onboarding/UI checks (see also iOS Simulator Known Limitations below).

```bash
# 1. Get the physical device id
flutter devices

# 2. Run in debug mode with stdout captured — prod flavor (dev flavor can fail codesigning on a
#    fresh worktree: "provisioning profile doesn't support the App Groups capability")
cd app && flutter run -d <device-id> --flavor prod > /tmp/omi-flutter.log 2>&1 &
# Wait for "A Dart VM Service ... is available" in the log

# 3. Connect agent-flutter — auto-detects the ws URI from the log
AGENT_FLUTTER_LOG=/tmp/omi-flutter.log agent-flutter connect
agent-flutter snapshot -i --json
```

**Gotchas:**
- **Fresh git worktrees need real prod config seeded from the primary checkout** before building the `prod` flavor: copy `app/.env`, `app/lib/firebase_options_prod.dart`, `app/ios/Config/Prod/GoogleService-Info.plist`, `app/lib/env/prod_env.g.dart`. The `test.sh` bootstrap seeds dev-placeholder versions that point at the wrong Firebase project.
- **adb-backed commands do NOT work on iOS**: `back`, `press x y`, `dismiss`, `text --press`, `text --fill`. Use in-app back buttons (find the top-left `IconButton` ref) and marionette ref presses only.
- **`fill @ref` can silently no-op on keyless `TextField`s on iOS** — it reports success but the controller stays empty. Verify via the marionette MCP `get_interactive_elements` (shows the `TextEditingController` contents). Durable fix: add a `ValueKey` to the field, hot reload (sheet state survives), then enter text by key.
- **`snapshot` labels are empty with `marionette_flutter` 0.3.0** on iOS. Primary orientation/assertion tool is `agent-flutter text` (semantic text dump) — assert outcomes by text presence (e.g. the copy snackbar text). Target elements by type + bounds from `snapshot -i`.
- `agent-flutter screenshot` output path must be under `/tmp`.
- Check behavior via the run log: `grep -iE 'exception|error' /tmp/omi-flutter.log` after each flow. A `PlatformException` 4001 (Intercom push token, notifications not granted) is benign.
- iOS terminates the debug connection if the app is backgrounded/locked too long ("The OS has terminated the Flutter debug connection for being inactive") — keep the device unlocked; reconnecting requires relaunching `flutter run`.
- General key guidance (same as Android): prefer `find key "name"`; when a control can't be targeted, add a `ValueKey` in source + hot reload rather than fighting coordinates.

### Commands

| Command | Purpose | Example |
|---------|---------|---------|
| `snapshot -i --json` | See all interactive widgets with refs, types, bounds | `agent-flutter snapshot -i --json` |
| `press @ref` | Tap a widget by ref | `agent-flutter press @e3` |
| `press x y` | Tap by coordinates (ADB input tap) | `agent-flutter press 540 1200` |
| `press @ref --adb` | Tap by ref using ADB (for stale refs) | `agent-flutter press @e3 --adb` |
| `dismiss` | Dismiss system dialogs (location, permissions) | `agent-flutter dismiss` |
| `find type X press` | Find widget by type and tap | `agent-flutter find type button press` |
| `find text "X" press` | Find by visible text and tap | `agent-flutter find text "Settings" press` |
| `find type X --index N press` | Tap Nth match (0-indexed) | `agent-flutter find type switch --index 0 press` |
| `fill @ref "text"` | Type into text field | `agent-flutter fill @e7 "search"` |
| `scroll down/up` | Scroll current view | `agent-flutter scroll down` |
| `back` | Android back button | `agent-flutter back` |
| `screenshot PATH` | Capture current screen | `agent-flutter screenshot /tmp/screen.png` |

**Key rules:**
- Refs go stale frequently (Flutter rebuilds widget tree aggressively) — always re-snapshot before every interaction, not just after mutations.
- `find type X` is more stable than hardcoded `@ref` numbers.
- `AGENT_FLUTTER_LOG` must point to `flutter run` stdout (not logcat).
- After hot restart: `disconnect` → wait 3s → `connect`.
- Widget text labels are often null — use `type`, `flutterType`, or `bounds` to identify.
- `back`, `press x y`, `dismiss`, and the `--adb`/`--press`/`--fill` text flags are ADB-backed — Android only. On a physical iOS device use marionette ref-based commands instead (see Setup (iOS physical device) above).

### Recovery
```bash
# "No isolate with Marionette" → bring app to foreground + reconnect
adb -s emulator-5554 shell am start -n com.friend.ios.dev/com.friend.ios.MainActivity
agent-flutter disconnect && agent-flutter connect

# Unhealthy widget tree → hot restart
kill -SIGUSR2 $(pgrep -f "flutter_tools.*run" | head -1)
sleep 3 && agent-flutter disconnect && agent-flutter connect
```

## App Navigation Architecture

### Screen Map
```
Onboarding (wrapper.dart)
├── Auth (auth.dart) → AI Consent
├── Pocket (variants/pocket/pocket_onboarding_flow.dart)
│   ├── Connect Omi (required for a new account) ⇄ waiting room (device_gate/device_waiting_room.dart)
│   ├── Pendant button walkthrough, right after connecting (CV1 only)
│   ├── Name, when missing from the account → Primary Language
│   ├── Omi is already listening (first_memory/first_memory_step.dart)
│   ├── Notifications → Location → Background activity (Android only)
│   └── How did you hear about us? → AI tools → Home
└── Returning users with missing permissions → permissions interstitial → Home

Home (home/page.dart) — main app after auth, 4-slot bottom nav
├── ["Ask Omi" input bar] → Chat (chat/page.dart) — full-width bar above bottom nav, not a tab
│   ├── Message history, "Ask anything" field, AI responses
│   └── AI-message action row: Copy ("✨ Message copied to clipboard" snackbar), thumbs up, thumbs down, Share
├── [mic in the bar] → Chat with voice auto-start
├── [battery/record widget, top left] (battery_info_widget.dart)
│   ├── Device connected → battery pill → Connected Device (home/device.dart); phone icon → Phone Calls
│   └── No device → Connect pill → Connect Device page (Your devices list, Pair a New Device)
├── [settings gear, top right] → Settings sheet (settings_drawer.dart) — present on every slot
│
├── [slot 0] Home (home/home_content.dart)
│   ├── Conversation capture widget, today's tasks widget
│   ├── Daily Recaps → Daily Summary Detail; "View All" → Conversations
│   ├── Mind Map → Memory Graph (memory_graph_page.dart) (only with ≥3 conversations)
│   └── Get-started tiles (only with <3 conversations)
│
├── [slot 1] Conversations (conversations_page.dart)
│   ├── Folder tabs (All, Starred, custom folders)
│   ├── Top-bar extras on this slot: sync icon (when paired/pending), search, calendar date filter
│   └── Conversation item (GestureDetector row) → Detail (conversation_detail/page.dart)
│       ├── Transcript, Summary, Action Items tabs, share, audio (search hidden on Action Items tab)
│       ├── Pull-down menu: Copy Transcript / Copy Summary / Copy ID / Share Audio (if audio) / Link Event / Test Prompt
│       └── Back via in-app top-left IconButton — not the OS/adb back gesture
│
├── [slot 2] Tasks (action_items_page.dart)
│   ├── Categories: Today, Tomorrow, Later, No Deadline, Overdue
│   ├── FAB → Create task sheet (action_item_form_sheet.dart)
│   ├── Task checkboxes, drag-drop reorder, task → goal linking
│   └── Top-bar extras on this slot: export → Task Integrations, completed toggle
│
└── [slot 3] Apps (apps/page.dart) — "Search apps" / "Featured" (explore_install_page.dart)
    ├── Popular apps (horizontal scroll)
    ├── Category sections → Category apps page
    ├── App item → App Detail (app_detail/app_detail.dart)
    │   └── Reviews, capabilities, install/enable, Chat button → Chat
    └── Top-bar "+" on this slot → Add App / Add MCP Server

Settings sheet (settings_drawer.dart) — search + close header, then five visual groups: Account ·
Plan & Usage, Referral Program · Device … Data & Privacy · Help & About, Feedback · Developer Settings.
Every top-level row has a ValueKey (`settings_account`, `settings_group_<group>`, or
`settings_row_<SettingsDestination>` for the direct rows Plan, Referral and Feedback); each page has a
Scaffold key (`settings_page_<page>`); rows on group/Account pages are `settings_row_<SettingsDestination>`
(plus `settings_row_voiceResponseMode`, `settings_row_backgroundMode`,
`settings_row_name`, `settings_row_email`, `settings_row_userId`, `settings_row_version`).
├── Account [settings_account] — shows the name, email as subtitle → Account page (profile.dart, ProfilePage)
│   ├── Name → Change name dialog; Email (read-only)
│   ├── User ID (tap copies)
│   └── Sign Out → Confirmation dialog; Delete Account (delete_account.dart)
├── Plan & Usage [settings_row_planAndUsage] (usage_page.dart) — "Pro" value when paid
├── Referral Program [settings_row_referral] (referral_page.dart) — NEW tag
├── Device [settings_group_device] → settings_groups.dart
│   ├── Device Settings (device_settings.dart) (only when a device is connected)
│   ├── Offline Sync (sync_page.dart / auto_sync_page.dart)
│   ├── Phone Calls (phone_call_settings_page.dart)
│   └── Permissions (permissions_page.dart) — microphone, Bluetooth, notifications
├── Recording & Transcription [settings_group_recording] → settings_groups.dart
│   ├── Transcription (transcription_settings_page.dart) — provider value; Language; Custom Vocabulary
│   ├── Voice Profile → Teach Omi your voice (voice_profile/voice_profile_page.dart); Identifying Others (people.dart)
│   ├── Voice Response (picker sheet); Conversation Timeout (picker)
│   └── Recording (BETA): Transcribe Later switch; Background Mode switch (Android only)
├── Notifications & Display [settings_group_notifications] → settings_groups.dart
│   └── Notifications (notifications_settings_page.dart); Home Screen; Conversation Display
├── Integrations [settings_group_integrations] (integrations_page.dart) — BETA; also opens from conversation detail
├── Data & Privacy [settings_group_privacy] → settings_groups.dart
│   ├── Data Protection (data_privacy_page.dart); Memories (memories/page.dart)
│   └── Export All Data (spinner while running); Import Data (import_history_page.dart)
├── Help & About [settings_group_help] → settings_groups.dart
│   ├── Help Center → help.omi.me (Intercom platforms only)
│   ├── What's New → Changelog sheet
│   └── Version + copy button (iOS/Android)
├── Feedback / Report a bug [settings_row_feedback] → feedback.omi.me (Intercom platforms only)
└── Developer Settings [settings_group_developer] (developer.dart)
(Settings search finds every row above and opens the page that holds it.)

Transcription Settings (transcription_settings_page.dart) — not in settings drawer; reached from
Plan & Usage, Developer Settings, or the Plans sheet
├── Source toggle: Omi Cloud vs Custom STT
├── Provider selector, API key, model config
└── Advanced JSON editors, logs viewer

Phone Calls (phone_calls_page.dart) — from battery-widget phone icon, record options, or get-started tile
├── Phone Setup Intro when no verified numbers
├── Contacts / Keypad tabs; call → Active Call page
└── Gear → Phone Call Settings (phone_call_settings_page.dart) — verified numbers list, delete button

Plans sheet (plans_sheet.dart) — from Plan & Usage, chat quota-exceeded, phone-calls upsell

Persona Profile (persona_profile.dart) — AI clone management
├── Avatar (100x100), name with verified badge
├── Share Public Link button
├── Make Public toggle
└── 10 social link rows (omi, Twitter active; others Coming Soon)
    └── Twitter → Social Handle Entry → Verify Identity → Clone Success

Connected Device (home/device.dart) — requires BLE
├── Device name, connection status, battery
├── Actions: Firmware Update, SD Card Sync, Disconnect, Unpair
└── Device info: Product, Model, Manufacturer, Firmware, ID, Serial

Voice Profile — Teach Omi your voice (voice_profile/voice_profile_page.dart; also Home's "Teach Omi your voice" card)
├── Same view as onboarding (voice_profile/teach_voice_view.dart): free talk, live transcript, sound meter, voice-sample progress
├── Listens through the Omi when one is connected, else the phone mic (asks for the mic first)
└── Continue (after 15 words) closes the talk into a conversation on Home and replaces the voice profile; Skip leaves
```

### Widget Patterns

**Bottom navigation bar:**
- Android: 4 `InkWell` widgets at `bounds.y > 780`, sorted left-to-right by `bounds.x`
- Detect with: `snapshot -i --json` → filter `flutterType == 'InkWell'` and `bounds.y > 780`
- Navigate home: press the leftmost one
- iOS (verified 2026-07-11, iPhone XR, 414pt-wide screen): 4 slots at y≈816, x=20/114/207/300, each w=94.
  Left to right: slot 0 = Home, slot 1 = Conversations (folder tabs All/Starred/…), slot 2 = Tasks,
  slot 3 = Apps marketplace ("Search apps" / "Featured")

**Chat entry point (not a bottom-nav tab):**
- Open chat by tapping the "Ask Omi" input bar on the home screen — a full-width gesture
  element directly above the bottom nav (~y=756, w≈382 on a 414pt-wide screen; verified iOS 2026-07-11)

**Settings gear:**
- Android: rightmost `button` widget in the top bar; detect by sorting buttons by `bounds.x` descending, take first
- iOS (verified 2026-07-11): single top-right icon on home at ~x=362, y=58 → Settings sheet (Account,
  Plan & Usage, Referral Program, Device, Recording & Transcription, Notifications & Display,
  Integrations, Data & Privacy, Help & About, Feedback, Developer Settings)

**Settings rows:**
- `gesture` widgets with `bounds.width > 300`
- Prefer the ValueKeys above (`settings_account`, `settings_group_*`, `settings_row_*`) over positions

**Switch toggles:**
- Type `switch` in snapshots
- Press to toggle ON/OFF (no separate ON/OFF actions)

**Bottom sheet pickers:**
- Open when you press a settings row
- Language items appear as `gesture` rows with `bounds.y > 380`
- Many items — use scroll if needed

**Conversation feed rows (iOS, verified 2026-07-11):**
- `GestureDetector` widgets, h≈84–96; detail opens on tap
- Go back with the in-app top-left `IconButton` (x=8, y=56, w=40) — not the OS/adb back gesture

**Chat AI-message actions (iOS, verified 2026-07-11):**
- Four small `InkWell`s (w≈12–14) under each AI message at x≈22/54/88/122; the first is copy —
  pressing it shows the "✨ Message copied to clipboard" snackbar

### Changing Locale
```bash
DEVICE=emulator-5554; APP_PKG=com.friend.ios.dev

# Read current
adb -s $DEVICE shell "run-as $APP_PKG cat shared_prefs/FlutterSharedPreferences.xml" | grep app_locale

# Change to Spanish, hot restart to apply
adb -s $DEVICE shell "run-as $APP_PKG cat shared_prefs/FlutterSharedPreferences.xml" > /tmp/prefs.xml
sed -i 's|flutter.app_locale">[^<]*|flutter.app_locale">es|' /tmp/prefs.xml
adb -s $DEVICE push /tmp/prefs.xml /data/local/tmp/FlutterSharedPreferences.xml
adb -s $DEVICE shell "run-as $APP_PKG cp /data/local/tmp/FlutterSharedPreferences.xml shared_prefs/FlutterSharedPreferences.xml"
kill -SIGUSR2 $(pgrep -f "flutter_tools.*run" | head -1)
sleep 3 && agent-flutter disconnect && agent-flutter connect
```

## Prerequisites Reference

Every flow lists `prerequisites:` — conditions that MUST be true before running. These describe the **real user state** — no bypasses, no shortcuts. Test the app the way users experience it.

| Prerequisite | What it means | How to achieve (Android) | How to achieve (iOS) |
|-------------|---------------|--------------------------|----------------------|
| `auth_ready` | User completed sign-in (Google or Apple), app shows home screen | Run `bash setup.sh android` → launch app → complete Google Sign-In flow → complete onboarding | Run `bash setup.sh ios` → launch on simulator or device → complete Google/Apple Sign-In → complete onboarding |
| `signed_out` | Fresh app, user NOT signed in, shows Get Started screen | Uninstall + reinstall, or clear app data via Settings → Apps → Omi → Clear Data | Delete app from simulator/device and reinstall |
| `microphone_permission` | App has mic permission granted | When app requests mic permission during use, tap "Allow". Or pre-grant: `adb shell pm grant com.friend.ios.dev android.permission.RECORD_AUDIO` | When app requests mic permission, tap "Allow" in the iOS permission dialog |
| `ble_on` | Bluetooth enabled on device | Enable Bluetooth in device Settings → Connected Devices. **Emulators/simulators do not support BLE** — requires physical device | Enable Bluetooth in device Settings. **iOS Simulator has no BLE** — requires physical iPhone |
| `omi_device_connected` | Omi hardware paired and connected via BLE | Power on Omi device within BLE range → app auto-discovers on home screen → tap Connect. **Physical device only** | Same — power on Omi, app discovers it. **Physical iPhone only** |
| `phone_number_verified` | Phone number added and verified in settings | Settings → Phone Calls → add phone number → receive SMS → enter code. Requires real phone number | Same flow — requires real phone number that receives SMS |
| `developer_settings_enabled` | Developer Settings screen is open | Settings drawer → scroll down → tap "Developer Settings" (visible to all users) | Same navigation path |
| `adb_access` | Shell access for locale/prefs manipulation (Android only) | Debug build + `adb` in PATH. Verify: `adb shell run-as com.friend.ios.dev ls shared_prefs/` | Not applicable — iOS equivalent uses `xcrun simctl` for simulator or Xcode for device |

### Prerequisite dependency chain
```
signed_out ─── (fresh install, no prior state)

auth_ready ─── launch app → sign in with Google/Apple → complete onboarding
  │             (this is the REAL user flow — no bypasses)
  ├── microphone_permission  (grant when prompted, or pre-grant via platform tools)
  ├── developer_settings_enabled  (navigate in-app to Settings → Developer Settings)
  ├── phone_number_verified  (in-app SMS verification — manual step)
  ├── ble_on + omi_device_connected  (physical device + physical Omi hardware)
  └── adb_access  (Android debug builds only — for locale manipulation)
```

### Platform setup
```bash
# Android: setup + build + launch
cd app && bash setup.sh android
# → completes: keystore, Firebase config, .dev.env, flutter run --flavor dev
# → sign in with Google when app launches, complete onboarding

# iOS: setup + build + launch
cd app && bash setup.sh ios
# → completes: Firebase config, .dev.env, flutter run --flavor dev
# → sign in with Google/Apple when app launches, complete onboarding
```

**Important:** Both platforms require completing the real sign-in and onboarding flows. Never bypass auth or onboarding — these are user-facing flows that must work correctly.

## YAML Flow Schema (v2)

Each flow file uses schema v2:
```yaml
version: 2
name: string          # Flow identifier
description: string   # What this flow covers
app: com.friend.ios.dev
evidence:
  video: true
covers: [string]      # Source files this flow exercises
preconditions: [string]  # Conditions required — see Prerequisites Reference above
steps: [Step]         # Ordered list of actions
```

Each step has these fields:

| Field | Required | Description |
|-------|----------|-------------|
| `id` | yes | Step ID (S1, S2, ...) |
| `name` | yes | Short description |
| `do` | yes | Instructions for executing |
| `verify` | no | `true` = must be verified even during snapshot replay |
| `expect` | no | Assertions (text_visible, interactive_count) |
| `evidence` | no | Screenshot filename (`.webp` preferred) |
| `note` | no | Edge case notes |

Supported `expect` kinds:

| Kind | Fields | Example |
|------|--------|---------|
| `text_visible` | `values: [string]` | Verify specific text appears |
| `interactive_count` | `min: number` | Verify minimum interactive widgets |

## Navigation Graph (flow-walker verified)

Real navigation edges verified by flow-walker run11 on Pixel 7a (26 screens, 44 edges, depth 3). Screen names mapped from fingerprint IDs to semantic names.

Note: run11 predates the current bottom nav — its tab labels below reflect the old layout (Conversations/Action Items/Memories/Apps as tabs). Today slot 0 is Home, Tasks is slot 2, Apps is slot 3, and Memories lives under Settings — see Screen Map above. The per-screen element counts and edges remain useful.

```
Home (24 elements: 17 gesture, 3 icon, 4 inkwell)
├── [tab 0] Conversations (17 el: 1 FAB, 9 gesture, 3 icon, 4 inkwell)
│   ├── Conversation Detail (27 el: 18 gesture, 4 icon, 4 inkwell, 1 textformfield)
│   │   └── Notifications Settings (14 el: 10 gesture, 1 icon, 1 inkwell, 1 switch, 1 textbutton)
│   ├── Settings Drawer (13 el: 13 gesture)
│   │   ├── Language Settings (13 el: 10 gesture, 1 icon, 1 switch, 1 textbutton)
│   │   │   ├── Sub-detail (5 el: 4 gesture, 1 icon)
│   │   │   ├── Sub-settings (7 el: 1 elevated, 5 gesture, 1 icon)
│   │   │   │   ├── Settings Confirmation (3 el: 1 gesture, 2 textbutton)
│   │   │   │   └── Settings Form (16 el: 1 elevated, 9 gesture, 3 icon, 1 inkwell, 2 textfield)
│   │   │   └── Filter Sheet (13 el: 6 gesture, 5 inkwell, 2 textbutton)
│   │   └── Back → Home
│   ├── Sub-detail (2 el: gesture, icon)
│   ├── Sub-page (3 el: 2 gesture, 1 icon)
│   └── Back → Home
├── [tab 1] Action Items (17 el: 1 FAB, 9 gesture, 3 icon, 4 inkwell)
│   └── Notifications Settings (same as above)
├── [tab 2] Memories (25 el: 15 gesture, 4 icon, 5 inkwell, 1 textfield)
│   ├── Notifications Settings
│   ├── Memory Detail (9 el: 5 gesture, 2 icon, 2 inkwell)
│   ├── Category Page (7 el: 4 gesture, 3 inkwell)
│   └── Memory Search (18 el: 12 gesture, 4 icon, 1 inkwell, 1 textfield)
├── [tab 3] Apps (19 el: 2 elevated, 1 FAB, 9 gesture, 1 icon, 5 inkwell, 1 textfield)
│   ├── Notifications Settings
│   ├── Confirmation Dialog (4 el: 1 elevated, 1 gesture, 2 icon)
│   ├── Apps Sub-page (14 el: 3 elevated, 6 gesture, 1 icon, 4 inkwell)
│   ├── App Form (5 el: 1 elevated, 2 gesture, 1 icon, 1 textfield)
│   └── Back → Home
├── [Ask Omi] Chat (22 el: 19 gesture, 1 textbutton, 2 textfield)
│   ├── Delete Account (6 el: 1 checkbox, 4 gesture, 1 textfield)
│   └── Back → Home
├── [record] Capturing (19 el: 2 elevated, 1 FAB, 9 gesture, 1 icon, 5 inkwell, 1 textfield)
├── [settings] Settings Drawer (13 el: 13 gesture)
├── [gesture] Sign Up (5 el: 1 elevated, 1 gesture, 3 textfield)
├── [gesture] Confirmation (2 el: gesture, textbutton)
└── [gesture] Conversations Alt (17 el: 10 gesture, 2 icon, 4 inkwell, 1 textfield)
```

### Screen Fingerprint Mapping

For flow-walker compatibility — maps auto-generated fingerprint names to semantic flow names.

| Fingerprint ID | Element Count | Semantic Name | Flow File |
|----------------|---------------|---------------|-----------|
| `92a58e321064` | 24 | Home | home-navigation, tab-navigation |
| `113cc0d4f097` | 17 | Conversations (FAB) | conversations |
| `59c8c3dba1aa` | 17 | Conversations Alt | conversations |
| `2108e83364c2` | 19 | Apps | apps |
| `2b9f6e0d087b` | 25 | Memories | memories |
| `13f37b3018c5` | 22 | Chat | chat |
| `49f053d00b0f` | 27 | Conversation Detail | conversation-detail |
| `011f78c61152` | 14 | Notifications Settings | settings-notifications |
| `1b40a175a5fd` | 13 | Language Settings | language-change |
| `4b666d4ec8e3` | 13 | Settings Drawer | home-navigation |
| `0f852433acc6` | 6 | Delete Account | delete-account |
| `a74411638a9c` | 5 | Sign Up Form | onboarding |
| `0ba3aef7f00f` | 2 | Confirmation Dialog | — |
| `8407c23c9698` | 2 | Sub-detail | — |
| `9580b20fb6e0` | 3 | Sub-page | — |
| `dacfbda46c10` | 5 | Sub-detail (settings) | — |
| `e8ea54a72f46` | 7 | Sub-settings | — |
| `0766ec584fb4` | 13 | Filter Sheet | apps |
| `f94e0140ed7e` | 4 | Confirmation Dialog | — |
| `88992c72a759` | 14 | Apps Sub-page | app-detail |
| `f757010c13b3` | 5 | App Form | apps |
| `485a8ce57ebc` | 9 | Memory Detail | memories |
| `a6983264d893` | 7 | Category Page | memories |
| `4450e0d3044e` | 18 | Memory Search | memories |
| `35c0d8ed0daa` | 3 | Settings Confirmation | settings-profile |
| `a864d8b70edf` | 16 | Settings Form | settings-profile |

## Verified Flows (v2 flow-walker)

Only flows that have been executed, verified, and pushed through the v2 flow-walker pipeline are listed here. Each has a `.snapshot.json` for fast replay.

| Flow | Steps | Prerequisites | What it tests | Reports |
|------|-------|--------------|---------------|---------|
| `flows/login.yaml` | 5 | signed_out | Auth screen → Google Sign-In → consent → OAuth → home | [normal](https://flow-walker.beastoin.workers.dev/runs/hao5vbBsBI.html), [replay](https://flow-walker.beastoin.workers.dev/runs/-aeMGlV88w.html) |
| `flows/onboarding.yaml` | 7 | signed_out + auth, a powered Omi | Consent → Waiting room → Connect → Training → Name, language → First conversation → Permissions → Survey → Home | [normal](https://flow-walker.beastoin.workers.dev/runs/UHqa8Fysj2.html), [replay](https://flow-walker.beastoin.workers.dev/runs/B9Py6uoJaO.html) |
| `flows/logout.yaml` | 5 | auth_ready | Home → Settings → Sign Out → Confirm → Auth screen | [normal](https://flow-walker.beastoin.workers.dev/runs/SH4MXH9gkv.html), [replay](https://flow-walker.beastoin.workers.dev/runs/NcZlCUW0W7.html) |
| `flows/ask-omi-chat.yaml` | 9 | auth_ready | Home → Ask Omi → Chat page → Type message → AI response → Chat apps drawer → Home | [normal](https://flow-walker.beastoin.workers.dev/runs/O5h8bR6izW.html) |

When you modify a Dart file, check if any flow's `covers:` includes it. If so, that flow describes the user journey your change affects — use it to understand context and verify your work.

## Verification & Evidence

After making changes, verify them in the live app:
1. Navigate to the affected screen using the commands above
2. Check that your changes appear (snapshot, screenshot)
3. Test interactions (press buttons, fill fields, scroll)
4. Capture evidence: `agent-flutter screenshot /tmp/evidence.png`
5. Generate video: `ffmpeg -framerate 1 -pattern_type glob -i '/tmp/e2e-*.png' -vf "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:-1:-1" -c:v libx264 -pix_fmt yuv420p /tmp/report.mp4`

## Visual audit (before/after screenshots without a device)

`app/scripts/visual_audit.sh` screenshots registered screen states at two revisions and pairs them
in one gallery. It pumps **production widgets** in `flutter-tester` with synthetic local state: the
app's own fonts (FontManifest plus Roboto from the pinned SDK), `buildOmiTheme()`, 390×844 logical
px at 2×, and a loopback-only network guard over the hermetic fixture backend. No login, simulator,
signing, customer data or external API.

**Use it** for layout, copy, grouping and visual-regression review of a UI change, and for the
before/after images a UI PR description needs. **Use agent-flutter / flow-walker (above) instead**
for anything a headless capture cannot show: native keyboard, status bar and safe areas, system
permission dialogs, BLE, audio, real network timing, screen readers, or a claim about the installed
app. The captures are evidence of a widget rendering, not of device behavior.

```bash
app/scripts/visual_audit.sh --list                                  # scenario ids, per suite
app/scripts/visual_audit.sh --base origin/main --head HEAD          # every scenario, both sides
app/scripts/visual_audit.sh --base <sha> --head <sha> --only settings-sheet,settings-device
app/scripts/visual_audit.sh --head WORKTREE --only settings-help    # this checkout, uncommitted, one side
```

Each revision is checked out in a temporary detached worktree under `$OMI_WORKTREES` (default: the
system temp dir), prepared like CI (generated env files, `pub get`, `build_runner`) and removed on
exit. The harness and scenarios always come from the checkout you run the command in, copied over
both sides. The current suite (`registry.dart`) compiles against current main; a revision from
before a large UI change is captured with a compat suite (`compat/<name>/`, chosen by its `UNTIL`
commit; see `compat/README.md`) that pumps the equivalent old page under the same id, so the old
Profile page pairs with Account. A page only one side has is shown as "did not exist" there. The
output directory (`--out`,
default a new temp dir; it must be empty and outside the repository) holds `before/` and `after/`
PNGs named `<id>.png` or `<id>-<step>.png`, per-side `capture.log`, `INDEX.md` with both SHAs and
capture times, and a static `gallery.html`. A scenario that throws on one side is reported as failed
there and the rest still capture. **Never commit screenshots.**

`OMI_AUDIT_BRIGHTNESS=light` draws the light pages, `fresh` the light pages in the omi.me look (`fresh_look`).

**Add a scenario** in `app/integration_test/visual_audit/scenarios/<area>.dart` (new areas are
spread into `registry.dart`). Put `id` first; it is lowercase-hyphenated, starts with the area, and
names the PNGs:

```dart
AuditScenario(
  id: 'settings-device',
  title: 'Device group, device connected',
  page: 'lib/pages/settings/settings_groups.dart (DeviceGroupPage)',
  state: 'Signed-in fixture account; a device connected',
  run: (a) async {
    await a.pump(const DeviceGroupPage(), providers: [
      ChangeNotifierProvider<DeviceProvider>.value(value: AuditDeviceProvider(connected: true)),
    ]);
    await a.scrollSeries('Open Device from the Settings sheet');
  },
),
```

`AuditRun` (`a`) gives `pump` (the production theme and a broad inert provider roster from
`fakes.dart`; your `providers` win), `pumpHost` (opens a sheet or dialog from a neutral host),
`tap`/`longPress`/`enterText` (each settles), `shot(action, step:)`, `scrollSeries(action)` (top,
every 700 px, exact bottom) and `server` (the running fixture backend: seed conversations, set
`assistantReplyText`, `failNext`). Seed state through providers and the fixture backend, find
widgets by stable `Key`s, and keep `expect(...)` checks that prove the intended state rendered.
`app/test/visual_audit/visual_audit_smoke_test.dart` renders every registered scenario in the
ordinary `app/test.sh` suite without writing images, so a scenario that breaks fails CI.

`visual_audit_large_text_test.dart` and `visual_audit_light_rtl_test.dart` beside it draw every scenario
again on a 320×568 phone, at the largest text size and in light right-to-left, and fail on overflow, cut
or broken words and unreadable text. A new scenario needs nothing more to be covered. To look at the pictures:
`VISUAL_AUDIT_OUT=<dir> flutter test --no-pub test/visual_audit/`. The states covered: `app/docs/screen-states.md`.

For fast single-checkout widget render tests (`cd app && flutter test --no-pub --dart-define=OMI_RENDER_OUTPUT=<dir> <render_test.dart>`),
use the shared shells in `app/test/helpers/render_shells.dart` (`setUpAll(loadFonts)`, `pumpHomeShell`, `pumpOnboardingShell`,
`pumpSheetOnShell`, `captureRenderFrame`) so Home, onboarding, and sheets render with realistic app context.

## Demo walk (one simulator video of those same pages)

`app/scripts/demo_walk.sh` plays a named list of visual-audit scenarios on one booted iOS
simulator and records it with `simctl io recordVideo`. The pages, fakes, and expects are the
scenarios above. The script generates the dev flavor files, boots the simulator, and records.
The test pushes each page as a route, so the recording shows the app's transitions rather than
a slideshow of PNGs.

```bash
app/scripts/demo_walk.sh --list
app/scripts/demo_walk.sh --walk ui-cleanup --out /tmp/omi-demo-walk.mp4
app/scripts/demo_walk.sh --walk ui-cleanup --device <UDID> --out /tmp/omi-demo-walk.mp4
```

**Add a page:** register an `AuditScenario` as in Visual audit, then add a `DemoWalkStep` with
that id in `app/integration_test/visual_audit/walks.dart`. A step can `tap` a visible label.
`afterTap` is text that tap must reveal; the walk holds it for four seconds. `revealPlans: true`
waits for the plans sheet and fails if it shows the load-failure state.

The plans sheet in this walk (and in the `settings-plans-ready` scenario) uses `DemoBillingUsage`
from `app/integration_test/visual_audit/demo_billing.dart`. That catalog is local: no StoreKit
charge and no payment request. Production billing is still `UsageProvider`'s real payment calls.
The demo provider is not referenced from `lib/`. It has to sit above the navigator, because the
sheet looks up `UsageProvider` from the overlay, which is not a child of the page route.

The walk binding does not paint the test pointer crosshair. `OMI_DEMO_WALK_HOLD_MS` changes how
long each frame is held (default 1600). The video is never committed; `--out` must be outside
the repository. Recording starts when the test reporter shows the walk is running, then stops
when the test passes. The walk itself runs in the simulator, so it cannot write a host marker file.

## Decision Tree

| Problem | Solution |
|---------|----------|
| Widget not found | Re-snapshot, try scrolling, check if on wrong screen, match by bounds position |
| Ref expired between commands | Use `press x y` with coordinates from last snapshot bounds, or `press @ref --adb` |
| System dialog blocking (location, permissions) | `agent-flutter dismiss` — detects and dismisses via ADB |
| "No isolate with Marionette" | ADB foreground + disconnect + reconnect |
| Snapshot returns 0 interactive elements | Marionette lost widget tree — `disconnect` then `connect` to re-attach |
| Bottom nav tabs not detected | `back` until nav bar appears, filter InkWell y > 780 |
| Hot restart breaks connection | Wait 3s → disconnect → connect |
| Text labels null | Match by `type`, `flutterType`, or `bounds` — Marionette doesn't extract child text |
| Non-English IME breaks text input | Set system locale to English: `adb shell "settings put system system_locales en-US"` |

## iOS Simulator Known Limitations

For a physical iOS device (has BLE, avoids most limitations below), see **Setup (iOS physical device)** under How to Explore the App.

| Issue | Workaround |
|-------|-----------|
| ASWebAuthenticationSession blocks Google Sign-In (system dialog, not automatable) | Use `FirebaseAuth.instance.signInWithCustomToken(token)` via VM Service evaluate |
| `agent-flutter scroll` fails (uses ADB/transport.swipe, Simulator window disconnected) | Scroll via VM Service Dart evaluation: `pos.jumpTo()` on Scrollable widgets |
| Simulator.app window shows Home Screen (not app) when booted via SSH user | Use `simctl screenshot` for true device state; use Marionette/VM Service for interaction |
| No `simctl` touch/swipe API | VM Service evaluate for Flutter-level interaction; cliclick only works if Simulator window is synced |
| iOS keychain persists through app uninstall | `xcrun simctl erase <UDID>` for full reset |
| iOS onboarding is shorter than Android (language only → home) | Mark skipped steps as pass with platform note |

**VM Service scroll expression** (target app root library):
```dart
(() { var count = 0; void visit(Element el) { if (el.widget is Scrollable) { try { final s = (el as StatefulElement).state as ScrollableState; final p = s.position; if (p.maxScrollExtent > 0 && p.pixels < p.maxScrollExtent) { p.jumpTo((p.pixels + 500).clamp(0.0, p.maxScrollExtent)); count++; } } catch (_) {} } el.visitChildren(visit); } WidgetsBinding.instance.rootElement?.visitChildren(visit); return count; })()
```

**iOS simulator auth** (dev Firebase tokens rejected by prod API — needs local backend):
```bash
# .dev.env must point to a local/dev backend
API_BASE_URL=http://<your-backend-host>:<port>/
USE_WEB_AUTH=false
USE_AUTH_CUSTOM_TOKEN=true
# Regenerate envied after .dev.env change, rebuild app
```

## Guard Conditions

**NEVER:**
- Use development env vars to bypass auth — test with real auth flows
- Set `hasCompletedOnboarding` to skip onboarding — test the real flow
- Modify source code to make tests pass — report the failure instead
- Commit screenshots to git — use GCS upload for PR evidence
