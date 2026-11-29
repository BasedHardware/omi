# Local emulator manual QA runbook

## Daily dev (30 seconds)

```bash
cp backend/.env.local-dev.template backend/.env.local-dev  # once
# set OPENAI_API_KEY (GEMINI_API_KEY / ANTHROPIC_API_KEY optional; see "Real AI with only an OpenAI key")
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

### Live transcripts without API keys (`OMI_LOCAL_STT=parakeet`)

Offline mode alone gives a phone or pendant recording no words: the live chain is pinned to Parakeet and there is
no Parakeet service to reach. With `OMI_LOCAL_STT=parakeet` the harness also starts `local-stt`, production's
pinned Parakeet checkpoint (`nvidia/parakeet-tdt-0.6b-v3`, the batch worker's revision) on CPU behind the Parakeet
service's own routes, and points the backend's existing Parakeet clients at it on loopback. No key, no Hugging
Face token.

```bash
# once: the model runtime the prod-parity batch worker also uses (1.6 GB; a few minutes on a cold uv cache)
uv venv backend/.venv-eval --python 3.11
uv pip install --python backend/.venv-eval/bin/python -r backend/scripts/diarization_eval/requirements-eval.txt

export PROVIDER_MODE=offline OMI_LOCAL_STT=parakeet   # keep both exported for every make dev-* command
make dev-up
make dev-listen-probe                    # LibriSpeech clip through /v4/listen as phone-mic PCM16
make dev-listen-probe ARGS="--codec opus --language multi"   # as the pendant's Opus, app-default language
```

- **First start** downloads the 2.5 GB checkpoint into the Hugging Face cache (`~/.cache/huggingface`, or
  `HF_HOME`; about a minute on a fast link). `make dev-up` waits up to 15 minutes for `local-stt` to report
  ready. Later starts load it in about 15 s. The process holds about 3.7 GB of memory.
- **What is real:** live `/v4/listen` text for PCM16 and Opus at 16 kHz, in single- and multi-language mode (the
  checkpoint's 25 languages are admitted; English is what the probe checks). Recorded audio (offline sync,
  uploads) goes to the same service instead of the offline stub; see
  [Voice profile and recorded audio](#voice-profile-and-recorded-audio-with-omi_local_stt). On an Apple M4, a 5 s
  utterance decodes in about 0.5 s.
- **What is not:** a segment arrives after the speaker pauses (0.6 s) or after 15 s of continuous speech, not word
  by word. Every live segment is `SPEAKER_0`. Language detection (`/v2/language`) answers unavailable. Titles,
  summaries and memories come from the offline LLM fake (or your own `OPENAI_API_KEY` with `PROVIDER_MODE=real`);
  see [Finished conversations](#finished-conversations-on-the-default-stack).
- **During a sync backlog** the one CPU model also decodes the recorded files, so live segments arrive a few
  seconds later. A live utterance takes the model before any waiting file utterance, and the stream keeps
  answering the backend's keepalive while it waits. Before that, a pendant backlog could make the backend drop
  the stream (`Parakeet WS recv error: code=1006 diagnostic=timeout`, then the Parakeet circuit opened for 180 s
  and the app showed "Not transcribing").
- `make dev-listen-probe` exits 0 only when the recording's words come back (recall ≥ 0.8 for the fixture);
  pass `--wav PATH` for your own 16 kHz mono PCM16 file. `make dev-logs` shows `local-stt.log`, one line per
  utterance.

### Voice profile and recorded audio with `OMI_LOCAL_STT`

The same switch makes the app's voice enrollment and offline sync work without keys:

- **`voice-embedding`** (backend port + 9): production's `/v2/embedding` handler
  (`backend/diarizer/embedding.py`) and its pinned model, `pyannote/wespeaker-voxceleb-resnet34-LM`, on CPU in
  the same `backend/.venv-eval`. It is production's model, not a stand-in: unlike the batch diarizer it is public on
  Hugging Face, so no token is needed. First start downloads 27 MB (seconds); later starts load in about 5 s. The
  backend's `HOSTED_SPEAKER_EMBEDDING_API_URL` points at it, so `POST /v3/upload-audio` stores the voice profile
  (Home stops asking to teach Omi your voice) and both the live session and the sync speaker step compare voices
  with it. `OMI_LOCAL_VOICE_EMBEDDING=off` leaves it out.
- **Recorded audio goes to `local-stt`.** The app records in `multi` unless the user picked a language, and
  production's pre-recorded language guard sends undeclared audio to Modulate unless a language probe proves a
  Parakeet language. This stack has neither the probe nor Modulate, so the harness sets
  `STT_PRERECORDED_LANGUAGE_GUARD_ENABLED=false`; the multilingual checkpoint detects its own languages.
- **Both sync lanes are queued, as in production** (every default stack, with or without the switch):
  `SYNC_DISPATCH_MODE=cloud_tasks` through `task-queue`, `sync-jobs-fresh` for recent recordings and
  `sync-backfill-fresh` for anything older than six hours, both delivered to the backend's own
  `/v2/sync-jobs/run`. Before, a phone that had been offline for hours got 503 `backfill_capacity`
  (`sync_backfill_dispatch_unavailable`) for those recordings. On macOS the backend runs on the stdlib event loop,
  as in prod-parity: uvloop's clock runs ahead of `time.monotonic()` after the Mac has slept, which made every
  worker delivery a 409 `handler_preamble_expired`.

Check it without a phone (`H="Authorization: Bearer local-dev-admin-key-local-dev-user"`, backend on 8000):

```bash
curl -H "$H" -F "file=@voice.wav" http://127.0.0.1:8000/v3/upload-audio   # 5-180 s, 16 kHz mono WAV -> {"url": ...}
curl -H "$H" http://127.0.0.1:8000/v3/speech-profile                       # {"has_profile": true}
# A phone-mic sync file: 16 kHz PCM16 frames, each behind its 4-byte little-endian length; the name ends in the
# capture time in ms. Opus files (the pendant's) frame each packet the same way.
f=audio_phonemic_pcm16_16000_1_fs160_$(($(date +%s) * 1000)).bin
python3 - speech.wav "$f" <<'PY'
import struct, sys, wave
pcm = (w := wave.open(sys.argv[1])).readframes(w.getnframes())  # a 16 kHz mono PCM16 WAV
with open(sys.argv[2], "wb") as out:
    for i in range(0, len(pcm), 320):
        out.write(struct.pack("<I", len(pcm[i:i + 320])) + pcm[i:i + 320])
