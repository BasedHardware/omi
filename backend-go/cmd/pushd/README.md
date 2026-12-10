# pushd

A Go server for the listen→pusher WebSocket, meant to replace Python `prod-omi-pusher`
(`backend/pusher/main.py`, `backend/routers/pusher.py`). It speaks the full
`/v1/trigger/listen` wire protocol. The session engine is
[`internal/pushd`](../../internal/pushd/README.md).

**`PUSHD_MODE=shadow` is the default and the only mode that starts today.** Every side effect
goes through a port in `ports.go` and `live.go`. Shadow mode's adapter returns fixed settings
and accepts every dispatch without egress; it never touches a live adapter, so a shadow pod
cannot deliver a webhook or write audio. `PUSHD_MODE=live` wires the real adapters and refuses
to start, naming each port that still has none, the same way Python's
`_validate_static_capabilities` refuses a revision that cannot finalize.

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
| Config | Defaults to shadow mode. Live mode needs `FIRESTORE_PROJECT`, `BUCKET_PRIVATE_CLOUD_SYNC` and a 32-byte `ENCRYPTION_SECRET`; the production project accepts only `FIRESTORE_DATABASE_ID=omi-uc1`. Bad values fail at startup. | `TestConfigDefaultsToShadowAndChecksLiveSettings` |
| Mode isolation | Shadow mode never calls a live adapter, whatever it is given. Live mode reads settings once per socket and delivers transcripts, audio, finalization and speaker samples through the live ports. | `TestShadowModeNeverTouchesALiveAdapterAndLiveModeDeliversThroughThem` |
| Live gate | Live mode lists every port without an adapter and refuses to start. Today that is developer settings, the four delivery sinks, finalization and speaker learning. | `TestLiveModeRefusesToStartUntilEveryPortHasAnAdapter` |
| Deleting owner | An owner whose deletion marker forbids access is closed 1008 before any dispatch. An unreadable marker is a settings failure (1011). | `TestADeletingOwnerIsClosedWithPolicyBeforeAnyDispatch` |
| Custody fence | Live custody wires the GCS writer to the Firestore owner fence: a deleting owner never reaches storage. | `TestLiveCustodyFenceStopsADeletingOwnerBeforeStorage` |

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

## Before `live` can start

Each item is one adapter behind a port, plus its test. `integrationfanout` is not reused for
realtime fanout: it delivers a *finalized* conversation revision under a queue guard with
durable receipts, and realtime transcripts and audio have no revision and no receipt. Its
SSRF-safe sender (`internal/adapters/integrations/network.go`) should move to
`internal/platform` and be shared by the delivery adapters below.

1. **Owner settings** (`ownerSource`), **done**:
   [`pushdowner`](../../internal/adapters/pushdowner/README.md) reads
   `private_cloud_sync_enabled` and `data_protection_level` from `users/{uid}` behind the
   `account_deletions/{uid}` marker, in one read-only fenced transaction per socket.
2. **Developer settings** (`developerSource`): the audio-bytes webhook interval from Redis
   (`users:{uid}:developer:webhook*`) and whether an enabled app takes audio bytes
   (`users:{uid}:enabled_plugins`, then the Firestore `apps` count). backend-go has no Redis
   client yet. Measure the reads per socket against Python before ramping.
3. **Transcript delivery** (`transcriptSink` ×2): `trigger_realtime_integrations` (app
   webhooks, proactive notifications, account-deletion gate) and
   `realtime_transcript_webhook` (client segment projection, `uid` query, 1/5/30 s retry,
   no retry on deterministic 4xx, circuit breaker, health and auto-disable, DLQ, `message`
   notification).
4. **Audio delivery** (`audioSink` ×2): `trigger_realtime_audio_bytes`, and
   `send_audio_bytes_developer_webhook` (1 s chunks, `sample_rate`/`uid` query, per-uid
   serialization, same retry and health rules).
5. **Finalization** (`finalizer`): `process_conversation_task`, or a handoff to the Go
   finalization owner in `cmd/workerd` keyed by `finalization_job_id`/`dispatch_generation`.
   The `201` result bytes come from that owner.
6. **Speaker learning** (`speakerLearner`): `run_authorized_person_learning`.
7. **Private-cloud custody.** The window writer (`custodian`) is **done**:
   [`pushdcustody`](../../internal/adapters/pushdcustody/README.md) commits one immutable
   media object and one manifest per window, behind the owner fence, and its receipt encodes
   as a byte-identical `203`. Still to come, in the session engine and binary: buffering
   windows (60 s of audio or of wall time, conversation switch, discontinuity, process
   request, tail), the pod PCM admission budget, sending `203` when `audio_custody=1`, the
   record barrier, record-close v2 (`204`/`206`) and the projection queue that writes the
   legacy chunk index. Until then a live pod must not serve a user with private cloud sync
   on; such sessions are counted in
   `omi_pushd_unported_sessions_total{capability="private_cloud_custody"}`.
8. **Deploy**: Helm chart, image target, Cloud Monitoring scrape, and a preStop hook that
   curls `/__internal/drain`. `terminationGracePeriodSeconds` must cover
   `PUSHD_SHUTDOWN_GRACE + PUSHD_DRAIN_TIMEOUT + PUSHD_FINALIZE_TIMEOUT` (60 s by default).
   Before relying on a 256 MiB pod, cap optional audio per pod and re-measure with
   `PUSHD_SHADOW_AUDIO_APPS` and `PUSHD_SHADOW_WEBHOOK_SECONDS` on.

## Rollout

1. **Shadow load**: deploy one pushd pod in shadow mode with no traffic. Drive it with a
   replay of recorded listen frames (no user audio leaves the cluster) and record CPU, RSS
   and the drop counters at 100, 300 and 600 sockets.
2. **Mirror**: listen tees frames to pushd behind a default-off listen flag, for a named
   cohort. pushd stays in shadow mode. Compare per-session `omi_pushd_dispatch_total` and
   drop counts with Python's for the same sessions.
3. **Canary**: once adapters 1–6 land and `live` starts for sessions without private
   cloud sync, listen routes a cohort's `HOSTED_PUSHER_API_URL` to pushd. Ramp 1% → 10% →
   50% → 100% of eligible sessions. The kill switch is the listen-side route back to Python.
4. **Custody**: after item 7, admit private-cloud sessions and retire the Python pods.

Savings: none until step 3. At step 4 the target is a few pods at 500m CPU / 256 MiB, in
place of the current 35 × 450m / 2 GiB (15.75 vCPU / 70 GiB), to be confirmed by the shadow
load numbers. The Firestore reads saved depend on the settings adapter's caching and are
not claimed here.
