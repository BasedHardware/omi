# Request: vendor key and release-secret custody for the Go service

To: `gp-00-captain`, for an ASK to David. From: `gp-45-stt-tts-proxy`.

Slice 2 of `../DESIGN.md`, and V4 in Slice 1, need the Go API service to read secrets that only
the Python backend holds today. No new secret is created; every entry is an existing Secret
Manager reference. Granting the Go service account accessor on any of them is an IAM change,
which needs David's approval of that exact grant. This lane makes no grant itself.

The secrets fall into three separate approvals. Each is asked for, approved and granted on its
own; approving one implies nothing about the others.

## Approval A: V4 model-pick key (Slice 1)

| Secret (env name in Python) | Routes | Slice |
| --- | --- | --- |
| `ARTIFICIALANALYSIS_API_KEY` | V4 `/v1/auto/model-pick` | 1 |

This grant is a Slice 1 dependency: V4 takes no traffic until it lands. Without the key, Go
serves V4 from the no-key path, which always answers `geminiFlashLive` with reason
`no ARTIFICIALANALYSIS_API_KEY; default to Gemini`, and that differs from Python in production.
The other six Slice 1 routes need no secret.

## Approval B: Slice 2 vendor keys

| Secret (env name in Python) | Routes | Slice |
| --- | --- | --- |
| `GEMINI_API_KEY` | V9, V10 (Gemini TTS) | 2 |
| `ELEVENLABS_API_KEY` | V9 (legacy TTS) | 2 |
| `OPENAI_API_KEY` | V10 (legacy TTS) | 2 |
| `MODULATE_API_KEY`, `HOSTED_PARAKEET_API_URL` | V8 | 2 |

These keys bill per request. Asked for together with Slice 2's Opus `DESIGN: OK`, as one
approval.

## Approval C: `RELEASE_SECRET` custody

| Secret (env name in Python) | Routes | Slice |
| --- | --- | --- |
| `RELEASE_SECRET` | V11 `/updates/releases`, V12 `/updates/releases/promote` | 2 |

This is not a vendor key. It authorises writes to `desktop_releases`, which decide what desktop
update every client is offered, so its custody is a distinct approval from Approval B. The ask
states that the Go service reads it only for V11 and V12, and that Python keeps reading it
during the overlap.

Recommendation: approve A with Slice 1. Ask B with Slice 2's Opus `DESIGN: OK`. Ask C on its
own, when V11 and V12 have a ramp plan.
