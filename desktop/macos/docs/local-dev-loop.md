# Desktop local dev loop

Moved from `desktop/macos/AGENTS.md`, which keeps the rules that always apply.

## Build PATH

- `run.sh` prepends the native Homebrew prefix (`/opt/homebrew/bin` on Apple Silicon or `/usr/local/bin` on Intel), because agent and launchd shells may not inherit Homebrew's PATH — this keeps `pkg-config` and other build tools discoverable without a machine-wide shell profile change.

## Named bundles

When the user asks to test a feature or bug fix, **always create a separate named bundle** so it can run side-by-side with the existing dev/prod apps:
```bash
OMI_APP_NAME="omi-fix-rewind" ./run.sh
```
This creates `/Applications/omi-fix-rewind.app` with bundle ID `com.omi.omi-fix-rewind`, completely independent of "Omi Dev" and "Omi Beta". Name it after the feature/bug being tested. The user can then run multiple test builds simultaneously without interfering with each other or the production app.

**Build-lock invariant:** `./run.sh` locks per worktree (repo-root `.dev/run-sh-build.lock.d`), through build→install→seed→`open`, then releases before the long-running wait. Parallel worktrees must not block each other. Two named-bundle builds in the *same* worktree still serialize (shared `Desktop/.build/`). Do not reuse the same explicit `OMI_APP_NAME` across worktrees — `/Applications/$APP_NAME.app` is machine-global and not cross-locked.

- The named bundle gets its own permissions and writable database. A full `./run.sh` install auto-seeds auth/onboarding and a one-time consistent Rewind snapshot from the shared local profile; every full or fast named-bundle launch mirrors the curated settings allowlist — including both hotkeys — from the resolved settings authority: `OMI_SETTINGS_SEED_SOURCE` if set (fail-closed when that domain is missing), else production "Omi" (`com.omi.computer-macos`) when installed, else "Omi Dev". Set `OMI_SKIP_REWIND_SEED=1` to start with an empty Rewind profile or `OMI_SKIP_SETTINGS_SEED=1` to preserve intentional bundle-local settings.

- Named/dev bundles default to the development Python backends unless
  an explicit launch URL overrides them. Before QA, run
  `./scripts/omi-ctl health`; its unauthenticated identity payload reports the
  resolved backend environment/URLs plus the agent-runtime handshake state.
  A protocol-compatible runtime that omits a required capability is rejected at
  startup; health never reports the expected protocol as if it were negotiated.
- Run `./scripts/agent-logic-harness.sh --cross-surface-smoke` before building a
  QA bundle. This is the compact Swift/Node/Python contract gate; reserve full
  component suites and the live continuity gauntlet for PR readiness.

## Run variants and parallel worktrees

- `./run.sh --yolo` — quick start against the dev backend, no local services. `OMI_SKIP_BACKEND=1` — app only, remote backend via `OMI_DESKTOP_API_URL`. `OMI_SKIP_TUNNEL=1` — no Cloudflare tunnel.
- **Parallel worktrees auto-isolate.** `scripts/dev-instance.sh` derives a unique instance from each linked git worktree, so `run.sh` (and `backend/scripts/dev-serve.sh`) pick per-worktree ports (desktop 10201+, Python 8080+, automation 47777+) and bundle name (`omi-<worktree>`). Kills are pidfile-scoped, and a taken port fails loud instead of clobbering. Override any of `OMI_INSTANCE` / `PORT` / `PYTHON_PORT` / `OMI_AUTOMATION_PORT` / `OMI_APP_NAME` to opt out.
- `Omi Dev` is the canonical shared development profile (reusable permissions, default auth seed source). To rebuild the real Omi Dev (`com.omi.desktop-dev`) from a linked worktree, pass the explicit override `OMI_APP_NAME="Omi Dev" ./run.sh` — auto-isolation would otherwise derive an `omi-<worktree>` named bundle, and the explicit name resolves back to the shared dev bundle id.
- Local Python backend (per-worktree port): `cd backend && ./scripts/dev-serve.sh`.

## Self-testing fast path

Fast path (skips web login and sidebar click-through):

1. **Build + launch a named bundle** (see Testing with Named Bundles above). `./run.sh` auto-clones Omi Dev auth/onboarding plus common shortcuts/settings **before launch**. Manual seeding:
   ```bash
   ./scripts/omi-auth-dump.sh                                  # capture the Omi Dev session
   ./scripts/omi-auth-seed.sh com.omi.omi-<feature> \
     tmp/desktop-auth.json "/Applications/omi-<feature>.app"   # clears stale Keychain; UD→KC migrate
   ./scripts/omi-settings-seed.sh com.omi.omi-<feature>        # replay shortcuts/settings
   ```
2. **Prefer the local bridge — it never touches the cursor.** It calls the app's real code in-process (no synthetic mouse events). Use it before reaching for `agent-swift click`/`cliclick`/computer-use. Auto-enables on non-prod bundles; run several at once via distinct `OMI_AUTOMATION_PORT` (default 47777). Navigation stays backgrounded unless `--show` is passed.
   - `./scripts/omi-ctl state` — app-state snapshot (selected tab, auth, onboarding).
   - `./scripts/omi-ctl navigate <screen> [settings-section]` — jump straight to a screen in ~150ms (`omi-ctl screens` lists targets).
   - `./scripts/omi-ctl actions` discovers semantic actions; `action <name> [k=v …]` runs them. Registrations require [effects](../../../.github/agent-docs/desktop-automation-effects.md); `--read-only` rejects effectful actions.
   - `agent-swift` only for UI the bridge can't reach yet (`click` moves the cursor).
3. **Read logs to confirm behavior:** app + chat bridge in the exact path from
   `./scripts/omi-ctl log-path` (named dev bundles) or `/private/tmp/omi.log`
   (production); `./run.sh` prints the isolated local Python desktop-backend log path at
   launch; PostHog for remote events.
4. **Verify the actual behavior**, not just that the app launched — exercise the feature and check the logs/UI reflect the change.

## omi-macos-dev

`omi-macos-dev` defaults to bounded JSON summaries so an agent can safely inspect a busy machine. Pass `--verbose` to the specific command for path-level records (for example, `clean plan --verbose`); cleanup always requires the exact current plan hash. The normal 14-day retention window can be deliberately bypassed with `--older-than 0` only when the operator has explicitly approved immediate cleanup.

## Open-source merge hygiene (full text)

- Before starting and before committing, `git fetch origin && git rebase origin/main` (or merge) — other contributors land changes continuously; never review your diff against a stale base.
- Keep diffs surgical: touch only lines your change needs. No drive-by reformatting, renames, or import reshuffles in files others may have in-flight PRs against.
- After rebasing onto new upstream work, re-run the test suites for every file you touched **and** every file the rebase brought in that overlaps your change; a clean build alone is not revision.
- If your change modifies shared surfaces (Theme tokens, `SettingsSection`, bridge actions, INV-* contract files), grep for all usages — including tests and e2e flows — and update them in the same commit so concurrent contributors inherit a consistent tree.

## Agent logic harness (full text)

When touching desktop agent runtime, floating agent pills, realtime hub, PTT, or `pi-mono-extension`, run the focused harness before broader checks:
```bash
cd desktop/macos && ./scripts/agent-logic-harness.sh
```
It is self-driving for agents: it runs the risky Swift lifecycle/state tests, focused agent runtime tests, exact `pi-mono-extension` package tests, and prints per-step runtime. Use `--swift-only`, `--node-only`, or `--skip-install` only when narrowing a failure.
