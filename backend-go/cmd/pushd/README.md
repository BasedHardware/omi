# pushd

A Go server for the listen→pusher WebSocket, meant to replace Python `prod-omi-pusher`
(`backend/pusher/main.py`, `backend/routers/pusher.py`). It speaks the full
`/v1/trigger/listen` wire protocol. The session engine is
[`internal/pushd`](../../internal/pushd/README.md).

**Shadow is the default.** Every side effect goes through a port in `ports.go`. A
port uses its `shadow` adapter, which returns fixed settings and accepts every dispatch
without egress, unless its production adapter is selected (`adapters.go`). `PUSHD_MODE=serve`
refuses to start while any port has no production adapter, naming each one, the same way
Python's `_validate_static_capabilities` checks the capabilities of a serving revision.

| Port | Production adapter | Selected by |
| --- | --- | --- |
| `settingsSource` | [`pushdsettings`](../../internal/adapters/pushdsettings/README.md): Python's Redis keys and Firestore documents, read once per socket | `PUSHD_SETTINGS=live` with `REDIS_DB_HOST`/`REDIS_DB_PORT`/`REDIS_DB_PASSWORD`, `FIRESTORE_PROJECT`, `FIRESTORE_DATABASE_ID` |
| `transcriptSink` `transcript_webhook`, `audioSink` `audio_webhook` | [`devwebhook`](../../internal/adapters/devwebhook/README.md): the developer realtime transcript and audio-bytes webhooks, with Python's retries, breaker, Redis health, auto-disable and dead letters. | `PUSHD_DEV_WEBHOOKS=live`, accepted only with `PUSHD_MODE=serve` and live settings: in shadow mode it would deliver twice beside Python |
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
| Replies | A close control answers `206 unsupported`. An external close notice sends no reply. A legacy finalization request answers `201`. | `TestDelayedPlatform104RepliesJobQueuedAndTouchesNothing` |
| Failure closes | Malformed binary frames normally close 1003. Text messages and array or object close phases raise Python application errors and close 1011. A frame over `PUSHD_MAX_FRAME_BYTES` (default 16 MiB) closes 1009 with an empty reason. `PUSHD_RECEIVE_TIMEOUT` must be positive; no frame for that interval (default 300 s) closes 1011. | `TestInvalidFrameCloseCodesMatchPython`, `TestOversizedFrameClosesWith1009`, `TestSilentUpstreamClosesWith1011AfterReceiveTimeout` |
| Backpressure | A stuck audio consumer evicts the oldest optional audio. Capture keeps reading, and the drain is bounded by `PUSHD_DRAIN_TIMEOUT` plus 5 s. | `TestSlowAudioConsumerNeverStallsCaptureAndDrainIsBounded` |
| Drain | `/ready` turns 503 on drain. `/__internal/drain` accepts only loopback peers; `pushd drain` (the preStop hook) calls it. SIGTERM staggers 1012 restart closes over the last half of `PUSHD_SHUTDOWN_GRACE` (at most 5 s), then drains queues. Zero grace closes immediately. A listener failure runs the same drain and returns the listener error. | `TestShutdownClosesOpenSocketsWith1012`, `TestHealthReadyAndLoopbackOnlyDrain`, `TestRunServesUntilSignalThenDrains`, `TestListenerErrorStillDrainsOpenSocketsAndKeepsTheError` |
| Memory | 300 live sockets with audio flowing stay under 256 KiB of heap each, measured with the server and client in one process. `PUSHD_MODE=serve` refuses to start when `PUSHD_MAX_SESSIONS` × per-socket worst case (20 MiB with live custody, plus 8 MiB with live audio apps or audio webhook) exceeds `PUSHD_POD_MEMORY_LIMIT_BYTES` (the container limit through the downward API; default 512 MiB) less 128 MiB. Shadow never applies it. | `TestHundredsOfSessionsFitTheMemoryBudget`, `TestServeMemoryBudgetRefusesSessionsThePodCannotHold`, `TestServeMemoryBudgetReadsThePodLimitAndNeverRefusesShadow` |
| Config | Defaults to shadow mode with fixed settings. Bad values fail at startup. Live settings need Redis and a Firestore project, and refuse a production database outside `based-hardware`. | `TestConfigDefaultsToShadowAndRefusesServeWithoutAdapters`, `TestLiveSettingsNeedTheirStoresAndRefuseAStrayProductionDatabase` |
| Serve gate | `PUSHD_MODE=serve` needs live settings, live developer webhooks, live FCM, live app integrations, live speaker learning and live custody, and is refused while any port lacks a production adapter; the refusal names each. Live webhooks and live custody are refused in shadow mode; live custody needs its bucket and key. | `TestServeRequiresLiveAdaptersAndSufficientMemory`, `TestLiveSettingsNeedTheirStoresAndRefuseAStrayProductionDatabase`, `TestLiveCustodyNeedsServeLiveSettingsABucketAndAKey` |
| Live adapters | Live settings and developer webhooks are wired to their ports and measured: `omi_pushd_settings_reads_total{result}`, `omi_pushd_firestore_reads_total{op}`, `omi_pushd_dev_webhook_deliveries_total{webhook,outcome}`, `omi_pushd_dev_webhook_attempts_total{webhook,result}`, `omi_pushd_port_seconds{port,result}`. | `TestLiveAdaptersAreWiredAndMeasured` |
| Python webhook settings parity | Opt-in CPython 3.11 helpers write the Redis setting, then pushd reads it, buffers and queues a full audio batch, delivers it, auto-disables at the seeded health threshold, and Python reads back disabled. Uses real Redis and Firestore; skips by default. | `TestPythonWrittenAudioSettingsReachSessionAndAutoDisable` |
| Live FCM | Notifications read the owner's tokens behind the deletion fence, post to the project's `messages:send` and are counted: `omi_pushd_fcm_notifications_total{outcome}`, `omi_pushd_fcm_device_sends_total{code}`. | `TestLiveFCMIsWiredAndMeasured` |
| Shadow custody | Without `PUSHD_CUSTODY=live` the custody port is nil: a shadow pod never writes audio. | `TestShadowSinksNeverWriteCustody` |
| Deleting owner | With live custody the settings read goes through the owner fence once per socket and takes its custody switches. An owner whose deletion marker forbids access is closed 1008 before any other read or dispatch; an unreadable marker is a settings failure (1011). | `TestFencedSettingsReadTheOwnerOnceAndTakeItsCustodySwitches`, `TestADeletingOwnerIsClosedWithPolicyBeforeAnyDispatch` |
| Custody fence | The GCS writer is wired to the Firestore owner fence: a deleting owner never reaches storage. | `TestLiveCustodyFenceStopsADeletingOwnerBeforeStorage` |
| Custody session (C3) | A private-cloud socket registers its producer token before buffering a byte of its conversation (row 1). It commits the open window on 103, on a 104 before any legacy reply, and at the tail. An unknown storage outcome is never rerun: the socket latches, holds the token and closes 1011 (row 5). An owner fence refusal closes 1011 and leaves tokens to the deletion executor. A tombstoned conversation drops its later windows. A lost begin or clear response keeps the exact candidate (row 11). With the lease serving, frames renew at most every half lease, and a failed renewal holds the window; with the lease off, nothing renews. `audio_custody=1` gets a `203` for each committed window, only after its commit; no `204` is ever sent (D2). Only sealed windows (`pushd.SealedWindow`) reach the writer: a window that fails its seal is refused and its recording marked failed. Each committed window's conversation owes one projection debt marker (`projectionDebt.Mark`). The marker must persist before `203`. Without ACKs, writes coalesce per flush. On failure the retained drain retries with backoff before clearing the producer or sealing. A late frame on a pre-policy record (Python's `admission_fallback`, unported) is refused fail-closed before any token or recovery write and counted in `omi_pushd_custody_recovery_refused_total` (D4). Runs on the C1 `WindowBuffer` and the C2 `pushdrecord` store (`record_binding.go`), which reads its lease, seal, ledger and stage settings from Python's environment names and its producer identity from `/proc`. | `TestCustodyRegistersTheTokenBeforeBufferingAndReleasesItAtClose`, `TestFailedBeginMarksTheRecordingFailedAndHoldsTheCandidate`, `TestUnknownCommitOutcomeIsNeverRerunHoldsTheTokenAndCloses1011`, `TestProcessCloseCommitsTheWindowBeforeTheLegacyReply`, `TestOwnerFenceLatchesTheSocketWithoutTouchingTokens`, `TestDeletedConversationDropsItsLaterWindows`, `TestLostTokenResponsesKeepTheExactCandidate`, `TestIdleSocketResumesAfterLeaseLapse`, `TestServingRenewalFailureHoldsTheWindow`, `TestAudioCustodyOptInReceivesEachReceipt`, `TestNoAudioCustodyAckWithoutTheOptIn`, `TestCommittedWindowsOweProjectionDebtUntilMarked`, `TestProjectionDebtPrecedesCustodyAck`, `TestProjectionDebtFailureWithholdsAckAndProducerRelease`, `TestAWindowThatFailsItsSealNeverReachesTheWriter`, `TestRecordStoreRefusesWithoutAProducerIdentity`, `TestEmulatorRecoveryRefusedFailsClosedBeforeAnyCustodyWrite` |
| Custody interruptions | Commit outcome unknown: committed once, never rerun, no `203`, token held, 1011. Peer gone after commit: one commit, the debt still marked, then the exact token cleared and sealed. SIGTERM mid-commit: 1012, nothing released while the call is outstanding, then marked, cleared and sealed within the drain grace, never abandoned. Reconnect mid-conversation: each socket its own token and custody root; each clears only its own token, and a seal that finds the other producer pending is retried (fakes, and the real token store on the emulator). | `TestInterruptionCommitOutcomeUnknown`, `TestInterruptionPeerGoneAfterCommit`, `TestInterruptionSIGTERMMidCommit`, `TestInterruptionReconnectMidConversation`, `TestEmulatorReconnectMidConversationReleasesEachExactToken` |
| Custody drains | A closed socket's exact-token clears and seals run at process scope, up to 64 retained (`PUSHER_MAX_CLOSED_RECORD_DRAINS`), retried with Python's backoff; `producer_pending` retires after 6. Past the cap, the settled socket's tokens are abandoned instead. On SIGTERM, drains get `PUSHD_CUSTODY_DRAIN_GRACE` (30 s), then are cancelled, and only a socket whose calls have all returned is abandoned (4 at once, 256 queued, 60 s queue deadline); one still inside a call keeps its token held (row 9). | `TestShutdownAbandonsOnlyDrainsWhoseCallsReturned`, `TestShutdownWithUnknownStorageOutcome`, `TestDrainRegistryAbandonsWhatItCannotRetain` |
| Custody harness | On the integrated C1 buffer, C2 store, owner fence and writer: heap per private-cloud socket with a 59 s 16 kHz window open while 64 drains are retained; 12 fence reads per committed window with regional routing off on the emulator (`omi_pushd_firestore_reads_total{op="custody_<kind>"}`, the owner's ceiling), with C2's token reads metered apart (`custody_token_<kind>`); release and settled abandon on real rows. | `TestPrivateCloudCustodyMemoryHarness`, `TestIntegratedCustodyReadsPerWindowAndRelease` |
| Custody gates | `PUSHD_CUSTODY=live` refuses to start until `RECORD_PRODUCER_PROOF_COVERAGE=pusher,pushd`, so record seal repair lists pushd pods before a pushd producer token can exist (custody C0, SCA-8598 rev 5; the key is set only after C0 SERVING, its 24 h readback and the permanent floor). It also refuses Python custody flags pushd does not port: `AUDIO_CUSTODY_FRAMED_PERCENT>0`, `LIVE_PRIVACY_LEASE=serve`, `PUSHER_STORAGE_PCM_BUDGET_MB>0`, `PUSHER_RECORD_CLOSE_NOTIFY_ENABLED`. Regional raw-live requires both `PUSHD_REGIONAL_RAW_LIVE=on` (default off) and `AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED=true`, with a distinct `BUCKET_AUDIO_CANONICAL_REGIONAL`. | `TestRegionalRawLiveOptInLiftsOnlyItsOwnGate`, `TestLiveCustodyIsRefusedUntilProducerProofCoversPushd`, `TestLiveCustodyRefusesPythonCustodyFlagsItDoesNotPort` |

Metrics are served at `/metrics`. Python's names are in parentheses:
`omi_pushd_active_ws_connections` (`pusher_active_ws_connections`),
`omi_pushd_queue_drops_total` and `omi_pushd_queue_dropped_bytes_total` (same `queue`
labels), `omi_pushd_sessions_total{outcome,reason}`, `omi_pushd_frames_total{opcode}`,
`omi_pushd_dispatch_total{sink,result}`, `omi_pushd_unported_sessions_total{capability}` and
`omi_pushd_finalization_requests_total{route,byok}`. Logs are JSON with closed causes. They never carry uids,
conversation ids or remote text.

Deliberate differences from Python: a protocol error closes the socket at once, where
Python leaves it open until the 30 s drain ends. permessage-deflate is declined, and listen's `websockets` client falls back to
uncompressed frames. A projection debt Mark has 30 s (`closeMetadataDeadline`), where Python
gives each marker attempt 1.25 s (`MARKER_ATTEMPT_SECONDS`); this goes with the D1 work.

## Replay the HTTP routes

From `backend-go/`, run `../backend/.venv/bin/python -B tools/replay/pusher.py`
after backend setup and with the Go modules cached. Add `--python-only` to inspect
the reference trace. Both runs include a deliberate retry-state mismatch to
check that the comparison detects it.

The [ordered requests](testdata/routes.json) exercise readiness, rejected and
repeated drains, and liveness. The runner compares HTTP status, JSON body and
drain state after each request. It loads just the Python route definitions
with an isolated readiness gate, and calls Go's router with `httptest`.
This covers neither service startup and middleware nor WebSocket delivery.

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
   counts external close notices. Unexpected legacy requests get Python's
   `job_queued` response (or `durable_job_required` when coordinates are missing).
   Custody owns applying the recording-close action once private-cloud sessions
   are admitted. See the [rollout and rollback order](../../../backend/docs/listen_pusher_pipeline/changes/2026-12-11-pushd-external-finalization.md).
5. **Speaker learning** (`speakerLearner`): the dark port schedules unnamed tasks.
   The C4 projection port must call `pushdlearn.Tasks.ProjectionApplied` after a successful
   projection commit makes audio readable. Backend-sync owns the execution and the ledger
   claim. See the [speaker learning contract](../../../backend/docs/listen_pusher_pipeline/speakers.md#pushd-speaker-learning).
6. **Private-cloud custody**: the window writer (`custodian`) is done:
   [`pushdcustody`](../../internal/adapters/pushdcustody/README.md) commits one immutable
   media object and one manifest per window, behind the
   [`pushdowner`](../../internal/adapters/pushdowner/README.md) fence (deletion marker,
   legal-hold gate, conversation tombstone), and its receipt encodes as a byte-identical
   `203`. With live custody the owner fence adds 2 Firestore reads per socket (marker and
   `users/{uid}`, which `pushdsettings` also reads) and 12 per window, measured on the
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
   custody and memory checks still apply. Record-close v2
   (`204`/`206`) and the PCM admission budget stay unported, and their Python flags refuse
   live custody (`custody_gate.go`). A pod without every custody port (a shadow pod) never
   builds a custody session; `get_user_private_cloud_sync_enabled` defaults to **true** for a
   user without the field, so most users have it on. Such sessions are counted in
   `omi_pushd_unported_sessions_total{capability="private_cloud_custody"}`.
7. **Deploy**: done for the shadow steps. The workerd image carries `/pushd`; the chart is
   [`deploy/pushd`](../../deploy/pushd/README.md) (off by default; enabled, zero replicas, no
   Service, shadow mode, PodMonitoring on `/metrics`, preStop `/pushd drain`). Not done: the
   release workflow entry that installs it, and the listen-side mirror and activation of the gated route.

## DESIGN: developer webhook delivery (`devwebhook`)

Scope: the developer realtime transcript and audio-bytes webhooks, only when
`PUSHD_MODE=serve` and `PUSHD_DEV_WEBHOOKS=live`. Shadow mode sends neither webhook.

- **Reads, per delivery** (Python reads the same, uncached): Redis `GET` of the toggle, and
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
  icon). Retries at most 4 on 500/503 (or 413/429/503 with `Retry-After`) and 1 on a
  transport failure. Moving a user from Python to pushd moves the notification; live FCM is
  refused in shadow mode, so it is never doubled.
- **Access**: FCM authenticates with the pod's application-default identity. The chart's
  only identity today is the read-only Firestore service account (`firestoreServiceAccount`),
  which cannot send messages or delete token documents. Before `PUSHD_FCM=live`, pushd needs
  an identity with FCM send (`roles/firebasecloudmessaging.admin` or a custom role with
  `cloudmessaging.messages.create`) and Firestore write on `users/*/fcm_tokens`, in the
  Firebase project named by `FIRESTORE_PROJECT`. That is an IAM change for David to
  approve; the chart renders neither `PUSHD_FCM` nor such an identity.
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

## Paired WebSocket runs

Run from backend-go with the backend virtualenv, store wrapper dependencies
and libopus development files (`pkg-config opus`, version 1.6.1 in Dockerfile.listend).
Use the same shared library for Python and Go. The runner builds with cgo and
the libopus tag for the 16 kHz codec cases.
Install the filesystem-backed GCS emulator on PATH first, for example with
`go install github.com/fsouza/fake-gcs-server@v1.54.0`.

```sh
bash cmd/pushd/testdata/socket/run.sh
```

Pass `push`, `proxy`, `edge`, or one or more case prefixes to select a subset.
The runner prints a private trace directory. Each file holds direct Python first,
then Go, with one observation per connection, including reconnects. Compare
`wire` (close code, reason, ordered replies), `audio` (hash per Parakeet input),
`documents` (all Firestore paths and typed fields), `redis` (binary dumps without TTL)
and `rows` (all user tables in the disposable PostgreSQL database). Neither socket
service currently opens a Postgres store. Differences are reported, including
generated IDs, clocks and cache effects. An incomplete run exits nonzero.

Both Go peers use test-only overlays. Push uses live settings, owner, token, projection
debt and object adapters with shadow downstream deliveries. An unsupported close
control marks the end of a valid push sequence before the client closes normally.
Listen runs the real Python route directly and through the Go relay with a fixed
test identity, a loopback Parakeet peer and the separate pusher bridge disabled.
The client reads for 1.4 seconds after sending listen packets, then disconnects.
The runner waits for both session handlers to finish before taking a snapshot.
Reconnect legs share the seeded stores and reconnect budget. Independent cases start
with fresh stores and budget. In-process caches and generated timestamps can vary.
The runner compares the final state after each leg, without recording transient writes.

`TestSocketQueryPython` replays the admission results recorded by Python. To refresh
`testdata/socket/queries.json`, run the push suite and copy `queries.json` from the
trace directory. A filtered run records only the selected queries.

## Local load measurement

On 55de8dff9 with the socket patches, four cores and 16 GiB, 40 clients
each sent one 20 ms mono Opus frame at 16 kHz every 20 ms for 20 minutes.
A loopback Parakeet peer returned a numbered word per second. Delay runs
from sending the corresponding final frame to first seeing that word.
Both paths used one Python listen worker, test identities and local stores.

| Path | Mean mCPU/socket | Mean RSS MiB/socket | Median / p95 / p99 ms |
| --- | ---: | ---: | --- |
| Native listend edge, Python listen, shadow pushd | 30.53 | 14.31 | 892 / 2184 / 2746 |
| Python listen and pusher | 23.99 | 22.60 | 719 / 1752 / 2508 |

RSS includes warm process baselines. At 80 clients the listener used
about one core. Of 1,000 Go path attempts at eight starts per second,
28 remained after the first 30 s sample following warmup. Shadow mode
excludes cloud delivery and audio custody. Measure those costs before sizing.
