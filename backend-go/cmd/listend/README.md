# Who owns a listen session

At b48808199, [transcribe.py](../../../backend/routers/transcribe.py) and
[main.go](main.go) mount three WebSockets. There is no v1, v2 or v3 listen
handler to retire. Older load-balancer paths and vendor /v1/listen URLs
do not define Omi routes.

The serving path is a relay. **Edge** means Go converts audio to
[LEP1](../../docs/contracts/listen-edge-v1.md) before forwarding it.
**Batch** below means the separate direct mobile subset with
`LISTEND_DIRECT_PERCENT=0`. **Replay** means the loopback-only dependency
injected by tests. Neither replaces Python for live traffic.

Python file references below are relative to
[routers/listen](../../../backend/routers/listen) unless qualified.

| Session step | Python decision or effect | Go ownership and remaining work |
| --- | --- | --- |
| Upgrade | transcribe.py 198–259 checks trusted LEP peers and formats after header auth. Explicit LEP refusal can carry HTTP 403 and X-Omi-Edge-Refused. | server.go 79–145 validates upgrade and drain, strips transport and edge headers, dials before accepting, retries explicit LEP refusal once without LEP. Preserves query, subprotocol, application headers and frames. |
| /v4/listen and /v4/live-words | utils/other/endpoints.py 481–613 verifies token, deletion, cutover, plane and enrolled BYOK. No generic UID lock. Rejection before accept normally becomes HTTP 403. Refresh and sign-in codes include 4001 and 4004, BYOK 4003. | Relay uses subject for cohort and optional shadow verification. Python decides. Batch and replay verify before claim. |
| /v4/web/listen | transcribe.py 273–end accepts first, requires JSON auth within 5 s. Format failures close 1008. Token or policy errors can send auth_response false before close. Success sends true and resolves device and location. | Passes frames both ways. No native browser authentication. |
| Admission | transcribe.py 42–80 warms cohorts and watches deletion every 30 s, blocking persistence and closing 4005 or 1013 on unavailable state. runtime.py 564–590 checks UID, per-process UID/device burst 3 and refill 6/min, UUID tombstone, then format. Exhaustion sends stt_failed with retry_after and 1011. | Relay forwards decisions. reconnect.go measures reports. Direct store fences do not implement the session watcher or the token bucket. |
| Bootstrap | runtime.py 591–792 reads profile, onboarding, subscription, private sync, language history and pinned policy. Applies custom STT, speaker, preview, meeting, geolocation and credit options. Bad user or unsupported language closes 1008. | Python owns these reads. Batch requires an eligible English mobile policy. Replay requires a pinned en or multi profile. |
| Audio | utils/transcribe_decisions.py 78–119 and receiver.py 2755–3049 validate rates (1003), normalize opus_fs320 and lc3_fs1030, route channel prefixes, pair claims, archive tiny or failed frames and decode Opus, AAC, LC3 or PCM. | Edge decodes mono 16 kHz Opus and PCM, also 8 kHz PCM8. Other modes pass through. Replay skips ≤2 bytes and accepts 16 kHz PCM8, PCM16 and Opus with at most 32,000 decoded bytes per send. |
| VAD and time | receiver.py 1474–1492, 2713–2970 chooses live gate, batch speech clock, capture timeline, replay ring and source map. | Edge scores 512-sample Silero windows, obeys 40/200 ms controls and sends requested scores. Python owns gating and timeline. Batch tracks samples and VAD. |
| STT | runtime.py 655–711, utils/stt/streaming.py 983 onward and receiver.py 1324–1502 select by language, profile, preference, configured models, circuits and capacity. Paths include Soniox, Modulate, Parakeet/window, deferred, held, custom and batch. | Relay delegates. Replay runs one Soniox epoch with PCM alignment, idle keepalive, final words and drain against a stub. No paid dial. |
| Switch | receiver.py 1548–2088 and demand_switch.py serialize failover, exclude failed targets, budget replay, realign speaker and capture epochs and switch on demand. | Python retains this state. Replay ends on provider loss. |
| Resume | conversations.py 173–246, 430–548, 1247–1344 restores or creates the recording, checks ownership, renews producer (300 s lease, 120 s renewal), emits session events and processes previous work. Clean batch grace is bounded by quiet, rotation and configured grace (≤120 s). | Batch supports fresh and resumed claims. Relay leaves #30558 in Python. Eligible Dart builds ≥1789 wait 10 s, up to 15 s for closing, with ordered EarlyPackets and release proof. Busy or changed ownership can close 1013. Direct batch does not wait. |
| Controls | receiver.py 2447–2565 dispatches listen_idle_v1, end_checkpoint, image_chunk, onboarding start/skip, suggested_transcript, preview unavailable, speaker_assigned, background_socket_health, client_state, capture_evidence_frame and finalization_reason. | Edge pairs a claim once. Barriers flush first. Python handles checkpoint drain, Redis receipt and ack, images, assignments, demand and stop reason. Replay skips malformed text and invalid checkpoints alongside state and finalization advisories. Valid checkpoints still stop replay. |
| Events and storage | runtime.py 1230–1306 starts status, last conversation, preparation, STT, pusher, loops and ready. transcripts.py 900–1655 projects and persists segments, removals, translations, photos and speaker changes. Archive and pusher own original audio and receipts. | Relay copies events. Batch seals originals and forwards verified receipts. Replay exercises fenced encrypted merges, Home invalidation and client projection on the emulator. No complete live custody or finalization. |
| Limits and usage | contracts.py 182–196 bounds segments (1000), photos (100), audio (10 MiB), pending requests (100), speaker requests (50), image chunks (50, 60 s TTL). runtime.py 794–1076 pings every 10 s, closes idle >90 s with 1001, flushes usage every 60 s and at teardown, checks fair use and refreshes credit (900 s cache). Receive timeout 300 s. | Relayed. Usage stays in Python. |
| End | runtime.py 1440–1618 rechecks owner, drains, flushes, closes, handles quiet/resume or processing, seals rotations and closes pusher. utils/ws_drain.py 249–291 sends 1012 on restart. | Copies peer close or drop. Edge skips tail on policy/deletion, uses 1009 over 65535 bytes, 1011 on edge error, 1013 for unreachable upstream. Local drain sends 1012 to client and 1001 upstream. |
| /v4/live-words | live_words.py 268–352, 481–542, 593 onward gates experiment, 16 kHz Opus/PCM16 and three Redis slots. Sends ack and lines, optional end cut, no transcript storage. Provider idle 20 s, client idle 600 s. Replacement 4009, idle 4008, bad frame 1008, failure 1011. | Passes through. No native slot handoff or display stream. |

