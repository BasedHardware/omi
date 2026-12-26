# Who owns a listen session

At 4c348a425, [transcribe.py](../../../backend/routers/transcribe.py) and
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
| /v4/listen and /v4/live-words | utils/other/endpoints.py 481–613 verifies token, deletion, cutover, plane and enrolled BYOK. No generic UID lock. Rejection before accept normally becomes HTTP 403. Refresh and sign-in codes include 4001 and 4004, BYOK 4003. | Relay uses subject for cohort and optional shadow verification. Python decides. Batch and replay verify before claim. Replay stamps iOS or Android and the eight-digit device hash for a pinned mobile peer. |
| /v4/web/listen | transcribe.py 273–end accepts first, requires JSON auth within 5 s. Format failures close 1008. Token or policy errors can send auth_response false before close. Success sends true and resolves device and location. | Relay forwards the first frame. Browser replay verifies a signed token, handles malformed JSON and checks owner state before success. Replay normalizes the browser device hash. Location, policy cutover and enrolled BYOK remain in Python. |
| Admission | transcribe.py 42–80 warms cohorts and watches deletion every 30 s, blocking persistence and closing 4005 or 1013 on unavailable state. runtime.py 564–590 checks UID, per-process UID/device burst 3 and refill 6/min, UUID tombstone, then format. Exhaustion sends stt_failed with retry_after and 1011. | Relay forwards decisions. reconnect.go measures reports. Replay checks deletion on admission and every 30 s. Replay checks the budget for the pinned owner and device, then tombstones and format. Direct batch still uses store fences. |
| Bootstrap | runtime.py 591–792 reads profile, onboarding, subscription, private sync, language history and pinned policy. Applies custom STT, speaker, preview, meeting, geolocation and credit options. Bad user or unsupported language closes 1008. | Batch requires an eligible English mobile policy. Replay checks the user, language preference, subscription and monthly totals for a pinned en or multi profile. Replay provisions a missing Basic plan under the owner fence and handles absent preferences, active promotions, support credit carryover and the Plus warning. Replay skips managed credits for an existing custom STT preference. General grants, changing the preference, credit refresh, fair use and learned profiles remain in Python. |
| Audio | utils/transcribe_decisions.py 78–119 and receiver.py 2755–3049 validate rates (1003), normalize opus_fs320 and lc3_fs1030, route channel prefixes, pair claims, archive tiny or failed frames and decode Opus, AAC, LC3 or PCM. | Edge decodes mono 16 kHz Opus and PCM, also 8 kHz PCM8. Other modes pass through. Replay skips ≤2 bytes and accepts 16 kHz PCM8, PCM16 and Opus with at most 32,000 decoded bytes per send. |
| VAD and time | receiver.py 1474–1492, 2713–2970 chooses live gate, batch speech clock, capture timeline, replay ring and source map. | Edge scores 512-sample Silero windows, obeys 40/200 ms controls and sends requested scores. Python owns gating and timeline. Batch tracks samples and VAD. |
| STT | runtime.py 655–711, utils/stt/streaming.py 983 onward and receiver.py 1324–1502 select by language, profile, preference, configured models, circuits and capacity. Paths include Soniox, Modulate, Parakeet/window, deferred, held, custom and batch. | Relay delegates. Replay runs Soniox with PCM alignment, keepalive, final words and drain against a stub. Replay also runs Modulate-first and plain Parakeet sessions. Separate connect tests cover legacy Modulate and Parakeet fallbacks on 503. Python owns general selection, capacity and health. |
| Switch | receiver.py 1548–2088 and demand_switch.py serialize failover, exclude failed targets, budget replay, realign speaker and capture epochs and switch on demand. | Replay supports one early Soniox retry on a 500 frame or switch to a pinned local Modulate peer on 429. A Modulate internal error or a closed Parakeet stream can move to Soniox. Replay can skip Modulate during its first 180 s cooldown. With no peer, a 429 ends with stt_failed and 1011. The Soniox watchdog can retire after 14 s without PCM and reopen before the first transcript. One cross-provider switch can preserve the first utterance. Window replay, demand switching, escalation, half-open probes and broader recovery remain in Python. |
| Resume | conversations.py 173–246, 430–548, 1247–1344 restores or creates the recording, checks ownership, renews producer (300 s lease, 120 s renewal), emits session events and processes previous work. Clean batch grace is bounded by quiet, rotation and configured grace (≤120 s). | Batch supports fresh and resumed claims. Relay leaves #30558 in Python. Eligible Dart builds ≥1789 wait 10 s, up to 15 s for closing, with ordered EarlyPackets and release proof. Busy or changed ownership can close 1013. Direct batch does not wait. Browser replay supports one reconnect to a drained recording with zero or one prior segment, checking the lease, encrypted content and diagnostics. It neither owns nor reimplements the batch wait. |
| Controls | receiver.py 2447–2565 dispatches listen_idle_v1, end_checkpoint, image_chunk, onboarding start/skip, suggested_transcript, preview unavailable, speaker_assigned, background_socket_health, client_state, capture_evidence_frame and finalization_reason. | Edge pairs a claim once. Barriers flush first. Replay drains through the End barrier, stores a Redis receipt for 600 s, acknowledges repeats and persists a valid stop reason. The web subset reports mobile batch admission as false, validates partial image chunks, and can roll over once from silence to a fresh recording after End. For a custom web session with no PCM, replay accepts a single suggested utterance. Complete photo uploads, persisted edits, demand, source coverage proofs and onboarding remain in Python. |
| Events and storage | runtime.py 1230–1306 starts status, last conversation, preparation, STT, pusher, loops and ready. transcripts.py 900–1655 projects and persists segments, removals, translations, photos and speaker changes. Archive and pusher own original audio and receipts. | Relay copies events. Batch seals originals and forwards verified receipts. Replay creates a recording, projects private segments after fenced encrypted writes, invalidates Home, maintains the Redis pointer and arms quiet finalization. An owned disk archive supports one uncompressed PCM window with optional frame claims. Pusher, translations, edited segments and cloud delivery still require Python. |
| Limits and usage | contracts.py 182–196 bounds segments (1000), photos (100), audio (10 MiB), pending requests (100), speaker requests (50), image chunks (50, 60 s TTL). runtime.py 794–1076 pings every 10 s, closes idle >90 s with 1001, flushes usage every 60 s and at teardown, checks fair use and refreshes credit (900 s cache). Receive timeout 300 s. | Replay sends text pings, distinguishes a missing first packet from later inactivity, and expires incomplete image groups. Usage stays in Python. The local harness bounds frames to 32,000 bytes and inline transcripts to 256 KiB. |
| End | runtime.py 1440–1618 rechecks owner, drains, flushes, closes, handles quiet/resume or processing, seals rotations and closes pusher. utils/ws_drain.py 249–291 sends 1012 on restart. | Copies peer close or drop. Edge skips tail on policy/deletion, uses 1009 over 65535 bytes, 1011 on edge error, 1013 for unreachable upstream. Local drain sends 1012 to client and 1001 upstream. For the replayed phone source the persisted state at close is in_progress with a waiting_quiet job. Summary processing is downstream. |
| /v4/live-words | live_words.py 268–352, 481–542, 593 onward gates experiment, 16 kHz Opus/PCM16 and three Redis slots. Sends ack and lines, optional end cut, no transcript storage. Provider idle 20 s, client idle 600 s. Replacement 4009, idle 4008, bad frame 1008, failure 1011. | Passes through. No native slot handoff or display stream. |

