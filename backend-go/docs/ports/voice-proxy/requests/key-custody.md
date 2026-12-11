# Request: vendor key and release-secret custody for the Go service

To: `gp-00-captain`, for an ASK to David. From: `gp-45-stt-tts-proxy`.

Slice 2 of `../DESIGN.md`, and V4 in Slice 1, need the Go API service to read secrets that only
the Python backend holds today:

| Secret (env name in Python) | Routes | Slice |
| --- | --- | --- |
| `ARTIFICIALANALYSIS_API_KEY` | V4 `/v1/auto/model-pick` | 1 |
| `GEMINI_API_KEY` | V9, V10 (Gemini TTS) | 2 |
| `ELEVENLABS_API_KEY` | V9 (legacy TTS) | 2 |
| `OPENAI_API_KEY` | V10 (legacy TTS) | 2 |
| `MODULATE_API_KEY`, `HOSTED_PARAKEET_API_URL` | V8 | 2 |
| `RELEASE_SECRET` | V11, V12 | 2 |

No new secret is created; every entry is an existing Secret Manager reference. Granting the Go
service account accessor on them is an IAM change, which needs David's approval of that exact
grant. This lane makes no grant itself.

If V4's key is not granted, Slice 1 serves V4 from the no-key path, which always answers
`geminiFlashLive` with reason `no ARTIFICIALANALYSIS_API_KEY; default to Gemini`. That differs
from Python in production, so the V4 route would take no traffic until the grant lands.

Recommendation: grant only the V4 key with Slice 1. Grant the Slice 2 keys together with Slice 2's
Opus `DESIGN: OK`, as one approval.
