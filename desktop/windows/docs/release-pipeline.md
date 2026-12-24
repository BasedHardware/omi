# Windows release pipeline

The Windows desktop app ships through `.github/workflows/desktop_windows_release.yml`.
It mirrors the macOS auto-release shape (`.github/workflows/desktop_auto_release.yml`)
in what it produces — a tagged version, a beta build — but unlike the macOS workflow
it is **manual only** (`workflow_dispatch`, no `push` trigger): Windows has no external
CI (no Codemagic), so the same workflow also builds the installer on a `windows-latest`
runner with electron-builder (NSIS).

## Stage a Beta installer for review

Run the workflow on main with `release_mode=draft_beta`. It builds the dispatch
commit, stamps the version only on the runner and uploads the four verified
assets to a draft prerelease. It does not push a tag, synchronize the version
to main or publish an update. The normal release modes still publish directly.

Record the source SHA, release ID, asset IDs and SHA-256 digests. Scan the
installer with active, up-to-date Defender on an isolated Windows machine,
then test installation and upgrade. Before approving publication, recheck
the IDs, digests, manifest, version availability and both update feeds. If any
asset changed, repeat qualification. Publish the approved draft itself,
keeping the prerelease flag. Rerunning a build produces different bytes.

## What it does

For `release_now` and `force_release`:

1. **plan-and-tag** (Ubuntu)
   - Finds the latest `v*-windows` tag (the version source of truth).
   - Skips if there is no releasable `desktop/windows` change since that tag
     (unless `release_mode: force_release`).
   - Computes the next **patch** version (from the latest tag, or the checked-in
     `package.json` version for the very first release).
   - Stamps `desktop/windows/package.json` to that version, commits it, tags the
     commit `v<version>-windows`, and pushes **the tag** (carrying the bump
     commit to origin — `main` itself is untouched here).
   - Opens a best-effort PR to sync the version bump back to `main`. If `main`
     is protected and the PR cannot auto-merge, the release still succeeded (the
     tag is authoritative) and the PR waits for a manual merge.
2. **build-and-publish** (Windows)
   - Checks out the `v<version>-windows` tag (so `package.json` already has the
     right version).
   - Provisions `.env` from the tracked `.env.beta.example` profile (public
     Firebase/PostHog config plus the Beta API and desktop-backend endpoints),
     then `pnpm install --frozen-lockfile` (rebuilds `better-sqlite3`, builds
     the .NET OCR/automation helpers).
   - Builds the NSIS installer. **Signed** if the Azure Trusted Signing secrets
     are present, **unsigned** otherwise (the release notes say which).
   - Checks the installer and app versions against the tag, verifies Authenticode
     on signed builds, and checks both installer names against the SHA-512 in
     `latest.yml`. Stages the two installers, versioned blockmap, and manifest
     together before publishing a **prerelease** GitHub
     Release named `Omi for Windows <version> (beta)`, using `gh`.

The release workflow is the Windows Beta path: it copies
`desktop/windows/.env.beta.example` to `.env` before installing and building.
That profile points memory-enabled requests at the development serving plane
(`api.omiapi.com` and the development desktop backend), while retaining the
same Firebase project and analytics settings as the stable app. The checked-in
`.env.example` remains the stable production profile for local or stable builds;
the workflow must not be changed to copy it for a Beta release.

### electron-builder config (`--config electron-builder.config.mjs`)

The build is configured by `desktop/windows/electron-builder.config.mjs`, a JS
config that computes the pi-mono (`@earendil-works/pi-coding-agent`) `asarUnpack`
closure at pack time — the coding agent is spawned as a plain-Node child and every
package in its runtime closure must be unpacked to disk.