## Differential checks

From backend-go, with the backend environment installed, run

```sh
for name in claims audio provider fallback; do ../backend/.venv/bin/python cmd/listend/testdata/$name.py; done
scripts/with-redis.sh scripts/with-firestore.sh ../backend/.venv/bin/python cmd/listend/testdata/admission.py demo-listen --record
for name in browser header bootstrap sessions live mobile archive devices resume rollover languages idle empty reopen chunks parakeet dropped terms quiet cost custom multiple timeouts; do
  scripts/with-redis.sh scripts/with-firestore.sh ../backend/.venv/bin/python cmd/listend/testdata/$name.py demo-$name
done
for mode in retry switch recover; do
  scripts/with-redis.sh scripts/with-firestore.sh ../backend/.venv/bin/python cmd/listend/testdata/after.py demo-after-$mode $mode
done
LISTEND_TEST_PYTHON="$PWD/../backend/.venv/bin/python" scripts/with-postgres.sh scripts/with-redis.sh scripts/with-firestore.sh go test -race -count=1 ./cmd/listend ./internal/stream/listen/... ./internal/adapters/listenlive
```

The HTTP parity runner does not upgrade WebSockets. The recorders use
port_goldens snapshots and loopback sockets. TestListenRefusalsThroughPython
compares direct FastAPI observations through the relay and checks Firestore
for changes. Its held-frame phase runs the real receiver with a stub at the
STT buffer. TestLiveAudioMatchesPython compares provider writes after normal
and held Python input. TestSonioxReceiveBoundariesMatchPython checks each
callback and checkpoint. TestSonioxPythonDurableReplay compares stored and
client results separately. None proves a complete paid session.

## Local session replay

