# Desktop downloads and voice preferences

The public download and latest endpoints query desktop_releases in descending build order.
Only a live stable release qualifies. The separate v2 appcast is served by updates.
No desktop client in this checkout requests the old root appcast. The vendor-backed
model selector remains on Python pending provider approval.

`TestSliceOneRoutePoliciesAndMountGate` checks route effects and authentication.
`TestVoicePatchMalformedJSON` covers syntax errors. The shell limits PATCH to 1 MiB.
The four authenticated routes require activity hooks. Client keys are the two optional
public client settings captured when apid builds the unit.

Record from backend with the emulator and replay from backend-go with Redis and Firestore.

```sh
../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --jobs 3 --unit voice-proxy --dir ../backend-go/internal/api/voiceproxy/testdata/slice-1
cd ../backend-go
./scripts/with-firestore.sh ./scripts/with-redis.sh go test ./cmd/apidreplay -run TestVoiceProxy
```

## Cutover boundaries

Keep release creation on Python. The stable promotion workflow still calls
`POST /updates/releases` with X-Release-Secret. The global transaction
allowlist in docstore/global_tx.go does not include desktop_releases.
The v2 stable promotion route belongs to desktop-control. The root appcast and
legacy promotion PATCH have no callers in this checkout.

Realtime usage and minting are registered separately in desktop-realtime.
Keep BYOK chat and BYOK Gemini routing with their Python provider and
metering paths. The Python pod's preStop drain belongs to its listen sockets.

The two public reads require the existing descending build_number index on
desktop_releases. Both scan all matching rows, in Go in pages of 500. An exact
multiple of 500 costs an extra empty query. The voice read fetches one user
document alongside the deletion fence. The write merges one user document
through the fence. Keep the activity and privacy hooks enabled in full mode.

## Desktop synthesis

Run desktop-speech separately from public probes with a shared Redis and
FFmpeg with libmp3lame on PATH. TTS_PROVIDER selects gemini (default,
GEMINI_API_KEY) or legacy (OPENAI_API_KEY) at process startup. Keep BYOK
headers on Python as for usage-quota. The batch admission lane is disabled
in this revision. Recheck admission before enabling that lane.

A supplied voice costs one user read for time_zone. Otherwise both runtimes
also read assistant_voice_id. Go checks the deletion marker on each read.
Redis charges the burst and daily totals together before provider access.
The input bound is 1 MiB, Gemini events 16 MiB and legacy MP3 32 MiB.
Provider timeouts are total budgets of 60 and 30 seconds respectively.
Use the same FFmpeg build for recording and replay. The tests compare SHA-256
of silence encoded through the actual stream and skip no audio bytes.

```sh
cd ../backend
../backend-go/scripts/with-firestore.sh ../backend-go/scripts/with-redis.sh env PYTHONPATH=../backend-go .venv/bin/python ../backend-go/internal/api/voiceproxy/testdata/record_speech.py
cd ../backend-go
./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race ./cmd/apidreplay -run TestDesktopSpeech
```

## Voice inbox reads

The voice-inbox unit serves the public Markdown and the owner's Lead Agent
selection. TestVoiceInbox in cmd/apidreplay compares both with Python,
including unsupported, missing and other-owner keys. The lookup uses
CredentialMetadata filtered by owner and document ID. No key material is
returned. Keep switching on Python because it can move pending prompts.

Refresh guide.md from backend/utils/voice_inbox_guide.py by writing the
VOICE_INBOX_GUIDE string without an additional newline. Record unit voice-inbox
into ../backend-go/cmd/apidreplay/testdata/voice-inbox from backend.

The agent-inbox fixtures exercise MCP key admission, the shared read bucket,
key-specific delivery, last seen and account deletion. Regenerate with
`python -m parity.port_goldens record --unit agent-inbox --dir ../backend-go/cmd/apidreplay/testdata/agent-inbox`.
The three cold deletion fixtures retain Python's result in then. Their
expect_go entries require the same 403 and no writes. Report these separately.

The wait cases need scripts/with-redis.sh around the recorder and --jobs 1.
Seeded notices expire in 30 seconds. The replay compares the refreshed lease
and the complete stream, including the initial entry on idle polls. The
blocking pool is separate from admission Redis. Explicit 50-second waits
require a load balancer deadline that leaves time to recheck access.

The MCP scope fence runs after the account gate and before the shared
mcp:read bucket. TestReviewInboxServer in cmd/apid checks that a denied
scope leaves the counter unchanged. Keep legacy grant repairs and first-use
telemetry on Python pending integration with the key adapter.

Large agent-inbox and entity-pages seeds use the recorder's
given.firestore_packed format. For a reverse-order --check, copy the
cases to a temporary directory, expand the compact JSON with
parity.port_goldens.snapshot.canonical and regenerate the manifest there
with write_manifest. Keep the packed field intact. The Go replay expands
it before substituting the per-case owner.
