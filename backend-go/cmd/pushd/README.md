# pushd

A Go server for the listen→pusher WebSocket, meant to replace Python `prod-omi-pusher`
(`backend/pusher/main.py`, `backend/routers/pusher.py`). It serves the
`/v1/trigger/listen` wire protocol. The session engine is
[`internal/pushd`](../../internal/pushd/README.md).

**Only shadow and mirror can start.** This build refuses `PUSHD_DEV_WEBHOOKS=live`
until the adapter checks delivery before each POST. Since serve requires live developer
webhooks, leave routing on Python.

**Shadow is the default.** Every side effect goes through a port in `ports.go`. A
port uses its `shadow` adapter, which returns fixed settings and accepts every dispatch
without egress, unless its production adapter is selected (`adapters.go`). `PUSHD_MODE=serve`
refuses to start while any port has no production adapter, naming each one, the same way
Python's `_validate_static_capabilities` checks the capabilities of a serving revision.

| Port | Production adapter | Selected by |
| --- | --- | --- |
| `settingsSource` | [`pushdsettings`](../../internal/adapters/pushdsettings/README.md): Python's Redis keys and Firestore documents, read once per socket | `PUSHD_SETTINGS=live` with `REDIS_DB_HOST`/`REDIS_DB_PORT`/`REDIS_DB_PASSWORD`, `FIRESTORE_PROJECT`, `FIRESTORE_DATABASE_ID` |
| `transcriptSink` `transcript_webhook`, `audioSink` `audio_webhook` | [`devwebhook`](../../internal/adapters/devwebhook/README.md): the developer realtime transcript and audio-bytes webhooks, with Python's retries, breaker, Redis health, auto-disable and dead letters. | `PUSHD_DEV_WEBHOOKS=live`, refused at startup until per-POST delivery checks are available |
| `devwebhook.Notifier` | [`pushdfcm`](../../internal/adapters/pushdfcm/README.md): Python's `send_notification`, with firebase_admin's message, retries and token cleanup. Under `PUSHD_FCM=shadow` notifications are counted and not sent. | `PUSHD_FCM=live`, accepted only with live developer webhooks (its only caller); FCM project is `FIRESTORE_PROJECT` |
| `custodian` (opcode `203` windows) | [`pushdcustody`](../../internal/adapters/pushdcustody/README.md): the GCS window writer, behind the [`pushdowner`](../../internal/adapters/pushdowner/README.md) account-deletion and legal-hold fence. The settings read then goes through `pushdowner` first, so a deleting owner is closed 1008, and takes `private_cloud_sync_enabled` and `data_protection_level` from that fenced read. The custody session (`custody_session.go`) drives it with the C1 window buffer and the C2 token store (`record_binding.go`). See item 6 for playback refresh. | `PUSHD_CUSTODY=live` with `BUCKET_PRIVATE_CLOUD_SYNC` and a 32-byte `ENCRYPTION_SECRET`, accepted only with `PUSHD_MODE=serve` and live settings: a shadow pod never writes audio |
| `speakerLearner` (opcode `105`) | Creates an unnamed Cloud Task with a 120 s delay. Backend-sync runs Python learning under the existing ledger claim. | `PUSHD_SPEAKER_LEARNING=shadow` by default. Live requires serve mode, approved backend-sync learning readback and dedicated task bindings. |
| `transcriptSink` `realtime_integrations`, `audioSink` `audio_app` | [`pushdapps`](../../internal/adapters/pushdapps/README.md): backend-sync's private `/internal/pushd/realtime-integrations` and `/internal/pushd/realtime-audio-bytes` routes, where Python runs `trigger_realtime_integrations` and `trigger_realtime_audio_bytes`. Audio batches get one attempt and no retry. | `PUSHD_APP_INTEGRATIONS=live` with `PUSHD_APP_INTEGRATIONS_URL` (the audio route is its sibling on the same host), `PUSHD_APP_INTEGRATIONS_AUDIENCE` and both approvals, accepted only with `PUSHD_MODE=serve` and live settings; backend-sync's `PUSHD_APP_INTEGRATIONS_ENABLED` gates both routes |

## What runs today

