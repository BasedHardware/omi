# Desktop (macOS) — Developer Guide

## Project Overview
OMI Desktop App for macOS (Swift). This is the `desktop/macos/` subfolder of the
**OMI monorepo** (`BasedHardware/omi`); the shared Python desktop backend lives
under `../../backend`.

## Logs & Debugging

For difficult SwiftUI/AppKit runtime bugs—stale views, lost input, layout loops, jumps, beachballs, or fast-interaction failures—follow [`docs/swiftui-appkit-runtime-debugging.md`](docs/swiftui-appkit-runtime-debugging.md).

### Local App Logs
- **App log file**: `/private/tmp/omi.log` (production). Each non-production
  launch writes to its own owner-only log; ask the running named bundle for its
  exact path with `./scripts/omi-ctl log-path` rather than reading a shared dev log.

### User Issue Investigation
When debugging issues for a specific user, check PostHog events, the local log, and the
diagnostics ring buffer. Desktop crash reporting was removed together with Sentry; the
release lane retains the UUID-verified dSYM as a GitHub release artifact for offline
symbolication. Firebase quick-connect snippet (project `based-hardware`):
[`docs/firebase-connection.md`](docs/firebase-connection.md).

### Product analytics integrity

The full measurement contract lives in [`docs/analytics-integrity.md`](docs/analytics-integrity.md). Hard rules that always apply:

- PostHog receives bounded dimensions and shape metadata only. Never send raw
  prompts, responses, notification/window titles, filesystem paths, or exception
  messages. Keep diagnostic detail in the private local log.
- Production `QueryTracer` output is shape-only and stored under a `0700`
  directory in `0600` files. Full prompt/response/tool content is a deliberate
  non-production debugging capability only.
- Product authority is independent from telemetry. Revoked or timed-out turns
  cannot apply late callbacks/results or persist a late response even if
  analytics is disabled or refactored.

### Fallback / resilience telemetry
Provider/mode switches and fail-open paths must call `DesktopDiagnosticsManager.recordFallback(area:from:to:reason:outcome:)` (PostHog `desktop_health_event` / `fallback_triggered`) or Rust `fallback::record_fallback`. Field contract: [`.github/agent-docs/fallback-telemetry.md`](../../.github/agent-docs/fallback-telemetry.md). Do not invent new health-event enum cases or product “Recording Error” events for successful heals (`outcome=recovered`).

Gemini Live has no safe mid-session system role. Background agent/card text stays on its canonical tool or visible UI surface and must never use Gemini's realtime user-input wire.

## Release Pipeline

Beta candidates ship on the **hourly release train**: `desktop_auto_release.yml` tags the newest releasable change, Codemagic (`omi-desktop-swift-release`) builds, signs, notarizes, smokes and publishes, and backend admission advances Beta. Mechanics, signed-smoke scope, recovery and the Codemagic CLI: [`docs/release.md`](docs/release.md).

- **Do not manually edit release visibility or pointers outside the promotion
  workflow.** Pause/resume only through the ADMIN_KEY-protected backend admission
  control. Rollback is audited incident-only and does not downgrade updated clients.
- Stable is manual (`desktop_promote_prod.yml`, `prod` environment); Codemagic never promotes Stable.
- Merging desktop code does not deploy either production backend (`gcp_backend.yml`,
  `desktop_backend_prod.yml`). Release builds are Codemagic-only.
- Production-bundle signed smoke stays fail-closed without
  `OMI_SIGNED_ARTIFACT_SMOKE_ALLOW_PRODUCTION_LAUNCH=1` and an isolated release runner.

## Module Layout (SwiftPM)

`Desktop/Package.swift` is incrementally splitting the monolithic executable into
library targets with enforced dependency edges:

- `OmiTheme` — shared colors, typography, chrome (`Sources/Theme/`)
- `OmiWAL` — write-ahead log model + coordinator (`Sources/OmiWAL/`)
- `OmiSupport` — shared desktop runtime helpers (`Sources/OmiSupport/`, e.g.
  `DesktopLocalProfile` and `Dictionary(lastWriteWins:)`)

`Rewind/Core/` remains in the executable target for now — it still references main-app
types (`TaskActionItem`, `PowerMonitor`, etc.) and needs a shared-models carve-out first.

