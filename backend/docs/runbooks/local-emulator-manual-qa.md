# Local emulator manual QA runbook

## Daily dev (30 seconds)

```bash
cp backend/.env.local-dev.template backend/.env.local-dev  # once
# set OPENAI_API_KEY, DEEPGRAM_API_KEY, GEMINI_API_KEY, ANTHROPIC_API_KEY
make dev-desktop
```

`make dev-desktop` starts emulators + backends, auto-seeds `happy_path`, and launches **Omi Dev** signed in as `alice`. Override user: `make desktop-run-local DESKTOP_USER=bob`.

Offline (no API keys): `PROVIDER_MODE=offline make dev-desktop`

### Harness-injected defaults (do not put in `.env.local-dev`)

| Setting | Value |
|---------|-------|
| Firebase project | `demo-omi-local` |
| Firestore database | `(default)` |
| Firestore emulator | `127.0.0.1:8085` |
| Auth emulator | `127.0.0.1:9099` |
| Redis | `127.0.0.1:6380` |
| Python API | `http://127.0.0.1:8000` |
| Rust desktop API | `http://127.0.0.1:10201` |
| Encryption / admin | harness test values (not prod) |

Non-secret keys in `backend/.env.local-dev` are **ignored** — see `make dev-status` for warnings.

### Seeded users

| Profile | Email | Password |
|---------|-------|----------|
| `alice` (default) | `alice@local.omi.invalid` | `alice-local-password-030` |
| `bob` | `bob@local.omi.invalid` | `bob-local-password-030` |
| `local_default_user` | `local_default_user@local.omi.invalid` | `local_default_user-local-password-030` |

### Running on a real iPhone

```bash
export OMI_DEV_HOST="$(ipconfig getifaddr en0)"   # the phone reaches the stack here
make dev-up
cd app && OMI_MOBILE_BUILD_MODE=profile bash setup.sh ios
```

On macOS `make dev-up` starts OrbStack or Docker Desktop when Docker is installed but not
running and no native `typesense-server` is available (`OMI_DEV_NO_DOCKER_AUTOSTART=1` turns
that off). `setup.sh ios` retries a flaky `pod install`, uses this Mac's LAN address when building
for a physical device without `OMI_DEV_HOST` (only in the build's defines; `app/.dev.env` stays
loopback), refuses a loopback address for a physical device, and stops before building when the
stack does not answer at that address (a stack started without `OMI_DEV_HOST` listens on loopback
only). Onboarding completion is stored server-side, so to test first run again: `make dev-reset-onboarding`, then delete the app from the phone.

### Useful commands

```bash
make dev-init      # one-time backend/.venv setup + template copy
make dev           # services + auto-seed
make dev-status    # endpoints, provider mode, seeded users
make dev-verify    # signed-in check + chat smoke + no aud errors
make dev-down      # stop harness processes
make dev-reset-onboarding                  # local-dev sign-in account sees first-run onboarding again
make dev-reset-onboarding ACCOUNT=<uid>    # same, for another local account
```

For perf testing with a release Rust binary: `OMI_DESKTOP_BACKEND_RELEASE=1 make dev`

To run the backend with production's service split and settings (batch transcription, task queues, scheduled
sweeps) for an end-to-end check with a real phone and pendant: `OMI_HARNESS_PROFILE=prod-parity make dev-up`, see
[`scripts/dev-harness/PROD_PARITY.md`](../../../scripts/dev-harness/PROD_PARITY.md).

---

<details>
<summary>Evidence class / activation framing (QA agents)</summary>

This workflow is for local product-use/manual QA only. It emits `LOCAL_EMULATOR_DEV` metadata and is not dev-cloud proof, production proof, IAM proof, deployed-index proof, telemetry proof, rollback proof, or activation evidence.

### Happy path (explicit steps)

```bash
make dev-up
make seed-memory-scenario SCENARIO=happy_path   # optional; dev-up auto-seeds on first run
make desktop-run-local DESKTOP_USER=alice
make dev-status
make dev-summary
```

The harness supplies instance-scoped filesystem storage for every backend `BUCKET_*` binding. Speech profiles,
conversation audio, and file uploads stay under `.local/dev-harness/<instance>/services/storage` and do not require
or use Google Cloud credentials.

Use offline providers for provider-independent debugging:

```bash
PROVIDER_MODE=offline make dev-up
PROVIDER_MODE=offline make dev-status
```

### Fail-closed scenario

```bash
make seed-memory-scenario SCENARIO=kill_switch
make dev-status
make desktop-run-local DESKTOP_USER=alice
```

Other scenario names: `make list-memory-scenarios`

### Reset

```bash
make dev-reset
```

Reset only clears sentinel-owned local harness state. It does not delete provider logs or provider-retained data from real external processors.

### Session summary labels

- `evidence_class: LOCAL_EMULATOR_DEV`
- `activation_eligible: false`
- `watermark: NOT_ACTIVATION_EVIDENCE`

Protected collection `before_digest`/`after_digest` fields remain `null` until live emulator instrumentation is wired; do not treat as dev-cloud or production no-write proof.

</details>