| Area | Behavior | Test |
| --- | --- | --- |
| Authenticated mirror | `PUSHD_MODE=mirror` selects shadow adapters, requires a nonblank secret and live settings, and omits the primary trigger path. Only private-cloud sessions enter the digest comparison. | `TestMirrorRequiresSecretAndLiveSettings`, `TestMirrorParity` |
| Shared secret | A configured `PUSHER_SHARED_SECRET` requires a matching `X-Pusher-Secret` header. With no secret, `PUSHER_SHARED_SECRET_REQUIRED` (`1`, `true`, `on`, `yes`) logs a startup error and refuses trigger streams with 403 before upgrade. Otherwise verification stays disabled with a startup warning. | `TestSharedSecretRequired`, `TestMirrorRefusesMissingRequiredSecret`, `TestSharedSecretUnsetAcceptsEveryCaller`, `TestSharedSecretMatchingHeaderUpgrades`, `TestSharedSecretMissingOrWrongHeaderIsRefused403BeforeUpgrade` |
| Admission | A bad query gets 403 before the upgrade. A bad sample rate, custody version or timeline version gets 1008 after accept. v2 gets the `202` ack first. A draining pod acks, then closes 1001. Over `PUSHD_MAX_SESSIONS` closes 1013. A settings read failure closes 1011. | `TestListenRefusesBadQueryBeforeUpgradeAndClosesAfterAcceptLikePython`, `TestListenRefusesOverCapacityWith1013`, `TestSettingsFailureClosesWith1011` |
| Dispatch | Transcripts flush every 1 s, in order, to realtime integrations and the transcript webhook concurrently. Optional audio wakes its consumer at once. Speaker samples age 120 s. After the peer closes, the queues keep draining. | `TestFramesReachEverySinkAndQueuesDrainAfterPeerClose` |
| Replies | An unnegotiated close control answers `206 unsupported`. An external close notice sends no reply. A legacy finalization request answers `201`. | `TestDelayedPlatform104RepliesJobQueuedAndTouchesNothing` |
| Failure closes | Malformed binary frames normally close 1003 after drain. Text messages and array or object close phases raise Python application errors and close 1011. A frame over `PUSHD_MAX_FRAME_BYTES` (default 16 MiB) closes 1009 with an empty reason. `PUSHD_RECEIVE_TIMEOUT` must be positive; no frame for that interval (default 300 s) closes 1011. | `TestInvalidFrameCloseCodesMatchPython`, `TestOversizedFrameClosesWith1009`, `TestSilentUpstreamClosesWith1011AfterReceiveTimeout` |
| Backpressure | A stuck audio consumer evicts the oldest optional audio. Capture keeps reading, and the drain is bounded by `PUSHD_DRAIN_TIMEOUT` plus 5 s. | `TestSlowAudioConsumerNeverStallsCaptureAndDrainIsBounded` |
| Drain | `/ready` turns 503 on drain. `/__internal/drain` accepts only loopback peers; `pushd drain` (the preStop hook) calls it. The hook waits for Python’s 20 s deregistration, uniform 0–180 s restart flags (PUSHER_DRAIN_JITTER_SECONDS), and up to 25 s for acknowledgements. Each socket finishes its next frame before 1012. Without preStop, SIGTERM staggers 1012 restart closes over the last half of `PUSHD_SHUTDOWN_GRACE` (at most 5 s), then drains queues. Zero grace closes immediately. A listener failure runs the same drain and returns the listener error. | `TestPreStopUsesFullPythonWindow`, `TestPreStopClosesBetweenFrames`, `TestPreStopWaitsForJitterAndAcknowledgement`, `TestShutdownClosesOpenSocketsWith1012`, `TestHealthReadyAndLoopbackOnlyDrain`, `TestRunServesUntilSignalThenDrains`, `TestListenerErrorStillDrainsOpenSocketsAndKeepsTheError` |
| Memory | 300 live sockets with audio flowing stay under 256 KiB of heap each, measured with the server and client in one process. `PUSHD_MODE=serve` refuses to start when `PUSHD_MAX_SESSIONS` × per-socket buffer allowance (20 MiB with live custody, plus 8 MiB with live audio apps or audio webhook) exceeds `PUSHD_POD_MEMORY_LIMIT_BYTES` (the container limit through the downward API; default 512 MiB) less 128 MiB. This check excludes inbound messages. See the [serve blockers](#blockers-before-routing-any-connection). Shadow never applies it. | `TestHundredsOfSessionsFitTheMemoryBudget`, `TestServeMemoryBudgetRefusesSessionsThePodCannotHold`, `TestServeMemoryBudgetReadsThePodLimitAndNeverRefusesShadow` |
| Config | Defaults to shadow mode with fixed settings. Bad values fail at startup. Live settings need Redis and a Firestore project, and refuse a production database outside `based-hardware`. | `TestConfigDefaultsToShadowAndRefusesServeWithoutAdapters`, `TestLiveSettingsNeedTheirStoresAndRefuseAStrayProductionDatabase` |
| Serve gate | `PUSHD_MODE=serve` needs live settings, live developer webhooks, live FCM, live app integrations, live speaker learning and live custody, and is currently refused by the live webhook guard. Live webhooks and live custody are refused in shadow mode; live custody needs its bucket and key. | `TestServeRequiresLiveAdaptersAndSufficientMemory`, `TestLiveSettingsNeedTheirStoresAndRefuseAStrayProductionDatabase`, `TestLiveCustodyNeedsServeLiveSettingsABucketAndAKey` |
| Live adapters | Live settings and developer webhooks are wired to their ports and measured: `omi_pushd_settings_reads_total{result}`, `omi_pushd_firestore_reads_total{op}`, `omi_pushd_dev_webhook_deliveries_total{webhook,outcome}`, `omi_pushd_dev_webhook_attempts_total{webhook,result}`, `omi_pushd_port_seconds{port,result}`. | `TestLiveAdaptersAreWiredAndMeasured` |
| Python webhook settings parity | Opt-in CPython 3.11 helpers write the Redis setting, then pushd reads it, buffers and queues a full audio batch, delivers it, auto-disables at the seeded health threshold, and Python reads back disabled. Uses real Redis and Firestore; skips by default. | `TestPythonWrittenAudioSettingsReachSessionAndAutoDisable` |
| Live FCM | Notifications read the owner's tokens behind the deletion fence, post to the project's `messages:send` and are counted: `omi_pushd_fcm_notifications_total{outcome}`, `omi_pushd_fcm_device_sends_total{code}`. | `TestLiveFCMIsWiredAndMeasured` |
| Shadow custody | Without `PUSHD_CUSTODY=live` the custody port is nil: a shadow pod never writes audio. | `TestShadowSinksNeverWriteCustody` |
| Deleting owner | With live custody the settings read goes through the owner fence once per socket and takes its custody switches. An owner whose deletion marker forbids access is closed 1008 before any other read or dispatch; an unreadable marker is a settings failure (1011). | `TestFencedSettingsReadTheOwnerOnceAndTakeItsCustodySwitches`, `TestADeletingOwnerIsClosedWithPolicyBeforeAnyDispatch` |
| Custody fence | The GCS writer is wired to the Firestore owner fence: a deleting owner never reaches storage. | `TestLiveCustodyFenceStopsADeletingOwnerBeforeStorage` |
| Custody session (C3) | A private-cloud socket registers its producer token before buffering a byte of its conversation (row 1). It commits the open window on 103, on a 104 before any legacy reply, and at the tail. An unknown storage outcome is never rerun: the socket latches, holds the token and closes 1011 (row 5). An owner fence refusal closes 1011 and leaves tokens to the deletion executor. A tombstoned conversation drops its later windows. A lost begin or clear response keeps the exact candidate (row 11). With the lease serving, frames renew at most every half lease, and a failed renewal holds the window; with the lease off, nothing renews. `audio_custody=1` gets a `203` for each committed window, only after its commit. Negotiated v3 sends `204` after any timeline ack. Only sealed windows (`pushd.SealedWindow`) reach the writer: a window that fails its seal is refused and its recording marked failed. Each committed window's conversation owes one projection debt marker (`projectionDebt.Mark`). The marker must persist before `203`. Without ACKs, writes coalesce per flush. On failure the retained drain retries with backoff before clearing the producer or sealing. A late frame on a pre-policy record (Python's `admission_fallback`, unported) is refused fail-closed before any token or recovery write and counted in `omi_pushd_custody_recovery_refused_total` (D4). Runs on the C1 `WindowBuffer` and the C2 `pushdrecord` store (`record_binding.go`), which reads its lease, seal, ledger and stage settings from Python's environment names and its producer identity from `/proc`. | `TestCustodyRegistersTheTokenBeforeBufferingAndReleasesItAtClose`, `TestFailedBeginMarksTheRecordingFailedAndHoldsTheCandidate`, `TestUnknownCommitOutcomeIsNeverRerunHoldsTheTokenAndCloses1011`, `TestProcessCloseCommitsTheWindowBeforeTheLegacyReply`, `TestOwnerFenceLatchesTheSocketWithoutTouchingTokens`, `TestDeletedConversationDropsItsLaterWindows`, `TestLostTokenResponsesKeepTheExactCandidate`, `TestIdleSocketResumesAfterLeaseLapse`, `TestServingRenewalFailureHoldsTheWindow`, `TestAudioCustodyOptInReceivesEachReceipt`, `TestNoAudioCustodyAckWithoutTheOptIn`, `TestCommittedWindowsOweProjectionDebtUntilMarked`, `TestProjectionDebtPrecedesCustodyAck`, `TestProjectionDebtFailureWithholdsAckAndProducerRelease`, `TestAWindowThatFailsItsSealNeverReachesTheWriter`, `TestRecordStoreRefusesWithoutAProducerIdentity`, `TestEmulatorRecoveryRefusedFailsClosedBeforeAnyCustodyWrite` |
| Custody interruptions | Commit outcome unknown: committed once, never rerun, no `203`, token held, 1011. A commit still running after 30 s is cut off and is such an outcome, unless the object just written proves to belong to a deleted conversation or owner. That last check (5 s) and the erase (10 s) run outside the 30 s, and the window then counts as deleted or fenced. Peer gone after commit: one commit, the debt still marked, then the exact token cleared and sealed. SIGTERM mid-commit: 1012, nothing released while the call is outstanding, then marked, cleared and sealed within the drain grace, never abandoned. Reconnect mid-conversation: each socket its own token and custody root; each clears only its own token, and a seal that finds the other producer pending is retried (fakes, and the real token store on the emulator). | `TestInterruptionCommitOutcomeUnknown`, `TestStalledCommitTimesOutAsAnUnknownOutcome`, `TestInterruptionPeerGoneAfterCommit`, `TestInterruptionSIGTERMMidCommit`, `TestInterruptionReconnectMidConversation`, `TestEmulatorReconnectMidConversationReleasesEachExactToken` |
| Custody drains | A closed socket's exact-token clears and seals run at process scope, up to 64 retained (`PUSHER_MAX_CLOSED_RECORD_DRAINS`), retried with Python's backoff; `producer_pending` retires after 6. Past the cap, the settled socket's tokens are abandoned instead. On SIGTERM, drains get `PUSHD_CUSTODY_DRAIN_GRACE` (30 s), then are cancelled, and only a socket whose calls have all returned is abandoned (4 at once, 256 queued, 60 s queue deadline); one still inside a call keeps its token held (row 9). | `TestShutdownAbandonsOnlyDrainsWhoseCallsReturned`, `TestShutdownWithUnknownStorageOutcome`, `TestDrainRegistryAbandonsWhatItCannotRetain` |
| Custody harness | On the integrated C1 buffer, C2 store, owner fence and writer: heap per private-cloud socket with a 59 s 16 kHz window open while 64 drains are retained; 12 fence reads per committed window with regional routing off on the emulator (`omi_pushd_firestore_reads_total{op="custody_<kind>"}`, the owner's ceiling), with C2's token reads metered apart (`custody_token_<kind>`); release and settled abandon on real rows. | `TestPrivateCloudCustodyMemoryHarness`, `TestIntegratedCustodyReadsPerWindowAndRelease` |
| Custody gates | `PUSHD_CUSTODY=live` refuses to start until `RECORD_PRODUCER_PROOF_COVERAGE=pusher,pushd`, so record seal repair lists pushd pods before a pushd producer token can exist (custody C0, SCA-8598 rev 5; the key is set only after C0 SERVING, its 24 h readback and the permanent floor). It refuses `LIVE_PRIVACY_LEASE=serve` and reads the existing Python framing, compression, record-close and PCM admission settings. Regional raw-live requires both `PUSHD_REGIONAL_RAW_LIVE=on` (default off) and `AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED=true`, with a distinct `BUCKET_AUDIO_CANONICAL_REGIONAL`. | `TestRegionalRawLiveOptInLiftsOnlyItsOwnGate`, `TestLiveCustodyIsRefusedUntilProducerProofCoversPushd`, `TestLiveCustodyRefusesPythonCustodyFlagsItDoesNotPort` |

Serve mode requires [authenticated scrapes](#blockers-before-routing-any-connection).
Shadow and mirror allow unauthenticated scrapes when the variable is unset.
`TestPythonMetricsRoute` checks eleven FastAPI responses including status, media
type and error JSON. The process series differ. Python’s names are in parentheses.
`omi_pushd_active_ws_connections` (`pusher_active_ws_connections`),
`omi_pushd_queue_drops_total` and `omi_pushd_queue_dropped_bytes_total` (same `queue`
labels), `omi_pushd_sessions_total{outcome,reason}`, `omi_pushd_frames_total{opcode}`,
`omi_pushd_dispatch_total{sink,result}`, `omi_pushd_unported_sessions_total{capability}` and
`omi_pushd_finalization_requests_total{route,byok}`. Logs are JSON with closed causes. They never carry uids,
conversation ids or remote text.

The server declines permessage-deflate, and listen's `websockets` client falls back to
uncompressed frames. Close scans bound marker attempts at 1.25 s. A marker required for a 203 has 30 s.
`TestPythonMarkerAttempt` compares the deadline and the committed Firestore fields.

## Replay the HTTP routes

From `backend-go/`, run `PYTHONPATH=.:../backend ../backend/.venv/bin/python -B tools/replay/pusher.py`
after backend setup and with the Go modules cached. Add `--python-only` to inspect
the reference trace. Both runs include a deliberate retry-state mismatch to
check that the comparison detects it.

The [ordered requests](testdata/routes.json) exercise readiness, rejected and
repeated drains, and liveness. The runner compares HTTP status, media type, body bytes, length and
drain state after each request. It loads just the Python route definitions
with an isolated readiness gate, and calls Go's router with `httptest`.
This covers neither service startup and middleware nor WebSocket delivery.

## Trigger replay and limits

Run from `backend-go` with the backend Python 3.11 environment. The HTTP recorder
uses the real Python handlers and an isolated readiness gate. The frame recorder
uses the port_goldens network guard, FastAPI router, HTTP metrics middleware,
Redis and Firestore emulator. Each frame is zlib-compressed then base64 encoded.
The terminator in most sequences is an intentionally invalid binary frame, so both
peers return an observable close. The strict secret setting is enabled. `TestPythonSocketSettings` compares 17 Redis and Firestore combinations including three pages of app IDs. The 119 socket sequences include 45 private captures. They compare destination bucket, upload order, decrypted digests, metadata, object names, sizes, generations, producer session counts, abandonment, debt, revision, admission and seal fields. The 257-segment case keeps the socket and developer webhook active. The backend-sync app route caps requests at 256 segments, so the app adapter refuses that delivery without splitting the event. The socket replay compares arguments at the dispatch boundary. Two adapter replays extend that check.

* `TestPythonDeliveries` checks developer webhook requests, retry keys, chunk digests,
  notification arguments, Redis health, disablement and dead letters. The recorder
  resolves the synthetic targets to loopback. Retry delays are zero on both sides.
* `TestPythonIntegrationHandoff` checks Go requests against Python backend-sync inputs
  and replays the resulting HTTP receipts, including duplicates. The recorder substitutes
  OIDC and the outbound notification transport, runs the direct pusher functions and
  backend-sync routes, and compares HTTP deliveries, Redis health and pub/sub events,
  notifications and decrypted chat fields. It also reads the sync request owner and effect
  claims. Sync assigns deterministic message IDs and adds the conversation to
  `memories_id` where direct Python leaves an empty list. Both links are recorded separately.
  The difference is in Python’s `utils/app_integrations.py` and belongs to the sync owner.
  The 20 cases include eight proactive responses. The recorder checks model prompts,
  simultaneous ordinary and proactive notifications, empty and invalid payloads,
  oversized prompts, short output, per-app throttling and the shared daily budget.
  It substitutes the Firebase identity lookup and model output. App HTTP uses loopback.
  Five messages in four cases have different conversation links. The other sixteen
  cases match all shared effects. Thirteen duplicate requests add no effects.

```sh
PYTHONPATH=.:../backend ../backend/.venv/bin/python tools/replay/pusher.py --record
scripts/with-redis.sh scripts/with-firestore.sh env PYTHONPATH=.:../backend ../backend/.venv/bin/python cmd/pushd/testdata/record.py
export PYTHON311=$PWD/../backend/.venv/bin/python
export OMI_DEVWEBHOOK_PYTHON_REDIS_PARITY=1 PUSHDRECORD_TEST_PYTHON=$PYTHON311 PUSHDPROJECTION_TEST_PYTHON=$PYTHON311
scripts/with-postgres.sh scripts/with-redis.sh scripts/with-firestore.sh go test -count=1 -race ./cmd/pushd ./internal/pushd ./internal/adapters/pushd... ./internal/adapters/devwebhook
```

| Message or effect | Python | Go | Evidence and limits |
| --- | --- | --- | --- |
| Health, readiness, drain | `pusher/main.py`, `ws_drain.py` | Loopback preStop, 20 s deregistration, independent uniform offsets, next-frame close, 25 s ack budget | `TestPusherRouteReplay` compares 12 steps. `TestPreStopUsesFullPythonWindow` controls the clock. |
| Trigger admission, 100 heartbeat | FastAPI binds uid, rate, client kind, timeline, custody and close versions | Query validation, secret check, sample-rate and version policy, heartbeat, 1012 restart | `TestPythonFrames` covers the strict mode, rejected upgrades, malformed bodies, binary and text closes and a drain flag. |
| 101 PCM, 202 timeline | Timeline v2 trims overlaps, drops duplicates. Optional bytes go to audio apps then developer webhooks. | Same queues, raw bytes to backend-sync and webhook | Replay compares ordered batch digests, sample rates and ack JSON under v1 and v2. |
| 102 transcript, 103 conversation | Realtime integrations and developer webhook run concurrently. The transcript memory id only routes that item. | Backend-sync owns app eligibility, webhook delivery, proactive processing and messages. Go owns developer delivery, breaker, health, dead letters and auto-disable. | Replay compares both sink streams and oldest eviction. `TestPythonTranscriptCadence` checks the next flush after a slow delivery. `TestPythonWrittenAudioSettingsReachSessionAndAutoDisable` exercises Redis readback. The separate backend-sync replay includes app calls, chats, Redis and publish outcomes. |
| 104 finalization, 201 result | External route signals close. Legacy route claims a durable job or refuses missing coordinates. | Read-only status for delayed legacy requests. Python retains durable execution. | Replay covers missing coordinates, malformed key envelopes and 15 emulator jobs including external, missing, terminal, blocked, stale v1/v2, leased and owned elsewhere. Server update times must stay unchanged. |
| 104 prepare, abort, commit, 204 capability, 206 result | Negotiated v3 tracks request id, byte watermark, producer and terminal choice. | Live custody uses Python’s existing opt-in cohort. The watermark includes duplicate bytes. A pending close gets a one-second scan while the socket stays open. Negotiated requests wait for a terminal choice until disconnect. A prepared disconnect holds the exact token for repair. | `TestPythonFrames` compares 204, 206, reply ordering, active tokens, abandonment, admission, seal and debt. A replayed prepare after commit returns the original watermark without starting another producer (`TestEmulatorPrepareReplayAfterSeal`). Five cases inspect the producer and seal before disconnect. `TestCloseNotifyMatchesPython` checks cohort selection. |
| 105 speaker | Age check, flush at disconnect, authorized learning | Delayed Cloud Task to backend-sync | Replay compares identifiers, task envelopes, Python authorization and ledger transitions, with extraction stubbed. Dispatch timing differs. |
| Private audio, 203 receipt | Producer barrier, window commit, media and manifest, ACK, chunk projection, debt and close repair | Fenced token and storage adapters, durable marker before ACK, retained drain and seal | Window and receipt fixtures in internal/pushd, Firestore tests in pushdrecord and pushdprojection. Private socket replay pins the source root and GCS generations and compares full 203 receipts. Five cases also compare every Firestore route field and document ID for regional media, framed media, a zero percent cohort, standard protection and a failed upload. The Python recorder stubs derived chunk uploads and declines optional playback scheduling. It retains the SDK, PCM readback and Firestore transactions. |
| Published audio | Successful refresh requests voice and identity retries | Seal observation or bounded readback requests a coalesced retry | `TestSealWakesLearningOnlyWithPublishedAudio` and `TestLearningSeesProjectionPublishedAfterSeal` replay Python’s saved audio list and wake decisions. The short test substitutes discovery. `TestPythonRepairsGoCapture` runs Python rebuild on the exact encrypted Go objects and sealed emulator rows. It compares the complete stored files for a gap, a regional capture and an empty capture with Python’s, then observes the two learning retries. |
| FCM | Developer reply and auto-disable notifications, plaintext, collapse tags, per-device retries, cleanup | pushdfcm, owner-fenced cleanup. No invalidation analytics. | `TestPythonTokenCleanup` compares 15 documents at the grace boundary, then checks the deletion fence. pushdfcm compares 20 SDK batches and stored token outcomes, including 58 loopback sends. |

### Metrics and rollout dependencies

* The frame replay checks deltas of `omi_pusher_http_requests_total`,
  `omi_pusher_trigger_auth_total`, `pusher_socket_frames_total`,
  `pusher_socket_closed_total` and `pusher_queue_{drops,dropped_bytes}_total`.
  It also checks `omi_journey_{accepted_total,terminal_total,failure_reason_total}`
  for `pusher_session` and observation counts for `omi_journey_latency_seconds` and
  `omi_pusher_http_response_seconds`. Operational routes do not count as upgrades.
  Go also exposes
  `omi_pusher_http_response_seconds`, `pusher_active_ws_connections`, `pusher_ready`,
  `pusher_drain_in_progress`, `omi_pusher_projection_debt_total`,
  `omi_pusher_record_seal_refused_total` and `omi_live_audio_unreceipted_sessions_total`.
  The `pusher_receive_work_{duration_seconds,stalls_total,stalled_handlers}` series
  cover record begin, custody commit and queue drain. `TestReceiveStallCountedOnce`
  checks the 300 s crossing. Python also times projection enqueue, inline finish
  and drain readback, upload and refresh.
* Python-only paths still own `omi_pusher_audio_file_{projection,full_discovery}_total`,
  `omi_pusher_close_refresh_retries_total`, `pusher_private_cloud_upload_drops_total`,
  `pusher_silent_run_flushes_skipped_total`, `pusher_reconcile_lists_skipped_total`,
  `omi_pusher_storage_pcm_errors_total`, `omi_audio_custody_backpressure_total`,
  `omi_audio_timeline_chunks_written_total`, `omi_fallback_total` and
  `omi_queue_rows_total{queue="record_projection_rebuild"}`.
  Python's background tasks report `omi_executor_{task_active,task_queued,max_workers}`.
  A successful media receipt says nothing about completed playback chunks.
  Keep chunk and refresh alerts on the Python projection workers.
* `TestPythonCloseAdmission` replays five snapshots of
  `omi_pusher_record_close_{abandoned_total,abandoned_outstanding,outstanding_refusals_total,refusals_total}`.
  The recorder shortens Python’s 30 s deadline to 250 ms for blocked executor calls.
  Go uses virtual time and the original deadline. Both admit four active calls and
  twelve outstanding with Python’s default sixteen workers. Go waits for a late
  store call to return before retrying that socket or abandoning its producer.
  `TestCloseCapacityLeavesProducerHeld` checks the token and seal on the emulator.
* Both paths expose `omi_pusher_storage_pcm_{inflight_bytes,budget_limit_bytes,refusals_total}`,
  `omi_pusher_record_barrier_failures_total` and
  `omi_audio_custody_{commits_total,failures_total,would_drop_total,last_risk_timestamp_seconds}`.
  The replay compares receipts, tail refusals and unreceipted sessions. Go updates failure
  counters at the storage port and has no queued chunk projection stage.
* The socket replay checks `omi_audio_timeline_replay_conflicts_total` against
  regular and gapped windows. Both engines also expose `omi_audio_pcm_storage_total`,
  `omi_audio_pcm_storage_{input_bytes,saved_bytes}_total` and
  `omi_audio_pcm_storage_{seconds,stage_seconds,stage_timeout_overshoot_seconds}`.
  `TestPythonPCMStorage` compares seven Python decisions and their output hashes.
  The recorder uses a 5 s budget for bitexact FFmpeg comparisons and an expired
  deadline for fallback. The 60 s boundary replay disables compression to separate
  window cuts from codec timing. Production gives both children 400 ms together.
  Provide FFmpeg in the runtime for equivalent compression. Missing binaries keep PCM.
  The Listen connector owns `pusher_circuit_breaker_state`. Python retains
  `listen_finalization_retries_total` and the capture and conversation finalization
  journey terminal events. It also owns STT cohort refresh and Pinecone mutation shutdown.
  The durable path skips the legacy batch digest ledger in `routers/pusher.py:1003`.
  Both engines treat an overlap outside the open window as unverified in this mode.
* Before any traffic, size the termination budget for up to 230 s in the hook
  plus SIGTERM and worker cleanup.
  The load balancer must retain removed connections across that window.
  Keep Python projection repair and backend-sync available. Neither a shutdown nor
  an exhausted readback schedule guarantees a retry after a later repair. The three
  waits are sequential (15, 60 and 180 seconds), with at most 128 concurrent observers.
  No new index is needed
  for seal readback. Each check reads the deletion marker, tombstone and recording,
  up to nine additional reads without transaction retries.

## Production adapters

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
2. **Developer webhooks** (`transcript_webhook`, `audio_webhook`): done, `devwebhook`.
   Its push notifications (`message` replies and auto-disable) go through `pushdfcm`
   (`send_notification`). See the DESIGN notes below for their writes.
3. **Realtime app integrations** (`realtime_integrations`): pushd sends transcript
   batches to backend-sync's dedicated OIDC route. Python retains app lookup, signed
   webhook delivery, health, usage, proactive processing and accepted message effects.
   Redis request tokens suppress duplicate work, refresh while accepted work runs, and
   fence processor effects; account deletion is freshly checked before processing and
   user-visible writes. A disconnected Go caller does not cancel accepted Python work.
   The route is disabled by default and contributes no traffic until both the backend-sync
   route gate and `PUSHD_APP_INTEGRATIONS=live` are enabled. Production identity and
   backend-sync headroom readbacks remain activation gates: the 24-hour peak concurrency
   must stay at or below 50% of measured free backend-sync capacity before approval
   (`ruling: R-20261215-01`). **Audio-bytes apps** (`audio_app`): done under the same gates. pushd posts
   each batched item's raw PCM to backend-sync's `/internal/pushd/realtime-audio-bytes`
   (owner and sample rate in headers) once, without retry; the route answers 202 and runs
   `trigger_realtime_audio_bytes` in a bounded background slot, so app lookup, delivery,
   breaker and health stay in Python.
4. **Finalization** (opcode `104`): Python retains the live-capture job. pushd
   counts external close notices and performs no job read for them. Delayed legacy
   requests with coordinates read the deletion marker and job in one transaction
   in live mode. Python also reads the job and normally the marker. Missing coordinates
   get `durable_job_required`. Actionable jobs, read errors and shadow requests
   retain the nonterminal `job_queued` fallback. Live job reads time out after 2 s.
   Custody applies the recording-close action before any legacy reply. See the [rollout and rollback order](../../../backend/docs/listen_pusher_pipeline/changes/2026-12-11-pushd-external-finalization.md).
5. **Speaker learning** (`speakerLearner`): shadow counts requests. Only the live port schedules unnamed tasks.
   A successful seal calls `pushdlearn.Tasks.ProjectionApplied` when the transaction sees
   published audio on an open recording. A debt marker alone never wakes learning.
   `TestSealWakesLearningOnlyWithPublishedAudio` covers this distinction. Rebuilds that
   first publish audio after seal are checked after successive waits of 15, 60 and 180 seconds.
   These are Python’s close refresh retry delays. A pod tracks at most 128 observations,
   cancels them on shutdown and releases the custody slot before waiting. A later or
   missed publication needs a wake from the rebuild committer. Backend-sync owns the execution and the ledger
   claim. See the [speaker learning contract](../../../backend/docs/listen_pusher_pipeline/speakers.md#pushd-speaker-learning).
6. **Private-cloud custody**: the window writer (`custodian`) is done:
   [`pushdcustody`](../../internal/adapters/pushdcustody/README.md) commits one immutable
   media object and one manifest per window, behind the
   [`pushdowner`](../../internal/adapters/pushdowner/README.md) fence (deletion marker,
   legal-hold gate, conversation tombstone), and its receipt encodes as a byte-identical
   `203`. With live custody the owner fence uses 2 Firestore reads per socket (marker and
   `users/{uid}`, including the protection level) and 12 per window, measured on the
   emulator: the marker, legal-hold gate and tombstone before and after each of the two
   objects. Regional routing adds four reads per reservation and four per regional
   publication attempt (the same authorities plus the route). The C2 token transactions add about 9 reads per conversation. The C3 custody
   session and drain registry run on the C1 window buffer and the C2 `pushdrecord` store,
   and refuse unported recovery fail-closed (D4); C1's buffer returns windows sealed by
   lane L1's `pushd.Seal`, and committed conversations are marked as projection debt through
   lane L3's `pushdprojection.Debt` (1 owner-fence read per committed window, metered as
   `custody_debt_<kind>`; Python reads nothing there, and a deleting owner gets no marker).
   **D1 (SCA-8610, `event:ev-4c0b5dbe22b316fea262`).** David Zhang ratified this
   behavior on 2026-12-15 at 22:13 UTC. pushd writes a projection debt marker to Firestore.
   The existing `record_projection_rebuild` CronJob runs every minute, and playback can
   refresh the projection on demand. pushd runs no in-process playback coordinator and
   does no per-flush `chunks/` projection. `unported()` is now empty. The live adapter,
   custody and memory checks still apply. Record-close v3
   (`204`/`206`) requires `PUSHER_RECORD_CLOSE_NOTIFY_ENABLED`, a matching
   `_SERVE_PERCENT` or `_SERVE_UID_SHA256S` cohort (default 100 percent), and durable outbox.
   `PUSHER_STORAGE_PCM_BUDGET_MB` enables process-wide storage admission at 27 MiB and above.
   A quarter is reserved for socket tails. Live refusals hold intake and retry the original window
   after 50 ms. A refused tail retains the producer and sends no receipt.
   An unresolved storage write also requests a repair scan and closes 1011, even if
   a malformed frame initiated the final flush.
   `TestPythonPCMAdmission` checks the Python limits and usage transitions.
   `TestLiveAdmissionRetriesOriginalWindow` checks resumption with the emulator. A pod without every custody port (a shadow pod) never
   builds a custody session; `get_user_private_cloud_sync_enabled` defaults to **true** for a
   user without the field, so most users have it on. Such sessions are counted in
   `omi_pushd_unported_sessions_total{capability="private_cloud_custody"}`.
7. **Deploy**: done for the shadow steps. The workerd image carries `/pushd`; the chart is
   [`deploy/pushd`](../../deploy/pushd/README.md) (off by default; enabled, zero replicas, no
   Service, shadow mode, PodMonitoring on `/metrics`, preStop `/pushd drain`). Not done: the
   release workflow entry that installs it, and the listen-side mirror and activation of the gated route.

## DESIGN: developer webhook delivery (`devwebhook`)

The adapter tests exercise realtime transcript and audio-bytes webhooks directly.
The startup guard keeps this adapter offline in every mode.

- **Go adapter reads, per delivery**: Redis `GET` of the toggle, and
  when on, `GET` of the URL setting. No Firestore.
- **Writes** (all Redis, all Python's existing keys and shapes; no new key):
  `dev_webhook_health:{uid}:{type}` — `HSET`+`EXPIRE 7d` on success, the unchanged
  `_DEV_RECORD_FAILURE_LUA` via `EVAL` on failure; `users:{uid}:developer:webhook_status:{type}`
  — `SET false` once, at the 100th consecutive failure; `dev_webhook_dlq:{uid}` —
  `LPUSH`/`LTRIM 0 99`/`EXPIRE 7d` of Python's JSON entry, which holds the URL and the
  transcript payload (audio entries hold none), after the last retry fails.
- **External effects**: one HTTP POST per transcript batch (1 s cadence) or per second of
  audio, plus up to 3 retries at 1/5/30 s; the same receivers Python posts to today. Moving a
  user from Python to pushd moves the delivery; it never doubles it, because live delivery
  is refused in shadow mode.
- **Cost per unit**: per delivered transcript batch, 2 Redis reads and 2 Redis writes; per
  failed one, 2 reads, 1 `EVAL` and 3 DLQ writes. No Firestore reads or writes. Egress is the
  payload Python already sends. Production number that proves it: the per-session
  `omi_pushd_dev_webhook_attempts_total` against Python's delivery logs for the same cohort
  at canary, before any ramp.
- **Implicit state**: the circuit breaker (`safehttp.Breakers`) and the per-uid audio lock
  are process-local, as in Python, so two pods (or a Python pod and a pushd pod during a
  ramp) each count their own breaker and may post one user's audio concurrently; safe because
  Python already runs 35 independent pods with the same property. Health counting is atomic in
  Redis (the Lua script), so pods share one failure count and one disable transition. The
  Idempotency-Key is per delivery, not durable: a pod that dies mid-retry loses the delivery,
  as Python's does. No write is fenced by the account deletion marker — the same as Python;
  the DLQ entry expires in 7 days and the health hash in 7 days.
- **Rollback**: route the cohort back to Python at listen (the canary kill switch). Setting
  `PUSHD_DEV_WEBHOOKS=shadow` makes `serve` refuse to start. Nothing pushd writes needs
  cleanup: every key is Python's, with Python's TTLs.

## DESIGN: push notifications (`pushdfcm`)

Scope: `send_notification(uid, title, body)` raised by the developer webhooks, only when
`PUSHD_FCM=live`, which needs `PUSHD_DEV_WEBHOOKS=live` and therefore `PUSHD_MODE=serve`.
Shadow mode sends no notifications.

- **Reads, per notification** (Python reads the same, uncached): one fenced Firestore
  transaction with the `account_deletions/{uid}` marker, one projected page of
  `users/{uid}/fcm_tokens` (one read per token document, at least one), and `users/{uid}`
  for the legacy token. Python reads the marker, streams the subcollection and reads the
  profile separately.
- **Writes**: only when FCM reports a token gone (`NOT_FOUND`): one fenced transaction that
  re-reads the marker and the token page and deletes the owner's matching
  `users/{uid}/fcm_tokens/*` documents. Python deletes the same documents, plus any other
  account's document with the same token; pushd never writes outside the owner.
- **External effects**: one FCM `messages:send` per device token, with firebase_admin's
  message (notification, Android collapse key and tag, APNs collapse id, webpush headers and
  icon). Retries at most 4 on 500/503 (or 413/429/503 with `Retry-After`) and one each on
  dial failure and disconnect before headers. Moving a user from Python to pushd moves the notification; live FCM is
  refused in shadow mode, so it is never doubled.
- **Access**: FCM authenticates with the pod's application-default identity. The chart's
  only identity today is the read-only Firestore service account (`firestoreServiceAccount`),
  which cannot send messages or delete token documents. Before `PUSHD_FCM=live`, pushd needs
  an identity with FCM send (`roles/firebasecloudmessaging.admin` or a custom role with
  `cloudmessaging.messages.create`) and Firestore write on `users/*/fcm_tokens`, in the
  Firebase project named by `FIRESTORE_PROJECT`. That is an IAM change for David to
  approve. The chart renders `PUSHD_FCM` only in serve mode. Mirror reads live settings
  with app integrations off, FCM in shadow and speaker learning in shadow.
  `TestMirrorKeepsDeliveryAdaptersDark` checks these defaults and rejects live overrides.
- **Image**: set `PUSHD_FCM=live` only on an image built from a commit that contains #30743
  (`c982ea0fc0d9d897274eed455fd4f6b51af5aa17`). An older one deletes a token registered
  moments ago when FCM does not know it yet.
- **Cost per unit**: per notification, about 3 Firestore reads plus one per token, and one
  FCM call per token (FCM is free). Notifications come only from developer-webhook `message`
  replies longer than 5 characters and the one-time auto-disable notice, so the volume is
  that of Python's same path. Production number that proves it:
  `omi_pushd_fcm_notifications_total`, `omi_pushd_firestore_reads_total{op=~"fcm_.*"}` and
  `omi_pushd_firestore_writes_total` against Python's
  `send_notification` log lines for the canary cohort.
- **Implicit state**: none in process. The token list is read per call, as Python does. The
  deletion marker fences both the read and the cleanup, so a deleting account gets no push
  and no token write.
- **Rollback**: route the cohort back to Python at listen. `PUSHD_FCM=shadow` makes `serve`
  refuse to start. A removed token was already rejected by FCM; the app registers a fresh one
  on next launch, as it does after Python's cleanup.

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

## Socket queries

`TestSocketQueryPython` replays Python admission results from `testdata/socket/queries.json`.
From backend-go, use fresh local stores and the backend Python 3.11 environment.
The paired runner checks the same queries against Uvicorn and a shadow Go process
with live settings. It compares close codes, reasons and binary replies, verifies
unchanged Firestore and Redis contents and an empty Postgres database, then writes
the Python admission results. Both read one user document and two Redis keys or
sets for an admitted peer with no apps, webhook or private cloud. Invalid queries
and pod probes read no stores. Live custody has separate owner and token costs.

## Shutdown and frame sizing

```sh
go build -o /tmp/pushd ./cmd/pushd
scripts/with-postgres.sh scripts/with-redis.sh scripts/with-firestore.sh env PYTHONPATH=.:../backend:../backend/testing/e2e ../backend/.venv/bin/python -Bu cmd/pushd/testdata/socket/compare.py /tmp/pushd
go test -race -count=5 -run 'TestCloseScan|TestResume' ./cmd/pushd
go test -race -v -run '^$' -bench PodShutdown -benchtime=1x -timeout=12m ./cmd/pushd
../backend/.venv/bin/python cmd/pushd/testdata/socket/memory.py /tmp/pushd --limit-mib 4096 --message-mib 4 --sessions 140
```

`TestCloseScanConcurrentDispatch` streams conversation and audio frames across
three live scans, checking each old producer's commit, clear and seal. The
blocked-Clear cases separately cover token replacement and disconnect.

`BenchmarkPodShutdown` is a manual loopback check. Three sockets exercise
`trickle` with known offsets of 1.5, 3 and 4.5 s after deregistration. Each
flagged socket sends a final partial batch and must receive 1012. Five more
sockets send audio for 360 s and through deregistration during the real preStop
request. They then go quiet with a partial batch pending. Cancelling the signal
context checks staggered SIGTERM closes. Both runs count accepted frames and
compare every batch byte for byte in order per peer at the webhook sink.
They do not exercise live custody, a load balancer or external sink outages.

The manual Linux sizing run starts a fresh shadow process per cell. It fails
if the total server peak RSS exceeds `--limit-mib` in any cell. Omit both
`--message-mib` and `--sessions` for the original four cells below. Shadow omits
live custody and optional audio buffers, so a pass against the full pod
limit provides no assurance that the serve profile fits. Each client sends
one uncompressed binary 101 message including the 12-byte prefix. A ping between
fragments confirms the server has read each payload before any client sends FIN.
The table gives server VmHWM in KiB and the increase over startup RSS divided
by the socket count, measured on Go 1.27.0 amd64. Client memory is separate.

| Message limit | One socket peak | Increase | 200 sockets peak | Increase per socket |
| --- | ---: | ---: | ---: | ---: |
| 4 MiB | 32,108 | 12,716 | 1,985,656 | 9,830.3 |
| 16 MiB | 58,248 | 38,700 | 7,013,024 | 34,968.2 |

Two Linux arm64 shadow runs with 140 simultaneous 4 MiB messages on Go
1.27.0 reached 1,400,252 KiB (failed `--limit-mib 48`) and 1,284,356 KiB
(passed `--limit-mib 4096`). The increase above startup was 1,350 MiB and
1,237 MiB respectively.

### Blockers before routing any connection

* **Inbound memory.** The production serve profile in
  `deploy/pushd/values-prod-serve.yaml` allows 140 sockets in 4 GiB.
  `checkServeMemory` counts 140 × (20 MiB custody + 8 MiB optional audio)
  plus 128 MiB reserve, leaving **48 MiB** of 4,096 MiB. It omits inbound
  messages and assembly copies. At the measured 9.6 MiB per socket, simultaneous
  4 MiB messages would need **about 1,340 MiB** more. This estimate uses the
  shadow measurement. Allow for concurrent reads alongside live buffers
  and validate the combined peak before serving.
* **Metrics authentication.** The chart omits `METRICS_SECRET` and neither
  `PodMonitoring` nor the custody `PodMonitor` sends credentials. Serve mode
  returns 401, hiding the custody alert counter. Provision the secret and
  verify successful scrapes with the matching bearer token on both monitors.

| Socket or shutdown limit | Go default | Production pushd serve profile | Python pusher |
| --- | --- | --- | --- |
| Message | 16 MiB | 4 MiB | Uvicorn 16 MiB |
| Concurrent sockets | 1,000 | 140 | No application cap or Uvicorn concurrency flag |
| Inbound buffering | One message at a time | Same | Uvicorn queue of 32 |
| Keepalive | No server pings | Same | 20 s ping and 20 s timeout |
| Pod memory | 512 MiB serve admission input | 4 GiB hard limit | Production limit 3.5 GiB |
| Closed drains | 64 | 64 | 32 default, 64 production |
| preStop client timeout | 230 s | 230 s | Production curl 240 s plus 15 s fallback |
| SIGTERM | 0 s socket grace, 75 s overall deadline | 10 s socket grace, 85 s overall | Uvicorn closes sockets on TERM, 90 s graceful timeout then lifespan cleanup |
| Pod termination | No pod timer | 360 s minimum | Production 360 s, LB draining 240 s |

Receive timeout (300 s), background drain (30 s), deregistration (20 s), jitter
(180 s), acknowledgement wait (25 s) and four concurrent abandons agree.
See `config.go`, `main.go`, `drain.go`, `drain_registry.go`, `deploy/pushd`,
Python's `pusher/Dockerfile`, `routers/pusher.py`, `utils/ws_drain.py`,
`utils/pusher_record_finish.py` and `charts/pusher/prod_omi_pusher_values.yaml`.
