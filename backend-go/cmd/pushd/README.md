# pushd

A Go server for the listen→pusher WebSocket, meant to replace Python `prod-omi-pusher`
(`backend/pusher/main.py`, `backend/routers/pusher.py`). It speaks the full
`/v1/trigger/listen` wire protocol. The session engine is
[`internal/pushd`](../../internal/pushd/README.md).

**This build serves shadow only.** Every side effect goes through a port in `ports.go`. A
port uses its `shadow` adapter, which returns fixed settings and accepts every dispatch
without egress, unless its production adapter is selected (`adapters.go`). `PUSHD_MODE=serve`
refuses to start while any port has no production adapter, naming each one, the same way
Python's `_validate_static_capabilities` refuses a revision that cannot finalize.

| Port | Production adapter | Selected by |
| --- | --- | --- |
| `settingsSource` | [`pushdsettings`](../../internal/adapters/pushdsettings/README.md): Python's Redis keys and Firestore documents, read once per socket | `PUSHD_SETTINGS=live` with `REDIS_DB_HOST`/`REDIS_DB_PORT`/`REDIS_DB_PASSWORD`, `FIRESTORE_PROJECT`, `FIRESTORE_DATABASE_ID` |

## What runs today

| Area | Behavior | Test |
| --- | --- | --- |
| Admission | A bad query gets 403 before the upgrade. A bad sample rate, custody version or timeline version gets 1008 after accept. v2 gets the `202` ack first. A draining pod acks, then closes 1001. Over `PUSHD_MAX_SESSIONS` closes 1013. A settings read failure closes 1011. | `TestListenRefusesBadQueryBeforeUpgradeAndClosesAfterAcceptLikePython`, `TestListenRefusesOverCapacityWith1013`, `TestSettingsFailureClosesWith1011` |
| Dispatch | Transcripts flush every 1 s, in order, to realtime integrations and the transcript webhook concurrently. Optional audio wakes its consumer at once. Speaker samples age 120 s. After the peer closes, the queues keep draining. | `TestFramesReachEverySinkAndQueuesDrainAfterPeerClose` |
| Replies | A close control answers `206 unsupported`. A finalization runs at process scope and may answer `201`. | `TestCloseControlAnswersAndFinalizationRepliesWith201` |
| Failure closes | An invalid frame or a text frame closes 1003. A frame over `PUSHD_MAX_FRAME_BYTES` closes 1009. No frame for `PUSHD_RECEIVE_TIMEOUT` (300 s) closes 1011. | `TestInvalidFrameClosesWith1003`, `TestOversizedFrameClosesWith1009`, `TestSilentUpstreamClosesWith1011AfterReceiveTimeout` |
| Backpressure | A stuck audio consumer evicts the oldest optional audio. Capture keeps reading, and the drain is bounded by `PUSHD_DRAIN_TIMEOUT` plus 5 s. | `TestSlowAudioConsumerNeverStallsCaptureAndDrainIsBounded` |
| Drain | `/ready` turns 503 on drain. `/__internal/drain` accepts only loopback peers. SIGTERM closes open sockets 1012 (uvicorn's restart code) after `PUSHD_SHUTDOWN_GRACE`, drains their queues and waits up to `PUSHD_FINALIZE_TIMEOUT` for finalizations. | `TestShutdownRefusesNewSocketsClosesOpenOnes1012AndWaitsForFinalization`, `TestShutdownReportsAStuckFinalization`, `TestHealthReadyAndLoopbackOnlyDrain`, `TestRunServesUntilSignalThenDrains` |
| Memory | 300 live sockets with audio flowing stay under 256 KiB of heap each, measured with the server and client in one process. | `TestHundredsOfSessionsFitTheMemoryBudget` |
| Config | Defaults to shadow mode with fixed settings. Bad values fail at startup. Live settings need Redis and a Firestore project, and refuse a production database outside `based-hardware`. | `TestConfigDefaultsToShadowAndRefusesServeWithoutAdapters`, `TestLiveSettingsNeedTheirStoresAndRefuseAStrayProductionDatabase` |
| Serve gate | `PUSHD_MODE=serve` needs live settings and is refused while any port lacks a production adapter; the refusal names each. | `TestServeIsRefusedUntilEveryPortHasAProductionAdapter` |
| Settings | Live settings reach the session and are measured (`omi_pushd_settings_reads_total{result}`, `omi_pushd_firestore_reads_total{op}`, `omi_pushd_port_seconds{port="settings"}`). | `TestLiveSettingsAreWiredAndMeasured` |

Metrics are served at `/metrics`. Python's names are in parentheses:
`omi_pushd_active_ws_connections` (`pusher_active_ws_connections`),
`omi_pushd_queue_drops_total` and `omi_pushd_queue_dropped_bytes_total` (same `queue`
labels), `omi_pushd_sessions_total{outcome,reason}`, `omi_pushd_frames_total{opcode}`,
`omi_pushd_dispatch_total{sink,result}`, `omi_pushd_unported_sessions_total{capability}` and
`omi_pushd_finalizations_inflight`. Logs are JSON with closed causes. They never carry uids,
conversation ids or remote text.

Deliberate differences from Python: a protocol error closes the socket at once, where
Python leaves it open until the 30 s drain ends. A text frame closes 1003, where Python
closes 1011. permessage-deflate is declined, and listen's `websockets` client falls back to
uncompressed frames.

## Before `serve` can exist

Each item below is one adapter behind an existing port, plus its test. `integrationfanout`
is not reused for realtime fanout. It delivers a *finalized* conversation revision under a
queue guard with durable receipts. Realtime transcripts and audio have no revision and no
receipt. Its SSRF-safe dialer and Python query encoding now live in
[`internal/platform/safehttp`](../../internal/platform/safehttp/dial.go), shared by the
delivery adapters below.

1. **Settings** (`settingsSource`): done, `pushdsettings`. Python caches none of these
   reads, so neither does pushd: per socket, 1–2 Redis `GET`s, one `SMEMBERS`, one
   Firestore read for `users/{uid}`, and one count query per 30 enabled apps until a hit.
   `omi_pushd_firestore_reads_total` measures it against Python during the mirror step.
2. **Transcript delivery** (`transcriptSink` ×2): `trigger_realtime_integrations` (app
   webhooks, proactive notifications, account-deletion gate) and
   `realtime_transcript_webhook` (client segment projection, `uid` query, 1/5/30 s retry,
   no retry on deterministic 4xx, circuit breaker, health and auto-disable, DLQ, `message`
   notification).
3. **Audio delivery** (`audioSink` ×2): `trigger_realtime_audio_bytes`, and
   `send_audio_bytes_developer_webhook` (1 s chunks, `sample_rate`/`uid` query, per-uid
   serialization, same retry and health rules).
4. **Finalization** (`finalizer`): `process_conversation_task`, or a handoff to the Go
   finalization owner in `cmd/workerd` keyed by `finalization_job_id`/`dispatch_generation`.
   The `201` result bytes come from that owner.
5. **Speaker learning** (`speakerLearner`): `run_authorized_person_learning`.
6. **Private-cloud custody**: the durable PCM window commits, `203` ACKs, the record barrier,
   record-close v2 (`204`/`206`) and the projection queue. This is the largest piece. Until it
   lands, pushd must not serve a user with private cloud sync on. Its sessions are counted in
   `omi_pushd_unported_sessions_total{capability="private_cloud_custody"}`.
7. **Deploy**: Helm chart, image target, Cloud Monitoring scrape, and a preStop hook that
   curls `/__internal/drain`. `terminationGracePeriodSeconds` must cover
   `PUSHD_SHUTDOWN_GRACE + PUSHD_DRAIN_TIMEOUT + PUSHD_FINALIZE_TIMEOUT` (60 s by default).

## Rollout

1. **Shadow load**: deploy one pushd pod in shadow mode with no traffic. Drive it with a
   replay of recorded listen frames (no user audio leaves the cluster) and record CPU, RSS
   and the drop counters at 100, 300 and 600 sockets.
2. **Mirror**: listen tees frames to pushd behind a default-off listen flag, for a named
   cohort. pushd stays in shadow mode. Compare per-session `omi_pushd_dispatch_total` and
   drop counts with Python's for the same sessions.
3. **Canary**: once adapters 1–5 land and `serve` is enabled for sessions without private
   cloud sync, listen routes a cohort's `HOSTED_PUSHER_API_URL` to pushd. Ramp 1% → 10% →
   50% → 100% of eligible sessions. The kill switch is the listen-side route back to Python.
4. **Custody**: after adapter 6, admit private-cloud sessions and retire the Python pods.

Savings: none until step 3. At step 4 the target is a few pods at 500m CPU / 256 MiB, in
place of the current 35 × 450m / 2 GiB (15.75 vCPU / 70 GiB), to be confirmed by the shadow
load numbers. The Firestore reads saved depend on the settings adapter's caching and are
not claimed here.