**Do not add new `.swift` files directly under `Desktop/Sources/`.** Place new
code in a feature directory (`Onboarding/`, `MainWindow/`, `Chat/`, etc.). CI
enforces this via `scripts/check-sources-root-layout.py`.

When carving out additional leaf modules, prefer bottom-up order (models and
storage before UI) and wire `import` + `public` on the extracted target's API.

### Bundled resources

`.process("Resources")` caches its manifest: after adding a file under
`Sources/Resources/`, touch `Desktop/Package.swift` or the build silently omits it.
It may flatten subdirectories — search both roots (`OmiSoundAssetLocator`), never
`Bundle.module`. Cinematic audio is generated: `scripts/make-onboarding-sounds.py`.

### Swift Formatting & SwiftLint

Run `swift-format` and SwiftLint only through `./scripts/swift-format-wrapper.sh` and
`./scripts/swiftlint-wrapper.sh`; the wrappers own pins, scope and usage. Config:
`Desktop/.swift-format`. The SwiftLint baseline is down-only and the wrapper roots a
temporary copy at the checkout — never hand-edit its paths. Detail and manual commands:
[`.github/agent-docs/formatting.md`](../../.github/agent-docs/formatting.md).

### Synchronous state-machine callbacks

- A reducer transition is atomic through model assignment, effect delivery, UI
  projection, and snapshot publication. A callback may request another event,
  but it must not recursively reduce against a half-published transition.
- Coordinators with synchronous effect/snapshot callbacks drain nested events
  through a FIFO, non-reentrant queue. Do not fix recursion with one-off boolean
  suppression or by dispatching after an arbitrary delay.
- Tests for callback-driven machines must synchronously enqueue from both an
  effect callback and an observer/snapshot callback, assert callback depth stays
  one, and assert the resulting event order.

### Collection safety

- Never use `Dictionary(uniqueKeysWithValues:)` for API responses, decoded
  persistence, runtime projections, or any other data whose key uniqueness is
  not enforced by the Swift type system. A duplicate key traps and terminates
  the process.
- Use `Dictionary(lastWriteWins:)` from `OmiSupport` when the newest record in
  input order is authoritative. Use another explicit non-trapping merge policy
  when the domain requires different semantics.
- A raw trapping initializer is allowed only for a statically proven uniqueness
  contract, with a local reason:
  `// omi-collection-safety: static-unique-keys -- <why the type guarantees uniqueness>`.
  Runtime validation, backend expectations, and “should be unique” are not
  static contracts.
- Run `python3 scripts/check_desktop_test_quality.py` after changing Swift
  collection construction.

### Swift test quality

- Behavior fixes require tests that call the production API and assert outcomes.
  Reading a production `.swift` file and asserting that it contains a function
  name or implementation string is not behavioral coverage. Source inspection is
  reserved for narrow forbidden-pattern or static wiring tripwires that
  supplement — never replace — behavioral coverage, each with a local reason:
  `// omi-test-quality: source-inspection -- static contract: <what cannot be expressed behaviorally>`.
- Do not add wall-clock sleeps to unit tests. Inject a `Clock`/sleeper, drive a
  callback/continuation, or await a deterministic state signal. An unavoidable
  real-scheduler integration wait needs
  `// omi-test-quality: wall-clock-wait -- <why injection cannot test this boundary>`.
- `python3 scripts/check_desktop_test_quality.py` ratchets both categories.
  Shared fixtures and the ratchet: [test isolation guide](../../.github/agent-docs/desktop-test-isolation.md).

## Key Architecture Notes

### Authentication
- Firebase (Apple/Google); desktop OAuth: `/v1/auth/authorize`
- Apple Services ID: `me.omi.web` (shared across all apps)
- iOS apps use native Sign-In, Desktop uses backend OAuth + custom token
- Session death is owned by `AuthSessionCoordinator` (`INV-AUTH-1`); use `invalidateSession` for expired/revoked Firebase creds, not nuclear `signOut()`.

- [Agent credentials](docs/agent-model-credentials.md).

#### Session 401 vs BYOK/provider 401