PY
curl -H "$H" -H "X-Device-Id-Hash: local01" -F "files=@$f" http://127.0.0.1:8000/v2/sync-local-files   # 202, job_id
curl -H "$H" http://127.0.0.1:8000/v2/sync-local-files/<job_id>            # "completed", successful_segments >= 1
```

`backend.log` then shows `event=sync_transcription_job outcome=success ... provider=parakeet` and
`local-stt.log` a `route=/v2/transcribe` line; `task-queue.log` one `delivered` line per job. A capture time
more than six hours old takes the backfill lane. What is still not production's: live segments are all
`SPEAKER_0` (local streaming does not separate voices), so a live segment is labelled as you when the session's
single voice matches your profile, even if someone else spoke in it. Recorded audio is split per utterance and
matched per segment.

### Finished conversations on the default stack

A recording ends the way production ends it: the app's End (`POST /v1/conversations`) and the stream's silence
timeout both hand the conversation to the finalization queue, and the queue's worker writes the title, summary and
memories, after which the app lists it as finished. `make dev-up` runs:

- `task-queue`: the local Cloud Tasks stand-in (`dev_harness/local_task_queue.py`, also used by prod-parity). The
  backend gets production's `LISTEN_FINALIZATION_DISPATCH_MODE=cloud_tasks` bindings, pointed at its own
  `/v1/conversation-finalization-jobs/run` on loopback, plus production's `OMI_SHAPED_AGENT_MODE=on` and
  `MEMORY_ENABLED=on`, which the summary and memory steps need.
- Production's rate-limit multiplier, `RATE_LIMIT_BOOST=100` (live-only on the `backend` service,
  `backend/deploy/ops/live_only.yaml`). With the base limits, End (`conversations:create`, 10 an hour per user,
  refused attempts counted) answered 429 from the eleventh End in an hour, and the app showed "Didn't go through.
  Your audio is safe." `backend.log` keeps uvicorn's request lines (production leaves them to its load balancer),
  so `grep '"POST /v1/conversations' backend.log` shows each End's status.
- `fake-llm` (offline only): the pipeline lab's schema-driven fake gateway on backend port + 7. Titles and
  overviews are synthetic text seeded from the transcript. Nothing calls a model vendor.

```bash
make dev-listen-probe ARGS="--finish end"       # stream the clip, press End, wait for completed + title (~20 s)
make dev-listen-probe ARGS="--finish silence"   # stream the clip, stay quiet past the 120 s timeout (~2.5 min)
```

Both exit 0 only when the conversation holding the clip's words is `completed` with a title and an overview, and
print it in the `finish` field. `task-queue.log` has one `delivered` line per finalization (`retry_in_Ns` when the
worker failed). A conversation left in progress from before the stack started is picked up by the backend's
startup reconciliation and finished the same way.

### Paywall and checkout (`local-stripe`)

`make dev-up` starts `local-stripe` (backend port + 6), a Stripe stand-in, and points the backend's Stripe SDK at
it on loopback. The paywall then shows production's plan sheet: the price IDs are production's committed
`STRIPE_*_PRICE_ID` values (`backend/deploy/runtime_env/prod.overlay.yaml`), checked against the plan catalog's
prod ledger, and the backend's own catalog rules choose the plans (Omi Pro, with a 7-day trial for a first-time
buyer). `make dev-status` prints the `billing:` line.

- **Amounts** live in Stripe and never in the repository. Read production's once (one `GET /v1/prices/<id>`
  per production price ID, nothing else, no writes) with a Stripe key that can read Prices:

  ```bash
  read -rs OMI_LOCAL_STRIPE_PRICE_READ_KEY && export OMI_LOCAL_STRIPE_PRICE_READ_KEY  # paste the key; not echoed
  make dev-stripe-prices; unset OMI_LOCAL_STRIPE_PRICE_READ_KEY
  ```

  The key goes only into the request's `Authorization` header: it is never printed or written, and no other
  process gets it (every `make dev-*` wrapper unsets it). The cache, `~/.cache/omi-dev-harness/stripe-prices.json`
  (`$XDG_CACHE_HOME` or `OMI_LOCAL_STRIPE_PRICE_CACHE` move it), keeps only each price's ID, amount, currency,
  interval and product name, plus the fetch time. Every checkout and instance on the machine shares it, and a
  running stack uses it on its next request. Without it, every plan shows **placeholder amounts** (US$0.01 a
  month, US$0.12 a year), the checkout page says "Prices not fetched", and `make dev-status` prints the fetch
  command. `OMI_LOCAL_STRIPE_PRICE_BOOK=<file>` (shape `{"plans": {"<plan>": {"month": {"unit_amount": …,
  "currency": "usd"}}}}`) overrides both.
- **Checkout** opens the stand-in's page in the app's checkout webview. It shows the trial terms the backend wrote,
  never asks for a card, and moves no money. **Start trial** creates a trialing subscription and sends the backend
  a signed `checkout.session.completed`, the event production grants Pro on. The app then shows the user as
  paid. **Simulate a declined card** changes nothing. **Manage subscription** opens a local portal whose Cancel and
  Renew buttons send `customer.subscription.updated`.
- The same flow runs on iOS and Android: the local stack sends no Google Play setup, so Android buys through
  Stripe here too. To see first run again after a purchase, use another seeded user, or `make dev-reset`.
- `OMI_LOCAL_STRIPE=off` turns it off (no Stripe, and the paywall shows "Unable to load plans"). Real StoreKit,
  Play Billing or Stripe test mode need accounts and keys the harness never holds.

### Real AI with only an OpenAI key

Real mode needs one model key. Every LLM call a phone session makes resolves to OpenAI: titles, overviews and
action items (`conversation_v3_*`, `conv_*`), memories (`memories`, `memory_*`), goals, onboarding, and the
voice question and chat agent (`chat_agent`) all route through the local `llm-gateway` (`OMI_LLM_GATEWAY_FEATURE_MODE=gateway`)
to OpenAI's Luna/nano models (`backend/llm_gateway/config/generated_route_overrides.yaml`). Speech stays on local
Parakeet.

```bash
cp backend/.env.local-dev.template backend/.env.local-dev  # once; set OPENAI_API_KEY in an editor
export PROVIDER_MODE=real OMI_LOCAL_STT=parakeet
make dev-check                                  # passes with OPENAI_API_KEY alone
make dev-up
say -o /tmp/plan.wav --data-format=LEI16@16000 "Quick launch check. The beta goes to 200 testers next Tuesday; Maria sends the onboarding email draft by Friday."
make dev-listen-probe ARGS="--finish end --wav /tmp/plan.wav"   # completed, model-written title and overview
```

Use a recording with something to remember. A real model discards the default 5 s fixture (one fiction sentence),
as production's discard step would: the probe then fails at once with `"discarded": true` and says so. The offline
fake never discards. `llm-gateway.log` has one `llm_gateway_terminal` line per model call, naming the lane, provider
and model. On a phone, the single press's voice question (`POST /v2/voice-messages`) is transcribed by local
Parakeet and answered by the `chat-agent` lane.

`make dev-check` refuses real mode without a live speech source: either `OMI_LOCAL_STT=parakeet` or a
`SONIOX_API_KEY` (the backend will not start with Soniox in its chain and no key). Deepgram is retired and is
not read from `.env.local-dev`. Without the optional keys `make dev-check` warns, and these stay off:

| Missing | Stays off |
|---------|-----------|
| `GEMINI_API_KEY` | Spoken answers (`POST /v2/tts/synthesize`, Gemini TTS); macOS Gemini proxy, realtime voice and screen-activity search |
| `ANTHROPIC_API_KEY` | macOS desktop chat requests naming a Claude model outside the managed lanes (direct Anthropic path of `POST /v2/chat/completions`) |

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
