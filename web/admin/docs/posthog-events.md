# Load-bearing PostHog events

This is the maintained dictionary for events that drive a product funnel,
reliability or compliance check, or a regression alert. It deliberately does
not inventory every analytics wrapper: most of those events are not
load-bearing, and a generated list of method names would not identify the
product boundary that owns emission.

The **authoritative emitter** below is the state or user-action boundary that
decides whether an event happened. Analytics-manager methods only shape and
send its payload.

## Maintenance contract

- Update this file in the same change when a listed event is renamed, moved,
  starts or stops emitting, changes a listed property/person property, or
  changes alert coverage.
- Add an event when a production funnel, reliability/compliance check, or
  regression alert begins to depend on it. Do not add every analytics method.
- Keep dimensions bounded and content-free. Normalize unknown values to
  `unknown`; never send transcripts, chat text, deletion errors, email, or
  device names in the properties documented here.
- **macOS and Windows are separate surfaces.** Windows has no BLE stack and
  cannot emit pairing, connection, or pendant-session events. Never report a
  blended "desktop" hardware funnel.
- Alert links below point to the checked-in configuration contract. The alerts
  are not live until their PostHog insight/alert links replace that local link;
  creating them is a separate production write.

`device_vendor` is the shared closed dimension:
`omi`, `limitless`, `plaud`, `bee`, `apple`, `fieldlabs`, `friend`,
`neosapien`, `above`, `utami`, `meta`, or `unknown`.

Every Flutter mobile event is stamped centrally with closed `app_platform` (`ios`, `android`, or `unknown`), semantic `app_version`, and store `app_build`. These canonical fields override conflicting call-site values; PostHog SDK-reserved version fields are not the cross-platform contract.

## Connection and purchase funnel