| Failure class | Owner | Action on 401 after forced refresh |
|---------------|-------|-----------------------------------|
| Firebase session token (default API `Authorization`) | `AuthSessionCoordinator` | `invalidateSession` → Sign-in CTA |
| BYOK provider key on request | `CredentialHealthManager` | Suppress/mark provider unhealthy; **do not** invalidate Firebase session |
| Realtime/voice managed lane | `CredentialHealthManager` + hub UX | `requiresLogin` only when session mint fails after refresh |
| Background poll with `RequestAuthPolicy.sessionPreserving` | Caller | Throw `.unauthorized`; no session invalidation |
| `DesktopLocalProfile` harness | Auth emulator bootstrap | Re-bootstrap emulator session; no prod invalidation side effects |

### Omi Coach

- [Workflow parity and verification](docs/omi-coach-workflow-parity.md). The private named bundle does not use main Omi authentication or storage.

### On-device tool surface
- Contacts/Messages/AppleScript actuation goes through kernel policy, never improvised shell; `desktop.messaging.read` is sensitive like `send` (a thread exposes the other party); `desktop.automation.act` never resolves without a dispatch or scoped grant; untrusted values reach `osascript` as `argv` only. `OMI_MESSAGES_DB` overrides the Messages store for tests. See `desktop/macos/docs/device-tool-surface.md`.

### Screen activity sync rollout

- `screen_activity_lossless_sync` enables durable per-row delivery, five-minute `(app, window)` compaction, and bounded embedding recovery. Production-family bundles wait for that PostHog flag; non-production dogfoods it (`OMI_FORCE_LOSSLESS_SCREEN_SYNC=0` off).
- OCR-bearing rows sync independently from embeddings. Embeddings are an optional later projection and must never gate capture, OCR, or text delivery.
- Firestore screen-activity timestamps use the lexicographically sortable UTC form `yyyy-MM-dd HH:mm:ss.SSS`. The backend normalizes ISO-8601 input before storage.
- Local embeddings: [ARCHITECTURE.md](Desktop/Sources/LocalInference/ARCHITECTURE.md).

### Feature-flag authority

Bundle vs PostHog vs `runtime_env` is catalogued in [`backend/docs/feature-flag-registry.md`](../../backend/docs/feature-flag-registry.md). Editing that file does not turn a feature on. Do not target Beta vs stable via PostHog person `update_channel`.

### User MCP Servers & Skills (Apps page)
User-managed MCP servers (~/.omi/mcp.json, incl. native OAuth) and skills
(`~/.omi/skills/<slug>/SKILL.md`), fully local and fail-open. Contract and
runtime wiring: [`.github/agent-docs/desktop-user-extensions.md`](../../.github/agent-docs/desktop-user-extensions.md).

## Development Workflow

### Building & Running
- **No Xcode project** — this is a Swift Package Manager project
- **Build command**: `xcrun swift build -c debug --package-path Desktop` (the `xcrun` prefix is required to match the SDK version)
- **Full dev run**: `./run.sh` — builds Swift app, starts Python backend, starts Cloudflare tunnel, launches app
- Fast-lane behavior (incremental patch/re-sign/relaunch, when it falls back to a
  full bundle, the focused `dev-feedback.py` loop, suite worker isolation, and
  the agent-runtime preparation caches) is documented in [`README.md`](README.md)
  — read it before assuming you need a full rebuild, and never launch the app
  only to obtain compile evidence.
- **Local Python backend**: direct `./run.sh` reuses a healthy worktree-owned backend when Python source/config are unchanged. Sync deps with `cd ../../backend && ./scripts/sync-python-deps.sh` before first launch.
- **DO NOT** use bare `swift build` — it will fail with SDK version mismatch
- **DO NOT** use `xcodebuild` — there is no `.xcodeproj`
- **DO NOT** launch from `build/` or hand-copy binaries into a bundle — always `./run.sh`. It installs to `/Applications/`, signs, and registers with LaunchServices; `build/` binaries go stale after a permission restart.
- **Code signing**: local entitlements key on the identity's Team ID, not its name. **Never** use `OMI_ALLOW_ADHOC_SIGN=1` to fix a launch failure — it kills that bundle's Screen Recording grant. [`docs/local-code-signing.md`](docs/local-code-signing.md)

- **DO NOT** kill, delete, or interfere with running "Omi", "omi", or "Omi Beta" app bundles — these are production/release installs the user relies on