Across the recordings, 108 web and ten mobile connections exercise the
native socket through disconnect. TestBrowserSession reads the 35
connections in testdata/live.json. The Python
recorder wraps run_listen_session only to wait for teardown. It runs the
scheduler, receiver and persistence code and redirects provider transports to
local WebSockets. It uses synthetic admin test tokens. The corresponding Go
client signs test JWTs against a local verifier. Authentication failures have
their own matrices in TestBrowserMatchesPython and TestHeaderMatchesPython.
TestWebDevice checks normalization of the optional hash.

The default fixture starts with a synthetic web owner, English phone source, mono
16 kHz PCM16, speech profiles off, enhanced protection, private cloud sync off
and no pusher. The test compares ordered client events and provider messages,
then reads the conversation, recording, Home links, quiet job, recovery
cursor, Redis pointer and checkpoint. It decrypts the transcript, corrections
and Home display. IDs and wall times vary across runs. Tests compare ID links,
word intervals, lease and quiet offsets before replacing those values.
The deletion case compares durable recording fields and frames. Diagnostic
telemetry on deletion, usage counters, ephemeral caches, asynchronous
notifications and processing after the quiet wake are outside this comparison.
The last two connections share an owner and recording. The second uses a new
checkpoint ID and must preserve the initial creation time and quiet job.

TestMobileSession uses header authentication on iOS and Android.
TestLiveLanguages covers automatic and multilingual recognition.
TestSpeechResume retains a previous utterance across reconnect and checks
speaker namespaces. TestRollover checks two End receipts, both recordings,
quiet jobs and the continuation when another frame follows a silent End.
TestIdleSession uses the real Python timeout. TestEmptySession shortens
only the first receive wait, after checking its 300 s default.
TestReopen checks capture wall time separately from the provider sample
clock. TestImageChunks stops before photo description. The recorder suppresses
notification delivery and checks that Plus requests it once. Python connects
to loopback peers only. TestLiveTerms checks which peer receives vocabulary,
including switches, the 100-keyword cut and the next selection during
a Modulate cooldown. The vocabulary fixture has no People or memory terms.

TestFailureAfterSpeech checks a 500 failure and both directions of a
Soniox and Modulate switch after text. Each recorder process starts with
fresh circuits. TestParakeetDrop checks a 1011 provider close followed by
a new Soniox connection. TestMergedSession checks the extended word,
the removed ID and its encrypted receipt. TestCustomSession checks one
suggestion or an empty list with no transcriber and no capture timestamps.
TestLiveTimeouts covers values below 120 s, the special -1, normal durations
and the 14,400 s quiet upper bound.

TestBrowserArchive enables private sync on an owned temporary directory,
with PCM compression off. It checks both encrypted objects, content hashes,
generation links, metadata, frame claims and projection debt. One window
may hold up to 60 s or 4096 frames. Source claims do not authorize deletion.
The fixture has no client custody acknowledgements, split windows, delayed
retries or real cloud writes.

TestSessionTraces separately drives receiver methods around a preexisting
capture. TestBootstrapMatchesPython checks policy inputs from the emulator.
TestConnectFallback checks two legacy connect pairs. TestParakeetSession
enables the Python streaming slot only for the local stub. With Soniox
first, the web route ignores stt_service. The iOS route promotes an eligible
Parakeet peer for either tested capitalization and ignores unknown engines.
Full switch traces
use a local target registry with both providers eligible. No command-line
option, deployment setting or production constructor installs the peers.

Recovery runs seven seconds after startup or on earlier shutdown, before
diagnostics. The fixture has an empty first recovery page. Older pending
and processing conversations still need the Python recovery worker.

TestQuietAfterSession evaluates the existing quiet adapter twice per session.
Both first wakes defer until lease expiry. Speech becomes ready with a
60 s successor. Silence retires on both sides. Go adds a last_failure_code
of record_orphan_repair to the retired job. The test checks that extra
field separately. It stops before worker admission and summary processing.

TestColdSpeechCost and cost.py measure one cold English speech connection
with an empty client control and a drained End. The Go store counted 55
reads and 13 writes. The Python meter counted 49 reads and 10 writes
including two usage writes. The counters cover different helper calls.
Go counts Home invalidation and the privacy marker. These logical counts
exclude fixture reads and do not establish billed cost.

Rollout needs the remaining Python decisions, complete storage and pusher
support, an approved provider and policy snapshot, equivalent usage accounting,
and load and deletion tests. Existing replay permissions are local only.
The browser fixture uses the hourly_usage year/month/id and stale conversation
status/finished_at queries. Each fenced update reads owner and privacy state,
the lease and conversation. Read parity and production capacity are unproven.