electron-builder only **auto-detects** a config named `electron-builder.<ext>`
(yml/json/js/cjs/mjs/ts); it does **not** auto-detect the `electron-builder.config.*`
name. So every build must pass `--config electron-builder.config.mjs` explicitly —
the workflow's unsigned path runs `pnpm build:win` (which already carries the flag)
and the signed path passes it by hand. Dropping the `--config` flag would silently
drop this whole config (and the pi-mono closure), shipping an installer that breaks
the coding agent. There is intentionally **no** `electron-builder.yml` — the
`.config.mjs` file is the single source of truth.

Every build command must also pass `--publish never` (`build:win` carries it; the
signed path passes it by hand). The config's `publish` block is only the
electron-updater feed pointer, but electron-builder treats it as an upload target
too and auto-publishes whenever it sees CI plus a checked-out git tag — exactly the
release job's situation — then fails on the missing `GH_TOKEN`. Publishing is done
explicitly with `gh release` in the workflow's final step instead.

The NSIS `artifactName` is `Omi-for-Windows-Setup-<version>.exe` (no spaces):
electron-updater downloads the installer by the exact url recorded in `latest.yml`,
and a spaced name url-encodes to a path that no longer matches the uploaded asset —
every auto-update would 404.

### Version & tags

- Tag format: `v<version>-windows` (e.g. `v1.0.1-windows`). The `-windows` suffix
  keeps Windows tags from colliding with the macOS `v*+<build>-macos` tags.
- The git tag is the source of truth. `package.json` is stamped from it at build
  time and synced back to `main` for humans; even if that sync PR never merges,
  the next release still computes correctly from the tag.

### Loop prevention

The bump must not re-trigger the workflow. Three independent guards:

1. Every git write uses `GITHUB_TOKEN`; GitHub does not start new workflow runs
   for pushes made with `GITHUB_TOKEN`.
2. The plan job skips any commit whose message starts with
   `chore(windows): release v`.
3. The plan job skips when there is no releasable `desktop/windows` change since
   the latest tag.

### Auto-update

`electron-updater` (see `src/main/updater.ts`) does not use GitHub's
repository-wide `/releases/latest` endpoint in production. This repository also
publishes macOS releases, so that endpoint can point a Windows client at a macOS
tag with no `latest.yml`. Before every check, the app asks
`/v2/desktop/update-feed/windows` for the selected Windows channel and points the
generic provider at that immutable release directory.

**Deploy before ship.** The stable profile resolves updates on `api.omi.me`.
The Beta build uses `api.omiapi.com` even when the user leaves beta updates
off. Before tagging and again from the release tag before publication,
`desktop_windows_release.yml` runs
`.github/scripts/probe_windows_update_feed.py --release-profiles`. It checks
both tracked profiles against the approved origins and probes both channels
on each. A missing route blocks the release because the client fails closed.
Repair the affected backend before retrying. For a missing production route,
deploy a release-eligible main SHA via `gcp_backend.yml` with
`environment=prod` and `deploy_targets=cloud-run-only`.

**Break-glass.** If the probe itself is broken or the GitHub runner cannot reach
one of the two origins, supply a `bypass_update_feed_probe_reason` with a
tracking-issue URL or short rationale **and** the literal phrase
`I ACKNOWLEDGE THE ROUTE IS REQUIRED` when dispatching the workflow. The
sentinel must be present or the probe runs regardless. That skips the probe for
that one release while leaving the reason in the run log for audit. Do not use
this to ship when the route is genuinely absent.

The workflow marks new Windows builds **prerelease**. Stable users receive only
releases that have been promoted by clearing that flag; beta users receive the
beta release and safely fall back to stable while the beta slot is empty after a
promotion. A stable check never falls through to beta. The `publish:` block in
`electron-builder.config.mjs` remains necessary for electron-builder to generate
`latest.yml` and packaged update config, but it is replaced at runtime before a
production check. `OMI_UPDATER_DEV=1` keeps using `dev-app-update.yml`.

> The workflow publishes to the repository it runs in (`${{ github.repository }}`),
> so on `BasedHardware/omi` the release lands exactly where the feed points. On a
> fork, betas land on the fork; installed apps still look at `BasedHardware/omi`
> per the committed feed.