| Event | Owning surface | Emission contract and authoritative emitter | Key properties / person properties | Alert |
|---|---|---|---|---|
| `Connect Device Page Opened` | Flutter mobile (iOS/Android) | Once when the connect-device page initializes: [`ConnectDevicePage.initState`](../../../app/lib/pages/capture/connect.dart) | No event or person properties. | Not alerted; funnel denominator for `Get Omi Device Clicked`. |
| `Get Omi Device Clicked` | Flutter mobile (iOS/Android) | Once per tap before the store opens in the browser or the app via [`openOmiStore`](../../../app/lib/pages/capture/connect.dart), [`openOmiShop` or `openWaitingRoomShop`](../../../app/lib/pages/shop/omi_shop.dart). | `source` is `auth_screen`, `connect_device` or `onboarding_waiting_room`. Older clients omit it. No person properties. | [Specified: weekly unique people](../../../backend/docs/runbooks/posthog-alerts.md#weekly-volume-contract); not yet provisioned. |
| `Permissions Interstitial Shown` | Flutter mobile (fresh-install permissions flow; repaired for Android) | Once per mounted interstitial: [`_PermissionsInterstitialPageState.initState`](../../../app/lib/pages/onboarding/permissions/permissions_checker.dart) | No event or person properties. | Not alerted; must be greater than or equal to `Permissions Interstitial Completed` by platform. |
| `Permissions Interstitial Completed` | Flutter mobile (iOS/Android) | When the user completes the permission actions and continues: [`PermissionsInterstitialPage`](../../../app/lib/pages/onboarding/permissions/permissions_checker.dart) | No event or person properties. | Not alerted; completion numerator for the shown/completed invariant. |
| `Device Connected` | Flutter mobile BLE (iOS/Android) | Once for each disconnected/different-device → connected transition, regardless of connection path: [`DeviceProvider.setConnectedDevice`](../../../app/lib/providers/device_provider.dart) | Event: closed `device_vendor`, closed `hardware_family`, enum-name `type`; `hardware_id` only when the device exposes a manufacturer serial, with `hardware_id_kind` and `hardware_id_stable`; the BLE `transport_device_id` is explicitly labeled `platform_dependent`. Person: `device_vendor`, `hardware_family`. | Specified: [weekly unique people](../../../backend/docs/runbooks/posthog-alerts.md#weekly-volume-contract) and [connected/disconnected ratio](../../../backend/docs/runbooks/posthog-alerts.md#connection-balance-contract). Mobile ratio uses this event against `Device Disconnected Detailed`, not the deprecated property-less disconnect. Unique people and reconnection volume are separate. Not yet provisioned. |
| `Device Connected` | macOS desktop BLE | Once for each successful `DeviceProvider.connect` happy path after the session becomes active: [`DeviceProvider.connect`](../../../desktop/macos/Desktop/Sources/Providers/DeviceProvider.swift) via [`AnalyticsManager.deviceConnected`](../../../desktop/macos/Desktop/Sources/AnalyticsManager.swift) | Event: closed `device_vendor`, enum `device_type`. Person: `device_vendor`. No free-text device names. | macOS ratio uses this event against macOS `Device Disconnected`. Report macOS separately from mobile. Unique people and reconnection volume stay separate. |
| `Device Disconnected` | Flutter mobile BLE (iOS/Android) | Historical property-less event on the BLE disconnect callback: [`DeviceProvider.onDeviceDisconnected`](../../../app/lib/providers/device_provider.dart). Deprecated. The live mobile signal is `Device Disconnected Detailed`. | No event or person properties. | Do not use this wire as the mobile connection-balance denominator. It remains registered so existing consumers keep resolving. |
| `Device Disconnected Detailed` | Flutter mobile BLE (iOS/Android) | On the BLE disconnect callback: [`DeviceProvider._trackDeviceDisconnected`](../../../app/lib/providers/device_provider.dart). One event per disconnect, so reconnect volume is the event count. | Closed `reason`, integer `reason_code` (`-1` when the native sentinel is absent), closed `app_state`. | Mobile connection-balance disconnect side, paired with `Device Connected`. Unique people use `person_id` / `distinct_id`. Reconnect volume is `count()`. A person who disconnects five times is one person and five reconnects. |
| `Device Disconnected` | macOS desktop BLE | Once per ended active session from `DeviceSessionCoordinator.onSessionEnded` (disconnect or active unpair); unpair of an already-disconnected device emits nothing: [`DeviceProvider`](../../../desktop/macos/Desktop/Sources/Providers/DeviceProvider.swift) / [`AnalyticsManager.deviceDisconnected`](../../../desktop/macos/Desktop/Sources/AnalyticsManager.swift) | No event or person properties. | macOS connection-balance disconnect side, paired with macOS `Device Connected`. Do not substitute mobile `Device Disconnected Detailed` for this surface. Unique people and reconnect volume stay separate. |
| `Device Paired` | Flutter mobile BLE (iOS/Android) | First successful connection to a `device.id` for the current local `uid`, deduped in local preferences: [`DeviceProvider.setConnectedDevice`](../../../app/lib/providers/device_provider.dart) | Event: closed `device_vendor`, closed `hardware_family`, enum-name `type`; `hardware_id` only when the device exposes a manufacturer serial, with `hardware_id_kind` and `hardware_id_stable`; the BLE `transport_device_id` is explicitly labeled `platform_dependent`. Person: `has_paired_device=true`, ISO-8601 `first_paired_at`, `device_vendor`, `hardware_family`. | [Specified: weekly unique people](../../../backend/docs/runbooks/posthog-alerts.md#weekly-volume-contract); not yet provisioned. |
| `Device Paired` | macOS desktop BLE | After a successful connection, once per new device ID in local preferences; a previously persisted device is seeded so an upgrade/reconnect is not mislabeled as a new pair: [`DeviceProvider.recordPairingAnalytics`](../../../desktop/macos/Desktop/Sources/Providers/DeviceProvider.swift) | Event: closed `device_vendor`, enum `device_type`, normalized `model`, boolean `is_first_pair`. Person: `has_paired_device=true`, `paired_device_type`, `device_vendor`, ISO-8601 `first_paired_at` when known. | Same shared weekly alert contract; report macOS separately from mobile. |
| `App Session Started` | Flutter mobile (iOS/Android) | Once at cold launch and once for each background-to-foreground transition; repeated resume callbacks without a background transition are ignored: [`AppSessionTelemetry`](../../../app/lib/utils/analytics/app_session_telemetry.dart) | Fresh opaque `app_session_id`; closed `start_kind` (`coldStart` or `foreground`). No person properties. | Not alerted; mobile session/retention denominator. |
| `App Launched` | Windows desktop | Once when the authenticated, onboarded main app shell mounts: [`AppShellInner`](../../../desktop/windows/src/renderer/src/App.tsx), through [`trackEvent`](../../../desktop/windows/src/renderer/src/lib/analytics.ts) | `$lib=omi-windows`, `$os=Windows`, `platform=windows`, and authenticated `distinct_id`. | Not alerted; Windows session/retention denominator. |
| `Onboarding How Did You Hear` | Windows desktop | When the Windows onboarding source is selected: [`Onboarding.handleHowDidYouHear`](../../../desktop/windows/src/renderer/src/pages/Onboarding.tsx), through [`trackHowDidYouHear`](../../../desktop/windows/src/renderer/src/lib/analytics.ts) | Event: allowlisted `source`, boolean `is_referral`; every Windows event also carries `$lib=omi-windows`, `$os=Windows`, `platform=windows`, and `distinct_id`. | Not alerted; this is the Windows transport canary. It is not a hardware-conversion event. |
| `Windows Auth Storage Fallback` | Windows desktop | At most once per app start, from the main window, when the app uses its fallback auth storage: [`reportAuthStorageFallback`](../../../desktop/windows/src/renderer/src/lib/authStorageFallback.ts), called by [`encryptedAuthPersistence`](../../../desktop/windows/src/renderer/src/lib/encryptedAuthPersistence.ts) and [`firebase.ts`](../../../desktop/windows/src/renderer/src/lib/firebase.ts) | Only closed `platform` (`windows` or `other`), without the fields other Windows events share. `distinct_id` is a new random value for every event, so it counts starts, not people. No account, device, reason or path. No person properties. | Not alerted; default sampling applies, so zero rows do not prove zero fallbacks. |
| `Onboarding Step Completed` | macOS desktop (Second Brain onboarding) | Once on every exit from a live `SBOnboardingModel.Step`, including skips and already-granted permission jumps: [`SBOnboardingModel.advance`](../../../desktop/macos/Desktop/Sources/Onboarding/SecondBrain/SBOnboardingModel.swift) / [`recordStepExit`](../../../desktop/macos/Desktop/Sources/Onboarding/SecondBrain/AnalyticsManager+OnboardingSteps.swift). | Bounded `step` (enum case name), `index`, non-negative `elapsed_ms`, boolean `skipped`, closed `exit_reason` (`answered` / `skipped` / `auto_granted`); permission steps also send closed `permission` and boolean `granted`. `skipped` is true for both a user Skip and an auto-granted jump; a skip-rate must filter `exit_reason=skipped`, not `skipped=true`. Never names, roles, or page copy. | Not alerted; denominator for the admin macOS onboarding funnel (`web/admin/lib/onboarding-funnel.ts`). |
| `Onboarding Completed` | macOS desktop (Second Brain onboarding) | Once when onboarding hands off to the app, on both finish and skip-the-rest: [`SBOnboardingModel.finishOnboardingHandoff`](../../../desktop/macos/Desktop/Sources/Onboarding/SecondBrain/SBOnboardingModel.swift). | No event properties. | Not alerted; terminal row of the admin macOS onboarding funnel. |
| `Guided Intro Started` | Flutter mobile guided introduction (removed) | **Deprecated (2026-11-28).** No current build emits it: the guided introduction (`SpeechProfileWidget` / `GuidedVoiceController`) was removed when the app moved to one voice-teaching experience. Older installed builds still send it. Was: once per mounted first-run or settings guided-introduction session: `SpeechProfileWidget.initState`. | Opaque `session_id`, closed `source=first_run|settings`, closed `variant`, and `prompt_count`. No personal content. | Historical analysis only; no current consumer. |
| `Guided Intro Prompt Viewed` | Flutter mobile guided introduction (removed) | **Deprecated (2026-11-28).** No current build emits it: the guided introduction (`SpeechProfileWidget` / `GuidedVoiceController`) was removed when the app moved to one voice-teaching experience. Older installed builds still send it. Was: once when a prompt becomes active, including the first prompt and prompts reached after skips: `GuidedVoiceController`. | `session_id`, `source`, `variant`, and zero-based `prompt_index`. | Historical analysis only; no current consumer. |
| `Guided Intro Recording Started` / `Guided Intro Recording Failed` | Flutter mobile guided introduction (removed) | **Deprecated (2026-11-28).** No current build emits it: the guided introduction (`SpeechProfileWidget` / `GuidedVoiceController`) was removed when the app moved to one voice-teaching experience. Older installed builds still send it. Was: after the microphone path confirms recording, or when it cannot start: `GuidedVoiceController.start`. | `session_id`, `source`, `variant`, `prompt_index`, bounded `attempt`; failures use bounded `failure_class=microphone`. No audio or transcript. | Historical analysis only; no current consumer. |
| `Guided Intro Prompt Completed` | Flutter mobile guided introduction (removed) | **Deprecated (2026-11-28).** No current build emits it: the guided introduction (`SpeechProfileWidget` / `GuidedVoiceController`) was removed when the app moved to one voice-teaching experience. Older installed builds still send it. Was: on an answered prompt, explicit skip, or transcription failure: `GuidedVoiceController.next` / `skipPrompt`. | `session_id`, `source`, `variant`, `prompt_index`, closed `result=answered|skipped|transcription_failed`, non-negative `duration_ms`, and boolean `transcript_present`. | Historical analysis only; no current consumer. |
| `Guided Intro Review Shown` | Flutter mobile guided introduction (removed) | **Deprecated (2026-11-28).** No current build emits it: the guided introduction (`SpeechProfileWidget` / `GuidedVoiceController`) was removed when the app moved to one voice-teaching experience. Older installed builds still send it. Was: each time the review screen is shown after the prompt sequence: `GuidedVoiceController._advance`. | `session_id`, `source`, `variant`, `answer_count`, `goal_present`, and bounded `review_attempt`. | Historical analysis only; no current consumer. |
| `Guided Intro Save Submitted` | Flutter mobile guided introduction (removed) | **Deprecated (2026-11-28).** No current build emits it: the guided introduction (`SpeechProfileWidget` / `GuidedVoiceController`) was removed when the app moved to one voice-teaching experience. Older installed builds still send it. Was: once per accepted save attempt, including retries: `GuidedVoiceController.saveAll`. | `session_id`, `source`, `variant`, selected answer/memory counts, `goal_selected`, `voice_attempted`, and bounded `attempt`. | Historical analysis only; no current consumer. |
| `Guided Intro Voice Enrollment` | Flutter mobile guided introduction (removed) | **Deprecated (2026-11-28).** No current build emits it: the guided introduction (`SpeechProfileWidget` / `GuidedVoiceController`) was removed when the app moved to one voice-teaching experience. Older installed builds still send it. Was: once per voice enrollment attempt after the attempt reaches validation or the upload boundary: `GuidedVoiceController._saveVoice`. | `session_id`, `source`, `variant`, closed `result=success|failure|short|unavailable`, non-negative `duration_ms`, and bounded `attempt`. | Historical analysis only; no current consumer. |
| `Guided Intro Content Save` | Flutter mobile guided introduction (removed) | **Deprecated (2026-11-28).** No current build emits it: the guided introduction (`SpeechProfileWidget` / `GuidedVoiceController`) was removed when the app moved to one voice-teaching experience. Older installed builds still send it. Was: after each memory/goal save pass: `GuidedVoiceController._saveMemories`. | `session_id`, `source`, `variant`, memory attempted/saved/failed counts, closed `goal_result=not_selected|attempted|saved|failed`, and bounded `attempt`. | Historical analysis only; no current consumer. |
| `Guided Intro Completed` | Flutter mobile guided introduction (removed) | **Deprecated (2026-11-28).** No current build emits it: the guided introduction (`SpeechProfileWidget` / `GuidedVoiceController`) was removed when the app moved to one voice-teaching experience. Older installed builds still send it. Was: once when the user saves successfully, explicitly skips, or the flow is disposed before completion: `GuidedVoiceController`. | `session_id`, `source`, `variant`, closed `completion_mode=saved|skipped|abandoned`, `voice_result`, `memory_saved`, `goal_result`, and non-negative `elapsed_ms`. | Not alerted. Older builds only: still counted by the admin mobile funnel's speech step (saved, first run), see [`mobile-onboarding-funnel.ts`](../lib/mobile-onboarding-funnel.ts). |
| `Onboarding First Memory Started` / `Onboarding First Memory Completed` / `Onboarding First Memory Skipped` | Flutter mobile first run (Pocket and `control` arms) | The voice step "Tell Omi about your week": Started once per page when the capture first answers, Completed on Continue (after at least 15 heard words), Skipped on Skip: [`TeachVoiceView`](../../../app/lib/pages/voice_profile/teach_voice_view.dart) with `TeachVoiceEvents.onboarding`, hosted by [`FirstMemoryStep`](../../../app/lib/pages/onboarding/first_memory/first_memory_step.dart). First run shows the step only when an Omi is connected as the step opens (after any post-pairing offer), so a run without one sends none of the three. Continue is not voice enrollment: only the upload receipt fires `Speech Profile Upload Succeeded`. | Started: closed `result=listening|needsMicrophone|failed` and `source=device|phone`. Completed: non-negative `words` (a count, never the words) and `source`. Skipped: closed `phase`. | Not alerted. Completed counts toward the admin mobile funnel's speech step. |
| `Onboarding Step Speech Profile Continued` / `Speech Profile Skipped` | Flutter mobile first run (`control` arm) | Continue or Skip on the same voice step in the native wizard: [`OnboardingWrapper`](../../../app/lib/pages/onboarding/wrapper.dart). Fires alongside `Onboarding First Memory Completed`/`Skipped`; not enrollment success. | No event properties. | Not alerted. Continued counts toward the admin mobile funnel's speech step. |
| `Voice Profile Capture Started` / `Voice Profile Capture Completed` / `Voice Profile Capture Skipped` | Flutter mobile voice profile page (Home "Teach Omi your voice" card, Settings > Voice Profile) | The same view and boundaries as the first-run events, under their own names so the page never counts as onboarding: [`VoiceProfilePage`](../../../app/lib/pages/voice_profile/voice_profile_page.dart) with `TeachVoiceEvents.voiceProfile`. | The first-run properties plus closed `entry=home|settings`. Started `result` can also be `busy`: the reader already had a recording running, so the page did not start. | Not alerted; not part of the onboarding funnel. |
| `Hardware Purchased` | External order-fulfilment system (not present in this repository) | **Not emitted today.** Emit only after fulfilment and email/order identity has been authoritatively reconciled to an Omi `uid`, using the backend's fail-open [`emit_posthog_event`](../../../backend/utils/integration_telemetry.py). Checkout intent or a client redirect is not fulfilment. | Planned event: `order_id`, normalized `sku`, `device_vendor=omi`, normalized `channel`, ISO country; `distinct_id=uid`. No person properties. | Not alerted until a real fulfilment emitter exists and has two completed weeks. |

The admin mobile first-run funnel's **speech** step ("Voice step completed",
optional, [`MOBILE_STEPS`](../lib/mobile-onboarding-funnel.ts)) counts a person
once if they sent any of `Onboarding First Memory Completed` (Pocket),
`Onboarding Step Speech Profile Continued` (`control`), or, from older builds,
`Guided Intro Completed` with `completion_mode=saved` and `source=first_run`.
It measures reaching Continue on the voice step, not a saved voice profile.
`Voice Profile Capture *` events are excluded.

## Reliability and deletion outcomes

`Encoded Audio Duration Measured` is emitted by the live listen receiver at session teardown from authoritative decoded mono PCM bytes and negotiated sample rate. It carries recording/conversation identity, codec, decoded bytes, and audio duration; malformed frames are excluded.

`Speech Positive Duration Measured` is emitted by the live listen receiver at session teardown from the server VAD's cumulative speech clock. It carries recording/conversation identity, seconds, VAD mode, and the closed `server_vad` measurement source.

`Diarization Completed` is emitted after the live transcript loop drains speaker work and durably flushes assignments. It carries recording/conversation identity, distinct STT speaker count, and the closed `stt_provider` source; no labels or transcript content.

| Event | Owning surface | Emission contract and authoritative emitter | Key properties / person properties | Alert |
|---|---|---|---|---|
| `Recording Requested` | Flutter mobile capture (phone mic and pendant) | Once when a capture session is prepared, before audio is confirmed: [`RecordingLifecycleTelemetry.prepare`](../../../app/lib/services/capture/recording_lifecycle_telemetry.dart). Automatic session rolls also emit it: [`CaptureController` `mintRecordingId`](../../../app/lib/services/capture/capture_controller.dart) completes the previous session with `reason=session_roll` and prepares the next one. | Client-minted `recording_id` and closed `recording_source`. Bounded `request_origin=explicit_user|automatic_roll|unknown`. `explicit_user` is a proven user attempt. `automatic_roll` is the session-roll prepare and is not a user attempt. `unknown` is used when caller intent is not proven. Do not infer a user attempt from the event alone. | Not alerted. Capture-session preparation. User-attempt funnels filter `request_origin=explicit_user` only. |
| `Recording Started` | Flutter mobile capture (phone mic and pendant; live and Transcribe Later) | Exactly once after the native/BLE capture path confirms it started producing audio: [`RecordingLifecycleTelemetry`](../../../app/lib/services/capture/recording_lifecycle_telemetry.dart), owned by [`CaptureController`](../../../app/lib/services/capture/capture_controller.dart) | Client-minted `recording_id` UUID and closed `recording_source=phone_mic_live|phone_mic_batch|phone_mic_batch_auto|pendant_live|pendant_batch`. Live sessions send the same UUID to `/v4/listen` as `client_conversation_id`, making it the resulting conversation and backend recording-session ID. | Not alerted; denominator for the mobile recording pipeline. |
| `Desktop Recording Stopped` | macOS desktop capture | Once when desktop transcription stops: [`PostHogManager.transcriptionStopped`](../../../desktop/macos/Desktop/Sources/PostHogManager.swift) | Closed `platform=macos` and non-negative `word_count`. A positive word count is a successful transcribed-speech output proxy; `Desktop Recording Started` alone is only an attempt. Newer builds add closed `upload_queue=running|signed_out|account_gate_closed|offline|database_failing|timer_stopped|pass_stuck` (why this Mac's recordings are or are not on their way to the account) and `uploads_waiting=unknown|0|1_9|10_99|100_plus` as of the last upload pass. | Not alerted; successful capture-output numerator for the Omi TV usage panel. |
| `Recording Completed` | Flutter mobile capture | Exactly once when a started phone-mic or pendant capture stops, including controller disposal: [`RecordingLifecycleTelemetry`](../../../app/lib/services/capture/recording_lifecycle_telemetry.dart) | Start-event fields plus non-negative `duration_seconds` and closed `reason=user_stopped|user_discarded|device_disconnected|mode_changed|pipeline_closed|unknown` (`user_discarded`: Undo on Home's recording bar). | Not alerted; terminal completion joined by `recording_id`. |
| `Recording Start Failed` | Flutter mobile capture | Exactly once when an ID was prepared but capture could not start; no `Recording Started` event is emitted for that attempt. A pendant muted before audio and an Undo before start are not failures and emit no terminal event: [`RecordingLifecycleTelemetry`](../../../app/lib/services/capture/recording_lifecycle_telemetry.dart) | `recording_id`, `recording_source`, and closed `failure_class=permission_denied|capture_unavailable|pipeline_unavailable|pipeline_closed|unknown`. No raw errors. | Not alerted; start-failure numerator joined by `recording_id`. |
| `Recording Upload Started` | Flutter mobile offline-audio queue (iOS/Android) | Once after account-cutover and rate-limit admission, immediately before every `/v2/sync-local-files` request: [`SyncUploadGate.upload`](../../../app/lib/services/wals/sync_upload_gate.dart) | Opaque `upload_attempt_id`; `recording_id` when the WAL is already bound to a conversation; `file_count`, `total_bytes`, boolean `claims_live_capture`, boolean `held_for_user` (a Transcribe Later recording the person sent, as opposed to automatic sync), and closed `upload_source=offline_audio_queue`. No filenames or paths. | Not alerted; denominator for upload completion/failure rate and latency. |
| `Recording Upload Completed` | Flutter mobile offline-audio queue (iOS/Android) | Exactly once when an admitted upload request returns HTTP 200 (completed) or 202 (accepted): [`SyncUploadGate.upload`](../../../app/lib/services/wals/sync_upload_gate.dart) | Start-event fields plus `duration_seconds` and closed `result=accepted|completed`. | Not alerted; terminal success numerator joined by `upload_attempt_id`. |
| `Recording Upload Failed` | Flutter mobile offline-audio queue (iOS/Android) | Exactly once when an admitted upload request throws; admission blocks do not masquerade as network attempts: [`SyncUploadGate.upload`](../../../app/lib/services/wals/sync_upload_gate.dart) | Start-event fields plus `duration_seconds` and closed `failure_class=rate_limited|timeout|network|authentication|server|refused|unknown` (`refused` = the server answered a 4xx other than 401/403 (`authentication`), 429 (`rate_limited`) and 408 (`unknown`); before 2026-12-12 builds these were `unknown`). On a refusal, `server_code` carries the server's body code (for example `sync_batch_privacy_blocked`, `audio_decode_failed`) when it is one of the upload routes' listed codes (`syncUploadServerCodes`, a subset of the backend `BODY_CODES`); any other value is omitted, so it is never free text. Never includes raw errors. | Not alerted; terminal failure numerator joined by `upload_attempt_id`. |
| `Recording Upload Held` | Flutter mobile offline-audio queue (iOS/Android) | Once per refused upload whose files leave the ordinary backoff: an explicit refusal parks them, or a 503 at least 72 hours after the first refusal moves them to one retry a day. Also once per recording an earlier build parked without a reason, when the permission check answers: [`SyncUploadGate`](../../../app/lib/services/wals/sync_upload_gate.dart) | `file_count`, closed `hold=parked|daily_retry`, closed `reason=privacy|own_key|temporary_503|recheck|other`. No ids, filenames or paths. `own_key` comes only from older builds: an own-key conflict now retries daily without this event. `parked` with `temporary_503` appears only with `mobile-wal-temporary-503-retry-off`. Default sample; reweight by `omi_sample_pct`. | Not alerted; parked files by reason. |
| `Transcript Started` | Backend `/v4/listen` provider lane | Once, when an Omi-owned live STT attempt receives its first nontrivial audio frame: [`LiveSTTAttempt`](../../../backend/utils/observability/transcription.py) | `recording_id`, `conversation_id` when allocated, closed `transcription_source`, bounded `stt_provider`, configured `stt_model`, `transcript_language`, and bounded `app_platform`. `uid` is only the PostHog `distinct_id`. No transcript content. | Not alerted; live transcription denominator. |
| `Transcript Completed` | Backend `/v4/listen` provider lane | Exactly once when a nonempty transcript is successfully delivered to the client WebSocket: [`LiveSTTAttempt.finish`](../../../backend/utils/observability/transcription.py) | Start-event fields plus non-negative `duration_seconds` and bounded terminal `phase`. | Not alerted; terminal success and first-transcript latency joined by `recording_id`. |
| `Transcript Failed` | Backend `/v4/listen` provider lane | Exactly once when an accepted live STT attempt terminates on a provider or pipeline failure before successful delivery: [`ListenSessionRuntime._finish_live_transcription`](../../../backend/routers/listen/runtime.py) | Start-event fields plus non-negative `duration_seconds` and bounded failure `phase`. Raw provider errors are excluded. | Not alerted; terminal failure numerator joined by `recording_id`. |
| `Transcript Cancelled` | Backend `/v4/listen` provider lane | Exactly once when accepted audio ends normally before any nonempty transcript is delivered: [`ListenSessionRuntime._finish_live_transcription`](../../../backend/routers/listen/runtime.py) | Start-event fields plus non-negative `duration_seconds` and `phase=teardown`. | Not alerted; separate from failures so silence/user cancellation does not inflate failure rate. |
| `Speaker Identity Proposed` | Backend `/v4/listen` speaker identification | Once for each speaker-label suggestion sent to the capture client: [`ListenSessionRuntime.emit_speaker_suggestion`](../../../backend/routers/listen/runtime.py) | `recording_id`, `conversation_id`, numeric session-local `speaker_id`, booleans `matched_existing_person` and `auto_assign_enabled`, and closed `proposal_source=live_speaker_identification`. Person IDs and names are excluded. | Not alerted; proposal denominator joined to the recording. |
| `Speaker Identity Confirmed` | Backend conversation speaker-assignment mutations | After the updated transcript segments are durably written by the single-segment, whole-speaker, or bulk assignment endpoint: [`conversations.py`](../../../backend/routers/conversations.py) | `conversation_id`, closed `confirmation=accepted|corrected`, closed `assignment=self|person|unassigned|mixed`, closed `scope=segment|speaker|bulk`, and `affected_segment_count`. Person IDs, names, and transcript content are excluded. | Not alerted; acceptance/correction numerator joined to its conversation. |
| `Task Extracted` | Backend conversation post-processing | After transcript-derived action items enter the canonical candidate path or are durably written to the legacy projection: [`_save_action_items`](../../../backend/utils/conversations/process_conversation.py) | `task_count`, identical `conversation_id` and legacy-compatible `memory_id`, closed `task_source=transcript`, and closed `persistence_path=canonical_candidate|legacy_projection`. No task descriptions. | Not alerted; extracted-task volume joined directly to its source recording. |
| `Task Assignee Corrected` | Backend canonical action-item update | After an action item's `owner` changes and the updated task is read back successfully: [`update_action_item`](../../../backend/routers/action_items.py) | `action_item_id`, `conversation_id` when present, closed `previous_assignee` and `new_assignee` (`user|other|unknown`), and `field_changed=owner`. No task description. | Not alerted; task-assignee correction volume. |
| `Device Session Ended` | Flutter mobile BLE (iOS/Android) | When `setConnectedDevice(null)` closes a session that has a recorded start: [`DeviceProvider.setConnectedDevice`](../../../app/lib/providers/device_provider.dart) | Native `duration_seconds`, bounded `reason`, and raw `hci_reason_code` when available; local duration/`unknown` fallback; closed `device_vendor`, normalized `model` and `firmware_revision`, `reconnect_attempt_count` (currently `0` because native retry starts after emission). No person properties. | Not alerted; reliability trend segmented by platform/vendor/model/firmware. |
| `Mobile Background Resource Session` | Flutter mobile (iOS/Android) | Once on foreground resume after at least 60 seconds backgrounded: [`BackgroundResourceTelemetry`](../../../app/lib/utils/analytics/background_resource_telemetry.dart), with lifecycle ownership in [`HomePage`](../../../app/lib/pages/home/page.dart) | Opaque `background_session_id`; duration; start/end recording state, connected booleans, and enum device type; batch/foreground-task booleans; Dart BLE/WebSocket byte deltas and rates; iOS native offline-writer byte/packet totals for the same background window; bounded BLE disconnect, timeout, fail-to-connect, reconnect, and history-saturation diagnostics. No device ID/name, audio, transcript, or location. | Not yet alerted; root-cause dataset for elevated iOS background energy reports. |
| `Saved Pendant Reconnect` | Flutter mobile BLE (iOS/Android), including native retry callbacks | Saved pairing launch/resume/adapter-on/backoff and native retry | `trigger`, `attempt`, `result` (`attempted`, `connected`, `failed_*`, `skipped_*`), `disconnected_ms`; no peripheral ID. At most seven distinct intermediate states plus connected per owner/outage; the consumer reports attempted episodes, connected outcomes and recovery rate separately for Dart/native owners. Dart/native attempt counters are separate; cold-start outage time begins at launch because the prior disconnect time may be unavailable. | [Reconnect question](../../../contracts/analytics/consumers/saved-pendant-reconnect.json); no alert provisioned. Default ON; only PostHog `saved-pendant-reconnect-kill=true` disables the new retry policy; missing cache defaults ON; refresh runs off the connect path and preserves the last cached boolean on failure. |
| `Capture Recovery Observed` | Flutter mobile capture and recording-transfer coordinator | A pendant capture start skipped during a fenced sync pass (`capture_start_skipped`) and its re-drive (`capture_start_redriven`); pendant audio received while capture held no listener (`pendant_audio_orphaned`, at most once per 10 min); a transfer pass ended by its hard time limit (`transfer_pass_timed_out`) | `kind`, `trigger` (`sync_pass`, `pass_ended`, `app_resumed`, `orphan_audio`, `periodic`, `other`); no device or user identifiers | [Capture recovery question](../../../contracts/analytics/consumers/capture-recovery.json); no alert provisioned. |
| `Mobile Device Health Daily` | Flutter mobile BLE (iOS/Android) | At most once per pendant per local day, from extended diagnostics: [`DeviceHealthTelemetry.maybeEmit`](../../../app/lib/utils/analytics/device_health_telemetry.dart) | Firmware, `drain_percent_per_hour`, `connected_time_fraction`, `cliff_count`, and bounded diagnostic rollups. The local device id is not emitted. Schema 3 adds the [pendant drop-off fields](../../../app/docs/device-dropoff-telemetry.md) (gap cause, battery before the gap, failed reconnects, connected-without-audio split). | [Candidate battery alert](../../../backend/docs/runbooks/posthog-alerts.md#candidate-battery-alerts-not-yet-provisioned); not yet provisioned. |
| `Phone Battery Sample` | Flutter mobile (iOS/Android) | **Shipping in a parallel PR** — not emitted by this revision. The admin device-health route reads it and reports `awaiting_instrumentation` until events exist. | Planned: battery level, charging flag, OS, and app build. No device name. | [Candidate battery alert](../../../backend/docs/runbooks/posthog-alerts.md#candidate-battery-alerts-not-yet-provisioned); not yet provisioned. |
| `Delete Account Confirmed` | Flutter mobile and macOS desktop | User confirms deletion, before the backend wipe: [`DeleteAccountPage`](../../../app/lib/pages/settings/delete_account.dart) and [`SettingsContentView`](../../../desktop/macos/Desktop/Sources/MainWindow/Pages/Settings/Components/SettingsContentView+SettingsUpdates.swift) | No event or person properties. | Not alerted; intent denominator only. It is not proof that the wipe completed. |
| `Account Deletion Wipe Completed` | Backend account-deletion worker | Only after required derived-data deletion and authoritative Firestore deletion succeed; completion-status persistence is then attempted: [`background_wipe_user_data`](../../../backend/services/users/account_deletion.py) | `duration_seconds`, `vectors_deleted`, `recordings_deleted`, required/best-effort failure counts, bounded operation names in `failed_operations`. No `uid` property beyond PostHog `distinct_id`. | [Specified: weekly unique people](../../../backend/docs/runbooks/posthog-alerts.md#weekly-volume-contract); not yet provisioned. |
| `Account Deletion Wipe Failed` | Backend account-deletion worker/reconciler | On a wipe exception and when the reconciler claims a stale `running` wipe: [`background_wipe_user_data` and `reconcile_pending_deletion_wipes`](../../../backend/services/users/account_deletion.py) | Bounded operation names in `failed_operations`, non-negative `retry_count`, boolean `terminal`. No raw error and no `uid` property beyond `distinct_id`. | Not alerted by the weekly volume contract; investigate alongside the completed/confirmed gap. |

## Other regression-alert events

| Event | Owning surface | Emission contract and authoritative emitter | Key properties / person properties | Alert |
|---|---|---|---|---|
| `Sign In Completed` | macOS desktop | After a successful Apple or Firebase-provider sign-in: [`AuthService`](../../../desktop/macos/Desktop/Sources/AuthService.swift) | Bounded auth `provider`. No event-level email/name. | [Specified: weekly unique people](../../../backend/docs/runbooks/posthog-alerts.md#weekly-volume-contract); not yet provisioned. |
| `Account Created` | Flutter mobile OAuth | Once when Firebase's successful credential result authoritatively reports `isNewUser=true`: [`AuthenticationProvider`](../../../app/lib/providers/auth_provider.dart) | `is_first_auth=true`, bounded auth provider, and `mobile_oauth` acquisition source. Identify also sets `auth_method`, UTC `user_created_at`, and closed `user_role`. | Not alerted; account acquisition denominator. |
| `Memory Created` | Flutter mobile and macOS desktop | After a server conversation/recording is created and reconciled: [`CaptureController`](../../../app/lib/services/capture/capture_controller.dart), [`AppState+ListenEvents`](../../../desktop/macos/Desktop/Sources/AppState/AppState+ListenEvents.swift), and [`TranscriptionStorage`](../../../desktop/macos/Desktop/Sources/Rewind/Core/TranscriptionStorage.swift) | Mobile: bounded `memory_id`, `memory_result`, `conversation_source`, `transcript_language`, `duration_seconds`, and recording hardware type and firmware revision (`not_applicable` for phone). Does not read transcript text to derive length, word, or speaker counts. macOS: bounded `conversation_source` plus `duration_seconds` when known. No transcript text. | [Specified: weekly unique people](../../../backend/docs/runbooks/posthog-alerts.md#weekly-volume-contract); not yet provisioned. |
| `chat_agent_query_completed` | macOS desktop assistant | Emitted by the typed chat query lifecycle after a complete assistant response: [`ChatQueryTelemetryEvent.analyticsPayload`](../../../desktop/macos/Desktop/Sources/Chat/ChatQueryTelemetry.swift) | Non-negative `duration_ms`, bounded tool and screen-tool outcome fields, response length, and cost; no prompt or response text. | Not alerted; completed assistant-user activity series for the Omi TV usage panel. |
| `Chat Message Sent` | Flutter mobile and macOS desktop | On the user-send boundary: [`MessageProvider`](../../../app/lib/providers/message_provider.dart) and the macOS chat surfaces through [`AnalyticsManager.chatMessageSent`](../../../desktop/macos/Desktop/Sources/AnalyticsManager.swift) | Message length/count only, attachment/context booleans and counts, bounded source; no message text. No person properties. | [Specified: weekly unique people](../../../backend/docs/runbooks/posthog-alerts.md#weekly-volume-contract); not yet provisioned. |
| `Upgrade Succeeded` | Flutter mobile | After the subscription purchase/restore result succeeds: [`PlansSheet`](../../../app/lib/pages/settings/widgets/plans_sheet.dart) | No event or person properties. | [Specified: weekly unique people](../../../backend/docs/runbooks/posthog-alerts.md#weekly-volume-contract); not yet provisioned. |
| `Firmware Update Started/Completed/Failed` | Flutter mobile Omi pendant DFU | At the authoritative Nordic DFU or MCU Manager start and terminal callbacks: [`FirmwareMixin`](../../../app/lib/pages/home/firmware_mixin.dart) | Opaque attempt ID, closed protocol, from/to firmware versions, and bounded failure class. Native error messages and device IDs are excluded. | Not alerted; firmware reliability funnel. |
| `Subscription Plan Changed` | Flutter mobile | After a reactivation or checkout returns success: [`PlansSheet`](../../../app/lib/pages/settings/widgets/plans_sheet.dart) | Closed previous/new plan identifiers, billing interval, and `mobile_checkout` source. | Not alerted; subscription transition analysis. |

Mobile search-completion events (`Search Query Entered`, `Conversation Detail Search Query Entered`, `Fact Searched`, and `Apps Searched`) share the content-free fields `query_length`, `query_word_count`, `results_count`, and closed `search_surface`. Raw query text is never emitted.

`Conversation Created` is not an Omi PostHog event: both current conversation
emitters retain the historical name `Memory Created`.

## Final infrastructure dispositions

These follow the frozen transport contract. Legacy PostHog events stay until the parent records real parity. This dictionary does not switch consumers.

| Event | Disposition | Consumer after acceptance |
|---|---|---|
| Recording Upload Started / Completed / Failed | Move after parity. Dual-write during canary. HTTP 202 is accepted custody, not durable completion. | Durable upload aggregates / Grafana |
| Conversation Processing Completed | Move after parity. Completion is the client-visible processing row. | Client-visible completion aggregates / Grafana |
| Capture Ingress Health; Capture Wedge Detected | Move after parity | Ingress and recovery aggregates / Grafana |
| Device Session Ended | Move after parity | Session aggregates / Grafana |
| Screen Task Frame Terminal | Move exact counters and histograms after parity | Screen-task aggregates / Grafana |
| `desktop_health_event` | Keep. Shadow voice and fallback now. Retire only after the voice panel and fallback triage both pass. | Admin voice reader and fallback triage |
| Device Disconnected Detailed (mobile); Device Disconnected (macOS) | Keep | Repaired connection-balance PostHog consumer |
| Device Connected | Keep, platform and vendor segmented | Product and connection balance |
| Recording Requested | Keep. `request_origin` is `explicit_user`, `automatic_roll`, or `unknown`. Session rolls are `automatic_roll`. | PostHog capture-session preparation. User-attempt funnels use `explicit_user` only. |
| Mobile Render Observation | Delete routine PostHog. Bounded opt-in local debug only. | Local diagnostics |
| `wal_transcript_coverage` | Delete the PostHog duplicate | Existing debug log |
| Suggestion Assistant Gate Outcome | Keep eligible and consumed. Suppress repeated `skippedDwell` / `skippedCooldown`. | PostHog product evaluation outcomes |
| Recording Started / Start Failed, Memory Created, onboarding, chat, purchases, product outcomes | Keep | Existing PostHog consumers |

Chat and product analytics stay on PostHog. The admin reliability reader's replacement flag defaults off (`RELIABILITY_REPLACEMENT_READER=on` plus an explicit `RELIABILITY_REPLACEMENT_CUTOVER` UTC day). Transport shadow and retirement flags are independent and are not read by this reader. Direct BigQuery billing (`lib/services/gcp-billing.ts`) and plan economics (`lib/services/plan-economics.ts`) are unchanged. There is no PostHog GCP aggregate.


## Ingestion sampling

**PostHog is for product analytics only.** Debugging and health signals
(failures, retries, health samples, wedge/stuck/coverage observations) go to the
client telemetry collector (#21449) and Prometheus, not to PostHog. Ruling:
David Zhang, 2026-11-23 (SCA-3665). The savings target is under $500 a month
on the vendor billing projection. David set a standing $700/month ceiling
on December 7, 2026 (SCA-3921).

The ingestion config lives in
[`contracts/analytics/posthog.json`](../../../contracts/analytics/posthog.json):
the ordered Hog transformations, the keep-list, the 2%
default, warehouse syncs, the budget and price tiers, and one entry per event
with its measured `est_events_per_day`, `identified`, `purpose` and `reader`.
It is the source of truth; this page does not repeat its rates.

The repository is public. An event that counts users, sign-ins, onboarding or
subscriptions, and every event kept at 100%, carries one of the two group
averages in `measured.private_counts` instead of its own count. The groups add
up to the measured total, so the cost estimate holds. Read real counts in
PostHog and keep them out of the file, its notes and the pull request.

To change sampling:

1. Edit `contracts/analytics/posthog.json` in a pull request. Never PATCH a Hog
   function or warehouse schema through the API by hand.
2. CI (`mobile-event-registry` in `.github/checks-manifest.yaml`) runs
   `scripts/check_posthog_config.py`. It prints
   `PostHog estimate: $X/mo (base $Y/mo, delta $Z)` and fails when an event kept
   at 100% has no measured estimate or no reader, when a debug/ops event is
   kept above 2% without an unexpired waiver signed by David Zhang, when the
   estimate exceeds the standing ceiling in `budget.monthly_usd`, when
   `feature_flags.measured_requests_per_day` is missing, or when a warehouse
   schema full-refreshes more than 1M rows per run. It also prints the
   estimate at flags = 0.
3. After merge, the release owner runs `scripts/posthog/apply.py plan`, then
   `apply --snapshot-dir DIR` from `main`. A missing managed sampler, a missing
   enablement readback, or an `enabled` mismatch blocks all patches. Release
   verifies and restores sampler enablement to the reviewed value in PostHog,
   then reruns the plan for the same rollout step before applying it. Apply
   saves the before-state even when blocked by this gate. `apply.py drift`
   exits 1 on every difference. The release owner runs it after each apply.
   A daily schedule is tracked in SCA-3665.

Keep-list membership exempts an event from the 2% default; a later sampler in
the file can still sample it. `$` events (except `$rageclick`) and names
containing `onboard`, `paywall`, `subscri`, `purchase`, `checkout`, `trial`,
`plan`, `pricing`, `upgrade`, `signup`, `sign up`, `sign in`, `login` or
`experiment` pass by a rule in the keep-list function's source, not its inputs.

### iOS AccessorySetupKit upgrade and Connect

- `Accessory Setup Migration` is a process-launch summary for installs with saved BLE
  peripherals. Read `reason` with `picker_started` and the bounded persisted attempt
  count. `remaining_count` counts unresolved migration candidates. An absent
  `authorized_count` means activation did not yield an active session. `error`, when
  present, is an AccessorySetupKit numeric code.
- `Connect Accessory Saved Device` records `saved_device_authorized` once per Connect
  panel visit with a saved BLE device and an active ASK snapshot. The comparison
  includes every authorized accessory, even when its descriptor cannot produce a row.
- `Connect Accessory Listed Device` records one terminal outcome per row attempt.
  `timeout` is the pairing flow's deadline, `failed` includes failures returned by
  the connection layer, and `stopped` covers leaving the flow or stopping its attempt.
  Pairing a new device is measured separately by `Connect Accessory Picker`.
- `Connect Accessory Picker` and `Onboarding Accessory Picker` also carry what the
  sheet's discovery found (omi#27313). `discovery_filtered` is false below iOS 26.1,
  where the sheet lists its own finds and nothing else is observed. On iOS 26.1 and later:
  - `found_count` counts discovery events and `rows_shown` counts the rows listed.
  - `found_<entry>` counts finds per catalog descriptor, for example `found_limitless_name`.
    `found_kind_<service|name|company|unmatched>` counts them per descriptor kind. iOS 26.3
    hands back an empty descriptor, so a find is classified from its advertisement.
  - `limitless_ad_service` and `limitless_ad_no_service` count Limitless finds whose
    advertisement does or does not list the Limitless service UUID. When no primary catalog
    service matches, a single catalog UUID in service data also counts as advertised.
  - The discovery query reports single-row Limitless picks that discovery could not classify
    as a subset of unmatched finds. A selection alone gives no evidence of a name or service.
  - `picker_empty` marks a closed sheet that never listed a row.

  Every value is a bounded count; no event carries identifiers or names. Use the
  [discovery query](../../../contracts/analytics/consumers/ios-accessory-picker-discovery.sql).

SCA-6563 keeps `Connect Accessory Picker` in full.

The [HogQL outcomes query](../../../contracts/analytics/consumers/ios-accessory-setup-outcomes.sql)
groups the four events by app namespace, build, and their outcome fields.
The three new events inherit the 2% default. Measure seven complete days
after release before proposing full coverage. Keeping the migration diagnostic
above 2% also requires an unexpired waiver signed by David Zhang. #27681
retains that event-level requirement under the $700 monthly ceiling.
The cost model omits events with no measured volume, so its current
estimate does not price the three new streams.

### Reading sampled events

Every kept event from a sampled stage carries the numeric `omi_sample_pct`
property; untagged rows were kept at 100%. Weight each row by
`100 / omi_sample_pct` before grouping (`SAMPLE_WEIGHT_SQL` in
`lib/posthog-sampling.ts`); for unique users divide by the largest rate seen, as
the Device Signals rules do. Do not multiply ratios after aggregation. The
sampler hashes `distinct_id`, so a sampled user's events are all kept or all
dropped: quantiles and per-user sequences stay valid on the sample, and
minimum-sample guards should count sampled users. Build every new count this
way, so its event can be sampled later without a code change; do not ask for
an event to be kept at 100% instead.

### Cost footguns

- **Identified events cost about 3x anonymous ones** (the enhanced-persons
  add-on bills every event with a person profile on top of the event itself).
- **Estimate from measured volume, never a guess.** Use the 7-day HogQL count
  reweighted by `omi_sample_pct`; earlier agent estimates were 2-6x low.
- **Per-device retry storms dominate.** `Recording Upload Failed` runs about
  140 events per device per day; one noisy device class outweighs a whole
  funnel.
- **A warehouse `full_refresh` re-bills every row on every run.** The raw GCP
  billing export (31M rows, weekly) was the largest single line in 2026-11.
- **Feature-flag requests are billed too**, separately from events. Current
  mobile, desktop and web clients block PostHog `/flags` and read Omi flags;
  the remaining requests come from older builds still in the field. The check
  prices them from `feature_flags.measured_requests_per_day`; refresh it from
  `/api/billing/usage` when it moves. Never set a flag billing limit.
- **Setting `$process_person_profile=false` in a transformation does nothing**
  for billing. Sent from the client it still does nothing for a signed-in
  user: an event whose `distinct_id` already has a person profile is billed
  as identified (PostHog `person_mode` `force_upgrade`). About 99% of Omi's
  events are identified, so each extra million events costs about $104.

### Debugging events and Device Signals (2026-11-23)

David's ruling for SCA-3665: `Capture Wedge Detected`, `Local WAL Stuck`,
`Recording Start Failed` and `Recording Upload Failed` are sampled at 2%;
other debugging and health events are dropped from PostHog unless a product
reader needs them (the drop list is in `contracts/analytics/posthog.json`).
The Device Signals alert rules read these events from PostHog, so they are
coarse at 2% (one sampled device stands for about 50) and the dropped events
no longer reach any alert, until SCA-3922 moves the alerts to the client
collector and Prometheus.

### Product events sampled at 2% (2026-11-23)

David's ruling for SCA-3665: the $500 target includes product sampling.
`Device Session Ended`, `Memory Created` and `Recording Started` left the
keep-list and take the 2% default, like the rest of the recording journey
(`Recording Requested`, `Recording Completed`, `Recording Observation`,
`Device Connected`), on the same `distinct_id` hash. Readers that count them
weight by `omi_sample_pct`:

Per-account capture frequency does not survive this sampling: reweighting
restores counts, not which days one account captured. The server's
`Capture Day Marked` (`backend/docs/server-product-telemetry.md`) exists for
that: one row per account per captured UTC day. Readers that need "captured on
N days" use it; readers that count captures keep the weights below. The
keep-list lists it, so it is kept for every account from the apply that follows
its PR.

The new-account MCP set-up funnel (opened set-up, connected a client, retrieved)
reads the mobile `Add MCP Server Opened`, `MCP Active` and `MCP Daily Activity`.
`Add MCP Server Opened` is kept in full from the same apply. `MCP Active` (one
row per account and client per UTC day) is kept in full from the apply that
follows its own change. Before that apply it took the 2% default (since
2026-10-17), so earlier account counts need the `omi_sample_pct` weight and the
funnel's "connected" step reads low for earlier sign-up weeks.

- Omi TV qualified actors (`activityQuery`, `mauOffsetsQuery` in
  `lib/wall-posthog.ts`): an actor seen only through saved captures counts
  100/pct; one with foreground or MCP activity counts once. Saved creators,
  cohort `captured` and device-funnel `conv1`/`conv7` weight each person by
  100/pct of the rows that show the outcome.
- `viral-metrics` weights activation per signup, saved conversations per row,
  and each conversation creator once per day at their highest saved-row rate.
- Omi TV weekly growth population uses the same weights as the activity
  snapshot. Weeks touching November 23, 2026 UTC or later omit growth
  transitions, quick ratio and stickiness because the sampled capture stream
  lacks the days and transitions needed for those measures. The L1–L7 (Power
  users) distribution counts foreground-or-MCP days (`__fgdays_` rows), which
  are never sampled, so it is shown for every week; capture-only days are left
  out on both sides of the cutover. The BigQuery rollup emits only `__days_`
  rows, so with the rollup on, a week it serves has no Power users bar.
- BigQuery's `daily-1` Omi TV reader serves historical windows ending at or
  before November 23, 2026 00:00 UTC. Later windows use HogQL, even if BigQuery
  reports full coverage. The writer skips scheduled dates and rejects
  backfills on and after the cutoff. Deploy the updated admin reader before
  step A.

Activation's two-day rule, retention curves, established users, capture-source
segments and the saved insights listed in PR #26119 still read low for people
seen only through sampled events. Recording-journey ratios in the scorecard stay unbiased because the
whole journey is sampled per user; its counts are at 2% scale. Small groups
are noisy: one sampled person stands for 50.

`MCP Tool Use Succeeded` is replaced by the server's `MCP Daily Activity`
rollup (`backend/docs/server-product-telemetry.md`). Step A keeps raw successes
at 100%. Generate its temporary configuration from the checked-in file:

```sh
jq --arg raw 'MCP Tool Use Succeeded' '
  .functions |= map(
    if .kind == "keep_list" then .events |= (. + [$raw] | unique)
    elif .kind == "drop" then .events |= map(select(. != $raw))
    else . end
  )' contracts/analytics/posthog.json > posthog-step-a.json
python3 scripts/posthog/apply.py plan --config posthog-step-a.json
python3 scripts/posthog/apply.py apply --config posthog-step-a.json --snapshot-dir <dir>
```

After step A, drift against the checked-in file should show only this event's
keep-list and drop-stage input changes. At step B, plan and apply the
checked-in file after the first full UTC day matches the raw-row reader.

CI enforces the standing $700/month ceiling in `budget.monthly_usd`, which
has no expiry or renewal. The vendor billing projection target is under
$500/month. Event-level sampling waivers expire and allow only the specified
debug/ops event to exceed 2%. The cost estimate includes traffic from waived
events.

Four events with only presence checks or long-unviewed insights as readers
also take the 2% default:
`Rewind Screenshot Viewed`, `Battery Indicator Clicked`,
`Apple Reminders Sync Completed` and `Action Items Page Opened`.

### Sampled windows on 2026-10-17

Some events were sampled at 5%, then 2%, for a few hours before they returned to 100%. Counts in these windows read low; outside them the counts are complete.

- `App Session Started`: ~04:00Z–10:14Z. Saved insights `EblY7Tul` Downloads per day, `L0xHnHgX` Country breakdown, `e8wp6WgL` iOS vs. Android, `bZShNqgU` Mobile vs. Desktop and `ViHw9RI8` DAU / WAU carry a note.
- Admin-read events (crash rate, releases, macOS versions, device health, desktop ratings, desktop prompts, floating-bar usage, notifications, K-factor): ~04:00Z–10:53Z.
- `Task Extracted`, `Device Disconnected`, `Action Items Page Opened`: ~04:00Z–~10:12Z.
- `Recording Upload Failed`: 3% from ~04:25Z to ~10:05Z, then 100% until ~11:25Z. Since ~11:25Z it is sampled (10%, then 3% and 2% from 2026-11-23), not complete; the current rate is in `contracts/analytics/posthog.json`.

Readers that still see sampled events without weights:
`Product Journey Outcome` (2%) in
`contracts/product-telemetry/posthog/journey-scorecard.hogql` and
`experiment-comparison.hogql`; `Device Connected` (2%) in the
`backend/docs/runbooks/posthog-alerts.md` spec and
`lib/telemetry/connection-balance.ts` (fixture-only). Broad all-event readers
(retention, DAU trends, activation first-seen) also mix in sampled long-tail
events. Fix the reader with the weight above rather than adding the event to
the keep-list.

The `desktop_health_event` readers (response-reliability physical voice and
both fallback-triage queries) weight each row by its `omi_sample_pct` tag,
which every row has carried since the 2026-10-17T03:43:08Z cutover; earlier
rows weigh one. Duration sums receive the same weight as event counts, and
success/failure ratios remain ratios. Do not multiply already-weighted
fallback tallies again. Chat, legacy floating-voice, and unsampled
replacement aggregate rows are unchanged.