## Differential checks

From backend-go, with the backend environment installed, run

```sh
for name in claims audio provider; do ../backend/.venv/bin/python cmd/listend/testdata/$name.py; done
scripts/with-redis.sh scripts/with-firestore.sh ../backend/.venv/bin/python cmd/listend/testdata/admission.py demo-listen --record
LISTEND_TEST_PYTHON="$PWD/../backend/.venv/bin/python" scripts/with-redis.sh scripts/with-firestore.sh go test -race -count=1 ./cmd/listend ./internal/stream/listen/...
```

The HTTP parity runner does not upgrade WebSockets. The recorders use
port_goldens snapshots and loopback sockets. TestListenRefusalsThroughPython
compares direct FastAPI observations through the relay and checks Firestore
for changes. Its held-frame phase runs the real receiver with a stub at the
STT buffer. TestLiveAudioMatchesPython compares provider writes after normal
and held Python input. TestSonioxReceiveBoundariesMatchPython checks each
callback and checkpoint. TestSonioxPythonDurableReplay compares stored and
client results separately. None proves a complete paid session.

## Default relay replay

Record from the backend at the patch base on fresh loopback stores. The
`--record` run dials FastAPI directly. The test repeats those inputs through
`server.routes` with zero edge and direct percentages and no local replay.

```sh
scripts/with-redis.sh scripts/with-firestore.sh ../backend/.venv/bin/python cmd/listend/testdata/relay.py demo-listen --record
LISTEND_TEST_PYTHON="$PWD/../backend/.venv/bin/python" scripts/with-postgres.sh scripts/with-redis.sh scripts/with-firestore.sh go test -race -count=1 ./cmd/listend ./internal/stream/listen/...
```

TestDefaultRelayThroughPython uses a local Soniox WebSocket. It checks
upgrade negotiation, ordered text events, PCM and provider controls, close
codes and reasons, Firestore changes and Redis values containing the test
UID. The session has no Postgres port. Generated IDs, wall times and
encrypted values are compared by relationship, relative time or plaintext.
The slow reader delays consumption with a one-message queue. This does not
test a sustained network stall. Shutdown calls Python's registered restart
callbacks. TestDrainClosesBothSides covers local Go drain separately.

| Sequence | Direct Python reads | Relayed reads including Python |
| --- | ---: | ---: |
| Mobile speech, ignored controls and duplicate End | 50 | 50 |
| Browser disconnect (4000), then resume | 49 + 40 | 49 + 40 |
| Slow browser | 49 | 49 |
| Provider 1011 and replacement | 56 | 56 |
| Single 16 MiB + 1 frame | 39 or 40 | 37 |
| Same size across fragments | 37 | 37 |
| Restart with sockets open | 49 | 49 |

These are SDK document counts on the fixture, excluding snapshots. Go
itself adds zero reads. A single oversized write returned 1009 on both
paths. Direct Python sent an extra provider keepalive and finalize during
teardown. The test pins this pre-existing difference separately.

TestLocalReplayContinuesAfterIgnoredPythonControls reuses the recorded
controls on the injected mobile socket. TestLocalReplayStillStopsAtValidCheckpoint
keeps valid End barriers out until there is a receipt writer. No production
configuration installs this dependency. Browser admission, producer resume,
provider replacement, checkpoint writes and rollover remain with Python.