### App Names & Build Artifacts
- `./run.sh` builds **"Omi Dev"** → installs to `/Applications/Omi Dev.app` (bundle ID: `com.omi.desktop-dev`)
- **"Omi"** stable (bundle ID: `com.omi.computer-macos`) and **"Omi Beta"** (bundle ID: `com.omi.computer-macos.beta`, isolated "Omi Beta" storage root, runs side-by-side with stable) are built by Codemagic CI only

### Testing with Named Bundles
When the user asks to test a feature or bug fix, **always create a separate named bundle** so it can run side-by-side with the existing dev/prod apps: `OMI_APP_NAME="omi-fix-rewind" ./run.sh` creates `/Applications/omi-fix-rewind.app` (bundle ID `com.omi.omi-fix-rewind`). Seeding, the build lock, run variants and parallel-worktree isolation: [`docs/local-dev-loop.md`](docs/local-dev-loop.md).

**Rules:**
- NEVER use the default `./run.sh` (which overwrites "Omi Dev") when testing a specific feature — always set `OMI_APP_NAME`
- **ALWAYS prefix the name with `omi-`** (e.g., `omi-fix-rewind`, `omi-6512-polling`, `omi-vision-test`) so named bundles are visually grouped in `/Applications/` alongside "Omi Dev" and "Omi Beta"
- Use short names: the name sets the app name and bundle ID suffix.
- Do not reuse the same explicit `OMI_APP_NAME` across worktrees — `/Applications/$APP_NAME.app` is machine-global and not cross-locked.
- To connect agent-swift: `agent-swift connect --bundle-id com.omi.omi-fix-rewind`
- **Skip the web login:** sign into "Omi Dev" once; named bundles launched by `./run.sh` clone that session before launch, falling back to the production "Omi" session when Omi Dev's is missing (`OMI_AUTH_DUMP_SOURCE=<bundle-id>` pins a source explicitly).
- **Jump to a screen without clicking:** the automation bridge auto-enables on non-prod bundles — `./scripts/omi-ctl navigate <screen>` (e.g. `rewind`, `memories`, `settings rewind`). See "Fast-Path for Local Iteration" in `e2e/SKILL.md`.
- Before QA, run `./scripts/omi-ctl health` (resolved backend environment and agent-runtime
  handshake) and `./scripts/agent-logic-harness.sh --cross-surface-smoke`.

### Self-Testing the App (agents)

**Hard rule: you may not ask the user to verify a feature you have not actually exercised yourself.** Compiling, "looks correct from the code", or "scroll down to see it" are not verification. If the obvious path is blocked (permission, focus, missing tool), try a long sequence of alternatives before involving the user — extend the bridge with a new action, add a temporary in-process hook, search the web for a workaround, grant the missing permission yourself if you can, write a tiny standalone harness. Roughly: spend ten serious attempts across different approaches before you escalate. Asking the user is the last move, not the first.

Fast path: launch a named bundle (`./run.sh` clones Omi Dev auth/settings before launch), then **prefer the local bridge — it never touches the cursor**: `./scripts/omi-ctl state`, `navigate <screen>`, `actions` / `action <name>` (registrations require [effects](../../.github/agent-docs/desktop-automation-effects.md)). Use `agent-swift` only for UI the bridge cannot reach. Confirm behavior in the log from `./scripts/omi-ctl log-path` and PostHog, not just that the app launched. Manual seeding and bridge detail: [`docs/local-dev-loop.md`](docs/local-dev-loop.md).

### Default agent development loop

1. **Edit or diagnose:** run the smallest relevant unit/static harness. For repeated saves, start `./scripts/dev-feedback.py --watch swift '<filter>'` or `... python '<pytest path>'`; do not launch the app only to obtain compile evidence.
2. **Swift/UI behavior:** reuse the existing named bundle with `OMI_APP_NAME=omi-<feature> ./run.sh --yolo --fast-only`; add `--no-wait` only with a harness/external backend, then use the local bridge (`omi-ctl action`, `state`, or a semantic snapshot) to assert the changed behavior.
3. **Package boundary:** use `./run.sh --full` only for the first named launch, resource/entitlement/package/runtime input changes, or when `--fast-only` reports an expected fingerprint mismatch.
4. **QA, commit, and PR readiness:** run `./scripts/omi-macos-dev doctor`, exercise the real user-facing path, then run the appropriate full component/PR contract.