## One-time signing setup (owner)

Until these secrets exist the pipeline builds **unsigned** installers — they work,
but Windows SmartScreen warns "unknown publisher" on first run. Wiring Azure
Trusted Signing removes that warning with no code changes (the workflow detects
the secrets and switches to the signed build path automatically).

### 1. Create an Azure Trusted Signing account

1. In the [Azure Portal](https://portal.azure.com), create a **Trusted Signing
   account** (search "Trusted Signing"). Note the **region** — it determines the
   signing endpoint, e.g. `https://eus.codesigning.azure.net/` (East US).
2. Inside the account, create a **Certificate Profile** (type: *Public Trust* for
   publicly distributed apps). Complete the identity validation Microsoft
   requires. Note the **profile name**.
3. Note the **account name** (the Trusted Signing account's name).
4. The **publisher name** must match the validated identity on the certificate
   profile (e.g. `Based Hardware`).

### 2. Create an Entra ID (Azure AD) app registration for CI auth

1. Entra ID → **App registrations** → **New registration**. Note the
   **Application (client) ID** and your **Directory (tenant) ID**.
2. **Certificates & secrets** → **New client secret**. Copy the secret **value**.
3. Grant that app the **Trusted Signing Certificate Profile Signer** role on the
   Trusted Signing account (account → Access control (IAM) → Add role assignment).

### 3. Add the GitHub repository secrets

Create these under the repo's **Settings → Secrets and variables → Actions**. The
names must match exactly (the workflow reads these):

| Secret | Value | Purpose |
|--------|-------|---------|
| `AZURE_TENANT_ID` | Directory (tenant) ID | auth |
| `AZURE_CLIENT_ID` | Application (client) ID | auth |
| `AZURE_CLIENT_SECRET` | client secret value | auth |
| `AZURE_CODE_SIGNING_ENDPOINT` | e.g. `https://eus.codesigning.azure.net/` | signing profile |
| `AZURE_CODE_SIGNING_ACCOUNT` | Trusted Signing account name | signing profile |
| `AZURE_CERT_PROFILE_NAME` | certificate profile name | signing profile |
| `AZURE_PUBLISHER_NAME` | validated publisher name (e.g. `Based Hardware`) | signing profile |

The build path treats a build as "signed" only when **all seven** secrets (the
three auth values plus the four signing-profile values) are present. Add all seven
together — a partial set falls back to an unsigned build.

Once the secrets exist, the next release is signed automatically — no workflow or
`electron-builder.config.mjs` change needed.

## Manual / local

- **Trigger a release by hand:** Actions → *Auto Release Desktop (Windows) on
  Main* → **Run workflow**. `release_mode: force_release` releases even with no
  new changes; `next_version` pins an explicit version.
- **Build the installer locally** (unsigned): from `desktop/windows/`,
  `pnpm build:win`. Output lands in `dist/` (`Omi-for-Windows-Setup-<version>.exe`,
  its `.blockmap`, and `latest.yml`).
- **If the build job fails after the tag was created:** re-run the **failed jobs
  only** (Actions → the run → "Re-run failed jobs") — that reuses the plan job's
  tag/version outputs. The workflow never overwrites a published release.
  Check for a leftover draft after an interrupted upload. Do *not* "Re-run all
  jobs": the plan job would see no new change since the just-created tag and skip,
  stranding the tag with no assets. Alternatively, `workflow_dispatch` with
  `release_mode: force_release` cuts a fresh version.

## Public download link (backend-served)

Every release also uploads a canonical `omi-setup.exe` asset (exact lowercase
name — the Windows analog of macOS's `omi.dmg`). The backend resolves it:

- `https://api.omi.me/v2/desktop/download/windows` — latest **stable** Windows
  release (or beta when no stable exists — see fallback below), served as an
  auto-download landing page
- `…/v2/desktop/download/windows?channel=beta` — latest beta (or stable when
  the beta slot is empty)
- `…/v2/desktop/download/latest?platform=windows` — same, but strict (404s
  when the exact channel is empty; QA/tooling contract)

Channel mapping is GitHub's own release state (`backend/routers/updates.py`):
the auto-cut **prerelease is the beta channel**; clearing the prerelease flag
(`gh release edit v<version>-windows --prerelease=false`) **promotes it to
stable** — no KEY_VALUE block needed. Releases marked draft are never served.

Because promotion empties the beta slot until the next cut (and before the
first promotion there is no stable at all), the `/v2/desktop/download/windows`
public-link route falls back to the other channel instead of 404ing, records
it via `record_fallback`, and the landing page shows the channel actually
served. `/v2/desktop/download/latest` keeps strict channel semantics.

### windows.omi.me (live infra)

Both `macos.omi.me` and `windows.omi.me` are Namecheap A records
(`registrar-servers.com` DNS) pointing at the GCP global load balancer
(`34.54.223.100`, project `based-hardware`), covered by its managed
certificate. URL map `custom-domains-49a4` holds one `routeRules` matcher per
host issuing 301 `urlRedirect`s (`pathRedirect` **can** carry a query string):

- `windows.omi.me/` → `api.omi.me/v2/desktop/download/windows`
- `windows.omi.me/beta` → `api.omi.me/v2/desktop/download/windows?channel=beta`
- (`macos.omi.me` mirrors this shape onto `/v2/desktop/download/latest`)

Check the live redirects before relying on this mapping. On 2026-12-21, both
`/beta` and `/beta/*` still had the [July emergency pin](https://github.com/BasedHardware/omi/issues/10240#issuecomment-5051146235)
to the owner-tested 1.0.0 installer under `v1.0.1-windows`. The original versioned
1.0.1 installer referenced by its manifest crashes on launch. Keep that alias
intact. Clients using the repository-wide updater need a direct reinstall.

### Stable qualification

For the Windows cleanup fixes in #30101 and #30108, wait until **28 December
2026 or later** and at least 48 hours of healthy Beta operation, whichever
comes later. Check for crashes, failed updates and lost recordings. Hold the
release while any regression remains unresolved.

Qualify a separate **production-profile** build on Windows. Clearing a
prerelease flag does not change Beta endpoints. Until signing is provisioned,
an unsigned installer may ship only after all checks below pass. Once signing
is available, both the installer and the installed executable must have valid
Authenticode signatures from the expected publisher. A failed signing attempt
or missing credential after setup blocks release.

1. Record the source commit, version, asset IDs and SHA-256 hashes. Verify the
   manifest and both installer names against the same release.
2. Scan the exact installer on an isolated Windows machine with active,
   up-to-date Microsoft Defender. Require a clean result. Keep Defender and
   SmartScreen enabled.
3. Test a clean install and a separate upgrade over the pinned build. Restart
   the app and check update discovery in both cases. Confirm that pending
   recordings survive the upgrade.
4. Recheck the hashes before publishing the tested files. Keep the pinned
   installer and redirects untouched. Retain a private URL map backup and a
   verified stable installer for recovery.

If delivery fails, stop offering the affected update first. Restore the last
verified stable installer for direct download and verify its hash and the
stable feed independently. Do not restore the broken 1.0.1 manifest or
assume the updater will downgrade an installed app.

To check a downloaded release directory containing all four assets, run
`python .github/scripts/verify_windows_release.py <directory> <version>` from
the repository root with Python 3.11+ and PyYAML installed.

Emergency pin: to serve a known-good installer while the backend or a release
is broken, edit the matcher to redirect to the immutable GitHub asset
(`hostRedirect: github.com`, `pathRedirect:
/BasedHardware/omi/releases/download/v<version>-windows/omi-setup.exe`) — the
shape the links launched with. `gcloud compute url-maps export/import
custom-domains-49a4 --global` is the edit loop; export a backup first.