Never ask a user to test an unexercised path. A fast named-bundle launch plus a semantic bridge assertion is valid inner-loop evidence; a clean full bundle is release/QA evidence.

### After Implementing Changes

- `xcrun swift build` is for **compile checks only** — it does NOT start the backend
- Voice-path verification means a natural authenticated PTT turn on a named bundle — signed-out, forced-transcript, or reducer-only runs do not count; provider mint or payload changes must also show the deploy-inline provider probe.
- **When the user says "test it"**, use the `test-local` skill to build, run, and verify via macOS automation

### macOS Version Compatibility
- The deployment floor is `.macOS("14.0")` in `Desktop/Package.swift`. Every change must work on every supported macOS version from that floor up.
- Never call an API newer than the floor unguarded: wrap it in `if #available(macOS XX, *)` **and give the `else` branch a working fallback** (degrade the feature, don't blank it). Example: System Audio capture gates on `#available(macOS 14.4, *)` and hides cleanly below it.
- Version-dependent system facts (renamed apps, moved paths, changed defaults) get an explicit mapping with the old value still handled — stored user data may predate the change (example: `AppIconCache.renamedApps` maps "System Preferences" → "System Settings").
- Raising the deployment floor or dropping a fallback is a product decision — never do it as a side effect of another change.

### Open-Source Merge Hygiene
- Rebase on `origin/main` before starting and before committing, and re-run the tests for every touched file after a rebase; keep diffs surgical (no drive-by reformatting, renames or import reshuffles).
- When you change a shared surface (Theme tokens, `SettingsSection`, bridge actions, INV-* contract files), update every usage, tests and e2e flows included, in the same commit.

### Agent Logic Harness
When touching desktop agent runtime, floating agent pills, realtime hub, PTT, or `pi-mono-extension`, run `./scripts/agent-logic-harness.sh` (from `desktop/macos`) before broader checks; `--swift-only`, `--node-only`, `--skip-install` only to narrow a failure.

### Chat Continuity Write-Path (INV-6)

Main Chat, Home chat, and floating/notch chat are one timeline over one `ChatProvider` (`historyChatProvider`). Kernel `main_chat` turns are the durable source of truth; journal acceptance publishes the immediate pending projection, and **UI must never append a pre-journal turn**. No second durable transcript store, no `ChatProvider()` besides `mainInstance` for speculative warm, never dedupe turns by assistant/user text, and no new free-text agent identity formats.

The full contract (apply gate, idempotency keys, structured identity, derived pill cache, snapshot aliases, resources-on-message, preview text, forbidden dual-write patterns), the continuity PR definition of done, and the gauntlet gate policy live in [`docs/chat-continuity-write-path.md`](docs/chat-continuity-write-path.md). A PR touching chat write-path, kernel projection, floating viewport, agent timeline identity/open, or pill projection is incomplete without them: hermetic behavioral tests, `./scripts/agent-logic-harness.sh` green, and — for write-path/cross-surface changes — the named-bundle continuity gauntlet with evidence noted in the PR.

### Verifying UI Changes (agent-swift)

Verify Swift UI changes programmatically with [agent-swift](https://github.com/beastoin/agent-swift) (Accessibility-API CLI): setup, command reference, and key rules in [`docs/agent-swift-ui-verification.md`](docs/agent-swift-ui-verification.md). Never automate prod bundles.

### Changelog Entries

After completing a desktop task with user-visible impact, add one fragment file under `desktop/macos/changelog/unreleased/`. Format, automation, and guidelines: [`changelog/README.md`](changelog/README.md).

- Write from the user's perspective ("Fixed X", "Added Y"), one sentence, no period, unique kebab-case filename; commit the fragment with your other changes (same commit is fine)
- Internal-only **production** edits (dead-code deletion, refactors in `Sources/`) need an in-repo marker, not the `no-changelog-needed` PR label — that label is invisible after merge and reddens main. Add `{"kind": "none"}` under `desktop/macos/changelog/unreleased/` instead
- Do not edit `CHANGELOG.json` by hand; release automation regenerates it

## User Task Completion Reporting

When a task came from an app user's request and you have their email, follow
[`docs/user-task-reporting.md`](docs/user-task-reporting.md).
