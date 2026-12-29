// Realtime capture execution engine: socket streaming, STT/codec configuration,
// permissions, geolocation, and recording-preserving recovery for live sessions.
//
// Async work that can outlive a session checks a generation token and effects cross the
// explicit seams in capture_seams.dart, because stale callbacks after stop or
// device/account switches were the recurring capture-corruption incidents. The
// ownership reducer lives in capture_coordinator.dart; this controller executes
// (OWNERSHIP.md).
import 'package:crypto/crypto.dart' show sha256;
import 'package:omi/services/experiments/locked_park_v2.dart';
import 'package:omi/services/telemetry/capture_intervals.dart';
import 'package:omi/services/telemetry/phone_resource_observations.dart';
import 'package:omi/services/capture/capture_speaker_assignment.dart';
import 'package:omi/models/voice_question_result.dart';
import 'package:omi/services/capture/live_held_audio_state.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/capture/local_stt_custody.dart';
import 'package:omi/services/freemium_transcription_service.dart';
import 'package:omi/services/sockets/local_stt_failure.dart';
import 'dart:async';

import 'package:omi/services/capture/uplink_silence_timer.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/sync_wake_scope.dart';
import 'dart:convert';
import 'package:permission_handler/permission_handler.dart';
import 'package:omi/services/audio_sources/microphone_input.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'dart:io';

import 'package:omi/utils/analytics/analytics_manager.dart' show AnalyticsManager;
import 'package:omi/utils/boot_clock.dart';
import 'package:omi/utils/hot_path.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/services/experiments/native_locked_bg_park.dart';
import 'package:omi/services/experiments/paused_pendant_reminder.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/services/experiments/phone_microphone_gate.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/utils/id_token_claims.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

import 'package:flutter_provider_utilities/flutter_provider_utilities.dart';
import 'package:path_provider/path_provider.dart';
import 'package:omi/services/capture/capture_evidence_identity.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/speaker_labels.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/capture/button_action.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/services/capture/background_socket_health.dart';
import 'package:omi/services/capture/capture_coordinator.dart';
import 'package:omi/services/capture/capture_end.dart';
import 'package:omi/services/capture/end_checkpoint.dart';
import 'package:omi/services/capture/calendar_capture_gap_monitor.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/capture_lifetime.dart';
import 'package:omi/services/capture/capture_metrics_tracker.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/capture/device_mute_sync.dart';
import 'package:omi/services/capture/conversation_source_for_device.dart';
import 'package:omi/services/capture/conversation_location_capture.dart';
import 'package:omi/services/capture/native_ble_stream_config.dart';
import 'package:omi/services/capture/freemium_threshold_tracker.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/capture/recording_lifecycle_telemetry.dart';
import 'package:omi/backend/http/shared.dart' show accountDeletionWebSocketCloseCode;
import 'package:omi/services/telemetry/client_telemetry.dart';
import 'package:omi/services/capture/capture_policy.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/power_signpost.dart';
import 'package:omi/services/capture/capture_session_owner.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/capture/capture_continuity_monitor.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/capture/finish_outcome.dart';
import 'package:omi/services/capture/home_row_telemetry.dart';
import 'package:omi/services/capture/lead_agent_voice_capture.dart';
import 'package:omi/services/capture/live_finalize_gate.dart';
import 'package:omi/services/capture/locked_uplink_park.dart';
import 'package:omi/services/capture/optimistic_processing.dart';
import 'package:omi/services/capture/speaker_suggestions.dart';
import 'package:omi/services/capture/manual_live_labels.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/sync_health_watchdog.dart';
import 'package:omi/services/voice_playback/omi_voice_playback_service.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/sockets/pure_socket.dart' show ListenProgress;
import 'package:omi/services/sockets/transcription_service.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/capture/capture_ingress_health.dart';
import 'package:omi/services/audio_sources/ble_device_source.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/limitless_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/mobile_standard_batch.dart';
import 'package:omi/services/wals/native_recording_directory.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_words_coordinator.dart';
import 'package:omi/services/live_preview/live_words_route.dart';
import 'package:omi/services/live_preview/local_preview_admission.dart';
import 'package:omi/services/experiments/android_background_batch_journal_gate.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/image/image_utils.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/services/battery_widget_service.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/app_globals.dart';

import 'package:omi/backend/schema/message_event.dart'
    show
        MessageEvent,
        MessageServiceStatusEvent,
        ConversationProcessingStartedEvent,
        ConversationSessionEvent,
        ConversationEvent,
        LastConversationEvent,
        SpeakerLabelSuggestionEvent,
        TranslationEvent,
        PhotoProcessingEvent,
        PhotoDescribedEvent,
        FreemiumThresholdReachedEvent,
        SegmentsDeletedEvent,
        SttCapLiveHeldEvent;

part 'capture_socket_event_listener.dart';
part 'capture_speaker_events.dart';
part 'capture_transcript_snapshot.dart';
part 'capture_uplink_policy.dart';
part 'capture_live_recovery.dart';
part 'capture_continuity_watch.dart';
part 'capture_phone_discard.dart';
part 'capture_voice_questions.dart';
part 'capture_conversation_custody.dart';
part 'capture_microphone.dart';
part 'capture_pendant_mute.dart';
part 'capture_frame_routing.dart';
part 'capture_transcription_route.dart';
part 'capture_in_progress_poll.dart';

enum _VoiceCommandTrigger { toggle, legacyLongPress }

class CaptureController extends ChangeNotifier
    with MessageNotifierMixin, CaptureSpeakerAssignment
    implements ITransctiptSegmentSocketServiceListener, ListenCustodyReceiptListener, LiveWordsCapture {
  static const MethodChannel _nativeBleTranscriptChannel = MethodChannel('com.friend.ios/native_ble_transcript');
  static const int _maxInProgressConversationRefreshAttempts = 30;
  static const Duration _inProgressConversationRefreshInterval = Duration(seconds: 2);

  final ConversationLocationCapture _conversationLocationCapture;
  final Future<void> Function()? _inProgressConversationLoader;
  final Future<List<String>?> Function()? _nativeTranscriptDrain;
  final Future<BleAudioCodec> Function(String deviceId)? _audioCodecLoader;
  // Controllable external boundaries (capture_seams.dart). Null means the
  // production default: the shared singletons, wall clock, and dart:async
  // timers — identical behavior to before these seams existed.
  final IWalService? _walServiceOverride;
  final CaptureAuthBoundary? _authOverride;
  final DateTime Function()? _nowOverride;
  final CaptureScheduling? _schedulingOverride;
  final CaptureBleListeners? _bleListeners;
  final CaptureConversationSocketOpen? _openSocketOverride;
  final CaptureSessionOwner? _sessionOwner;
  final SharedPreferencesUtil _preferences;
  final Future<bool> Function(String deviceId, int level)? _speakerHaptic;
  final Future<CreateConversationResponse?> Function()? _processInProgressConversationOverride;
  final Future<InProgressProcessOutcome> Function()? _processInProgressOutcomeOverride;
  final InProgressConversationRequestSender? _processRequestSender;
  final _PhoneDiscardState _phoneDiscard;
  final Future<DeviceConnection?> Function(String deviceId)? _deviceConnectionLoader;
  final Future<void> Function(String deviceId)? _pendantReconnectLoader;

  /// Whether the reader disconnected this pendant themselves; null uses the
  /// device service's own answer in the production reconnect path.
  final bool Function(String deviceId)? _pendantReconnectBlocked;
  final ValueListenable<PhoneCallState>? _omiCallState;
  int _callCaptureEpoch = 0;
  final CaptureNativeWriterGate _nativeWriterGate;
  final CaptureWedgeMonitor? _wedgeMonitorOverride;
  void Function(String deviceId, int byteCount)? _ingressByteObserver;
  Geolocation? _sessionGeolocation;
  int _sessionGeolocationGeneration = 0;
  bool _sessionGeolocationPublishedToWal = false;
  final RecordingLifecycleTelemetry _recordingTelemetry;
  final Future<bool?> Function(String deviceId)? _deviceMuteReader;
  final Duration? Function() _sinceBoot;
  final Future<void> Function(String deviceId, bool muted)? _deviceMuteWriter;
  int _captureExplanationGeneration = 0;
  int? _deliveredExplanationGeneration;
  int? _announcedNoConversationGeneration;
  final CalendarCaptureGapMonitor? _calendarGapMonitor;
  MobileStandardBatch? _mobileStandardBatch;

  /// Lets a host test enter native park, which otherwise runs only on Android and iOS.
  @visibleForTesting
  static bool nativeParkForTesting = false;
  bool _mobileBatchOwnsSocketAudio = false;
  HomeRowTelemetry? homeRowTelemetry;
  LeadAgentVoiceCapture? leadAgentVoice;

  HomeCaptureKey? get _homeCaptureKey {
    final id = activeRecordingId;
    return id == null ? null : (recordingId: id, windowRevision: _conversationWindowRevision);
  }

  void noteHomeRowEndTap({String? conversationId}) {
    beginHomeRowEndTap(conversationId: conversationId)?.call(true);
  }

  void Function(bool)? beginHomeRowEndTap({String? conversationId}) {
    final key = _homeCaptureKey;
    return key == null ? null : homeRowTelemetry?.beginEndTap(key, conversationId: conversationId);
  }

  /// End checkpoint (experiment `end_checkpoint`): the last pendant transport index this phone
  /// received and when, and the End still waiting for its closing packet.
  int? _lastPendantPacket;
  int _endAudioRevision = 0;
  DateTime? _lastPendantPacketAt;
  int? _lastPendantPacketUs;

  /// Production clock for side effects that do not need a sample per packet.
  /// Virtual tests inject [_nowOverride] and still observe every packet.
  final Stopwatch _packetSideEffectClock = Stopwatch()..start();
  int _custodySampleAtMs = -1000;
  int _syncActivityAtMs = -60000;
  DateTime? _batchSilenceNowCached;
  int _batchSilenceNowAtMs = -1000;
  bool _socketHealthSawForeground = false;
  String? _socketHealthSampledId;

  static const int _custodySampleIntervalMs = 1000;
  static const int _syncActivityIntervalMs = 60000;
  static const int _batchSilenceIntervalMs = 1000;
  EndCheckpoint? _pendingEnd;

  /// End-of-recording clock for pendant audio the batch lane journals. Fed by
  /// the lane's VAD; reports through [captureEndReporter] when one is installed.
  final CaptureEndDetector _captureEnd = CaptureEndDetector();

  /// Home samples the existing speech clocks on its one-second tick. No audio listener or
  /// capture notifications are needed. Account-wide transcript snapshots have no local arrival.
  bool heardSpeechSince(DateTime cutoff) {
    final speech = _captureEnd.lastSpeechAt;
    if (speech != null && speech.isAfter(cutoff)) return true;
    final segment = segments.lastOrNull;
    final arrival = segment == null ? null : _segmentArrivals[segment.id];
    if (arrival != null && arrival * 1000 > cutoff.millisecondsSinceEpoch) return true;
    final line = livePreview?.lines.lastOrNull;
    final word = line?.endedAt ?? line?.spans.lastOrNull?.endedAt ?? line?.startedAt ?? line?.firstSeenAt;
    return word != null && word.isAfter(cutoff);
  }

  CaptureEndReporter? captureEndReporter;
  void Function(String recordingSessionId)? onMobileBatchCaptureEnded;

  void _reportCaptureEnd(CaptureEndSignal? signal) {
    if (signal == null) return;
    onMobileBatchCaptureEnded?.call(signal.recordingSessionId);
    final reporter = captureEndReporter;
    if (reporter != null) unawaited(reporter.report(signal));
  }

  void installMobileStandardBatch(MobileStandardBatch lane) {
    if (_captureControllerDisposed) {
      unawaited(lane.close());
      return;
    }
    _mobileStandardBatch = lane;
    lane.onSpeech = (recordingId, at, windowRevision) {
      _captureEnd.speech(recordingId, at);
      if (recordingId != null && windowRevision != null) {
        homeRowTelemetry?.speech((recordingId: recordingId, windowRevision: windowRevision), at);
      }
    };
    lane.authorize(_localPreview.admitted);
    lifetime.listenTo(lane.visibility, lane.visibilityChanged);
    lifetime.own(lane.close);
  }

  // Mobile local preview (lib/services/live_preview/README.md): display-only, never in [segments].
  late final _localPreview = LocalPreviewAdmission(
      now: _now,
      onChanged: () {
        if (!_captureControllerDisposed) notifyListeners();
      },
      schedule: (delay, callback) => _scheduling.once(delay, callback))
    ..mayBeVolatile = _walMayHoldOnlyInMemory;

  /// Local-preview custody probe: true unless the safety WAL reports this
  /// frame strictly durable (on disk, index saved, current generation).
  bool _walMayHoldOnlyInMemory(HeldPendantFrame frame) {
    final positioned = frame.positioned;
    final phone = _wal.getSyncs().phone;
    if (positioned == null || phone is! LocalWalSyncImpl) return true;
    return !phone.isFrameDurable(positioned);
  }

  /// Account cleanup discards the WAL tail. Preserve suppressed, not-yet-durable
  /// frames in the old owner's batch journal for later sync.
  bool _preserveSuppressedForAccountChange(List<HeldPendantFrame> frames) =>
      _localPreview.preserveForAccountChange(frames, _mobileStandardBatch, activeRecordingId,
          microphone: _capture.readModel.phoneOwnsCapture);
  LivePreviewController? get livePreview => _localPreview.preview;
  bool get localPreviewAdmitted => _localPreview.admitted;
  bool get liveWordsFallbackActive => _localPreview.fallbackActive;

  // Refusal revokes the socket grant, but setup remains available for this capture.
  bool get livePreviewNeedsSetup =>
      liveCaptureSource != null &&
      (_localPreview.engineUnavailableForCapture || (localPreviewAdmitted && livePreview?.engineUnavailable == true));

  /// Display only. Capture routing still uses [localPreviewAdmitted].
  bool get liveWordsShown => localPreviewAdmitted || _liveWordsInFront;
  bool _liveWordsInFront = false;

  @override
  bool get liveWordsUseCustomStt => _socket?.customSttMode == true;
  @override
  final liveWordsRoute = LiveWordsRoute();

  @override
  bool get liveWordsLeftOutByTour =>
      _localPreview.leftOutByTour &&
      !_localPreview.engineUnavailableForCapture &&
      _localPreviewRefusal(pendantTapCodec, customStt: _socket?.customSttMode == true) == null;

  /// The codec of the pendant packets on the device audio tap.
  BleAudioCodec get pendantTapCodec => _localPreview.pendantCodec;

  @override
  void sealOpenPhoneFile() => _mobileStandardBatch?.sealForEnd();

  /// Reliability experiment live_words_cascade: told the instant of every End. Cuts the live words there
  /// and returns the words shown for the conversation being ended, for the End request (`live_tail`);
  /// null when the experiment is off or there are none. Set by the composition root.
  Map<String, Object?>? Function(DateTime endedAt)? liveWordsOnEnd;

  /// Experimental design: the server accepted the End pressed at that instant; the live words are cut
  /// there only now, so an End that fails or never answers leaves them on screen.
  void Function(DateTime endedAt)? liveWordsOnEndAccepted;

  // Experimental design: the instant of an End whose request has not been answered. An End pressed
  // again within [_endResendWindow] is the same End sent again, not a later one: the next
  // conversation must not lose the words spoken while the first request was lost.
  DateTime? _unansweredEndAt;
  EndCheckpoint? _unansweredEndCheckpoint;
  int? _unansweredEndAudioRevision;
  String? _unansweredEndWindow;
  static const _endResendWindow = Duration(minutes: 2);

  /// Reliability experiment end_open_conversation: the longest an End's request waits for the file queue.
  @visibleForTesting
  static Duration endDiskWait = const Duration(seconds: 2);

  @override
  void showLiveWordsInFront(bool value) {
    if (_liveWordsInFront == value) return;
    _liveWordsInFront = value;
    if (!_captureControllerDisposed) notifyListeners();
  }

  void installLivePreview(LivePreviewController preview) {
    if (_captureControllerDisposed) return preview.dispose();
    lifetime.own(_localPreview.install(preview, _captureFrameListeners));
    lifetime.listenTo(preview, _checkLocalPreviewEngine);
  }

  bool _appSuspended = false;
  Timer? _calendarGapTimer;
  Timer? _continuityTimer;

  final _captureEvidenceIdentity = CaptureEvidenceIdentity();

  String get _captureEvidenceRoot {
    final sync = _wal.getSyncs().phone;
    return _captureEvidenceIdentity.rootFor(sync, sync.captureEvidenceGeneration, _preferences.uid);
  }

  @override
  CaptureExternalActions externalActions;
  final Future<bool> Function(String, List<String>)? _excludeSpeaker;
  final SpeakerLineRejectionCall _excludeLine;
  DeviceOnboardingProvider? deviceOnboardingProvider;

  // Cache refresh for backend-created persons
  Future<void>? _peopleRefreshFuture;

  TranscriptSegmentSocketService? _socket;
  int _socketEventGeneration = 0;
  static const _silencePausedKey = 'uplinkSilencePaused';
  late final _pendantMuteRequests = _PendantMuteRequests(_preferences, _sinceBoot);
  _PendantMuteEvidence? _pendantMuteEvidence;
  Timer? _pendantMuteRetry;
  Timer? _pendantResumeExpiry;
  int _pendantMuteAttempts = 0;
  Object? _pendantMuteAttemptsLink;
  int _pendantLinksLost = 0;
  bool get silencePaused => _preferences.getBool(_silencePausedKey);
  late final _uplinkSilence = UplinkSilenceTimer(
    scheduling: lifetime,
    now: _now,
    timeout: () => UplinkSilenceTimer.fromPreference(_preferences.conversationSilenceDuration),
    onTimeout: () => unawaited(_dispatchLogged(UplinkSilenceElapsed(activeRecordingId))),
  );

  Future<void> resumeAfterSilence() async {
    if (_captureControllerDisposed) return;
    final outcome = await _dispatchWithResumeFence(const ResumeSilencePaused());
    outcome.throwIfFailed();
  }

  /// Charging wakes capture only when the timer paused it; manual mute wins.
  void onChargingStarted() {
    unawaited(_resumeSilenceLogged());
  }

  Timer? _keepAliveTimer;
  final _liveRecovery = _LiveRecoveryState();
  late final _lockedPark = _newLockedUplinkPark();
  ({String id, DateTime at})? _parkedRecording;

  /// One closure per controller, so an unpark clears only the hold this controller installed.
  late final bool Function() _parkedUplinkBacklogHold = _parkHoldsHistoricalUploads;
  late final void Function() _removeRingCustodyListeners;
  bool _ringCustodyCheckQueued = false;
  _NativeParkRetryKey? _nativeParkRetryKey;

  @visibleForTesting
  LockedUplinkPark get lockedUplinkParkForTesting => _lockedPark;

  static const Duration _rejectedTokenRefreshInterval = Duration(seconds: 30);
  DateTime? _lastRejectedTokenRefreshAt;
  DateTime? _keepAliveLastExecutedAt;
  bool _keepAliveReconnectInFlight = false;
  Timer? _inProgressConversationRefreshTimer;
  int _inProgressConversationRefreshAttempts = 0;
  bool _isRefreshingInProgressConversation = false;

  /// The in-progress poll is a display refresh: it waits while the app is in the background and runs
  /// once when the app returns.
  bool _inProgressConversationRefreshDeferred = false;

  IWalService get _wal => _walServiceOverride ?? ServiceManager.instance().wal;

  /// Audio taps for a caller that needs the sound itself (onboarding's dictation enrolls the voice
  /// and meters the level from the device's encoded packets.
  void Function(List<int> packet)? deviceAudioTap;

  // Extra tap listeners (the live preview); the slots above stay onboarding's.
  final _captureFrameListeners = AudioTapListeners();
  void addCaptureFrameListener(void Function(List<int>) listener) => _captureFrameListeners.add(listener);
  void removeCaptureFrameListener(void Function(List<int>) listener) => _captureFrameListeners.remove(listener);
  final _deviceAudioListeners = AudioTapListeners();
  final List<void Function(List<int> packet)> _deviceAudioListenerRegistry = [];
  void addDeviceAudioListener(void Function(List<int> packet) listener) {
    _deviceAudioListenerRegistry.add(listener);
    _deviceAudioListeners.add(listener);
  }

  void removeDeviceAudioListener(void Function(List<int> packet) listener) {
    if (!_deviceAudioListenerRegistry.remove(listener)) return;
    _deviceAudioListeners.remove(listener);
  }

  /// Set by a first-run step that explains a short capture itself: holds the generic notice.
  bool suppressShortCaptureNotice = false;

  /// The conversation-capture recorder. Resolves an injected override first so
  /// deterministic scenarios can drive the real pipeline through the production
  /// decision path, then falls back to the shared service manager.

  DateTime _now() => _nowOverride?.call() ?? DateTime.now();

  late final CaptureAuthBoundary _auth = _authOverride ?? CaptureAuthBoundary.production;
  late final CaptureLifetime lifetime = CaptureLifetime(_schedulingOverride ?? const WallClockCaptureScheduling());
  CaptureScheduling get _scheduling => lifetime;

  AudioSource? _activeSource;

  bool _isWalSupported = false;

  bool get isWalSupported => _isWalSupported;

  late final CaptureConnectivityBoundary _connectivity;
  late bool _isConnected;

  get isConnected => _isConnected;

  final MicrophoneInput Function() _makeMicrophone;
  final Future<bool> Function() _requestMicrophone;
  MicrophoneInput? _microphone;
  bool _micStarting = false;
  bool _micPermissionDenied = false;
  String _micStopReason = 'user_stopped';
  int? _requestedMicIntent;
  int _micCallEpoch = 0;
  int _micIntent = 0;
  String? _deletingCaptureOwner;
  bool _micUsedBatch = false;
  Timer? _micHealth;
  DateTime? _micLastBytes;

  DateTime? _micFlagRead;
  bool get _phoneEnabled {
    final now = _now();
    if (_micFlagRead == null || now.difference(_micFlagRead!) >= const Duration(minutes: 2)) {
      _micFlagRead = now;
      unawaited(_refreshMicrophoneGate());
    }
    return !PhoneMicrophoneGate.cachedDisabled && !_preferences.getBool(PhoneMicrophoneGate.killSwitchFlag);
  }

  bool get canStartPhoneMic =>
      !_captureControllerDisposed &&
      !_micStarting &&
      _preferences.uid.isNotEmpty &&
      _preferences.uid != _deletingCaptureOwner &&
      !_preferences.batchModeEnabled &&
      MicrophoneAccess.available &&
      _capture.state.phase == CapturePhase.idle &&
      _capture.state.suspended.isEmpty &&
      !_omiCallActive &&
      !isPendantAwaitingReconnect &&
      recordingState != RecordingState.systemAudioRecord &&
      _auth.isSignedIn() &&
      _phoneEnabled;

  /// Keep the pending Start mounted until permission and microphone admission settle.
  bool get showPhoneMicStart => _micStarting || canStartPhoneMic;

  Future<void> startPhoneMic() async {
    if (!canStartPhoneMic) throw StateError('Capture unavailable');
    _micIntent++;
    _micStarting = true;
    _micPermissionDenied = false;
    _requestedMicIntent = _micIntent;
    _micCallEpoch = _callCaptureEpoch;
    notifyListeners();
    try {
      final outcome = await _capture.dispatch(const MicrophoneStartRequested());
      if (_micPermissionDenied) throw const MicrophonePermissionDenied();
      outcome.throwIfFailed();
      if (!outcome.state.phoneOwns) throw StateError('Capture unavailable');
    } finally {
      _micStarting = false;
      _requestedMicIntent = null;
      if (!_captureControllerDisposed) notifyListeners();
    }
  }

  Future<void> stopPhoneMic() async {
    _micIntent++;
    final sessionKey = _capture.stagedReadModel.state.active?.sessionKey;
    if (sessionKey == null) return;
    final outcome =
        await _capture.dispatch(PhoneStopRequested(reason: 'user_stopped', userStop: true, sessionKey: sessionKey));
    outcome.throwIfFailed();
  }

  String? microphoneName;
  double microphoneLevel = 0.0;

  bool get outOfCredits => externalActions.isOutOfCredits ?? false;

  String? get topConversationId => externalActions.topConversationId;

  final FreemiumThresholdTracker _freemiumThreshold = FreemiumThresholdTracker();

  bool get freemiumThresholdReached => _freemiumThreshold.reached;
  int get freemiumRemainingSeconds => _freemiumThreshold.remainingSeconds;

  /// Whether user needs to take action (e.g., setup on-device STT)
  bool get freemiumRequiresUserAction => _freemiumThreshold.requiresUserAction;

  List<MessageEvent> _transcriptionServiceStatuses = [];
  List<MessageEvent> get transcriptionServiceStatuses => _transcriptionServiceStatuses;
  MessageServiceStatusEvent? _terminalTranscriptionFailure;
  MessageServiceStatusEvent? get terminalTranscriptionFailure => _terminalTranscriptionFailure;

  /// How long the custom STT endpoint has been unreachable, or null if it is
  /// not in use or is currently healthy.
  LocalSttFailure? _localSetupFailure;

  /// The plan's cloud minutes are spent and this phone is transcribing the session live (S17).
  bool _transcribingOnPhoneAtCap = false;
  bool get transcribingOnPhoneAtCap => _transcribingOnPhoneAtCap;

  /// This session's socket transcribes on the phone: the cap switch or a persisted on-device choice.
  bool _transcribingOnPhone = false;
  bool get transcribingOnPhone => _transcribingOnPhone;
  LocalSttFailure? get localSttFailure => customSttPollingSocket(_socket?.socket)?.localFailure ?? _localSetupFailure;
  Future<void> retryLocalTranscription() async {
    final polling = customSttPollingSocket(_socket?.socket);
    if (polling != null) {
      await polling.retryLocalTranscription();
    } else {
      await onRecordProfileSettingChanged();
    }
    notifyListeners();
  }

  Duration? get customSttBufferingDuration => customSttBufferingFor(_socket?.socket);
  SttBufferingReason? get customSttBufferingReason => customSttBufferingReasonFor(_socket?.socket);

  final _transcriptReads = <int, _TranscriptRead>{};

  late final CaptureMetricsTracker _metrics = CaptureMetricsTracker(onNotify: notifyListeners);

  double get bleReceiveRateKbps => _metrics.bleReceiveRateKbps;
  double get wsSendRateKbps => _metrics.wsSendRateKbps;
  int get lifetimeBleBytesReceived => _metrics.lifetimeBleBytesReceived;
  int get lifetimeWsSocketBytesSent => _metrics.lifetimeWsSocketBytesSent;

  /// Call this in initState of a widget that needs BLE/WS metrics
  void addMetricsListener() {
    _metrics.addMetricsListener();
  }

  /// Call this in dispose of a widget that uses BLE/WS metrics
  void removeMetricsListener() {
    _metrics.removeMetricsListener();
  }

  void setMetricsAppActive(bool active) {
    _metrics.setAppActive(active);
  }

  /// Check if any segment has a personId not in local cache.
  /// Uses Set difference for O(N+M) complexity instead of O(N*M).
  bool _hasMissingPerson(List<TranscriptSegment> segments) {
    final cachedIds = _preferences.cachedPeople.map((p) => p.id).toSet();
    final segmentPersonIds = segments.map((s) => s.personId).whereType<String>().toSet();
    return segmentPersonIds.difference(cachedIds).isNotEmpty;
  }

  CaptureController({
    CaptureExternalActions? externalActions,
    Future<bool> Function(String, List<String>)? excludeSpeaker,
    SpeakerLineRejectionCall excludeLine = rejectConversationLine,
    ConversationLocationCapture? conversationLocationCapture,
    Future<void> Function()? inProgressConversationLoader,
    @visibleForTesting Future<List<String>?> Function()? nativeTranscriptDrain,
    Future<BleAudioCodec> Function(String deviceId)? audioCodecLoader,
    RecordingLifecycleTelemetry? recordingTelemetry,
    MicrophoneInput Function()? microphoneInput,
    Future<bool> Function()? requestMicrophone,
    Future<bool> Function(String deviceId, int level)? speakerHaptic,
    IWalService? walService,
    CaptureConnectivityBoundary? connectivity,
    CaptureAuthBoundary? authBoundary,
    DateTime Function()? now,
    Duration? Function()? bootClock,
    CaptureScheduling? scheduling,
    SharedPreferencesUtil? preferences,
    CaptureBleListeners? bleListeners,
    CaptureConversationSocketOpen? openSocket,
    CaptureSessionOwner? sessionOwner,
    Future<CreateConversationResponse?> Function()? processInProgressConversation,
    Future<bool?> Function(String deviceId)? deviceMuteReader,
    Future<void> Function(String deviceId, bool muted)? deviceMuteWriter,
    Future<InProgressProcessOutcome> Function()? processInProgressOutcome,
    @visibleForTesting InProgressConversationRequestSender? processRequestSender,
    Future<bool> Function(String conversationId)? deleteDiscardedConversation,
    List<Duration> discardDeleteRetryDelays = const [Duration(seconds: 5), Duration(seconds: 30), Duration(minutes: 2)],
    Future<DeviceConnection?> Function(String deviceId)? deviceConnectionLoader,
    Future<void> Function(String deviceId)? pendantReconnect,
    bool Function(String deviceId)? pendantReconnectBlocked,
    ValueListenable<PhoneCallState>? omiCallState,
    CaptureNativeWriterGate? nativeWriterGate,
    CaptureWedgeMonitor? captureWedgeMonitor,
    CalendarCaptureGapMonitor? calendarGapMonitor,
    MobileStandardBatch? mobileStandardBatch,
  })  : _excludeSpeaker = excludeSpeaker,
        _excludeLine = excludeLine,
        externalActions = externalActions ?? const NoopCaptureExternalActions(),
        _conversationLocationCapture = conversationLocationCapture ?? ConversationLocationCapture(),
        _inProgressConversationLoader = inProgressConversationLoader,
        _nativeTranscriptDrain = nativeTranscriptDrain,
        _audioCodecLoader = audioCodecLoader,
        _makeMicrophone = microphoneInput ?? MicrophoneInput.new,
        _requestMicrophone = requestMicrophone ?? (() async => (await Permission.microphone.request()).isGranted),
        _recordingTelemetry = recordingTelemetry ?? RecordingLifecycleTelemetry(),
        _speakerHaptic = speakerHaptic,
        _walServiceOverride = walService,
        _connectivity = connectivity ?? CaptureConnectivityBoundary.production(),
        _authOverride = authBoundary,
        _nowOverride = now,
        _sinceBoot = bootClock ?? sinceBoot,
        _schedulingOverride = scheduling,
        _bleListeners = bleListeners,
        _openSocketOverride = openSocket,
        _sessionOwner = sessionOwner,
        _processInProgressConversationOverride = processInProgressConversation,
        _processInProgressOutcomeOverride = processInProgressOutcome,
        _processRequestSender = processRequestSender,
        _phoneDiscard = _PhoneDiscardState(
          retryDelays: discardDeleteRetryDelays,
          deleteOverride: deleteDiscardedConversation,
        ),
        _deviceConnectionLoader = deviceConnectionLoader,
        _pendantReconnectLoader = pendantReconnect,
        _pendantReconnectBlocked = pendantReconnectBlocked,
        _omiCallState = omiCallState,
        _nativeWriterGate = nativeWriterGate ?? const NoopCaptureNativeWriterGate(),
        _wedgeMonitorOverride = captureWedgeMonitor,
        _calendarGapMonitor = calendarGapMonitor,
        _preferences = preferences ?? SharedPreferencesUtil(),
        _deviceMuteReader = deviceMuteReader,
        _deviceMuteWriter = deviceMuteWriter {
    final seal = _sealSttRoute;
    SharedPreferencesUtil.beforeSttRouteChange = seal;
    lifetime.own(() {
      if (identical(SharedPreferencesUtil.beforeSttRouteChange, seal)) {
        SharedPreferencesUtil.beforeSttRouteChange = null;
      }
    });
    var retainedOnPhone = OnDeviceTranscriptionController.instance.shouldKeepAudioLocal;
    void onOverflowChanged() {
      final next = OnDeviceTranscriptionController.instance.shouldKeepAudioLocal;
      if (next == retainedOnPhone) return;
      retainedOnPhone = next;
      unawaited(_reconcileNativeBackgroundStreamingPolicy());
    }

    OnDeviceTranscriptionController.instance.addListener(onOverflowChanged);
    lifetime.own(() => OnDeviceTranscriptionController.instance.removeListener(onOverflowChanged));
    if (mobileStandardBatch != null) installMobileStandardBatch(mobileStandardBatch);
    _isConnected = _connectivity.initiallyConnected;
    // No link is up yet, so the widget may not go on saying what it said before.
    if (isPaused) {
      unawaited(Future<void>.microtask(_showMuteOnWidget)
          .catchError((Object e) => Logger.debug('[Capture] mute on widget failed: $e')));
    }
    // Local mute lives in capturePolicy (isPaused). On reconnect,
    // streamDeviceRecording() reads the pendant over BLE (device wins) and
    // falls back to this policy for firmware without the mute characteristic.
    lifetime.listen(_connectivity.changes, onConnectionStateChanged);
    final ble = _bleListeners ?? const BleBridgeCaptureListeners();
    final ingress = _ingressPort;
    if (ingress != null) {
      ingress.addIngressListener(_onIngressHealthChanged);
      lifetime.own(() => ingress.removeIngressListener(_onIngressHealthChanged));
    }
    ble.addBatchRecordingFinalizedListener(_onOfflineRecordingFinalized);
    unawaited(
      _recoverCaptureRestoreMarkers().catchError((Object e) {
        Logger.debug('[CaptureProvider] capture restore recovery failed: $e');
      }),
    );
    unawaited(_resumeDiscardDeletes().catchError((Object e) => Logger.debug('discard delete resume failed: $e')));
    lifetime.own(() => _calendarGapMonitor?.dispose());
    if (calendarGapMonitor != null) {
      lifetime.listenTo(calendarGapMonitor.localMeetings, _syncCalendarGapTimer);
      _syncCalendarGapTimer();
    }
    _installIngressByteObserver();
    _installLiveRecovery();
    unawaited(Future<void>.microtask(_reportButtonTapsBeforeEngine)
        .catchError((Object e) => Logger.debug('[Capture] tap report before engine failed: $e')));
    final omiCall = _omiCallState;
    if (omiCall != null) {
      omiCall.addListener(_onOmiCallStateChanged);
      lifetime.own(() => omiCall.removeListener(_onOmiCallStateChanged));
    }
    // A Bee bracelet's capture-live state follows its encryption status (key
    // installed, audio decoding), which changes outside the capture pipeline.
    // Rebuild the capture surfaces when it does, so "needs key / no audio"
    // clears the instant audio starts decoding and shows the instant it stops.
    void onBeeEncryptionChanged() {
      if (_recordingDevice?.type == DeviceType.bee && !_captureControllerDisposed) notifyListeners();
    }

    BeeDeviceConnection.encryptionStatus.addListener(onBeeEncryptionChanged);
    lifetime.own(() => BeeDeviceConnection.encryptionStatus.removeListener(onBeeEncryptionChanged));
    lifetime.own(() {
      ble.removeBatchRecordingFinalizedListener(_onOfflineRecordingFinalized);
      _bleBytesStream?.cancel();
      _audioSubscriptionErrors?.cancel();
      _blePhotoStream?.cancel();
      _bleButtonStream?.cancel();
      _bleButtonTapsStream?.cancel();
    });
  }

  Future<void> setHomeForegroundRequired(bool required) async {
    await _sessionOwner?.setHomeForegroundRequired(required);
  }

  Future<void> _setCaptureForegroundRequired(bool required) async {
    final owner = _sessionOwner;
    if (owner == null) return;
    await owner.setForegroundRequired(required);
  }

  bool get _calendarCaptureOwns => _capture.state.pendantOwns || _capture.state.callActive;

  void _syncCalendarGapTimer() {
    _calendarGapTimer?.cancel();
    _calendarGapTimer = null;
    final monitor = _calendarGapMonitor;
    if (_captureControllerDisposed || _appSuspended || monitor == null) return;
    final now = _now();
    final due = monitor.nextCheckAt(now, captureOwns: _calendarCaptureOwns);
    if (due == null) return;
    _calendarGapTimer = lifetime.once(due.difference(now), () {
      _calendarGapTimer = null;
      unawaited(_checkCalendarCaptureGap());
    });
  }

  Future<void> _checkCalendarCaptureGap() async {
    await _calendarGapMonitor?.check(
      _now(),
      captureOwns: () => _calendarCaptureOwns,
      gapReason: () => _calendarCaptureOwns ? null : 'not_capturing',
      phase: () => _capture.state.phase.name,
    );
    _syncCalendarGapTimer();
  }

  void onAppLifecycleChanged(AppLifecycleState state) {
    if (_captureControllerDisposed) return;
    if (state == AppLifecycleState.resumed) {
      onAppResumed();
      return;
    }
    if (state == AppLifecycleState.paused) _lockedPark.appPaused();
    if (!_appSuspended) {
      _appSuspended = true;
      if (LockedParkV2.enabled) {
        _metrics.setAppActive(false);
        if (_recordingDevice != null) _syncContinuityWatch();
      }
      _syncCalendarGapTimer();
      _deferInProgressConversationRefresh();
    }
  }

  void onAppResumed() {
    if (_captureControllerDisposed) return;
    if (_appSuspended) {
      _appSuspended = false;
      _metrics.setAppActive(true);
      if (_recordingDevice != null) _syncContinuityWatch();
    }
    _lockedPark.appResumed();
    _syncCalendarGapTimer();
    _resumeInProgressConversationRefresh();
    unawaited(_resumeSilenceLogged());
    _recoverCaptureOnResume();
  }

  /// Called from the proxy provider on every upstream notify (conversations,
  /// chat, people, usage). Only an actual change of the backing actions is a
  /// capture state change; re-notifying here would rebuild every capture
  /// listener, and DeviceProvider after it, on each chat token or list refresh.
  /// Called from the proxy provider on every upstream notify (conversations,
  /// chat, people, usage). Only an actual change of the backing actions is a
  /// capture state change; re-notifying here would rebuild every capture
  /// listener, and DeviceProvider after it, on each chat token or list refresh.
  void updateExternalActions(CaptureExternalActions? actions) {
    final next = actions ?? const NoopCaptureExternalActions();
    if (next == externalActions) return;
    externalActions = next;
    notifyListeners();
  }

  BtDevice? _recordingDevice;
  BtDevice? _sessionRecordingDevice;

  /// Monotonic fence for pendant identity changes: bumped synchronously on every
  /// recording-device notification so an in-flight socket/BLE open that awaited a
  /// codec or resolver result cannot install transport across a same-id ABA.
  int _deviceIdentityRevision = 0;
  LimitlessDeviceConnection? _limitlessAudioConnection;

  /// Depth of in-flight `reconnectActiveCaptureForTesting` probes. Nonzero only
  /// under explicit testing probes; while held, `updateRecordingDevice` may
  /// retire the session generation synchronously for pre-coordinator fixtures
  /// that assert the retirement eagerly — but only while no coordinator owner is
  /// committed (`idle`), never under a real pendant/phone/call session where the
  /// queued `DeviceUpdated` roll must stay the only retirement.
  int _testingReconnectProbeDepth = 0;

  CaptureWedgeMonitor get _wedgeMonitor => _wedgeMonitorOverride ?? CaptureWedgeMonitor.instance;

  ({TranscriptSegmentSocketService socket, int handle})? _wedgeSession;

  String? _getConversationSourceFromDevice() {
    return conversationSourceForDeviceType(_recordingDevice?.type);
  }

  ServerConversation? _conversation;
  DateTime? get liveTranscriptStartedAt => _conversation?.startedAt;

  /// The conversation the server last closed on its own (quiet or boundary check), when, and the
  /// preview's word count and session then. Finish right after it, with nothing heard since, opens
  /// that conversation instead of finishing the new, empty one.
  ({String id, DateTime at, int previewWords, int previewSession})? _lastServerClose;
  ({String id, DateTime at, int previewWords, int previewSession})? get lastServerClose => _lastServerClose;

  /// The preview's word count and session when the reader last tapped Finish: a repeat Finish with
  /// no new words has nothing to process. Set by [noteClientFinish].
  ({DateTime at, int previewWords, int previewSession})? lastClientFinish;
  void noteClientFinish() =>
      lastClientFinish = (at: DateTime.now(), previewWords: _previewWords, previewSession: _previewSession);
  int get _previewWords => _localPreview.preview?.totalWordsSeen ?? 0;
  int get _previewSession => _localPreview.preview?.sessionGeneration ?? 0;
  @override
  List<TranscriptSegment> segments = [];
  List<ConversationPhoto> photos = [];

  final liveHeldAudio = LiveHeldAudioState();

  /// Unix timestamp (seconds) when the current capture session started.
  /// Used to scope WAL queries to only this session's audio.
  int _sessionStartSeconds = 0;

  /// A factual clock anchor plus a sequence: several conversations can close in one second.
  /// This identifies a conversation window, while [activeRecordingId] identifies its source.
  int _conversationWindowRevision = 0;
  @override
  String? get activeCaptureSessionId =>
      _sessionStartSeconds == 0 ? null : 'live-$_sessionStartSeconds-$_conversationWindowRevision';

  /// Client-minted UUID shared by capture, `/v4/listen`, and the resulting
  /// conversation so the pipeline can be joined without timing heuristics.
  String? get activeRecordingId => _recordingTelemetry.recordingId;

  /// Live segments received by this capture, excluding account-wide snapshot-only segments.
  Iterable<String> get locallyReceivedSegmentIds =>
      segments.map((segment) => segment.id).where(_segmentArrivals.containsKey);

  ({String uid, String? recordingId, CaptureSessionToken? token})? _liveSocketIdentity;

  bool get _canReuseTranscriptionSocket {
    final socket = _socket;
    return socket != null &&
        socket.state == SocketServiceState.connected &&
        (!socket.audioCustodyEnabled ||
            socket.hasCurrentListenOwner(_preferences.uid) && socket.clientConversationId == activeRecordingId);
  }

  /// Recording provenance from this phone's active listen connection. A
  /// per-user in-progress pointer or a nearby timestamp cannot prove it.
  String? get verifiedLiveServerRecordingId {
    final identity = _liveSocketIdentity;
    final socket = _socket;
    if (identity == null ||
        socket == null ||
        !socket.localPreview ||
        identity.recordingId == null ||
        identity.uid.isEmpty ||
        identity.uid != _preferences.uid ||
        identity.recordingId != activeRecordingId ||
        !_captureSessionIsCurrent(identity.token) ||
        socket.state != SocketServiceState.connected ||
        socket.stoppedIntentionally ||
        !socket.hasCurrentListenOwner(identity.uid) ||
        socket.clientConversationId != identity.recordingId) {
      return null;
    }
    // Listen rotates its own recording-session identifier on silence, even
    // when the direct connection and its client capture identifier stay valid.
    return socket.liveRecording?.recordingId;
  }

  // A pendant pause tears down Listen. Its last verified ID may differ from the
  // client's after silence. Keep it for paused UI only, never as a live socket.
  ({String uid, String clientId, String serverId})? _pausedRecording;

  String? get pausedServerRecordingId {
    final paused = _pausedRecording;
    if (paused == null ||
        !isPaused ||
        paused.uid != _preferences.uid ||
        paused.clientId != activeRecordingId ||
        hasClosedServerRecording(paused.serverId)) {
      return null;
    }
    return paused.serverId;
  }

  /// Whether the capture has seen the server close this exact recording.
  bool hasClosedServerRecording(String recordingId) => _closedServerRecordings.contains(recordingId);

  // Identifies a conversation boundary within a continuous recording. This is
  // presentation/action identity, not another capture authorization generation.
  int _systemSurfaceConversationRevision = 0;
  int get systemSurfaceConversationRevision => _systemSurfaceConversationRevision;
  // Committed coordinator ownership, as the live page reads it.
  // A parked uplink (locked_uplink_park) is recording into the safety copy, not reconnecting.
  bool get systemSurfaceBatchCapture => _capture.readModel.pendantBatchSession || _lockedPark.parked;

  /// A Live Activity button: one more caller of the live page's controls, so the
  /// coordinator decides what pause, resume and finish do for the source that
  /// owns capture. A tap from a card for an older recording or conversation fails,
  /// including one that queued behind the stop, handoff or finish that replaced it.
  Future<void> performSystemSurfaceAction(
    String action, {
    required String recordingId,
    required int conversationRevision,
  }) async {
    if (lifetime.isClosed ||
        activeRecordingId != recordingId ||
        _systemSurfaceConversationRevision != conversationRevision) {
      throw StateError('Recording changed');
    }
    _lockedPark.unpark('system_surface_$action');
    final target = SystemSurfaceTarget(recordingId: recordingId, conversationRevision: conversationRevision);
    // A reconnect is a device action, not a capture transition, so it does not
    // ride the coordinator's event fence; it re-establishes the link the
    // capture then keeps.
    if (action == 'reconnect') {
      await reconnectRecordingPendant();
      return;
    }
    final CaptureEvent event;
    switch (action) {
      case 'pause':
        if (isPaused) return;
        event = PauseCaptureRequested(target: target);
      case 'resume':
        if (!isPaused) return;
        event = ResumeCaptureRequested(target: target);
      case 'finish':
        event = FinishRequested(target: target, tappedAt: DateTime.now());
      default:
        throw ArgumentError.value(action, 'action');
    }
    final outcome = await _dispatchWithResumeFence(event);
    outcome.throwIfFailed();
    // Refused because capture shut down, or applied after the card's recording changed.
    if (!outcome.admitted || outcome.result is StaleSystemSurfaceTarget) throw StateError('Recording changed');
    if (action != 'finish') _reportMuteToggled(CaptureMuteSource.systemSurface, wasPaused: action == 'resume');
  }

  @visibleForTesting
  set testSessionStartSeconds(int v) => _sessionStartSeconds = v;

  /// Unix timestamp (seconds) when the current offline/batch device-recording
  /// session started. Set only in offline mode (the websocket path that sets
  /// [_sessionStartSeconds] is skipped there); drives the "captured so far"
  /// timer on the offline capture card. 0 when not offline-recording.
  int _offlineSessionStartSeconds = 0;
  int? get offlineRecordingStartedAt => _offlineSessionStartSeconds == 0 ? null : _offlineSessionStartSeconds;

  /// Wall-clock seconds when the current recording was muted, or null when not
  /// muted — the "captured so far" timer freezes at this point.
  int? _offlineMuteStartedAt;

  /// The phone is paused, but nothing on the link that is up now says that the pendant is, so
  /// it may still record. True for every Omi pendant that is away.
  bool get pausePending =>
      isPaused && !_capture.readModel.phoneOwnsCapture && _askedPendantId != null && !_pendantHoldsPause;

  /// [pausePending] after a Resume: the pendant may also still be muted.
  bool get resumePending => pausePending && _pendantMuteRequests.asked(_askedPendantId!) == false;

  /// A drop short enough to keep the recording. The pendant may still store audio meanwhile.
  void pendantLinkInterrupted() {
    if (_captureControllerDisposed) return;
    _forgetPendantMute();
    _publishCaptureChange();
  }

  bool get offlineMuted => _preferences.batchMuted;

  /// Elapsed seconds of the *current* recording for the capture-card timer:
  /// frozen while muted, and reset on each cut (manual or the 15-min rotation).
  ///
  /// Read-only: the freeze point is stamped by the mute transition itself
  /// (`_setCaptureMuted`, the cut/finalize handlers, streaming start). Writing
  /// it from here would let a `build()` that runs between a mute landing and
  /// the next recording pin a timestamp that then shifts that recording's
  /// timer, because every transition assigns with `??=`.
  int? get offlineRecordingElapsedSeconds {
    if (_offlineSessionStartSeconds == 0) return null;
    final end = _offlineMuteStartedAt ?? _nowSeconds;
    final secs = end - _offlineSessionStartSeconds;
    return secs < 0 ? 0 : secs;
  }

  int get _nowSeconds => _now().millisecondsSinceEpoch ~/ 1000;

  /// Mute/unmute Transcribe Later capture. The native writer drops packets while
  /// muted and resumes into the same recording; the card timer freezes meanwhile.
  Future<void> toggleOfflineMute() async {
    final outcome = await _capture.dispatch(const OfflineMuteToggled());
    outcome.throwIfFailed();
  }

  /// The shared policy is the admission authority for Dart and native sinks.
  /// Persistence completion acknowledges the durable intent, not OS teardown.
  Future<int> _setCaptureMuted(bool muted) async {
    _uplinkSilence.cancel();
    if (!muted && silencePaused) await _preferences.saveBool(_silencePausedKey, false);
    if (muted && !isPaused) {
      final server = verifiedLiveServerRecordingId;
      final client = activeRecordingId;
      _pausedRecording = server != null && client != null && !hasClosedServerRecording(server)
          ? (uid: _preferences.uid, clientId: client, serverId: server)
          : null;
    }
    final pending = _preferences.setCaptureMuted(muted);
    notifyListeners();
    try {
      final committed = await pending;
      if (committed.muted) {
        if (_offlineSessionStartSeconds != 0) _offlineMuteStartedAt ??= _nowSeconds;
        updateRecordingState(RecordingState.pause);
      } else if (_offlineSessionStartSeconds != 0 && _offlineMuteStartedAt != null) {
        _offlineSessionStartSeconds += _nowSeconds - _offlineMuteStartedAt!;
        _offlineMuteStartedAt = null;
      }
      if (committed.revision != _preferences.capturePolicy.revision) {
        notifyListeners();
        return committed.revision;
      }
      if (!committed.muted) _pausedRecording = null;
      await _setIngressAuthorized(!committed.muted && _capture.stagedReadModel.pendantOwns);
      notifyListeners();
      return committed.revision;
    } catch (_) {
      notifyListeners();
      rethrow;
    }
  }

  bool _admitsCapture(int revision) {
    final policy = _preferences.capturePolicy;
    return !policy.muted && policy.revision == revision;
  }

  /// Manually finalize the current recording and start a fresh one. The native
  /// writer cuts on the next packet; the timer resets immediately for feedback.
  void startNewOfflineRecording() {
    _systemSurfaceConversationRevision++;
    _overtakeWaitingFinish();
    _preferences.batchCutRequested = true;
    _offlineSessionStartSeconds = _nowSeconds;
    _offlineMuteStartedAt = isPaused ? _nowSeconds : null;
    notifyListeners();
  }

  void _onOfflineRecordingFinalized(String _) {
    // A finalized batch recording is a new WAL the sync pipeline must move:
    // capture is alive, so the stall watchdog counts it as activity (#15501).
    SyncHealthWatchdog.instance.recordSyncActivity(source: 'batch_recording_finalized');
    if (_offlineSessionStartSeconds == 0) return;
    _systemSurfaceConversationRevision++;
    _overtakeWaitingFinish();
    _offlineSessionStartSeconds = _nowSeconds;
    _offlineMuteStartedAt = isPaused ? _nowSeconds : null;
    notifyListeners();
  }

  final Map<String, _ConversationClose> _pendingConversationCloses = {};
  final Set<String> _seenConversationCloses = {};
  final Set<String> _closedServerRecordings = {};
  final Set<_ConversationClose> _admittedConversationCloses = {};
  final Set<_ConversationClose> _pendingProcessCloses = {};
  int _conversationCustodyEpoch = 0;
  bool _lastPublishedSocketCustomStt = false;
  bool _lastPublishedSocketOnDeviceLiveStt = false;

  /// Only durable stamping is ordered here; confirmation/recovery runs outside the chain.
  Future<void>? _pendingFinalizeAndStamp;

  /// When each live segment of the open conversation last arrived, in phone seconds. The saved
  /// transcript counts from the server's start, so these anchor it to the phone's own clock.
  final Map<String, int> _segmentArrivals = {};

  /// Set in onClosed() when the socket drops during active device recording.
  /// Consumed in _initiateWebsocket() to trigger onNetworkSocketReconnected()
  /// on the device connection (e.g. Limitless re-sends enable-data-stream).
  bool _socketReconnectPending = false;

  final _backgroundSocketHealth = BackgroundSocketHealth();

  String? get _socketHealthRecordingId => (Platform.isIOS || Platform.isAndroid) &&
          recordingState == RecordingState.deviceRecord &&
          _recordingDevice?.type == DeviceType.omi &&
          !_preferences.useCustomStt
      ? activeRecordingId
      : null;

  bool get _socketHealthBackground => !ListenClientState.instance.value.foreground;

  void _sendBackgroundSocketHealth(TranscriptSegmentSocketService socket, Map<String, Object>? payload) {
    if (payload != null) {
      unawaited(socket.sendText(jsonEncode(payload)).then<void>((_) {}, onError: (Object _) {}));
    }
  }

  /// Background gap accounting is per packet (sub-second gaps count). Foreground
  /// packets only clear that clock, so one sample per foreground stretch is enough.
  void _sampleBackgroundSocketHealth(TranscriptSegmentSocketService? socket, String id) {
    if (_lockedPark.parked) return; // An intentionally parked uplink is not an outage.
    final background = _socketHealthBackground;
    if (!background && _socketHealthSawForeground && _socketHealthSampledId == id) return;
    final payload = _backgroundSocketHealth.frame(
      _preferences.uid,
      id,
      background: background,
      connected: socket?.state == SocketServiceState.connected,
    );
    if (socket != null) _sendBackgroundSocketHealth(socket, payload);
    _socketHealthSampledId = id;
    _socketHealthSawForeground = !background;
  }

  /// Packet index advances every frame. Freshness, custody, and sync-activity
  /// stamps do not: at 100 pkt/s they were a DateTime each, and none of them
  /// decides whether the audio is kept.
  void _noteLivePendantPacket(int packetIndex) {
    _lastPendantPacket = packetIndex;
    _endAudioRevision++;
    if (_nowOverride != null) {
      _lastPendantPacketAt = _now();
      CaptureContinuityMonitor.instance.onFrameInCustody();
      SyncHealthWatchdog.instance.recordSyncActivity(source: 'ble_audio', timestamp: _lastPendantPacketAt);
      PausedPendantReminder.instance.audioArrived(_now());
      return;
    }
    _lastPendantPacketUs = _packetSideEffectClock.elapsedMicroseconds;
    final elapsed = _packetSideEffectClock.elapsedMilliseconds;
    if (elapsed - _custodySampleAtMs >= _custodySampleIntervalMs) {
      _custodySampleAtMs = elapsed;
      CaptureContinuityMonitor.instance.onFrameInCustody();
    }
    if (elapsed - _syncActivityAtMs >= _syncActivityIntervalMs) {
      _syncActivityAtMs = elapsed;
      SyncHealthWatchdog.instance.recordSyncActivity(source: 'ble_audio');
      PausedPendantReminder.instance.audioArrived(_now());
    }
  }

  /// Silence-end resolution is seconds. A one-second production stamp cannot
  /// fire the backstop early; virtual clocks keep [DateTime.now] per packet.
  DateTime _batchSilenceNow() {
    if (_nowOverride != null) return DateTime.now();
    final elapsed = _packetSideEffectClock.elapsedMilliseconds;
    final cached = _batchSilenceNowCached;
    if (cached != null && elapsed - _batchSilenceNowAtMs < _batchSilenceIntervalMs) return cached;
    _batchSilenceNowAtMs = elapsed;
    return _batchSilenceNowCached = DateTime.now();
  }

  bool _sessionTransportInterrupted = false;
  bool _socketCloseQueued = false;

  /// How many transcription socket attempts are running, per configuration.
  /// The keep-alive timer's callback is async, so a tick could start the same
  /// attempt again before the previous one finished and open a duplicate
  /// /v4/listen session (issue #11305). Only an identical repeat is dropped:
  /// an attempt with different parameters is a new intent (starting capture,
  /// a codec change), and a forced one replaces the socket outright.
  final Map<String, int> _websocketInitInFlight = {};
  int _websocketInitGeneration = 0;

  /// Returns unsynced WALs belonging to the current capture session.
  /// Empty when all frames have been streamed successfully (clean UI).
  List<Wal> get unsyncedSessionWals {
    if (_sessionStartSeconds == 0) return [];
    return _wal.getSyncs().phone.getSessionUnsyncedWals(_sessionStartSeconds);
  }

  /// How many of the session's local recordings still need to be sent for
  /// transcription ([pending]) out of how many the session accumulated
  /// ([total]) — the live-capture backlog chip renders "pending X/Y" from
  /// this and watches it drain after a transcription outage recovers. Same
  /// scope as [unsyncedSessionWals]: only WALs on phone storage count, so
  /// device-side files (SD card, pendant flash) never inflate it.
  ({int pending, int total}) get sessionTranscriptionBacklogCounts {
    if (_sessionStartSeconds == 0) return (pending: 0, total: 0);
    final sessionWals = _wal.getSyncs().phone.getSessionWals(_sessionStartSeconds);
    final pending = sessionWals.where((w) => w.status == WalStatus.miss).length;
    return (pending: pending, total: sessionWals.length);
  }

  /// Seconds of audio still in memory buffer (not yet chunked/flushed to disk).
  int get inFlightAudioSeconds => _wal.getSyncs().phone.getInFlightSeconds();

  /// Deliberate retry for session WALs the live-capture indicator reports as
  /// failed: each call resets that WAL's auto-retry budget and reuses the same
  /// single-recording upload path as the sync pages' "Failed — tap Retry".
  /// WALs that cannot succeed again (corrupted, out of recovery window) are
  /// left alone — `syncWal` would only re-spend the verdict. Uploads run one
  /// at a time with a repaint after each, so the indicator tracks progress
  /// even when nothing else in the session is notifying.
  Future<void> retryFailedSessionWalUploads() async {
    final failed = unsyncedSessionWals.where((w) => isRetryableSyncState(w.syncDisplayState)).toList();
    if (failed.isEmpty) return;
    final phoneSync = _wal.getSyncs().phone;
    for (final wal in failed) {
      await phoneSync.syncWal(wal: wal);
      notifyListeners();
    }
  }

  // Version counter for segments/photos content changes. Incremented on in-place mutations
  // (e.g., translation updates, photo description changes) to signal UI rebuilds when
  // list length and last-text remain unchanged.
  int _segmentsPhotosVersion = 0;
  int get segmentsPhotosVersion => _segmentsPhotosVersion;
  Map<String, SpeakerLabelSuggestionEvent> suggestionsBySegmentId = {};
  final Map<Object, String> _manualSpeakerDefaults = {};
  final Set<int> _excludedSpeakers = {};

  /// Monotonic decision epoch: bumped on every in-progress refresh request
  /// start, every snapshot install, and every exclusion acknowledgement.
  /// Exclusions record the epoch at their acknowledgement and each REST
  /// refresh records the epoch at its request start, so a refresh whose
  /// request predates the exclusion (its stale payload may still carry the
  /// old manual label) can never retire it: only a refresh that started
  /// after the acknowledgement — and therefore saw the committed exclusion
  /// server-side — may retire it.
  int _snapshotEpoch = 0;
  final Map<int, int> _excludedAtEpoch = {};

  /// Unplaced lines marked "Not a person", by the same epoch rule: only a refresh that started after
  /// the answer and carries a manual name for the line may put a name back.
  final Map<String, int> _clearedLinesAtEpoch = {};

  void _dropExcludedLabels({List<int>? serverExcluded}) {
    for (final segment in segments) {
      // A line being saved now carries the user's newer answer.
      final cleared = _clearedLinesAtEpoch.containsKey(segment.id) && !taggingSegmentIds.contains(segment.id);
      final excludedAuto = !segment.hasManualName && serverExcluded?.contains(segment.speakerId) == true;
      if (!cleared && !excludedAuto && !_excludedSpeakers.contains(segment.speakerId)) continue;
      segment.isUser = false;
      segment.personId = null;
      segment.speakerLabelSource = null;
    }
  }

  /// Decision epoch as of now; lets hermetic scenarios construct installs
  /// whose request predates a given exclusion acknowledgement.
  @visibleForTesting
  int get debugSnapshotEpoch => _snapshotEpoch;

  bool hasTranscripts = false;

  StreamSubscription? _bleBytesStream;
  StreamSubscription? _blePhotoStream;

  get bleBytesStream => _bleBytesStream;

  StreamSubscription? _bleButtonStream;
  StreamSubscription? _bleButtonTapsStream;

  /// Capability gate (discovered taps characteristic). Sticky for the
  /// connected device so legacy actions stay suppressed while streamButton
  /// re-attaches mid-gesture.
  bool _deviceHasButtonTaps = false;
  late ButtonTapDispatcher _tapDispatcher = ButtonTapDispatcher(_tapActionForCount);
  final _sequencedTapDispatchers = <int, ButtonTapDispatcher>{};
  int _buttonBinding = 0;
  DateTime? _voiceCommandSession;
  _VoiceCommandTrigger? _voiceCommandTrigger;
  DateTime? _lastVoiceCommandAutoSubmitAt;
  List<List<int>> _commandBytes = [];
  int _voiceCommandSubmissionGeneration = 0;
  bool _voiceCommandStartedDuringOnboarding = false;

  /// Counts the presses the app acted on. A buzz belongs to one, and plays only while it is the newest.
  int _buttonPress = 0;
  _SubmittedQuestion? _submittedQuestion;
  bool _isProcessingButtonEvent = false; // Guard to prevent overlapping button operations
  bool _nativeVoiceQuestionsSending = false;
  final LiveFinalizeGate _finalizeGate = LiveFinalizeGate();
  Timer? _voiceCommandTimeoutTimer; // Auto-end timer for voice questions
  static const Duration _voiceCommandAutoSubmitGrace = Duration(seconds: 2);

  @override
  RecordingState recordingState = RecordingState.stop;

  // -- One live source at a time (CAPTURE_POLICY.md, "Live sources") -------------------------

  static const _captureSnapshotKey = 'captureCoordinatorSnapshot';

  CaptureCoordinator? _captureInstance;
  Timer? _reconnectGraceTimer;
  DateTime? _reconnectGraceDeadline;
  bool _captureControllerDisposed = false;
  bool _uplinkReconcileNeeded = false;
  bool _uplinkReconcileRunning = false;
  CaptureCoordinator get _capture {
    if (_captureControllerDisposed) {
      throw StateError('capture coordinator requested after dispose');
    }
    return _captureInstance ??= CaptureCoordinator(
      ports: _buildCapturePorts(),
      readEnvironment: _readCaptureEnvironment,
      onCommit: (state) {
        if (!_captureControllerDisposed) {
          PhoneResourceObservations.instance.modeChanged(
              this,
              switch (state.phase) {
                CapturePhase.pendantLive => 'pendant_live',
                CapturePhase.pendantBatchLive => 'pendant_batch',
                CapturePhase.phoneLive => 'phone_live',
                CapturePhase.phoneBatchLive => 'phone_batch',
                _ => 'idle',
              });
          _syncCalendarGapTimer();
          _syncReconnectGraceTimer(state);
          _reconcileTranscriptionKeepAlive();
          notifyListeners();
        }
      },
    );
  }

  void _syncReconnectGraceTimer(CaptureCoordinatorState state) {
    final entry = state.pendantSuspension;
    final deadline = entry?.reason == SuspendReason.reconnect ? entry?.reconnectDeadline : null;
    if (deadline == _reconnectGraceDeadline && _reconnectGraceTimer?.isActive == true) return;
    _reconnectGraceTimer?.cancel();
    _reconnectGraceTimer = null;
    _reconnectGraceDeadline = deadline;
    if (deadline == null) return;
    final delay = deadline.difference(_now());
    _reconnectGraceTimer = lifetime.once(delay.isNegative ? Duration.zero : delay, () {
      unawaited(_dispatchLogged(const ReconnectGraceElapsed()));
    });
  }

  SuspendedCapture? get _pendantSuspension => _capture.stagedReadModel.pendantSuspension;

  /// The pendant is paused for an Omi phone call and resumes when the call ends.
  bool get pendantPausedForCall => _capture.readModel.pendantSuspendedForCall;

  /// A recent disconnect can still resume the same recording.
  bool get isPendantAwaitingReconnect => _reconnectGraceDeadline?.isAfter(_now()) ?? false;

  bool get isPendantBatchRecording => _capture.readModel.pendantBatchSession;

  /// The wearer resumed the pendant themselves since the app started, so what it records now was
  /// asked for, not just worn in the background.
  bool get pendantResumedByHand => _pendantResumedByHand;
  bool _pendantResumedByHand = false;

  static const _phoneRestorePendingKey = 'capturePhoneRestorePending';
  static const _phoneRestoreMutedKey = 'capturePhoneRestoreMuted';

  Future<void> _clearPhoneRestoreMarker() async {
    if (!_preferences.getBool(_phoneRestorePendingKey)) return;
    await _preferences.saveBool(_phoneRestorePendingKey, false);
  }

  /// Completes when the last Process Now request has an answer.
  Future<void>? _processInFlight;
  Future<InProgressProcessOutcome>? _lastProcessRequest;
  bool _firstCaptureProcess = false;

  /// Finish through the coordinator and return that exact Process Now answer, with why it has no
  /// conversation when it has none (transport, not found, empty). Throws [StateError] when this
  /// Finish made no request when capture had nothing to process.
  Future<InProgressProcessOutcome> finishCaptureWithOutcome({String? liveConversationId}) async {
    _lastProcessRequest = null;
    _firstCaptureProcess = true;
    try {
      if (liveConversationId == null) {
        await finishCapture();
      } else {
        await _requestFinish(FinishRequested(liveConversationId: liveConversationId, tappedAt: DateTime.now()));
      }
      final request = _lastProcessRequest;
      if (request == null) throw FinishMadeNoRequest();
      return await request;
    } finally {
      _firstCaptureProcess = false;
    }
  }

  // Force-processing requests share one optimistic row; only the newest may remove it.
  int _processingPlaceholderOwner = 0;
  int _endOrdinal = 0;
  static const _pendingFinishKey = 'pendingFinishConversationId';

  /// The conversation a Finish was still waiting to close when the app last stopped.
  late String? _finishFromLastRun = _preferences.getString(_pendingFinishKey);

  /// An offline cut ends the recording a waiting Finish was for, now and after a restart.
  void _overtakeWaitingFinish() {
    _endOrdinal++;
    _finishFromLastRun = null;
    unawaited(_preferences.saveString(_pendingFinishKey, ''));
  }

  /// Carries that Finish out once the server shows its conversation still open; anything else
  /// (closed since, or a newer one) means there is nothing left to do.
  void _resumePendingFinish(ServerConversation? open) {
    final target = _finishFromLastRun;
    if (target == null || target.isEmpty) return;
    _finishFromLastRun = null;
    unawaited(_preferences.saveString(_pendingFinishKey, ''));
    if (open?.id != target) return;
    unawaited(forceProcessingCurrentConversation(manualFinish: true, liveConversationId: target)
        .catchError((Object e, StackTrace s) => _reportDetachedCaptureError('capture_resume_finish', e, s)));
  }

  /// The active device source (e.g. 'omi'), or null.
  /// Derived solely from committed coordinator ownership, never recordingState.
  String? get liveCaptureSource => switch (_capture.readModel.liveOwnerName) {
        'phone' => ConversationSource.phone.name,
        'pendant' => _getConversationSourceFromDevice() ?? ConversationSource.omi.name,
        _ => null,
      };

  /// When the live recording started (it keeps counting through a pause), or null.
  DateTime? get liveCaptureStartedAt =>
      _usesNativeIngress ? (pendantCaptureVerified ? _verifiedIngressStartedAt : null) : _recordingTelemetry.startedAt;

  /// When this recording's current conversation window opened on this phone, or null: the recording's
  /// start, or the last close this recording kept streaming through, whichever is later. A pendant that
  /// streams without a break carries many conversations, so [liveCaptureStartedAt] names the whole
  /// session, never the conversation in progress.
  DateTime? get liveWindowStartedAt {
    final start = liveCaptureStartedAt;
    final rolled = _liveWindowRolledAt;
    if (start == null || rolled == null) return start;
    return rolled.isAfter(start) ? rolled : start;
  }

  DateTime? _liveWindowRolledAt;

  StreamSubscription<Object>? _audioSubscriptionErrors;
  DateTime? _verifiedIngressStartedAt;
  String? _ingressDeviceId;
  bool get _usesNativeIngress =>
      _recordingDevice?.type == DeviceType.omi &&
      _capture.stagedReadModel.pendantOwns &&
      _ingressPort?.requiresVerification(_recordingDevice!.id) == true;
  CaptureIngressPort? get _ingressPort {
    final ble = _bleListeners ?? const BleBridgeCaptureListeners();
    return ble is CaptureIngressPort ? ble as CaptureIngressPort : null;
  }

  /// The recording Bee bracelet's encryption status, or null when the recording
  /// device isn't a Bee (the native-pendant path below is then unchanged).
  BeeEncryptionStatus? get _beeCaptureStatus {
    final device = _recordingDevice;
    if (device?.type != DeviceType.bee) return null;
    return BeeDeviceConnection.encryptionStatus.value[device!.id];
  }

  bool get pendantCaptureVerified {
    // A Bee reads as listening only once its key is in and audio is decoding.
    // Until then the link can be up and capture active with no decodable sound.
    if (_recordingDevice?.type == DeviceType.bee) {
      return BeeDeviceConnection.beeCaptureVerified(_beeCaptureStatus);
    }
    if (!CaptureIngressHealth.hideUnverifiedListening || !_usesNativeIngress) return true;
    return _ingressPort!.ingressHealth(_recordingDevice!.id)?.verifiedAt(_now()) ?? false;
  }

  /// Connected again and waiting for the first sound ([CaptureIngressHealth.awaitingFirstAudio]).
  bool get pendantAwaitingFirstAudio =>
      _usesNativeIngress && (_ingressPort!.ingressHealth(_recordingDevice!.id)?.awaitingFirstAudio ?? false);

  /// Native recovery is exhausted while the pendant still owes audio: the link
  /// is there but no confirmed subscription ever delivered sound, and no
  /// automatic repair is left. The one ingress state surfaces may present as a
  /// failure with a reconnect action; every other unverified moment is a wait.
  bool get pendantCaptureActionRequired {
    // A Bee that needs the key page (no key, wrong key, key won't decrypt) is a
    // user action; awaiting the first decrypted audio is only a wait.
    if (_recordingDevice?.type == DeviceType.bee) {
      return BeeDeviceConnection.beeCaptureActionRequired(_beeCaptureStatus);
    }
    if (!CaptureIngressHealth.hideUnverifiedListening || !_usesNativeIngress) return false;
    return _ingressPort!.ingressHealth(_recordingDevice!.id)?.actionable ?? false;
  }

  /// A reader's Reconnect from a capture surface (Live Activity, Home, the
  /// device page): one disconnect-and-reconnect of the recording pendant
  /// through the shared managed path — the same recovery the wedge monitor's
  /// own retry uses. Native capture health sees the fresh link as a new
  /// generation and re-verifies it; this never loops and never spends the
  /// native recovery budget's own radio work.
  ///
  /// While one reconnect runs, later taps wait on it instead of tearing the
  /// link down a second time ([pendantReconnectInFlight]). The reader's own
  /// choices win over the action: a capture they paused (or a call holds) and
  /// a pendant they disconnected themselves are not revived from here — a
  /// forced reconnect would clear the manual-disconnect choice.
  Future<void> reconnectRecordingPendant() async {
    // The check and the claim run synchronously (before the first await), so two
    // taps in one turn cannot both start a reconnect.
    final running = _pendantReconnectInFlight;
    if (running != null) return running;
    final device = _recordingDevice;
    if (lifetime.isClosed || device == null) throw StateError('No pendant to reconnect');
    if (isPaused || pendantPausedForCall || (_pendantReconnectBlocked?.call(device.id) ?? false)) {
      return;
    }
    // Only the holder's own completion clears its slot: a call that saw the slot
    // filled joined the running reconnect, and the next call after the clear
    // starts a fresh one.
    final reconnect =
        (_pendantReconnectLoader?.call(device.id) ?? _managedPendantReconnect(device.id)).whenComplete(() {
      _pendantReconnectInFlight = null;
      if (!_captureControllerDisposed) notifyListeners();
    });
    _pendantReconnectInFlight = reconnect;
    notifyListeners();
    return reconnect;
  }

  /// True while a reader's Reconnect is restoring the pendant link; surfaces
  /// disable their action meanwhile so a second tap cannot interleave a
  /// disconnect with the running reconnect.
  bool get pendantReconnectInFlight => _pendantReconnectInFlight != null;

  Future<void>? _pendantReconnectInFlight;

  /// The production reconnect: the shared managed recovery, held back when the
  /// device service says this pendant is not ours to reconnect (the reader
  /// disconnected it), so the reader's manual-disconnect choice survives.
  Future<void> _managedPendantReconnect(String deviceId) async {
    final service = ServiceManager.instance().device;
    if (!service.canAutoReconnectDevice(deviceId)) return;
    await service.recoverConnection(deviceId, shouldRetry: () => true);
  }

  Future<void> _setIngressAuthorized(bool authorized) async {
    final port = _ingressPort;
    if (port == null) return;
    final target =
        authorized && !_omiCallActive && _recordingDevice?.type == DeviceType.omi ? _recordingDevice!.id : null;
    final previous = _ingressDeviceId;
    if (previous != null && previous != target) {
      if (port.supportsIngressHealth) await port.setCaptureAuthorized(previous, false);
      _wedgeMonitor.setNativeIngressOwner(previous, false);
      _verifiedIngressStartedAt = null;
    }
    _ingressDeviceId = target;
    if (target != null && port.supportsIngressHealth) {
      await port.setCaptureAuthorized(target, true);
      if (_omiCallActive || _ingressDeviceId != target) {
        await port.setCaptureAuthorized(target, false);
        _wedgeMonitor.setNativeIngressOwner(target, false);
        return;
      }
      _wedgeMonitor.setNativeIngressOwner(target, true);
    }
    if (target != null && !port.supportsIngressHealth) _onIngressHealthChanged();
  }

  void _onIngressHealthChanged() {
    if (_captureControllerDisposed) return;
    final deviceId = _ingressDeviceId;
    if (deviceId != null) {
      final health = _ingressPort?.ingressHealth(deviceId);
      if (_usesNativeIngress && health?.verifiedAt(_now()) == true) {
        _verifiedIngressStartedAt ??= _now();
        _markCaptureStarted(evidence: 'native_ingress');
      } else if (health == null) {
        _verifiedIngressStartedAt = null;
      }
      _wedgeMonitor.observeIngressHealth(deviceId, health);
    }
    notifyListeners();
  }

  /// Committed ownership for controller/API reads. Effect bodies that must see

  @override
  bool get isPaused => _preferences.deviceMuted;
  bool get isCallActive => _capture.state.callActive;

  // Conversations to star when they arrive: an earlier one can still be processing when this one is
  // marked. [_starUnnamed] marks the open conversation until its id is known.
  final Set<String> _starWhenCreated = {};
  bool _starUnnamed = false;
  String? get _openConversationId => _conversation?.id ?? verifiedLiveServerRecordingId;
  bool get isConversationMarkedForStarring => _starUnnamed || _starWhenCreated.contains(_openConversationId);

  @visibleForTesting
  Future<bool> Function(String id, bool starred) starRequest = setConversationStarred;

  void markConversationForStarring() {
    final id = _openConversationId;
    id == null ? _starUnnamed = true : _starWhenCreated.add(id);
    notifyListeners();
  }

  void unmarkConversationForStarring() {
    _starUnnamed = false;
    _starWhenCreated.remove(_openConversationId);
    notifyListeners();
  }

  bool _transcriptServiceReady = false;

  // The transcript service readiness is driven solely by the socket lifecycle
  // (set true on subscribe, false on close). The `&& _isConnected` gate was
  // removed (#6311): ConnectivityService can flicker false during a WiFi↔cellular
  // handoff or a brief DNS hiccup even while the WebSocket is alive and segments
  // are flowing, which made the UI show "Recording, reconnecting" over healthy
  // transcription. The socket is the authoritative connectivity signal.
  bool get transcriptServiceReady => _transcriptServiceReady;

  bool get recordingDeviceServiceReady =>
      _microphone != null || _recordingDevice != null || recordingState == RecordingState.systemAudioRecord;

  /// Injected capture-session owner. Null on the default production constructor.
  @protected
  CaptureSessionOwner? get sessionOwner => _sessionOwner;

  bool _captureSessionIsCurrent(CaptureSessionToken? token) {
    final owner = _sessionOwner;
    if (owner == null) return true;
    return token != null && owner.isCurrent(token);
  }

  bool _deviceIdentityStale(int? revision) => revision != null && _deviceIdentityRevision != revision;

  void _rollCaptureSession(String identity, {bool sameCapture = false}) {
    if (!_captureControllerDisposed) _lockedPark.unpark('session_changed');
    _releaseEndBarrier();
    _unansweredEndAt = null;
    _unansweredEndCheckpoint = null;
    _lastPendantPacket = null;
    _lastPendantPacketAt = null;
    _lastPendantPacketUs = null;
    _liveSocketIdentity = null;
    _pausedRecording = null;
    // Device details can arrive on an already resolved connection without another route decision.
    if (!sameCapture || !_socketRouteCurrent) liveWordsRoute.begin();
    _captureSttRevision = null;
    _mobileStandardBatch?.authorize(false);
    if (activeRecordingId case final id?) onMobileBatchCaptureEnded?.call(id);
    _localPreview.end(send: _openSocketSender, sameCapture: sameCapture);
    _captureEvidenceIdentity.reset();
    // A pending retry carries the session token it was scheduled for. Retire
    // it with that session, but keep attempt history and the shared cooldown so
    // the next session still respects the authorization rate limit.
    _liveRecovery.kickTimer?.cancel();
    _liveRecovery.kickTimer = null;
    if (!sameCapture) _liveRecovery.recoveredSilentSocket = false;
    _sessionOwner?.replaceSession(identity);
  }

  bool get havingRecordingDevice => _recordingDevice != null;

  BtDevice? get recordingDevice => _recordingDevice;

  void setHasTranscripts(bool value) {
    hasTranscripts = value;
    notifyListeners();
  }

  void setConversationCreating(bool value) {
    Logger.debug('set Conversation creating $value');
    // ConversationCreating = value;
    notifyListeners();
  }

  BtDevice? _recordingDevicePreservingNormalizedType(BtDevice? device) {
    final current = _recordingDevice;
    if (device == null || current == null || current.id != device.id) {
      return device;
    }
    // Same device: do not downgrade capability-normalized OpenGlass back to
    // the advertising-time Omi type (Home / speech-profile restarts).
    if (current.type == DeviceType.openglass && device.type == DeviceType.omi) {
      return device.copyWith(type: DeviceType.openglass);
    }
    return device;
  }

  void _updateRecordingDeviceBody(BtDevice? device) {
    if (_captureControllerDisposed) return;
    // Preserve a capability-normalized OpenGlass identity across recording-device
    // updates (Home / speech-profile restarts pass the raw advertising-time Omi
    // object; a downgrade would flip the button-actions gate mid-recording).
    final next = _recordingDevicePreservingNormalizedType(device);
    Logger.debug('connected device changed from ${_recordingDevice?.id} to ${next?.id}');
    // A BLE identity update does not change an active phone microphone session.
    // Every connect updates the Omi once more after recording started, when its details are read.
    final sameCapture =
        next != null && next.id == _sessionRecordingDevice?.id && recordingState == RecordingState.deviceRecord;
    if (!_capture.readModel.phoneOwnsCapture) _rollCaptureSession(next?.id ?? 'none', sameCapture: sameCapture);
    _deviceIdentityRevision++;
    _recordingDevice = next;
    _syncContinuityWatch();
    if (next == null) _endOfflineSession();
    notifyListeners();
  }

  void updateRecordingDevice(BtDevice? device, {String? reconnectDeviceId}) {
    if (_captureControllerDisposed) return;
    _deviceIdentityRevision++;
    _releaseEndBarrier();
    if (_testingReconnectProbeDepth > 0 &&
        _capture.readModel.phase == CapturePhase.idle &&
        !_capture.readModel.callActive) {
      _rollCaptureSession(device?.id ?? 'none');
    }
    _recordingDevice = _recordingDevicePreservingNormalizedType(device);
    if (device == null) _forgetPendantMute();
    _syncContinuityWatch();
    notifyListeners();
    unawaited(_dispatchLogged(DeviceUpdated(device, reconnectDeviceId: reconnectDeviceId)));
  }

  Future _resetStateVariables({bool rearmLive = false}) async {
    _systemSurfaceConversationRevision++;
    _stopInProgressConversationRefresh();
    segments = [];
    _segmentArrivals.clear();
    photos = [];
    hasTranscripts = false;
    suggestionsBySegmentId = {};
    _manualSpeakerDefaults.clear();
    _excludedSpeakers.clear();
    _clearedLinesAtEpoch.clear();
    _conversation = null;
    taggingSegmentIds = [];
    liveHeldAudio.reset();
    _sessionStartSeconds = rearmLive ? _nowSeconds : 0;
    _conversationWindowRevision++;
    _pausedRecording = null;
    _endOfflineSession();
    notifyListeners();
  }

  void _endOfflineSession() {
    _offlineSessionStartSeconds = 0;
    _offlineMuteStartedAt = null;
    if (_preferences.batchCutRequested) _preferences.batchCutRequested = false;
  }

  Future<void> onRecordProfileSettingChanged() async {
    final outcome = await _capture.dispatch(const RecordProfileChanged());
    outcome.throwIfFailed();
  }

  static bool supportsTranscribeLater(DeviceType? type) {
    return type == DeviceType.omi ||
        type == DeviceType.openglass ||
        type == DeviceType.friendPendant ||
        type == DeviceType.limitless;
  }

  bool get deviceSupportsTranscribeLater => supportsTranscribeLater(_recordingDevice?.type);

  Future<bool> setBatchMode(bool enabled) async {
    final outcome = await _capture.dispatch(BatchModeSetRequested(enabled: enabled));
    outcome.throwIfFailed();
    return outcome.result as bool? ?? outcome.admitted;
  }

  Future<Object?> _setBatchModeBody({required bool enabled}) async {
    if (_preferences.batchModeEnabled == enabled) return true;
    // With batch on the realtime socket is suppressed for every device type, so a
    // device without a batch capture path would record nothing at all.
    if (enabled && _recordingDevice != null && !deviceSupportsTranscribeLater) {
      Logger.debug('[setBatchMode] refused: ${_recordingDevice?.type} has no Transcribe Later support');
      return false;
    }
    _lockedPark.unpark('batch_mode_changed');
    final session = _preferences.accountSession;
    await configureNativeRecordingDirectory();
    if (session != _preferences.accountSession) return false;
    _preferences.batchModeEnabled = enabled;
    PlatformManager.instance.analytics.transcribeLaterToggled(enabled: enabled);
    // Only re-enable native streaming when turning batch OFF, a device with a
    // native BLE route is connected, and background mode is opted in.
    final enableNativeStreaming = _shouldEnableNativeBackgroundStreaming;
    await _preferences.saveBool('nativeBleStreamingEnabled', enableNativeStreaming);
    await _applyLimitlessRealtimeSuppression(enabled);
    notifyListeners();
    try {
      await _resetState();
    } catch (_) {}
    return true;
  }

  Future<void> _applyLimitlessRealtimeSuppression(bool suppressed) async {
    final device = _recordingDevice;
    if (device == null || device.type != DeviceType.limitless) return;
    try {
      final connection = await _ensureDeviceConnection(device.id);
      if (connection is LimitlessDeviceConnection) {
        await connection.setRealtimeAudioSuppressed(suppressed);
      }
    } catch (e) {
      Logger.debug('[batch] limitless realtime suppression toggle failed: $e');
    }
  }

  // Interactive device onboarding needs the realtime transcript + voice paths, which Transcribe
  // Later (batch mode) disables. Flipping batchModeEnabled off also re-opens the native->Dart audio
  // forward — the native BatchAudioWriter gate reads this same pref — so BLE audio reaches Dart again.
  // Skips the transcribeLaterToggled analytic on purpose; the persisted flag drives a crash-safe restore.
  Future<void> suspendBatchModeForOnboarding() async {
    final outcome = await _capture.dispatch(const OnboardingBatchChanged(suspended: true));
    outcome.throwIfFailed();
  }

  Future<void> restoreBatchModeAfterOnboarding() async {
    final outcome = await _capture.dispatch(const OnboardingBatchChanged(suspended: false));
    outcome.throwIfFailed();
  }

  Future<void> _suspendBatchForOnboardingBody() async {
    if (_preferences.batchModeSuspendedForOnboarding) return;
    if (!_preferences.batchModeEnabled) return;
    _preferences.batchModeSuspendedForOnboarding = true;
    _preferences.batchModeEnabled = false;
    await _applyLimitlessRealtimeSuppression(false);
    notifyListeners();
    try {
      await _resetState();
    } catch (_) {}
  }

  Future<void> _restoreBatchAfterOnboardingBody() async {
    if (!_preferences.batchModeSuspendedForOnboarding) return;
    _preferences.batchModeSuspendedForOnboarding = false;
    _preferences.batchModeEnabled = true;
    await _applyLimitlessRealtimeSuppression(true);
    notifyListeners();
    try {
      await _resetState();
    } catch (_) {}
  }

  final _socketSttRevision = Expando<int>();
  final _openedDuringTour = Expando<bool>();
  int? _captureSttRevision;

  /// Called when transcription settings are changed (e.g., custom STT provider)
  /// This resets the socket connection to use the new configuration
  Future<void> onTranscriptionSettingsChanged() async {
    final outcome = await _capture.dispatch(const TranscriptionSettingsChanged());
    outcome.throwIfFailed();
  }

  Future<void> changeAudioRecordProfile({
    required BleAudioCodec audioCodec,
    int? sampleRate,
    int? channels,
    bool? isPcm,
    String? source,
  }) async {
    await _resetState();
    await _initiateWebsocket(
      audioCodec: audioCodec,
      sampleRate: sampleRate,
      channels: channels,
      isPcm: isPcm,
      source: source,
    );
  }

  Future<void> _initiateWebsocket({
    required BleAudioCodec audioCodec,
    int? sampleRate,
    int? channels,
    bool? isPcm,
    bool force = false,
    String? source,
    bool ensureOnly = false,
  }) async {
    // locked_uplink_park: the uplink stays parked, or is about to park again after a reconnect.
    if (_lockedPark.holdsUplink() || _lockedPark.defersUplink) return;
    if (_fenceUplinkForSync() || (isPaused && _capture.stagedReadModel.pendantOwns)) return;
    // Resolve the defaults here so two callers that spell the same
    // configuration differently (null vs the value it defaults to) share a key.
    final effectiveSampleRate = sampleRate ?? mapCodecToSampleRate(audioCodec);
    final effectiveChannels =
        channels ?? ((audioCodec == BleAudioCodec.pcm16 || audioCodec == BleAudioCodec.pcm8) ? 1 : 2);
    final deviceRevision =
        !_captureControllerDisposed && _capture.stagedReadModel.pendantOwns ? _deviceIdentityRevision : null;
    final owner = _sessionOwner;
    if (owner != null) {
      // Configuration is the connect-attempt key within the capture generation.
      // Recording IDs stay correlation and must not split keepalive from connect.
      final configuration =
          '$audioCodec|$effectiveSampleRate|$effectiveChannels|$isPcm|$source|${_preferences.sttRevision}';
      final sessionToken = owner.token;
      try {
        final socket = await owner.connect<TranscriptSegmentSocketService>(
          configuration: configuration,
          open: () async {
            final opened = await _openTranscriptionSocket(
              ensureOnly: ensureOnly,
              audioCodec: audioCodec,
              sampleRate: effectiveSampleRate,
              channels: effectiveChannels,
              isPcm: isPcm,
              force: force,
              source: source,
              deviceRevision: deviceRevision,
            );
            if (opened == null) throw const _TranscriptionSocketSkipped();
            return opened;
          },
          close: (socket) async {
            _completeWedgeSession(socket, intentional: true);
            if (identical(_socket, socket)) {
              _socket?.unsubscribe(this);
              _releaseEndBarrier();
              _socket = null;
              _transcriptServiceReady = false;
            }
            await socket.stop(reason: 'superseded transcription socket');
          },
        );
        if (socket == null) return;
        if (!owner.isCurrent(sessionToken) || _deviceIdentityStale(deviceRevision)) {
          await _releaseStaleTranscriptionSocket(socket);
          return;
        }
        await _publishTranscriptionSocket(socket, sessionToken, deviceRevision: deviceRevision);
      } on _TranscriptionSocketSkipped {
        if (_shouldReconnectTranscriptionSocket && !_transcriptServiceReady) {
          _kickLiveRecovery('socket_open_skipped');
        } else {
          _startKeepAliveServices();
        }
      } catch (error) {
        if (_shouldReconnectTranscriptionSocket && !_transcriptServiceReady) {
          _kickLiveRecovery('socket_owner_connect_failed');
        }
        rethrow;
      }
      return;
    }
    final attemptKey =
        '$audioCodec|$effectiveSampleRate|$effectiveChannels|$isPcm|$source|${_recordingTelemetry.recordingId}|${_preferences.sttRevision}';

    if (!force && _websocketInitInFlight.containsKey(attemptKey)) {
      Logger.debug('initiateWebsocket skipped - an identical connection attempt is already in flight');
      return;
    }
    // Counted, because a forced attempt can share the key of the non-forced one
    // it is replacing; whichever finishes first must not ungate the other.
    _websocketInitInFlight.update(attemptKey, (running) => running + 1, ifAbsent: () => 1);
    final generation = ++_websocketInitGeneration;
    try {
      await _connectTranscriptionSocket(
        ensureOnly: ensureOnly,
        audioCodec: audioCodec,
        sampleRate: effectiveSampleRate,
        channels: effectiveChannels,
        isPcm: isPcm,
        force: force,
        source: source,
        generation: generation,
        deviceRevision: deviceRevision,
      );
    } finally {
      final running = (_websocketInitInFlight[attemptKey] ?? 1) - 1;
      if (running > 0) {
        _websocketInitInFlight[attemptKey] = running;
      } else {
        _websocketInitInFlight.remove(attemptKey);
      }
    }
  }

  /// Opens the transcription socket. Overridden in tests to control the timing
  /// of an attempt; production always goes through the socket service pool.
  @visibleForTesting
  Future<TranscriptSegmentSocketService?> openConversationSocket({
    required BleAudioCodec codec,
    required int sampleRate,
    required String language,
    required bool force,
    String? source,
    String? clientConversationId,
    CustomSttConfig? customSttConfig,
    Geolocation? geolocation,
    bool localPreview = false,
  }) {
    return _openSocketOverride?.call(
          codec: codec,
          sampleRate: sampleRate,
          language: language,
          force: force,
          source: source,
          clientConversationId: clientConversationId,
          customSttConfig: customSttConfig,
          geolocation: geolocation ?? _sessionGeolocation,
        ) ??
        ServiceManager.instance().socket.conversation(
              codec: codec,
              sampleRate: sampleRate,
              language: language,
              force: force,
              source: source,
              clientConversationId: clientConversationId,
              customSttConfig: customSttConfig,
              geolocation: geolocation ?? _sessionGeolocation,
              localPreview: localPreview,
            );
  }

  Future<void> _connectTranscriptionSocket({
    required BleAudioCodec audioCodec,
    required int sampleRate,
    required int channels,
    bool? isPcm,
    bool force = false,
    String? source,
    required int generation,
    int? deviceRevision,
    bool ensureOnly = false,
  }) async {
    final socket = await _openTranscriptionSocket(
      ensureOnly: ensureOnly,
      audioCodec: audioCodec,
      sampleRate: sampleRate,
      channels: channels,
      isPcm: isPcm,
      force: force,
      source: source,
      deviceRevision: deviceRevision,
    );
    if (socket == null) {
      _startKeepAliveServices();
      Logger.debug("Can not create new conversation socket");
      if (_shouldReconnectTranscriptionSocket && !_keepAliveReconnectInFlight) {
        _kickLiveRecovery('socket_open_failed');
      }
      return;
    }
    if (generation != _websocketInitGeneration || _deviceIdentityStale(deviceRevision)) {
      await socket.stop(reason: 'stale transcription socket attempt');
      return;
    }
    final keepAliveToken = _sessionOwner?.token;
    await _publishTranscriptionSocket(socket, keepAliveToken, deviceRevision: deviceRevision);
  }

  Future<TranscriptSegmentSocketService?> _openTranscriptionSocket({
    required BleAudioCodec audioCodec,
    required int sampleRate,
    required int channels,
    bool? isPcm,
    bool force = false,
    String? source,
    int? deviceRevision,
    bool ensureOnly = false,
  }) async {
    final wordsAttempt = liveWordsRoute.begin();
    Logger.debug('initiateWebsocket in capture_provider');

    // Batch (offline) mode: never open the realtime transcription socket. The
    // native layer stores incoming BLE audio to local .bin files instead, and
    // the user uploads recordings later. See _saveNativeBleStreamConfig.
    if (_preferences.batchModeEnabled) {
      Logger.debug('Batch mode enabled — skipping transcription websocket');
      return null;
    }

    BleAudioCodec codec = audioCodec;

    Logger.debug('is ws null: ${_socket == null}');
    Logger.debug('Initiating WebSocket with: codec=$codec, sampleRate=$sampleRate, channels=$channels, isPcm=$isPcm');

    String language = _preferences.hasSetPrimaryLanguage ? _preferences.userPrimaryLanguage : "multi";
    final customSttConfig = _preferences.customSttConfig;
    final sessionToken = _sessionOwner?.token;
    // Read the kill switch alongside the STT decision, not after it.
    final previewAllowed =
        _localPreview.preview?.requestAllowed().catchError((Object _) => true) ?? Future.value(false);
    final revision = _preferences.sttRevision;
    bool current() =>
        !_captureControllerDisposed &&
        _captureSessionIsCurrent(sessionToken) &&
        !_deviceIdentityStale(deviceRevision) &&
        (deviceRevision == null || !isPaused);
    final decision = await SttModeResolver.instance.decide(
      persistedCustomStt: customSttConfig,
      codec: codec,
      isCurrent: () => current() && !_preferences.sttWritePending && revision == _preferences.sttRevision,
    );
    if (!current()) return null;
    final resolvedRevision = _preferences.sttRevision;
    if (revision != resolvedRevision &&
        (decision.path != SttResolvedPath.onDevice ||
            decision.socketIdentity != _preferences.customSttConfig.sttConfigId)) {
      return null;
    }

    Logger.debug(
      'STT mode: path=${decision.path.name} reason=${decision.reason} '
      'custom=${customSttConfig.isEnabled} provider=${customSttConfig.provider}',
    );

    _captureSttRevision = resolvedRevision;
    LocalSttCustody.selectedLocalRoute = decision.keepsPhoneAudio;
    _transcribingOnPhoneAtCap = decision.path == SttResolvedPath.onDevice;
    _transcribingOnPhone = decision.transcribesOnPhone;
    _localSetupFailure = decision.blockSocket && decision.allowanceOnDevice
        ? LocalSttFailure(
            FreemiumTranscriptionService().appleReadiness?.status ?? 'unavailable',
            canProbeRecovery: true,
          )
        : null;
    if (decision.blockSocket) {
      Logger.warning('[SttMode] Blocking transcription socket (${decision.reason})');
      await _abandonTranscriptionSocket(reason: 'stt mode blocked: ${decision.reason}');
      if (!_captureSessionIsCurrent(sessionToken)) return null;
      await _reconcileNativeBackgroundStreamingPolicy();
      notifyListeners();
      _startKeepAliveServices();
      return null;
    }

    if (ensureOnly &&
        _canReuseTranscriptionSocket &&
        _socketRouteCurrent &&
        _socket?.language == language &&
        _socket?.codec == codec &&
        _socket?.sttConfigId == decision.socketIdentity) {
      liveWordsRoute.resolved(wordsAttempt, decision.path);
      return _socket;
    }
    final effectiveConfig = decision.customSttConfig;

    // Ask for the on-device preview only when this capture's routing can
    // journal pendant audio; the server decides admission (batch lane etc.).
    final allowed = await previewAllowed;
    if (!current() || resolvedRevision != _preferences.sttRevision) return null;
    final refusal = allowed
        ? _localPreviewRefusal(codec, customStt: effectiveConfig != null)
        : LocalPreviewClientRefusal.killSwitch;
    final localPreview = _localPreview.preview != null && refusal == null && !_localPreview.engineUnavailableForCapture;
    if (refusal != null) _localPreview.preview?.clientRefused(refusal.wireName, midSession: false);
    _localPreview.language = language;

    // A connect admitted in front can outlive the debounce while STT or preview flags load.
    if (_fenceUplinkForSync() || (LockedParkV2.enabled && _lockedPark.holdsUplink())) return null;
    final socket = await openConversationSocket(
      codec: codec,
      sampleRate: sampleRate,
      language: language,
      force: force,
      source: source,
      clientConversationId: _recordingTelemetry.recordingId,
      customSttConfig: effectiveConfig,
      geolocation: _sessionGeolocation,
      localPreview: localPreview,
    );
    if (!current() || resolvedRevision != _preferences.sttRevision) {
      await socket?.stop(reason: 'stale transcription socket attempt');
      return null;
    }
    if (socket != null) {
      liveWordsRoute.resolved(wordsAttempt, decision.path);
      _socketSttRevision[socket] = resolvedRevision;
      _openedDuringTour[socket] = refusal == LocalPreviewClientRefusal.onboarding;
    }
    return socket;
  }

  Future<void> _releaseStaleTranscriptionSocket(TranscriptSegmentSocketService socket) async {
    if (identical(_socket, socket)) {
      liveWordsRoute.begin();
      _socket?.unsubscribe(this);
      _releaseEndBarrier();
      _socket = null;
      _transcriptServiceReady = false;
      _completeWedgeSession(socket, intentional: true);
    }
    await socket.stop(reason: 'stale transcription socket attempt');
  }

  Future<void> _publishTranscriptionSocket(
    TranscriptSegmentSocketService socket,
    CaptureSessionToken? sessionToken, {
    int? deviceRevision,
  }) async {
    final socketWasReconnecting = _socketReconnectPending;
    if (_socketSttRevision[socket] != _preferences.sttRevision ||
        _deviceIdentityStale(deviceRevision) ||
        _lockedPark.holdsUplink()) {
      await _releaseStaleTranscriptionSocket(socket);
      return;
    }
    _transcriptionSocketRecovered();
    // A pooled socket can be republished after a queued close cleared the
    // synchronous readiness flag. Reuse has no new onConnected event, so every
    // successful publication must restore readiness.
    _transcriptServiceReady = true;
    final socketEventGeneration = ++_socketEventGeneration;
    if (!identical(_socket, socket)) {
      _socket?.unsubscribe(this);
      _releaseEndBarrier();
      _socket = socket;
      _liveSocketIdentity = (uid: _preferences.uid, recordingId: activeRecordingId, token: sessionToken);
      _lastPublishedSocketCustomStt = socket.customSttMode;
      _lastPublishedSocketOnDeviceLiveStt = _transcribingOnPhone || _transcribingOnPhoneAtCap;
      _mobileStandardBatch?.authorize(false);
      _localPreview.socketPublished(
          declared: socket.localPreview, send: _sendPendantToSocket, duringTour: _openedDuringTour[socket] == true);
      _beginWedgeSession(socket);
      _lockedPark
          .drainRefusedFrames((bytes) => _sendPendantToSocket(HeldPendantFrame(bytes, null, false, _now(), null)));
      if (_sessionStartSeconds == 0) {
        liveHeldAudio.reset();
        _sessionStartSeconds = _now().millisecondsSinceEpoch ~/ 1000;
      }
    }
    _socket?.unsubscribe(this);
    _socket?.subscribe(
      this,
      _CaptureSocketEventListener(controller: this, socket: socket, generation: socketEventGeneration),
    );

    _watchListenProgress(socket, socketEventGeneration);

    // Notify the device connection that the socket reconnected after a network
    // outage so it can re-enable streaming if needed (e.g. Limitless pendant).
    // Guard on deviceRecord: skip if the user has paused — no point waking the
    // device when _bleBytesStream is cancelled and audio would just be dropped.
    if (_socketReconnectPending && _recordingDevice != null && recordingState == RecordingState.deviceRecord) {
      if (!_captureSessionIsCurrent(sessionToken) || _deviceIdentityStale(deviceRevision)) {
        await _releaseStaleTranscriptionSocket(socket);
        return;
      }
      _socketReconnectPending = false;
      final conn = await _ensureDeviceConnection(_recordingDevice!.id);
      if (!_captureSessionIsCurrent(sessionToken) || _deviceIdentityStale(deviceRevision)) {
        await _releaseStaleTranscriptionSocket(socket);
        return;
      }
      await conn?.onNetworkSocketReconnected();
    }

    if (!_captureSessionIsCurrent(sessionToken) || _deviceIdentityStale(deviceRevision)) {
      await _releaseStaleTranscriptionSocket(socket);
      return;
    }
    if (_socketHealthRecordingId case final id?) {
      _sendBackgroundSocketHealth(socket, _backgroundSocketHealth.reconnected(_preferences.uid, id));
    }
    await _loadInProgressConversation();
    if (!_captureSessionIsCurrent(sessionToken) || _deviceIdentityStale(deviceRevision)) {
      await _releaseStaleTranscriptionSocket(socket);
      return;
    }
    await _drainNativeBleTranscriptMessages();
    if (!_captureSessionIsCurrent(sessionToken) || _deviceIdentityStale(deviceRevision)) {
      await _releaseStaleTranscriptionSocket(socket);
      return;
    }
    _startInProgressConversationRefresh();

    if (socketWasReconnecting) {
      final owner = _sessionOwner;
      if (owner != null) {
        unawaited(owner.requestRecovery(WakeTrigger.socketReconnected));
      } else {
        unawaited(RecordingTransferCoordinator.instance.wake(WakeTrigger.socketReconnected));
      }
    }

    notifyListeners();
  }

  void _beginWedgeSession(TranscriptSegmentSocketService socket) {
    final previous = _wedgeSession;
    if (previous != null) _completeWedgeSession(previous.socket, intentional: true);
    final handle = _isHardwareCaptureSocket(socket)
        ? _wedgeMonitor.onCaptureSessionConnected(
            deviceId: _recordingDevice!.id,
            source: socket.source ?? '',
            audioPausesInSilence: DeviceUtils.pausesAudioInSilence(_recordingDevice!),
          )
        : -1;
    _wedgeSession = (socket: socket, handle: handle);
    if (_mobileBatchOwnsSocketAudio && handle >= 0) _wedgeMonitor.setTranscriptExpected(handle, false);
  }

  bool _isHardwareCaptureSocket(TranscriptSegmentSocketService socket) {
    final device = _recordingDevice;
    if (device == null || socket.state != SocketServiceState.connected) return false;
    if (_pendantSuspension != null || isPaused || _preferences.batchModeEnabled) return false;
    if (socket.onboardingMode || socket.customSttMode) return false;
    final underlying = socket.socket;
    if (underlying is CompositeTranscriptionSocket && !underlying.forwardRawAudioToSecondary) return false;
    return socket.source == _getConversationSourceFromDevice();
  }

  void _completeWedgeSession(TranscriptSegmentSocketService socket, {required bool intentional}) {
    final session = _wedgeSession;
    if (session == null || !identical(session.socket, socket)) return;
    _wedgeSession = null;
    if (session.handle < 0) return;
    _wedgeMonitor.onCaptureSessionEnded(
      session.handle,
      binaryBytesSent: socket.binaryAudioBytesSent,
      intentional: intentional || socket.stoppedIntentionally,
    );
  }

  // Omi-button actions are user-configurable; when disabled, single/double-tap
  // and device-button voice commands are ignored. This gate intentionally does
  // NOT apply to interactive onboarding, which must still receive button events.
  bool get _omiButtonActionsDisabled =>
      _isOmiButtonActionsDevice(_recordingDevice) && !SharedPreferencesUtil().omiButtonActionsEnabled;

  /// Whether this device honors the Omi button actions preference. Identity is
  /// capability-normalized: BtDevice.getDeviceInfo() reclassifies image-stream
  /// hardware as DeviceType.openglass, and DeviceProvider pushes that normalized
  /// paired device into updateRecordingDevice after connect — so the device type
  /// alone is authoritative here and advertising names are never inspected.
  bool _isOmiButtonActionsDevice(BtDevice? device) {
    return device?.type == DeviceType.omi;
  }

  @visibleForTesting
  Future<void> processVoiceCommandBytesForTesting(String deviceId, List<List<int>> data) {
    return _processVoiceCommandBytes(deviceId, data);
  }

  void _endVoiceCommandSession(String deviceId, {bool autoSubmitted = false}) {
    final tapStop = !autoSubmitted && _voiceCommandTrigger == _VoiceCommandTrigger.toggle;
    _voiceCommandTimeoutTimer?.cancel();
    _voiceCommandTimeoutTimer = null;
    _voiceCommandSession = null;
    _voiceCommandTrigger = null;
    _lastVoiceCommandAutoSubmitAt = autoSubmitted ? _now() : null;
    if (_voiceCommandStartedDuringOnboarding) deviceOnboardingProvider?.onQuestionAutoSubmitted();

    // The started-during-onboarding exemption only holds while the tutorial is
    // still active: if onboarding exited (dispose/skip/complete), the session
    // should have been cancelled — never submit audio captured after leaving.
    final allowWhenDisabled =
        _voiceCommandStartedDuringOnboarding && deviceOnboardingProvider?.isOnboardingActive == true;
    _voiceCommandStartedDuringOnboarding = false;
    var data = List<List<int>>.from(_commandBytes);
    _commandBytes = [];
    unawaited(
      DebugLogManager.logEvent('pendant_voice_question', {
        'phase': 'submitted',
        'frames': data.length,
        'auto_submitted': autoSubmitted,
      }),
    );
    final question = _submittedQuestion = _SubmittedQuestion(_buttonPress);
    unawaited(_processVoiceCommandBytes(deviceId, data,
        allowWhenDisabled: allowWhenDisabled, stoppedByTap: tapStop, question: question));
  }

  void cancelActiveVoiceSession() {
    if (_voiceCommandSession != null) {
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.cancelled);
    }
    _voiceCommandSubmissionGeneration++;
    _voiceCommandTimeoutTimer?.cancel();
    _voiceCommandTimeoutTimer = null;
    _voiceCommandSession = null;
    _voiceCommandTrigger = null;

    _voiceCommandStartedDuringOnboarding = false;
    _commandBytes = [];
  }

  /// Cancel a voice session only if the tutorial started it.
  ///
  /// Tapping Start then exiting during step 0 never starts a voice session, so
  /// a pre-existing Omi command must be left alone.
  void cancelTutorialOwnedVoiceSession() {
    if (!_voiceCommandStartedDuringOnboarding) return;
    cancelActiveVoiceSession();
  }

  @visibleForTesting
  bool get hasVoiceCommandSessionForTesting => _voiceCommandSession != null;

  @visibleForTesting
  void addVoiceCommandBytesForTesting(List<int> payload) {
    _commandBytes.add(payload);
  }

  @visibleForTesting
  void endVoiceCommandSessionForTesting(String deviceId, {bool autoSubmitted = false}) {
    _endVoiceCommandSession(deviceId, autoSubmitted: autoSubmitted);
  }

  Future<void> streamButton(String deviceId, {DeviceConnection? connection}) async {
    Logger.debug('streamButton in capture_provider');
    final binding = ++_buttonBinding;
    final previous = _bleButtonStream;
    final link = connection ?? await _ensureDeviceConnection(deviceId);
    StreamSubscription? listener;
    listener = await link?.getBleButtonListener(
      onButtonReceived: (List<int> value) {
        if (_captureControllerDisposed ||
            _recordingDevice?.id != deviceId ||
            listener == null ||
            !identical(listener, _bleButtonStream)) {
          return;
        }
        final snapshot = List<int>.from(value);
        if (snapshot.length < 4) {
          _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.invalidButtonPayload);
          return;
        }
        final buttonState = ByteData.view(
          Uint8List.fromList(snapshot.sublist(0, 4).reversed.toList()).buffer,
        ).getUint32(0);
        Logger.debug("device button $buttonState");
        _handleButtonEvent(deviceId, buttonState,
            link: link, pendantEndPacket: buttonState == 2 ? EndCheckpoint.markerFromButtonPayload(snapshot) : null);
      },
    );
    if (_captureControllerDisposed || binding != _buttonBinding || _recordingDevice?.id != deviceId) {
      await listener?.cancel();
      return;
    }
    // A brief connection check failure during resume must not retire a working listener.
    if (listener != null) _bleButtonStream = lifetime.takeSubscription(previous, listener);
    unawaited(DebugLogManager.logEvent('pendant_button_listener', {
      'subscribed': _bleButtonStream != null,
      'retained': listener == null && previous != null,
    }));
    if (_bleButtonStream != null) unawaited(_sendNativeVoiceQuestions(deviceId));
    if (link != null) await _streamButtonTaps(deviceId, link, binding);
  }

  Future<void> _streamButtonTaps(String deviceId, DeviceConnection connection, int binding) async {
    if (!connection.supportsButtonTaps) return;
    StreamSubscription? listener;
    listener = await connection.getBleButtonTapsListener(onTapsReceived: (value) {
      if (_captureControllerDisposed || _recordingDevice?.id != deviceId ||
          listener == null || !identical(listener, _bleButtonTapsStream)) return;
      _onButtonTaps(deviceId, value, link: connection);
    });
    if (_captureControllerDisposed || binding != _buttonBinding || _recordingDevice?.id != deviceId) {
      await listener?.cancel();
      return;
    }
    if (listener == null) return;
    _tapDispatcher = ButtonTapDispatcher(_tapActionForCount);
    _sequencedTapDispatchers.clear();
    _bleButtonTapsStream = lifetime.takeSubscription(_bleButtonTapsStream, listener);
    _deviceHasButtonTaps = true;
  }

  void _onButtonTaps(String deviceId, List<int> value, {DeviceConnection? link}) {
    if (value.length < 2) return;
    if (deviceOnboardingProvider?.isOnboardingActive == true) {
      return;
    }
    final event = value[0];
    final count = value[1];
    // CV1 includes a sequence ID and an audio checkpoint on END. Older
    // firmware and DevKit still use the original two-byte notifications.
    final sequence = value.length >= 8 ? value[2] | (value[3] << 8) : null;
    final ButtonTapDispatcher? dispatcher;
    int? pendantEndPacket;
    if (sequence == null) {
      dispatcher = _tapDispatcher;
    } else if (event == 1) {
      if (_sequencedTapDispatchers.length >= 16 && !_sequencedTapDispatchers.containsKey(sequence)) {
        _sequencedTapDispatchers.remove(_sequencedTapDispatchers.keys.first);
      }
      dispatcher = _sequencedTapDispatchers.putIfAbsent(
        sequence,
        () => ButtonTapDispatcher(_tapActionForCount, waitForEnd: true),
      );
    } else if (event == 2) {
      dispatcher = _sequencedTapDispatchers.remove(sequence);
      if ((value[6] & 1) != 0) pendantEndPacket = value[4] | (value[5] << 8);
    } else {
      return;
    }
    final action = switch (event) {
      1 => dispatcher?.onTap(count),
      2 => dispatcher?.onSequenceEnd(count),
      _ => null,
    };
    if (action == null) return;
    if (_omiButtonActionsDisabled) return;
    if (action == ButtonAction.askQuestion) {
      _handleButtonEvent(deviceId, count == 2 ? 2 : 1, fromTaps: true, link: link);
      return;
    }
    if (_isProcessingButtonEvent) return;
    _lockedPark.unpark('button');
    _runButtonAction(action, deviceId: deviceId, link: link, trackDoubleTap: count == 2, pendantEndPacket: pendantEndPacket);
  }

  ButtonAction _tapActionForCount(int count) {
    final prefs = _preferences;
    switch (count) {
      case 1:
        return prefs.doubleTapAsks ? ButtonAction.none : resolveSingleTapAction(prefs.singleTapAction);
      case 2:
        return resolveDoubleTapAction(prefs.doubleTapAction);
      case 3:
        return resolveTripleTapAction(prefs.tripleTapAction);
      default:
        return ButtonAction.none;
    }
  }

  void _runButtonAction(ButtonAction action, {required String deviceId, DeviceConnection? link, required bool trackDoubleTap, int? pendantEndPacket}) {
    if (action == ButtonAction.none || action == ButtonAction.askQuestion || _isProcessingButtonEvent) return;
    if (action == ButtonAction.endConversation && !_finalizeGate.allowsDoubleTap) return;
    _buttonPress++;
    unawaited(_acknowledgeButton(deviceId, link));
    switch (action) {
      case ButtonAction.toggleMute:
        if (trackDoubleTap) {
          _togglePauseByDoubleTap(deviceId, link);
          return;
        }
        _isProcessingButtonEvent = true;
        if (isPaused) {
          if (trackDoubleTap) PlatformManager.instance.analytics.omiDoubleTap(feature: 'unmute');
          resumeDeviceRecording(
            source: trackDoubleTap ? CaptureMuteSource.pendantDoubleTap : CaptureMuteSource.other,
          ).then((_) {
            _isProcessingButtonEvent = false;
          }).catchError((e) {
            Logger.debug("Error resuming device recording: $e");
            _isProcessingButtonEvent = false;
          });
        } else {
          if (trackDoubleTap) PlatformManager.instance.analytics.omiDoubleTap(feature: 'mute');
          pauseDeviceRecording(
            source: trackDoubleTap ? CaptureMuteSource.pendantDoubleTap : CaptureMuteSource.other,
          ).then((_) {
            _isProcessingButtonEvent = false;
          }).catchError((e) {
            Logger.debug("Error pausing device recording: $e");
            _isProcessingButtonEvent = false;
          });
        }
        break;
      case ButtonAction.starConversation:
        if (!isConversationMarkedForStarring) {
          markConversationForStarring();
          if (trackDoubleTap) PlatformManager.instance.analytics.omiDoubleTap(feature: 'star_conversation');
          HapticFeedback.mediumImpact();
        } else {
          unmarkConversationForStarring();
          if (trackDoubleTap) PlatformManager.instance.analytics.omiDoubleTap(feature: 'unstar_conversation');
          HapticFeedback.lightImpact();
        }
        break;
      case ButtonAction.endConversation:
        if (!_finalizeGate.allowsDoubleTap) return;
        if (trackDoubleTap) PlatformManager.instance.analytics.omiDoubleTap(feature: 'process_conversation');
        HapticFeedback.lightImpact();
        unawaited(
          forceProcessingCurrentConversation(manualFinish: true, pendantEndPacket: pendantEndPacket).catchError(
            (Object error, StackTrace stack) => _reportDetachedCaptureError('capture_process_now', error, stack),
          ),
        );
        break;
      case ButtonAction.askQuestion:
      case ButtonAction.none:
        break;
    }
  }

  @visibleForTesting
  set deviceHasButtonTapsForTesting(bool value) => _deviceHasButtonTaps = value;

  @visibleForTesting
  void handleButtonTapsForTesting(String deviceId, List<int> value) => _onButtonTaps(deviceId, value);

  @visibleForTesting
  void handleButtonEventForTesting(String deviceId, int buttonState, {int? pendantEndPacket}) {
    _handleButtonEvent(deviceId, buttonState, pendantEndPacket: pendantEndPacket);
  }

  /// [pendantEndPacket]: on a double tap from newer firmware, the last audio packet captured before
  /// the tap (end checkpoint).
  void _handleButtonEvent(String deviceId, int buttonState, {DeviceConnection? link, bool fromTaps = false, int? pendantEndPacket}) {
    final tutorial = deviceOnboardingProvider;
    final doubleTapAsks = tutorial?.isOnboardingActive != true && SharedPreferencesUtil().doubleTapAsks;
    if (doubleTapAsks && (buttonState == 1 || buttonState == 3 || buttonState == 5)) return;

    unawaited(DebugLogManager.logEvent('pendant_button_event', {'state': buttonState}));
    _lockedPark.unpark('button');
    // Only an admitted capture transition may move the question UI. Raw
    // presses can be ignored (auto-submit grace / a reply already pending).
    if (tutorial?.isOnboardingActive == true) {
      if (tutorial!.currentStep != DeviceOnboardingProvider.askQuestionStep) {
        if (buttonState == 1) _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.tutorialConsumed);
        tutorial.onButtonEvent(buttonState);
        return;
      }
      if (buttonState != 1 || tutorial.questionSent) {
        _answerExtraTutorialPress(tutorial, buttonState, deviceId, link);
        return;
      }
      // A question started before the tutorial is not this step's question.
      if (_voiceCommandSession != null && !_voiceCommandStartedDuringOnboarding) cancelActiveVoiceSession();
    }

    if (!fromTaps && _deviceHasButtonTaps && (buttonState == 1 || buttonState == 2) &&
        tutorial?.isOnboardingActive != true) return;
    // Omi button actions are disabled by the user: skip action handling but
    // onboarding (handled above) still receives button events regardless.
    if (_omiButtonActionsDisabled && deviceOnboardingProvider?.isOnboardingActive != true) {
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.actionsDisabled);
      return;
    }

    if (buttonState < 1 || buttonState > 5) {
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.unknownButtonState);
      return;
    }

    if (buttonState == (doubleTapAsks ? 2 : 1)) {
      final action = doubleTapAsks ? ButtonAction.askQuestion : resolveSingleTapActionForSession(
          SharedPreferencesUtil().singleTapAction, onboardingAskQuestionStep: tutorial?.isOnboardingActive == true);
      if (action != ButtonAction.askQuestion) {
        _runButtonAction(action, deviceId: deviceId, link: link, trackDoubleTap: false);
        return;
      }
      _toggleVoiceCommandSession(deviceId, link);
      return;
    }

    // double tap
    if (buttonState == 2) {
      Logger.debug("Double tap detected");

      if (_isProcessingButtonEvent) {
        Logger.debug("Double tap: already processing, ignoring");
        return;
      }

      _runButtonAction(resolveDoubleTapAction(SharedPreferencesUtil().doubleTapAction),
          deviceId: deviceId, link: link, trackDoubleTap: true, pendantEndPacket: pendantEndPacket);
      return;
    }

    // Legacy support: start long press (for voice commands) - older firmware
    if (buttonState == 3 && _voiceCommandSession == null) {
      if (_refuseUnheardQuestion(deviceId, link)) return;
      _buttonPress++;
      debugPrint("Legacy: Long press start detected");
      _voiceCommandSession = _now();
      _voiceCommandTrigger = _VoiceCommandTrigger.legacyLongPress;
      _commandBytes = [];
      _voiceCommandStartedDuringOnboarding = deviceOnboardingProvider?.isOnboardingActive == true;

      _startVoiceCommandTimeout(deviceId);
      unawaited(_acknowledgeButton(deviceId, link));
    }

    if (buttonState == 5 &&
        _voiceCommandSession != null &&
        _voiceCommandTrigger == _VoiceCommandTrigger.legacyLongPress) {
      _endVoiceCommandSession(deviceId);
    }
  }

  void _toggleVoiceCommandSession(String deviceId, DeviceConnection? link) {
    if (_voiceCommandSession == null) {
      if (_justAutoSubmitted) {
        _acknowledgeLateStop(deviceId, link);
        _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.autoEndGrace);
        return;
      }
      if (_refuseUnheardQuestion(deviceId, link)) return;
      // Start voice question session (new toggle mode)
      _buttonPress++;
      unawaited(_acknowledgeButton(deviceId, link, level: _questionStartedPulse));
      debugPrint("Starting voice question session (toggle mode)");
      // Cut off any in-flight voice playback from a prior reply so the
      // new recording starts clean.
      if (OmiVoicePlaybackService.instance.isSpeaking) {
        OmiVoicePlaybackService.instance.interrupt(source: VoiceReplyPlaybackInterruptSource.newVoiceQuery);
      }
      _lastVoiceCommandAutoSubmitAt = null;
      _voiceCommandSession = _now();
      _voiceCommandTrigger = _VoiceCommandTrigger.toggle;
      _commandBytes = [];
      _voiceCommandStartedDuringOnboarding = deviceOnboardingProvider?.isOnboardingActive == true;
      if (_voiceCommandStartedDuringOnboarding) deviceOnboardingProvider!.onVoiceQuestionStarted();

      _startVoiceCommandTimeout(deviceId);
      unawaited(DebugLogManager.logEvent('pendant_voice_question', {'phase': 'started'}));
    } else {
      debugPrint("Ending voice question session (toggle mode)");
      _buttonPress++;
      // With no audio there is nothing to send, and the stop gets the failure pulse instead.
      if (_voiceCommandTrigger == _VoiceCommandTrigger.toggle &&
          _recordingDevice?.id == deviceId &&
          _commandBytes.isNotEmpty) {
        unawaited(_acknowledgeButton(deviceId, link));
      }
      _endVoiceCommandSession(deviceId);
    }
  }

  Future<bool> streamAudioToWs(String deviceId, BleAudioCodec codec, String? stepsOf, {int? deviceRevision}) async {
    final revision = _preferences.capturePolicy.revision;
    if (_audioStartBlock(revision, deviceRevision) case final step?) return _audioStartStopped(step, stepsOf);
    Logger.debug('streamAudioToWs in capture_provider');
    _localPreview.pendantCodec = codec;
    final subscription = await _getBleAudioBytesListener(
      deviceId,
      stepsOf,
      onAudioBytesReceived: (List<int> value) {
        if (_captureControllerDisposed ||
            !_admitsCapture(revision) ||
            _omiCallActive ||
            _recordingDevice?.id != deviceId) {
          return;
        }
        // One compact copy. The transport may reuse [value] after this callback.
        final snapshot = BleDeviceSource.ownPacket(value);
        if (snapshot.length < BleDeviceSource.headerSize) return;
        final packetIndex = snapshot[0] | (snapshot[1] << 8);
        // Native returns the original packet on an I/O or policy failure.
        if (_lockedPark.nativeActive) _lockedPark.unpark('native_fallback');
        _noteLivePendantPacket(packetIndex);
        // Home recording has no device-audio tap. Skip the empty listener copy.
        if (deviceAudioTap != null || _deviceAudioListenerRegistry.isNotEmpty) {
          _deviceAudioListeners.emit(snapshot, deviceAudioTap);
        }

        _metrics.addBleBytes(snapshot.length);
        if (snapshot.length > BleDeviceSource.headerSize) _socket?.observeSourceAudio();
        _recordingTelemetry.observeAudio(snapshot.length);
        final source = _activeSource;
        final List<WalFrame> frames;
        final List<int>? blePayload;
        if (source is BleDeviceSource) {
          final frame = BleDeviceSource.frameFor(snapshot);
          if (frame == null) {
            frames = const [];
            blePayload = null;
          } else {
            // WAL, upload, and command audio share this view. It aliases
            // [snapshot], which capture does not mutate.
            frames = <WalFrame>[frame];
            blePayload = frame.payload;
          }
        } else {
          frames = source?.processBytes(snapshot) ?? const [];
          blePayload = null;
        }

        // Ray-Ban PCM and third-party Opus arrive headerless. Apple Watch PCM has a three-byte prefix.
        if (source == null && (codec.isOpusSupported() || _recordingDevice?.type == DeviceType.raybanMeta)) {
          _captureFrameListeners.emit(snapshot, null);
        } else if (blePayload == null && snapshot.length > BleDeviceSource.headerSize) {
          _captureFrameListeners.emit(Uint8List.sublistView(snapshot, BleDeviceSource.headerSize), null);
        }
        bool voiceCommandSupported = _recordingDevice != null
            ? (_recordingDevice?.type == DeviceType.omi || _recordingDevice?.type == DeviceType.openglass)
            : false;
        // Once Omi button actions are disabled, stop collecting command audio so
        // a session missed by cancelActiveVoiceSession cannot keep buffering
        // frames that would be submitted later. Interactive onboarding still
        // receives command audio (its step-1 session runs while disabled).
        final collectCommandAudio = !_omiButtonActionsDisabled || deviceOnboardingProvider?.isOnboardingActive == true;
        final routedPayload = blePayload ?? source?.getSocketPayload(snapshot) ?? snapshot;
        if (_voiceCommandSession != null && voiceCommandSupported && collectCommandAudio) {
          _commandBytes.add(routedPayload);
          _endVoiceCommandAfterSilence(deviceId, codec, routedPayload);
        }

        if (snapshot.length > BleDeviceSource.headerSize && snapshot[2] == 0) {
          CaptureIntervals.active?.receivedFrame(_preferences.uid);
        }
        final socket = _socket;
        if (_socketHealthRecordingId case final id? when frames.isNotEmpty) {
          _sampleBackgroundSocketHealth(socket, id);
        }

        _consumeCaptureFrames(
          deviceId: deviceId,
          codec: codec,
          frames: frames,
          payload: routedPayload,
          journalEligible: blePayload != null,
          packetIndex: packetIndex,
          fragmentIndex: snapshot[2],
        );
      },
    );
    if (_audioStartBlock(revision, deviceRevision) case final step?) {
      await subscription?.cancel();
      return _audioStartStopped(step, stepsOf);
    }
    if (subscription == null) return false;
    _startMetricsTracking();
    _bleBytesStream = lifetime.takeSubscription(_bleBytesStream, subscription);
    _observePendantSubscription();
    if (_appSuspended) _syncContinuityWatch();
    notifyListeners();
    return true;
  }

  LocalPreviewClientRefusal? _localPreviewRefusal(BleAudioCodec codec, {required bool customStt}) =>
      localPreviewClientRefusal(
        omiPendant: _microphone != null || _recordingDevice?.type == DeviceType.omi,
        opusCodec: codec.isOpusSupported(),
        autoSyncOfflineRecordings: _preferences.autoSyncOfflineRecordings,
        batchModeEnabled: _preferences.batchModeEnabled,
        customStt: customStt,
        keptOnPhone: OnDeviceTranscriptionController.instance.shouldKeepAudioLocal,
        onboarding: deviceOnboardingProvider?.isOnboardingActive == true,
        journalInstalled: _mobileStandardBatch != null,
      );

  /// A per-session gate flipped while admitted: this socket streams like any
  /// other from now on, so the preview hides and today's cloud view returns.
  void _checkLocalPreviewGate(BleAudioCodec codec) {
    if (!_localPreview.admitted) return;
    final refusal = _localPreviewRefusal(codec, customStt: _socket?.customSttMode == true);
    if (refusal == null) return;
    _localPreview.preview?.clientRefused(refusal.wireName, midSession: true);
    _localPreview.refuseForSocket(
        send: _sendPendantToSocket, duringTour: refusal == LocalPreviewClientRefusal.onboarding);
    _mobileStandardBatch?.authorize(false);
  }

  void _checkLocalPreviewEngine() {
    _localPreview.handleUnavailableEngine(
        sendControl: (payload) => _socket?.sendText(jsonEncode(payload)),
        send: _sendPendantToSocket,
        revokeJournal: () => _mobileStandardBatch?.authorize(false));
    // No recogniser after the tour: stop asking, so the next grant starts it anew and reports it.
    if (_localPreview.leftOutByTour && livePreview?.phase == LivePreviewPhase.unavailable) {
      _localPreview.leftOutByTour = false;
      notifyListeners();
    }
  }

  /// The pendant sender while a transcription socket is still connected.
  void Function(HeldPendantFrame frame)? get _openSocketSender =>
      _socket?.state == SocketServiceState.connected ? _sendPendantToSocket : null;

  void _sendPendantToSocket(HeldPendantFrame frame) {
    if (!_socketRouteCurrent) return;
    final socketPayload = frame.payload;
    final positionedFrame = frame.positioned;
    if (positionedFrame?.captureRoot != null && positionedFrame!.payload.length == socketPayload.length) {
      _socket?.sendEvidenceFrame(positionedFrame);
    } else {
      _socket?.send(socketPayload);
    }
    final wedgeSession = _wedgeSession;
    if (wedgeSession != null && wedgeSession.handle >= 0 && identical(wedgeSession.socket, _socket)) {
      _wedgeMonitor.onSocketBytesSent(wedgeSession.handle, socketPayload.length);
    }
    _metrics.addSocketBytes(socketPayload.length);
    _recordingTelemetry.observeSent(socketPayload.length);
    // Do not mark pendant frames synced on transport send. The durable copy is
    // pruned only after transcript confirmation.
    // The End's closing packet is on the socket: the checkpoint follows it, in socket order.
    final end = _pendingEnd;
    final packetIndex = frame.packetIndex;
    if (end != null && packetIndex != null && end.closedBy(packetIndex)) _sendEndCheckpointFrame(end, positionedFrame);
  }

  // ---- End checkpoint (experiment `end_checkpoint`) -------------------------------------------------

  /// The capture or its socket changed: an End waiting for its closing packet goes on without the barrier.
  void _releaseEndBarrier() {
    _pendingEnd?.complete(EndLane.none);
    _pendingEnd = null;
  }

  /// Pendant audio is arriving now (not a stale index from an earlier session).
  int? get _livePendantPacket {
    if (_recordingDevice == null) return null;
    if (_nowOverride != null) {
      final at = _lastPendantPacketAt;
      if (at == null || _now().difference(at) > const Duration(seconds: 2)) return null;
      return _lastPendantPacket;
    }
    final us = _lastPendantPacketUs;
    if (us == null || _packetSideEffectClock.elapsedMicroseconds - us > 2000000) return null;
    return _lastPendantPacket;
  }

  void _completeEndBoundary(EndCheckpoint end, EndLane lane) {
    if (!end.isReached && identical(_unansweredEndCheckpoint, end)) {
      _unansweredEndAudioRevision = _endAudioRevision;
    }
    end.complete(lane);
  }

  EndLane _unconfirmedEndLane(EndCheckpoint end) =>
      end.targetPacket != null || _lastPendantPacket != null || recordingState == RecordingState.systemAudioRecord
          ? EndLane.pending
          : EndLane.none;

  /// Sends the checkpoint frame on the live socket: everything sent before it is the ended
  /// conversation's audio.
  void _sendEndCheckpointFrame(EndCheckpoint end, [WalFrame? positioned]) {
    if (identical(_pendingEnd, end)) _pendingEnd = null;
    final socket = _socket;
    if (socket == null || socket.state != SocketServiceState.connected) {
      _completeEndBoundary(end, _unconfirmedEndLane(end));
      return;
    }
    try {
      socket.sendText(jsonEncode(
          end.socketFrame(captureRoot: positioned?.captureRoot, sourceFrame: positioned?.sourceFramePosition)));
      _completeEndBoundary(end, EndLane.live);
    } catch (e) {
      Logger.debug('end_checkpoint send failed: $e');
      _completeEndBoundary(end, _unconfirmedEndLane(end));
    }
  }

  /// Seals the batch file at the End, tags it with the End and releases its upload hold.
  void _closeEndInBatch(EndCheckpoint end) {
    if (identical(_pendingEnd, end)) _pendingEnd = null;
    final session = activeRecordingId;
    final tagged = _mobileStandardBatch?.sealForEnd(endId: end.endId, recordingId: session) ?? false;
    if (session != null) onMobileBatchCaptureEnded?.call(session);
    _completeEndBoundary(end, tagged ? EndLane.batch : EndLane.pending);
  }

  /// Waits (bounded) until the End's closing packet has left this phone on the lane carrying
  /// pendant audio. Without pendant audio the barrier is now. Never throws.
  Future<EndLane> _closeEndBarrier(EndCheckpoint end) async {
    final earlier = _pendingEnd;
    if (earlier != null) _endAtCurrentAudio(earlier);
    if (end.targetPacket == null) {
      _endAtCurrentAudio(end);
      return end.reached;
    }
    _pendingEnd = end;
    return end.reached.timeout(EndCheckpoint.barrierTimeout, onTimeout: () {
      _endAtCurrentAudio(end);
      return end.lane ?? EndLane.none;
    });
  }

  /// Ends at whatever audio this phone has sent or journaled so far.
  void _endAtCurrentAudio(EndCheckpoint end) {
    if (end.isReached) return;
    if (_mobileBatchOwnsSocketAudio && _mobileStandardBatch != null) {
      _closeEndInBatch(end);
    } else if (_localPreview.holdsFrames) {
      if (identical(_pendingEnd, end)) _pendingEnd = null;
      _completeEndBoundary(end, EndLane.pending);
    } else {
      _sendEndCheckpointFrame(end);
    }
  }

  Future<void> _resetState({bool recordStartStep = true}) async {
    final stepsOf = recordStartStep ? activeRecordingId : null;
    Logger.debug('resetState');
    await _cleanupCurrentState();
    if (_pendantStartBlock(owner: false) case final step?) {
      notifyListeners();
      return _noteStartStep(step, stepsOf);
    }

    // Always try to stream audio if a device is present
    await _ensureDeviceSocketConnection();
    if (_omiCallActive) return _noteStartStep(RecordingStartStep.callActive, stepsOf);
    await _initiateDeviceAudioStreaming(stepsOf);
    if (_omiCallActive) return;

    // Additionally, stream photos if the device supports it
    if (_recordingDevice != null) {
      var connection = await _ensureDeviceConnection(_recordingDevice!.id);
      if (connection != null && await connection.hasPhotoStreamingCharacteristic()) {
        await _initiateDevicePhotoStreaming();
      }
    }

    notifyListeners();
  }

  Future _cleanupCurrentState({bool disableNativeBackground = false}) async {
    _socketReconnectPending = false;
    _stopInProgressConversationRefresh();
    await _closeBleStream(disableNativeBackground: disableNativeBackground);
    _activeSource = null;
    notifyListeners();
  }

  /// The device connection for [deviceId]: the injected loader in deterministic scenarios, else
  /// the shared device service.
  Future<DeviceConnection?> _ensureDeviceConnection(String deviceId, {bool force = false}) =>
      _deviceConnectionLoader?.call(deviceId) ??
      ServiceManager.instance().device.ensureConnection(deviceId, force: force);

  Future<BleAudioCodec> _getAudioCodec(String deviceId) async {
    if (_audioCodecLoader != null) return _rememberingCodec(deviceId, () => _audioCodecLoader!(deviceId));
    var connection = await _ensureDeviceConnection(deviceId);
    if (connection == null) {
      return BleAudioCodec.pcm8;
    }
    return _rememberingCodec(deviceId, connection.getAudioCodec);
  }

  Future<StreamSubscription?> _getBleAudioBytesListener(
    String deviceId,
    String? stepsOf, {
    required void Function(List<int>) onAudioBytesReceived,
  }) async {
    var connection = await _ensureDeviceConnection(deviceId);
    if (connection == null || _fenceUplinkForSync()) {
      _noteStartStep(connection == null ? RecordingStartStep.noConnection : RecordingStartStep.syncFenced, stepsOf);
      return null;
    }
    final subscription = await connection.getBleAudioBytesListener(onAudioBytesReceived: onAudioBytesReceived);
    if (subscription == null) _noteStartStep(RecordingStartStep.audioSubscribeFailed, stepsOf);
    return subscription;
  }

  Future<void> _ensureDeviceSocketConnection() async {
    final device = _recordingDevice;
    final staged = _capture.stagedReadModel;
    final pendantStreamPhase = staged.phase == CapturePhase.pendantLive || staged.phase == CapturePhase.pendantPaused;
    if (isPaused ||
        device == null ||
        _pendantSuspension != null ||
        staged.callActive ||
        _omiCallActive ||
        !pendantStreamPhase) {
      return;
    }
    final deviceRevision = _deviceIdentityRevision;
    BleAudioCodec codec = await _getAudioCodec(device.id);
    final postAwaitPhase = _capture.stagedReadModel.phase;
    if (_recordingDevice?.id != device.id ||
        _deviceIdentityStale(deviceRevision) ||
        _pendantSuspension != null ||
        (postAwaitPhase != CapturePhase.pendantLive && postAwaitPhase != CapturePhase.pendantPaused) ||
        _capture.stagedReadModel.callActive) {
      return;
    }
    await _initiateWebsocket(
      audioCodec: codec,
      force: true,
      ensureOnly: true,
      source: _getConversationSourceFromDevice(),
    );
  }

  Future<void> _initiateDeviceAudioStreaming(String? stepsOf) async {
    void note(RecordingStartStep step) => _noteStartStep(step, stepsOf);
    if (_fenceUplinkForSync()) return note(RecordingStartStep.syncFenced);
    final device = _recordingDevice;
    if (device == null || device.id.isEmpty) return note(RecordingStartStep.noDevice);
    if (_pendantStartBlock() case final step?) return note(step);
    final deviceId = device.id;
    final deviceRevision = _deviceIdentityRevision;
    const changed = RecordingStartStep.deviceChanged;
    final connection = await _ensureDeviceConnection(deviceId);
    if (connection == null) return note(RecordingStartStep.noConnection);
    if (_deviceIdentityStale(deviceRevision)) return note(changed);
    final codec = await _getAudioCodec(deviceId);
    if (_recordingDevice?.id != deviceId || _deviceIdentityStale(deviceRevision)) return note(changed);
    if (_pendantStartBlock(omiCall: false) case final step?) return note(step);
    await _wal.getSyncs().phone.configureDeviceAudio(codec, deviceId, device);
    if (_deviceIdentityStale(deviceRevision)) return note(changed);
    if (_omiCallActive) return note(RecordingStartStep.callActive);
    await _saveNativeBleStreamConfig(device, codec);
    if (_deviceIdentityStale(deviceRevision)) return note(changed);
    if (!_capture.stagedReadModel.pendantOwns) return note(RecordingStartStep.pendantNotOwner);
    await _setIngressAuthorized(!_preferences.capturePolicy.muted);
    await _audioSubscriptionErrors?.cancel();
    final transport = connection.transport;
    _audioSubscriptionErrors = transport is CaptureSubscriptionErrors
        ? (transport as CaptureSubscriptionErrors).audioSubscriptionErrors.listen((error) {
            if (_deviceIdentityStale(deviceRevision)) return;
            Logger.debug('[Capture] audio subscription failed: $error');
            _recordingTelemetry.subscriptionFailed();
          })
        : null;

    final pd = await device.getDeviceInfo(connection);
    if (_deviceIdentityStale(deviceRevision)) return note(changed);
    final deviceModel = pd.modelNumber.isNotEmpty ? pd.modelNumber : "Omi";
    if (device.type == DeviceType.omi || device.type == DeviceType.openglass) {
      _activeSource = BleDeviceSource(codec: codec, deviceId: deviceId, deviceModel: deviceModel);
    }
    _wal.getSyncs().phone.setDeviceInfo(deviceId, deviceModel);

    await streamButton(deviceId, connection: connection);
    if (_deviceIdentityStale(deviceRevision)) return note(changed);
    final priorBytesStream = _bleBytesStream;
    final foregroundAudioReady = await streamAudioToWs(deviceId, codec, stepsOf, deviceRevision: deviceRevision);
    if (_recordingDevice?.id != deviceId) {
      final installed = _bleBytesStream;
      if (installed != null && !identical(installed, priorBytesStream)) {
        _bleBytesStream = null;
        if (_appSuspended) _syncContinuityWatch();
        CaptureIntervals.active?.listen(_preferences.uid, false);
        await installed.cancel();
      }
      return note(changed);
    }
    if (foregroundAudioReady) {
      await _preferences.saveBool('nativeBleForegroundReady', true);
    } else {
      Logger.debug('[_initiateDeviceAudioStreaming] streamAudioToWs returned false for device $deviceId');
      return;
    }

    // Update state (limitless is excluded: the pendant records on-device, so the
    // capture card is driven by its stored-page count, not a live phone timer)
    if (_preferences.batchModeEnabled &&
        _recordingDevice?.type != DeviceType.limitless &&
        _offlineSessionStartSeconds == 0) {
      _offlineSessionStartSeconds = _now().millisecondsSinceEpoch ~/ 1000;
      _offlineMuteStartedAt = isPaused ? _nowSeconds : null;
    }
    if (_deviceIdentityStale(deviceRevision)) return note(changed);
    note(isPaused ? RecordingStartStep.captureMuted : RecordingStartStep.awaitingAudio);
    updateRecordingState(isPaused ? RecordingState.pause : RecordingState.deviceRecord);
    if (connection is LimitlessDeviceConnection && connection.supportsCustomLiveRecovery) {
      _limitlessAudioConnection = connection;
      _refreshLimitlessCustomLiveWatch();
    }
    _armUplinkSilence();
    notifyListeners();
  }

  void _stopLimitlessCustomLiveWatch() {
    _limitlessAudioConnection?.stopCustomLiveAudioWatch();
    _limitlessAudioConnection = null;
  }

  void _refreshLimitlessCustomLiveWatch() {
    final connection = _limitlessAudioConnection;
    if (connection == null) return;
    final device = _recordingDevice;
    final session = _capture.stagedReadModel.state.active;
    final recordingId = session?.recordingId;
    final accountId = session?.accountId;
    final captureRevision = _preferences.capturePolicy.revision;
    final config = _preferences.customSttConfig;
    if (device == null ||
        session == null ||
        recordingId == null ||
        accountId == null ||
        accountId.isEmpty ||
        !config.isEnabled ||
        config.provider != SttProvider.customLive) {
      connection.stopCustomLiveAudioWatch();
      return;
    }
    final configId = config.sttConfigId;

    bool isCurrent() {
      final capture = _capture.stagedReadModel;
      final currentSession = capture.state.active;
      // DeviceProvider publishes normalized metadata after starting capture.
      // Use the admitted recording and link, which survive that refresh.
      if (_captureControllerDisposed ||
          !identical(_limitlessAudioConnection, connection) ||
          !_admitsCapture(captureRevision) ||
          !_auth.isSignedIn() ||
          _preferences.uid != accountId ||
          _recordingDevice?.id != device.id ||
          currentSession?.sessionKey != session.sessionKey ||
          currentSession?.recordingId != recordingId ||
          activeRecordingId != recordingId ||
          _bleBytesStream == null ||
          _omiCallActive ||
          _pendantSuspension != null ||
          capture.phase != CapturePhase.pendantLive ||
          _preferences.batchModeEnabled) {
        return false;
      }
      return _preferences.customSttConfig.sttConfigId == configId;
    }

    if (!isCurrent()) {
      connection.stopCustomLiveAudioWatch();
      return;
    }
    _recordingTelemetry.observeCustomLiveAudioEligibility();
    if (_customLiveAudioRecoveryKilled) {
      connection.stopCustomLiveAudioWatch();
      _recordingTelemetry.observeCustomLiveAudioDetection(enabled: false);
      return;
    }
    connection.watchCustomLiveAudio(
      captureIsCurrent: () => isCurrent() && !_customLiveAudioRecoveryKilled,
      onEnabled: () => _recordingTelemetry.observeCustomLiveAudioDetection(enabled: true),
      report: (outcome) {
        if (activeRecordingId == recordingId) {
          _recordingTelemetry.observeCustomLiveAudioStall(outcome);
        }
      },
    );
  }

  // DeviceService's saved-reconnect policy already refreshes the shared flag cache.
  bool get _customLiveAudioRecoveryKilled =>
      !customLiveCaptureFixEnabled ||
      AnalyticsManager().isBooleanFeatureEnabledCached('android-custom-live-audio-recovery-kill');

  Future<void> _saveNativeBleStreamConfig(BtDevice device, BleAudioCodec codec) async {
    final audioTarget = _nativeBleAudioTarget(device);
    if (audioTarget == null) {
      // No native route — clear all background/streaming state and stale config.
      Logger.debug(
        '[saveNativeBleStreamConfig] no native BLE route for device ${device.id} type=${device.type} — clearing state',
      );
      await _preferences.saveBool('nativeBleForegroundReady', false);
      await _preferences.saveBool('nativeBleStreamingEnabled', false);
      _preferences.backgroundModeEnabled = false;
      await _preferences.remove('nativeBleStreamConfig');
      return;
    }

    final session = _preferences.accountSession;
    await configureNativeRecordingDirectory();
    if (session != _preferences.accountSession) return;
    await _preferences.saveString(
      'nativeBleStreamConfig',
      jsonEncode(
        buildNativeBleStreamConfig(
          uid: _preferences.uid,
          deviceId: device.id,
          codec: codec.toString(),
          sampleRate: mapCodecToSampleRate(codec),
          source: _getConversationSourceFromDevice(),
          apiBaseUrl: Env.apiBaseUrl ?? 'https://api.omiapi.com/',
          serviceUuid: audioTarget.key,
          characteristicUuid: audioTarget.value,
          deviceType: device.type.name,
          geolocation: _sessionGeolocation,
          recordingSessionId: activeRecordingId,
        ),
      ),
    );
    if (session != _preferences.accountSession) return;
    final batchMode = _preferences.batchModeEnabled;

    await _preferences.saveBool('nativeBleForegroundReady', false);
    // Default OFF: David's Dec 16 battery gate requires real-device Android battery
    // measurement before expansion above 1%. Native readers see only this cached decision.
    await _preferences.saveBool(
      'androidBgBatchJournalEnabled',
      Platform.isAndroid && AndroidBackgroundBatchJournalGate.enabled(),
    );
    await _preferences.saveBool('nativeBleStreamingEnabled', _shouldEnableNativeBackgroundStreaming);
    Logger.debug(
      '[batch] config saved: batchMode=$batchMode '
      'deviceId=${device.id} svc=${audioTarget.key} char=${audioTarget.value} type=${device.type.name}',
    );
  }

  MapEntry<String, String>? _nativeBleAudioTarget(BtDevice device) {
    switch (device.type) {
      case DeviceType.omi:
      case DeviceType.openglass:
        return const MapEntry(omiServiceUuid, audioDataStreamCharacteristicUuid);
      case DeviceType.friendPendant:
        return const MapEntry(friendPendantServiceUuid, friendPendantAudioCharacteristicUuid);
      case DeviceType.limitless:
        return const MapEntry(limitlessServiceUuid, limitlessRxCharUuid);
      case DeviceType.appleWatch:
      case DeviceType.bee:
      case DeviceType.fieldy:
      case DeviceType.plaud:
      // Ray-Ban Meta audio is bridged from the platform HFP route, so there is
      // no native BLE GATT target; capture runs on the foreground Dart path.
      case DeviceType.raybanMeta:
        return null;
    }
  }

  /// Whether the currently-connected recording device has a concrete native BLE
  /// audio route that the Background Mode / native streaming layer can use.
  /// Returns false for device types with no native route (Apple Watch, Bee,
  /// Fieldy, Limitless, Plaud) and for empty-device-id sentinel entries
  /// that may linger in preferences from stale state.
  @visibleForTesting
  bool get hasNativeBleAudioRoute {
    final device = _recordingDevice;
    if (device == null) return false;
    if (device.id.isEmpty) return false;
    return _nativeBleAudioTarget(device) != null;
  }

  /// Background Mode's native realtime streamer supports a subset of the routed
  /// devices: limitless has a route for batch capture (flash drain), but its
  /// background streaming lands with the native drain engine follow-up.
  bool get hasNativeBackgroundStreamRoute => hasNativeBleAudioRoute && _recordingDevice?.type != DeviceType.limitless;

  bool get _nativeOmiRawAudioAllowed {
    final config = _preferences.customSttConfig;
    return !config.isEnabled || config.sendRawAudioToOmi;
  }

  bool get _shouldEnableNativeBackgroundStreaming =>
      !OnDeviceTranscriptionController.instance.shouldKeepAudioLocal &&
      !isPaused &&
      !_preferences.batchModeEnabled &&
      hasNativeBackgroundStreamRoute &&
      _preferences.backgroundModeEnabled &&
      _nativeOmiRawAudioAllowed;

  Future<void> _reconcileNativeBackgroundStreamingPolicy() async {
    await _preferences.saveBool('nativeBleStreamingEnabled', _shouldEnableNativeBackgroundStreaming);
  }

  /// Enable or disable Background Mode through CaptureProvider so the provider
  /// can validate against the actual native BLE route before committing prefs.
  ///
  /// Returns `true` if the change was accepted, `false` if rejected (e.g. no
  /// connected device or the device lacks a native BLE audio route).
  ///
  /// When disabling: clears `backgroundModeEnabled`, `nativeBleStreamingEnabled`,
  /// and `nativeBleForegroundReady`. It keeps `nativeBleStreamConfig` only when
  /// batch mode is still enabled and the current device has a valid native route,
  /// because native batch writers use the same config for offline capture.
  ///
  /// When enabling with no concrete device or no native route: rejects the
  /// change and leaves all prefs false / removes stale config.
  ///
  /// When enabling with a valid route: sets global opt-in and enables effective
  /// native streaming only when batch mode is off.
  Future<bool> setBackgroundModeEnabled(bool requested) async {
    if (!requested) {
      // Disable realtime background streaming. Preserve nativeBleStreamConfig
      // whenever Transcribe Later remains enabled; batch capture uses the same
      // config for offline audio and may need it even while no route is
      // currently live. Reconnect/setup paths will refresh it when needed.
      final keepBatchConfig = _preferences.batchModeEnabled;
      _preferences.backgroundModeEnabled = false;
      await _preferences.saveBool('nativeBleStreamingEnabled', false);
      await _preferences.saveBool('nativeBleForegroundReady', false);
      if (!keepBatchConfig) {
        await _preferences.remove('nativeBleStreamConfig');
      }
      Logger.debug('[BackgroundMode] disabled — keepBatchConfig=$keepBatchConfig');
      notifyListeners();
      return true;
    }

    // Enable: must have a concrete device the native streamer supports.
    if (!hasNativeBackgroundStreamRoute) {
      Logger.debug(
        '[BackgroundMode] enable rejected — no device with native BLE route '
        '(device=${_recordingDevice?.id}, type=${_recordingDevice?.type})',
      );
      // Defensive: ensure prefs stay false and remove any stale config.
      _preferences.backgroundModeEnabled = false;
      await _preferences.saveBool('nativeBleStreamingEnabled', false);
      await _preferences.saveBool('nativeBleForegroundReady', false);
      await _preferences.remove('nativeBleStreamConfig');
      notifyListeners();
      return false;
    }

    // Valid route — enable and recreate the native config immediately. A user
    // can toggle Background Mode off and back on without reconnecting; in that
    // case the disable/reject paths may have removed nativeBleStreamConfig and
    // the native background streamer cannot start from nativeBleStreamingEnabled
    // alone.
    final device = _recordingDevice!;
    final BleAudioCodec codec;
    try {
      codec = await _getAudioCodec(device.id);
    } catch (e) {
      Logger.debug('[BackgroundMode] enable failed - unable to read audio codec: ');
      _preferences.backgroundModeEnabled = false;
      await _preferences.saveBool('nativeBleStreamingEnabled', false);
      await _preferences.saveBool('nativeBleForegroundReady', false);
      await _preferences.remove('nativeBleStreamConfig');
      notifyListeners();
      return false;
    }

    _preferences.backgroundModeEnabled = true;
    final wasForegroundReady = _preferences.getBool('nativeBleForegroundReady');
    await _saveNativeBleStreamConfig(device, codec);
    if (wasForegroundReady) {
      await _preferences.saveBool('nativeBleForegroundReady', true);
    }
    Logger.debug(
      '[BackgroundMode] enabled — device ${device.id} '
      'type=${device.type}, batchMode=${_preferences.batchModeEnabled}',
    );
    notifyListeners();
    return true;
  }

  Future<void> _initiateDevicePhotoStreaming() async {
    if (_recordingDevice == null) return;
    final deviceId = _recordingDevice!.id;
    var connection = await _ensureDeviceConnection(deviceId);
    if (connection == null) return;

    await connection.performCameraStartPhotoController();
    _blePhotoStream = lifetime.takeSubscription(
      _blePhotoStream,
      await connection.performGetImageListener(
        onImageReceived: (orientedImage) async {
          final rotatedImageBytes = rotateImage(orientedImage);
          final String tempId = 'temp_img_${DateTime.now().millisecondsSinceEpoch}';
          final String base64Image = base64Encode(rotatedImageBytes);

          // Add placeholder to UI for immediate feedback
          photos.add(ConversationPhoto(id: tempId, base64: base64Image, createdAt: DateTime.now()));
          photos = List.from(photos);
          _segmentsPhotosVersion++;
          notifyListeners();
          await emitBase64ImageChunks(
            base64Image,
            id: tempId,
            emit: (payload) async {
              if (_socket?.state == SocketServiceState.connected &&
                  !OnDeviceTranscriptionController.instance.shouldKeepAudioLocal) {
                _socket?.send(payload);
              }
            },
          );
        },
      ),
    );
    notifyListeners();
  }

  void clearTranscripts() {
    segments = [];
    hasTranscripts = false;
    notifyListeners();
  }

  Future<bool> clearUserData({bool accountDeleted = false}) async {
    liveWordsRoute.begin();
    LocalSttCustody.accountChanged();
    _micIntent++;
    _retireConversationClosures(accountChanged: true);
    _sessionStartSeconds = 0;
    _conversationWindowRevision++;
    _segmentArrivals.clear();
    _liveSocketIdentity = null;
    _pausedRecording = null;
    _starUnnamed = false;
    _starWhenCreated.clear();
    final microphone = _microphone != null || _micStarting || _captureInstance?.state.active?.deviceId == 'phone-mic';
    final batch = _mobileStandardBatch;
    if (accountDeleted) {
      _deletingCaptureOwner = _preferences.uid;
      batch?.buffer.blockDeletedOwner(_preferences.uid);
    }
    final edge = CaptureIdentityChanged(accountDeleted: accountDeleted);
    final retiring = microphone && _captureInstance != null ? _dispatchWithResumeFence(edge) : null;
    if (retiring == null && _captureInstance != null) unawaited(_dispatchLogged(edge));
    _mobileStandardBatch?.authorize(false);
    if (microphone) {
      // Every held phone packet is already in the retiring account's journal.
      _localPreview.end();
    } else {
      _localPreview.end(send: _openSocketSender, preserveForAccountChange: _preserveSuppressedForAccountChange);
    }
    _captureEvidenceIdentity.reset();
    segments = [];
    photos = [];
    hasTranscripts = false;
    _transcriptionServiceStatuses = [];
    _terminalTranscriptionFailure = null;
    suggestionsBySegmentId = {};
    _manualSpeakerDefaults.clear();
    _excludedSpeakers.clear();
    _clearedLinesAtEpoch.clear();
    taggingSegmentIds = [];
    notifyListeners();
    // The caller must distinguish indexed custody from an owner-private retry.
    final stopped = retiring == null || !(await retiring).failed;
    if (accountDeleted) await batch?.buffer.pending;
    return stopped;
  }

  /// Ends the fences [clearUserData] set for a deleted account the server says is active again.
  void accountRestored(String uid) {
    if (_deletingCaptureOwner == uid) _deletingCaptureOwner = null;
    _mobileStandardBatch?.buffer.allowRestoredOwner(uid);
  }

  void _startMetricsTracking() {
    _metrics.start();
  }

  void _stopMetricsTracking() {
    _metrics.stop();
  }

  @visibleForTesting
  bool get metricsSamplingForTesting => _metrics.isSampling;

  /// Triggers a metrics calculation for testing.
  /// This allows verifying that notifyListeners is gated by _metricsNotifyEnabled.
  @visibleForTesting
  void calculateMetricsForTesting() {
    _metrics.calculateForTesting();
  }

  Future _closeBleStream({bool disableNativeBackground = false}) async {
    _releaseEndBarrier();
    _uplinkSilence.cancel();
    await _audioSubscriptionErrors?.cancel();
    _audioSubscriptionErrors = null;
    await _setIngressAuthorized(false);
    await _cancelUplinkAudio();
    await _blePhotoStream?.cancel();
    _buttonBinding++;
    final buttonStream = _bleButtonStream;
    _bleButtonStream = null;
    await buttonStream?.cancel();
    final tapsStream = _bleButtonTapsStream;
    _bleButtonTapsStream = null;
    _deviceHasButtonTaps = false;
    _sequencedTapDispatchers.clear();
    await tapsStream?.cancel();
    _stopMetricsTracking();
    if (disableNativeBackground) {
      await _preferences.saveBool('nativeBleForegroundReady', false);
      await _preferences.saveBool('nativeBleStreamingEnabled', false);
    } else {
      await _preferences.saveBool('nativeBleForegroundReady', false);
    }
    if (_recordingDevice != null) {
      var connection = await _ensureDeviceConnection(_recordingDevice!.id);
      if (connection != null && await connection.hasPhotoStreamingCharacteristic()) {
        await connection.performCameraStopPhotoController();
      }
    }
    notifyListeners();
  }

  void _installIngressByteObserver() {
    _ingressByteObserver = (deviceId, byteCount) {
      if (_captureControllerDisposed) return;
      _wedgeMonitor.onBleIngressBytes(deviceId, byteCount);
    };
    NativeBleTransport.ingressByteObserver = _ingressByteObserver;
  }

  void _clearIngressByteObserver() {
    if (identical(NativeBleTransport.ingressByteObserver, _ingressByteObserver)) {
      NativeBleTransport.ingressByteObserver = null;
    }
    _ingressByteObserver = null;
  }

  @override
  void dispose() {
    _stopLimitlessCustomLiveWatch();
    _clearIngressByteObserver();
    _uplinkSilence.cancel();
    if (_microphone != null) {
      unawaited(_drainMicrophone().catchError(
          (Object error, StackTrace stack) => _reportDetachedCaptureError('microphone disposal', error, stack)));
    }
    CaptureIntervals.active?.listen(_preferences.uid, false);
    PhoneResourceObservations.instance.modeChanged(this, 'idle');
    _captureControllerDisposed = true;
    _retireConversationClosures(accountChanged: false);
    _reconnectGraceTimer?.cancel();
    _reconnectGraceTimer = null;
    _calendarGapTimer?.cancel();
    _calendarGapTimer = null;
    unawaited(_setIngressAuthorized(false));
    _captureInstance?.dispose();
    _rollCaptureSession('disposed');
    unawaited(_setCaptureForegroundRequired(false));
    _clearSessionLocation();
    _recordingTelemetry.complete(reason: 'pipeline_closed');
    _socket?.unsubscribe(this);
    _metrics.dispose();
    _peopleRefreshFuture = null;
    // Synchronous belt-and-braces: the keep-alive periodic must not outlive
    // dispose even before lifetime.close()'s drain reaches its release
    // (that drain is async; tests assert the no-pending-timers invariant
    // synchronously).
    _keepAliveTimer?.cancel();
    _keepAliveTimer = null;
    _liveRecovery.kickTimer?.cancel();
    _liveRecovery.listenWatch?.cancel();
    _lockedPark.close();
    _removeRingCustodyListeners();
    final coordinator = RecordingTransferCoordinator.instance;
    if (identical(coordinator.holdsBacklogForParkedUplink, _parkedUplinkBacklogHold)) {
      coordinator.holdsBacklogForParkedUplink = null;
    }
    _continuityTimer?.cancel();
    _continuityTimer = null;
    unawaited(_sessionOwner?.close());
    unawaited(lifetime.close());
    super.dispose();
  }

  void _publishCaptureChange() => notifyListeners();

  void updateRecordingState(RecordingState state) {
    recordingState = state;
    if (state == RecordingState.stop) {
      _releaseEndBarrier();
      _lockedPark.clearRefusedFrames();
      _localPreview.end(send: _openSocketSender);
    }
    if (state == RecordingState.deviceRecord) _reconcileTranscriptionKeepAlive();
    notifyListeners();
  }

  Future<Geolocation?> _captureSessionLocation({bool uploadCompatibility = true, required bool promptIfDenied}) async {
    final owner = _sessionOwner;
    final ownerToken = owner?.token;
    final generation = ++_sessionGeolocationGeneration;
    // Do not let a prior session's snapshot cover the interval while the new
    // capture is waiting on the location service.
    _sessionGeolocation = null;
    _wal.getSyncs().phone.setSessionGeolocation(null);
    _sessionGeolocationPublishedToWal = true;
    final Geolocation? geolocation;
    if (owner != null) {
      geolocation = await _conversationLocationCapture.capture(promptIfDenied: promptIfDenied);
      if (!owner.isCurrent(ownerToken!)) return null;
      if (uploadCompatibility && geolocation != null) {
        await _conversationLocationCapture.uploadCompatibilitySnapshot(geolocation);
        if (!owner.isCurrent(ownerToken)) return null;
      }
    } else {
      geolocation = uploadCompatibility
          ? await _conversationLocationCapture.captureAndUpload(promptIfDenied: promptIfDenied)
          : await _conversationLocationCapture.capture(promptIfDenied: promptIfDenied);
      if (generation != _sessionGeolocationGeneration) return null;
    }
    _sessionGeolocation = geolocation;
    _wal.getSyncs().phone.setSessionGeolocation(geolocation);
    _sessionGeolocationPublishedToWal = true;
    return geolocation;
  }

  void _clearSessionLocation() {
    _sessionGeolocationGeneration++;
    _sessionGeolocation = null;
    // CaptureController is also constructed by settings-only widget trees before
    // ServiceManager starts. Disposal still invalidates pending location work,
    // but must not resolve the WAL singleton unless this controller published a
    // session snapshot to it.
    if (_sessionGeolocationPublishedToWal) {
      _wal.getSyncs().phone.setSessionGeolocation(null);
      _sessionGeolocationPublishedToWal = false;
    }
  }

  /// Finish the current device conversation.
  Future<void> finishCapture() => _requestFinish(FinishRequested(tappedAt: DateTime.now()));

  Future<void> _requestFinish(FinishRequested event) async {
    final outcome = await _capture.dispatch(event);
    outcome.throwIfFailed();
  }

  // -- Pendant suspension ------------------------------------------------------

  Future<void> _suspendPendantBody({required SuspendReason reason, required bool wasPaused}) async {
    _keepAliveTimer?.cancel();
    _keepAliveTimer = null;
    _socketReconnectPending = false;
    _activeSource = null;
    notifyListeners();
  }

  Future<void> _convertCallSuspensionBody() async {
    _recordingTelemetry.complete(reason: 'user_stopped');
  }

  Future<DeviceMuteResolved?> _resumeSuspendedPendantBody({required bool wasPaused}) async {
    if (_recordingDevice == null) {
      notifyListeners();
      return null;
    }
    // The pendant may have been paused, resumed or away during the call.
    final asked = _pendantMuteRequests.asked(_recordingDevice!.id) != null;
    final resolved = asked || _pendantMute == null ? await _resolveDeviceMute() : DeviceMuteResolved(wasPaused);
    if (resolved.paused) {
      updateRecordingState(RecordingState.pause);
      notifyListeners();
      return resolved;
    }
    await _ensureDeviceSocketConnection();
    await _initiateDeviceAudioStreaming(activeRecordingId);
    return resolved;
  }

  @visibleForTesting
  Future<void> get pendingSourceSwitch => _capture.pendingDrain;

  bool get _omiCallActive {
    final state = _omiCallState?.value;
    return state == PhoneCallState.connecting || state == PhoneCallState.ringing || state == PhoneCallState.active;
  }

  void _onOmiCallStateChanged() {
    if (!_captureControllerDisposed && _omiCallActive) {
      _lockedPark.unpark('call');
      _callCaptureEpoch++;
      _micIntent++;
    }
    if (_omiCallActive && (_microphone != null || _captureInstance?.readModel.phoneOwnsCapture == true)) {
      _queueMicrophoneStop('call');
    }
    final debt = _captureInstance?.readModel.pendantSuspension;
    final reconnecting = debt?.reason == SuspendReason.reconnect || debt?.reconnectResumePending == true;
    if (!_captureControllerDisposed &&
        reconnecting &&
        _omiCallActive &&
        (_captureInstance?.stagedReadModel.pendantOwns ?? false)) {
      // A queued call event cannot interrupt an awaited codec/socket/setup
      // operation. Retire its physical tokens before that operation resumes.
      _deviceIdentityRevision++;
      _rollCaptureSession(_recordingDevice?.id ?? 'device');
      unawaited(_setIngressAuthorized(false));
    }
    unawaited(_dispatchLogged(const CallStateChanged()));
  }

  Future streamDeviceRecording({BtDevice? device, bool userInitiated = false}) async {
    Logger.debug("streamDeviceRecording $device");
    _liveRecovery.deviceStoppedByCaller = false;
    if (SyncWakeScope.syncOnly) {
      if (device != null) updateRecordingDevice(device);
      _deferDeviceStartPastSyncPass();
      return;
    }
    final outcome = await _capture.dispatch(DeviceStartRequested(device: device, userInitiated: userInitiated));
    outcome.throwIfFailed();
  }

  Future<Object?> _startDeviceSessionBody(
      {required bool deviceRequested, required bool promptLocation, bool deferForCall = false}) async {
    final callEpoch = _callCaptureEpoch;
    if (deviceOnboardingProvider == null && _preferences.batchModeSuspendedForOnboarding) {
      await _restoreBatchAfterOnboardingBody();
    }
    _sessionRecordingDevice = _recordingDevice;

    // Drain the old session's in-memory WAL tail before replacing its location
    // snapshot; otherwise those frames could be flushed under the next session's
    // location.
    await _wal.getSyncs().phone.finalizeCurrentSession();
    _bindSafetyWalRecordingSession();
    _rollCaptureSession(_recordingDevice?.id ?? 'device');
    _sessionTransportInterrupted = false;
    _clearSessionLocation();
    unawaited(_captureSessionLocation(promptIfDenied: promptLocation));

    await _resetStateVariables();
    // A fresh start must verify its own ingress or explicitly commit a muted start.
    if (deviceRequested) updateRecordingState(RecordingState.initialising);
    await _resetState(recordStartStep: deviceRequested);

    if (deferForCall && (_omiCallActive || callEpoch != _callCaptureEpoch)) return null;
    if (deviceRequested) _commitMutedStartAsPaused();
    // The sync fence can rise mid-start. A registered re-drive will verify
    // transport once the fence drops and ownership commits.
    if (recordingState == RecordingState.deviceRecord || recordingState == RecordingState.pause) {
      if (!_usesNativeIngress || _ingressPort?.supportsIngressHealth == false) _markCaptureStarted();
    } else if (deviceRequested && !_uplinkReconcileNeeded) {
      updateRecordingState(RecordingState.stop);
      _recordingTelemetry.failStart(failureClass: 'capture_unavailable');
      return const CaptureStageFailure('capture_unavailable');
    }
    return null;
  }

  Future stopStreamDeviceRecording({bool cleanDevice = false}) async {
    _liveRecovery.deviceStoppedByCaller = !cleanDevice;
    final outcome = await _capture.dispatch(DeviceStopRequested(cleanDevice: cleanDevice));
    outcome.throwIfFailed();
  }

  Future<void> _stopDeviceSessionBody({required bool cleanDevice}) async {
    _rollCaptureSession('stopped');
    await _cleanupCurrentState(disableNativeBackground: true);
    await _wal.getSyncs().phone.finalizeCurrentSession();
    if (cleanDevice) {
      _updateRecordingDeviceBody(null);
    }
    updateRecordingState(RecordingState.stop);
    _keepAliveTimer?.cancel();
    _keepAliveTimer = null;
  }

  Future<void> _deviceStopTelemetryBody({required bool cleanDevice}) async {
    // A lost or removed pendant is not user intent; only an explicit stop is.
    _reportCaptureEnd(_captureEnd.stopped(
      activeRecordingId,
      cleanDevice ? CaptureEndType.disconnect : CaptureEndType.userInitiated,
      DateTime.now(),
    ));
    _recordingTelemetry.complete(reason: cleanDevice ? 'device_disconnected' : 'user_stopped');
  }

  @override
  void onClosed([int? closeCode]) {
    _handleSocketClosed(_socket, _socketEventGeneration, closeCode);
  }

  bool _isCurrentSocketListener(TranscriptSegmentSocketService socket, int generation) =>
      !_captureControllerDisposed && generation == _socketEventGeneration && identical(_socket, socket);

  void _onSocketConnected(TranscriptSegmentSocketService socket, int generation) {
    if (!_isCurrentSocketListener(socket, generation)) return;
    unawaited(_dispatchLogged(SocketConnected(generation: generation)));
  }

  void _onSocketClosed(TranscriptSegmentSocketService socket, int generation, int? closeCode) {
    if (!_isCurrentSocketListener(socket, generation)) return;
    _handleSocketClosed(socket, generation, closeCode);
  }

  void _handleSocketClosed(TranscriptSegmentSocketService? socket, int generation, int? closeCode) {
    if (generation != _socketEventGeneration || (socket != null && !identical(_socket, socket))) return;
    if (socket != null && !socket.stoppedIntentionally) {
      if (_socketHealthRecordingId case final id?) {
        _backgroundSocketHealth.closed(_preferences.uid, id, background: _socketHealthBackground);
      }
    }
    liveWordsRoute.begin();
    final closedGeneration = ++_socketEventGeneration;
    _mobileStandardBatch?.authorize(false);
    _localPreview.revoke();
    _socketCloseQueued = true;
    _transcriptServiceReady = false;
    // Schedule recovery as soon as the transport closes. The serialized
    // capture queue may still be draining the connection that just ended.
    _startKeepAliveServices();
    _kickLiveRecoveryAfterClose(closeCode);
    unawaited(_dispatchLogged(SocketClosed(closeCode: closeCode, generation: closedGeneration)));
  }

  Future<void> _socketClosedBody(int? closeCode, int? generation) async {
    if (generation != null && generation != _socketEventGeneration) return;
    _socketCloseQueued = false;
    liveHeldAudio.reset();
    _transcriptionServiceStatuses = [];
    _transcriptServiceReady = false;
    final wedgeSocket = _wedgeSession?.socket;
    if (wedgeSocket != null) _completeWedgeSession(wedgeSocket, intentional: wedgeSocket.stoppedIntentionally);

    if (closeCode == 4002) {
      externalActions.markAsOutOfCreditsAndRefresh();
    }

    if (closeCode == 4001) {
      unawaited(_refreshRejectedAuthToken());
    }

    if (closeCode == accountDeletionWebSocketCloseCode) {
      // Same fence as the HTTP 403 `account_deletion_in_progress`: no
      // reconnect can succeed, the session is over.
      unawaited(_auth.expireDeletedAccountSession());
    }

    // Mark that a device-recording session was interrupted by a network drop.
    // _initiateWebsocket() will call onNetworkSocketReconnected() on the device
    // connection so it can re-enable streaming (e.g. Limitless re-sends the
    // enable-data-stream command after its BLE audio times out).
    if (recordingState == RecordingState.deviceRecord) {
      _socketReconnectPending = true;
      _sessionTransportInterrupted = true;
    }

    notifyListeners();
  }

  @visibleForTesting
  bool get keepAliveScheduledForTesting =>
      (_keepAliveTimer?.isActive ?? false) || (_socketCloseQueued && _shouldReconnectTranscriptionSocket);

  @visibleForTesting
  void debugArmVoiceCommandTimeout(String deviceId) {
    _voiceCommandSession = _now();
    _startVoiceCommandTimeout(deviceId);
  }

  void _startKeepAliveServices() {
    _keepAliveTimer?.cancel();
    _keepAliveTimer = null;
    if (!_shouldReconnectTranscriptionSocket) return;
    final keepAliveToken = _sessionOwner?.token;
    _keepAliveTimer = _scheduling.periodic(const Duration(seconds: 20), (t) async {
      Logger.debug("[Provider] keep alive");
      if (!_captureSessionIsCurrent(keepAliveToken)) {
        t.cancel();
        _keepAliveTimer = null;
        return;
      }
      if (!_shouldReconnectTranscriptionSocket) {
        t.cancel();
        _keepAliveTimer = null;
        return;
      }
      if (_liveRecovery.kickTimer?.isActive ?? false) {
        return;
      }
      if (_keepAliveReconnectInFlight) return;
      if (_reconnectCooldownRemaining() > Duration.zero) {
        Logger.debug("[Provider] keep alive - reconnect cooldown is active");
        return;
      }

      // onClosed clears readiness without necessarily dropping the socket object.
      // A still-connected transport is not "healthy transcription"; readiness is.
      if (!recordingDeviceServiceReady || _transcriptServiceReady) {
        t.cancel();
        _keepAliveTimer = null;
        return;
      }

      if (!_auth.isSignedIn()) {
        Logger.debug("[Provider] keep alive - user not signed in, cancelling reconnect");
        t.cancel();
        _keepAliveTimer = null;
        return;
      }

      _keepAliveLastExecutedAt = _now();
      _keepAliveReconnectInFlight = true;
      try {
        await _capture.dispatch(const KeepAliveTick());
        if (!_transcriptServiceReady && _shouldReconnectTranscriptionSocket) {
          _kickLiveRecovery('keepalive_failed');
        }
      } finally {
        _keepAliveReconnectInFlight = false;
      }
    });
  }

  /// Close code 4001 is the server saying the presented token is expired.
  ///
  /// It is the only authority on that: the local expiry copy and the device
  /// clock can both call a dead token valid, which is how #11694's clients
  /// re-presented a three-day-expired token every ~15s indefinitely. Refresh
  /// before the next attempt so the reconnect carries a new credential.
  Future<void> _refreshRejectedAuthToken() async {
    final token = _sessionOwner?.token;
    final now = _now();
    final last = _lastRejectedTokenRefreshAt;
    if (last != null && now.difference(last) < _rejectedTokenRefreshInterval) return;
    _lastRejectedTokenRefreshAt = now;
    try {
      // refreshIdToken persists the new token and its expiry itself.
      final result = await _auth.refreshIdToken();
      if (!_captureSessionIsCurrent(token)) return;
      Logger.debug('[Provider] token refresh after 4001: ${result.runtimeType}');
    } catch (e) {
      if (!_captureSessionIsCurrent(token)) return;
      Logger.debug('[Provider] token refresh after 4001 failed: $e');
    }
  }

  Future<void> _reconnectSystemAudioBody() async {
    if (recordingState != RecordingState.systemAudioRecord || !_captureSessionIsCurrent(_sessionOwner?.token)) return;
    // System audio uses the legacy mobile PCM source on the server.
    await _initiateWebsocket(
      audioCodec: BleAudioCodec.pcm16,
      sampleRate: 16000,
      source: ConversationSource.phone.name,
    );
  }

  @visibleForTesting
  Future<void> reconnectActiveCaptureForTesting() async {
    _testingReconnectProbeDepth++;
    try {
      final outcome = await _capture.dispatch(const KeepAliveTick(testingProbe: true));
      outcome.throwIfFailed();
    } finally {
      _testingReconnectProbeDepth--;
    }
  }

  @override
  void onError(Object err) {
    unawaited(_dispatchLogged(SocketError(err)));
  }

  Future<void> _socketErrorBody(Object err) async {
    if (err is LocalSttFailure) {
      FreemiumTranscriptionService().reportLocalFailure(err.code);
      notifyListeners(); // WAL/microphone and the healthy transcript-ingest socket continue.
      return;
    }
    liveHeldAudio.reset();
    _recordingTelemetry.observeSocketError();
    _transcriptionServiceStatuses = [];
    _transcriptServiceReady = false;
    final wedgeSocket = _wedgeSession?.socket;
    if (wedgeSocket != null) _completeWedgeSession(wedgeSocket, intentional: wedgeSocket.stoppedIntentionally);

    notifyListeners();
    _startKeepAliveServices();
    _kickLiveRecovery('socket_error');
  }

  @override
  void onConnected() {
    unawaited(_dispatchLogged(SocketConnected(generation: _socketEventGeneration)));
  }

  Future<Object?> _socketConnectedBody(int? generation) async {
    if (generation != null && generation != _socketEventGeneration) return null;
    liveHeldAudio.reset();
    _transcriptionSocketRecovered();
    _recordingTelemetry.observeConnected();
    _transcriptServiceReady = true;
    final socket = _socket;
    if (socket != null && _wedgeSession?.socket != socket) {
      _beginWedgeSession(socket);
    }
    notifyListeners();
    return null;
  }

  Future refreshInProgressConversations() async {
    _loadInProgressConversation();
  }

  /// One authoritative in-progress snapshot when the socket path cannot order
  /// a decision by generation. Coalesced: a burst of segments triggers one
  /// refresh, and a queued refresh never stacks behind itself. Bound to the
  /// capture lifetime: a stop/replace/dispose during the delay or the load
  /// cancels the reconcile instead of installing into a later session.
  @visibleForTesting
  static Duration exclusionReconcileDelay = const Duration(milliseconds: 300);

  void _scheduleExclusionReconcileRefresh() {
    if (_exclusionReconcileRefresh != null) {
      // A conflict arrived while another reconcile is in flight: its GET may
      // have read before this write committed, so queue one follow-up refresh
      // instead of discarding the event (the coalescing invariant still holds
      // — at most one queued refresh behind the running one).
      _exclusionReconcileQueued = true;
      return;
    }
    var cancelled = false;
    final owned = lifetime.own(() => cancelled = true);
    // Per-recording identity (owner token) at schedule time: a stop, replace,
    // or dispose during the delay or the load must not install into a later
    // capture. activeCaptureSessionId is deliberately NOT used here — it can
    // stay identical across sequential recordings.
    final sessionToken = _sessionOwner?.token;
    bool stillCurrent() => !cancelled && !lifetime.isClosed && _captureSessionIsCurrent(sessionToken);
    _exclusionReconcileRefresh = Future<void>(() async {
      // Give the in-flight decision writes a moment to settle, then let the
      // persisted snapshot reconcile the local exclusion.
      await Future<void>.delayed(exclusionReconcileDelay);
      if (!stillCurrent()) return;
      await _loadInProgressConversation(stillCurrent: stillCurrent);
    }).catchError((Object error, StackTrace stack) {
      // The reconcile is best-effort: a failed refresh leaves the exclusion
      // standing, which is the safe default; never surface it as a capture
      // error.
      Logger.debug('Exclusion reconcile refresh failed: ${error.runtimeType}');
    }).whenComplete(() async {
      // Decide before release(): release() runs the cancel callback, which
      // flips this closure's own cancelled flag.
      final queueFollowUp = _exclusionReconcileQueued && stillCurrent();
      _exclusionReconcileQueued = false;
      // Free the in-flight slot and schedule any follow-up synchronously,
      // before the first await in this completion: once this closure yields
      // (release awaits a microtask boundary), a conflict can arrive, see
      // _exclusionReconcileRefresh still set, queue itself, and return —
      // and would then be stranded when the slot is nulled afterwards with
      // the earlier queueFollowUp == false. With the slot freed first, that
      // conflict instead schedules a fresh refresh itself.
      _exclusionReconcileRefresh = null;
      if (queueFollowUp) {
        _scheduleExclusionReconcileRefresh();
      }
      // The reconcile finished on its own: stop tracking this cancellation
      // so one-shot entries do not accumulate in the lifetime ledger.
      await owned.release();
    });
  }

  Future<void>? _exclusionReconcileRefresh;
  bool _exclusionReconcileQueued = false;

  @visibleForTesting
  void startInProgressConversationRefreshForTesting() => _startInProgressConversationRefresh();

  @visibleForTesting
  bool get inProgressConversationRefreshActiveForTesting => _inProgressConversationRefreshTimer?.isActive ?? false;

  @visibleForTesting
  int get inProgressConversationRefreshAttemptsForTesting => _inProgressConversationRefreshAttempts;

  Future<void> _drainNativeBleTranscriptMessages() async {
    final drain = _nativeTranscriptDrain;
    if (drain == null && !Platform.isAndroid) return;

    List<String>? messages;
    try {
      messages = await (drain ?? () => _nativeBleTranscriptChannel.invokeListMethod<String>('drain'))();
    } on MissingPluginException {
      return;
    } catch (e) {
      Logger.debug('Failed to drain native BLE transcript messages: $e');
      return;
    }

    if (messages == null || messages.isEmpty) return;
    Logger.debug('Draining ${messages.length} native BLE transcript messages');

    for (final message in messages) {
      await _handleNativeBleTranscriptMessage(message);
    }
  }

  Future<void> _handleNativeBleTranscriptMessage(String message) async {
    dynamic jsonEvent;
    try {
      jsonEvent = jsonDecode(message);
    } catch (e) {
      Logger.debug('Failed to decode native BLE transcript message: $e');
      return;
    }

    if (jsonEvent is List) {
      final newSegments = jsonEvent.map((e) => TranscriptSegment.fromJson(e)).toList();
      await _processNewSegmentReceived(newSegments);
      return;
    }

    if (jsonEvent is Map && jsonEvent.containsKey('type')) {
      onMessageEventReceived(MessageEvent.fromJson(Map<String, dynamic>.from(jsonEvent)));
    }
  }

  /// Hermetic test seam for the in-progress snapshot fetch
  /// ([getConversationsResult]): lets capture tests model authoritative
  /// snapshots and transport failures without the non-injectable
  /// [makeApiCall] singleton. Null in production.
  @visibleForTesting
  static Future<({List<ServerConversation> items, bool ok, bool truncated})> Function()?
      inProgressConversationFetchForTesting;

  /// Settings > Ignored Voices restoration signal for a live capture.
  ///
  /// Restoring a voice removes the ignored-voice marker and the rejection
  /// receipt server-side but intentionally writes no positive label, so no
  /// later snapshot can satisfy the manual-positive retirement condition in
  /// [applyInProgressConversation] — without this signal the local exclusion
  /// would keep blanking the voice and suppressing its suggestions until the
  /// conversation changes. Retire the local exclusion for this conversation so
  /// the voice is undecided again (unlabeled, eligible for prompts).
  void onIgnoredVoiceRestored(String conversationId, int speakerId) {
    if (_conversation?.id != conversationId) return;
    if (_excludedSpeakers.remove(speakerId)) {
      _excludedAtEpoch.remove(speakerId);
      notifyListeners();
    }
  }

  /// Install an acknowledged server snapshot. Shared by REST refresh and
  /// hermetic capture scenarios that control the conversation boundary.
  /// [requestEpoch] is the decision epoch observed when the refresh's HTTP
  /// request started; a null value means a direct install that began now
  /// (hermetic scenario / test seam) and is treated as fresh.
  void applyInProgressConversation(ServerConversation? nextConversation, {int? requestEpoch}) {
    final isSameConversation = _conversation?.id == nextConversation?.id;
    final read = _transcriptReads[requestEpoch];
    // Silence can roll an empty poll result over to a new id before the first words arrive.
    // An empty server snapshot alone isn't enough: we may already have live words from it.
    final quietStart = read?.startedEmpty == true && _conversation?.transcriptSegments.isEmpty == true;
    final mergeLive = isSameConversation || _conversation == null || quietStart;
    if (!isSameConversation) {
      suggestionsBySegmentId.clear();
      _manualSpeakerDefaults.clear();
      _excludedSpeakers.clear();
      _clearedLinesAtEpoch.clear();
      _excludedAtEpoch.clear();
    } else if (nextConversation != null) {
      // Read before the call below, which marks the names kept here as manual too.
      for (final line in nextConversation.transcriptSegments) {
        if (line.hasManualName && (requestEpoch ?? _snapshotEpoch + 1) > (_clearedLinesAtEpoch[line.id] ?? 0)) {
          _clearedLinesAtEpoch.remove(line.id);
        }
      }
      retainManualLiveLabels(segments, nextConversation.transcriptSegments, _manualSpeakerDefaults);
    }
    _snapshotEpoch++;
    final startedAt = requestEpoch ?? _snapshotEpoch;
    _conversation = nextConversation;
    if (_starUnnamed && nextConversation != null) {
      _starUnnamed = false;
      _starWhenCreated.add(nextConversation.id);
    }
    _resumePendingFinish(nextConversation);
    if (_conversation != null) {
      final live = segments;
      segments = List<TranscriptSegment>.of(_conversation!.transcriptSegments);
      if (isSameConversation) {
        // A persisted positive label only retires the exclusion when it
        // carries whole-voice authority. The server's `excluded_speakers`
        // projection IS that authority: it mirrors the manual receipt's
        // still-winning whole-voice not_a_person set, which alone distinguishes
        // a range-only positive (segment_only; the exclusion stands — its
        // in-range manual label must not drop the speaker-wide exclusion) from
        // a selected-segment superseder (bulk assign; the receipt already
        // retired the exclusion even though only its segments project a
        // manual label). Only a refresh that *started* after the exclusion's
        // acknowledgement may retire it: one requested earlier can still be
        // carrying the pre-exclusion manual label when it installs.
        // Older servers without the projection fall back to the whole-cluster
        // projection heuristic: a whole-voice positive labels EVERY segment of
        // the speaker, so requiring full coverage never retires on a range-only
        // label; it just cannot see selected-segment superseders.
        final receiptExcluded = _conversation?.excludedSpeakers;
        for (final speakerId in List<int>.of(_excludedSpeakers)) {
          if (startedAt <= (_excludedAtEpoch[speakerId] ?? 0)) continue;
          bool retire;
          if (receiptExcluded != null) {
            retire = !receiptExcluded.contains(speakerId);
          } else {
            final cluster = segments.where((segment) => segment.speakerId == speakerId).toList();
            retire = cluster.isNotEmpty && cluster.every((segment) => segment.hasManualName);
          }
          if (retire) {
            _excludedSpeakers.remove(speakerId);
            _excludedAtEpoch.remove(speakerId);
          }
        }
      }
      // Decide exclusions from server receipts alone, then filter the merged result.
      if (mergeLive) read?.merge(segments, live);
      segments.sort((a, b) => a.start.compareTo(b.start));
      _dropExcludedLabels(serverExcluded: _conversation!.excludedSpeakers);
      // Merge server photos with locally-captured temp photos to avoid losing
      // photos that haven't been processed server-side yet.
      final serverPhotos = _conversation!.photos;
      final localTempPhotos = photos.where((p) => p.id.startsWith('temp_img_')).toList();
      final serverPhotoIds = serverPhotos.map((p) => p.id).toSet();
      // Keep local temp photos that aren't already on the server
      final mergedPhotos = List<ConversationPhoto>.from(serverPhotos);
      for (final local in localTempPhotos) {
        if (!serverPhotoIds.contains(local.id)) {
          mergedPhotos.add(local);
        }
      }
      photos = mergedPhotos;
    } else {
      segments = [];
      photos = [];
    }
    _segmentsPhotosVersion++; // Bump version so Selector rebuilds
    setHasTranscripts(segments.isNotEmpty);
    notifyListeners();
  }

  @override
  void onCustodyReceipt(
    TranscriptSegmentSocketService socket,
    MessageEvent event, {
    required String owner,
    String? recordingSessionId,
  }) {
    final identity = _liveSocketIdentity;
    if (_captureControllerDisposed ||
        !identical(_socket, socket) ||
        socket.state != SocketServiceState.connected ||
        socket.stoppedIntentionally ||
        !socket.hasCurrentListenOwner(owner) ||
        identity == null ||
        identity.uid != owner ||
        owner != _preferences.uid ||
        !_captureSessionIsCurrent(identity.token) ||
        recordingSessionId != socket.clientConversationId ||
        (recordingSessionId != null && recordingSessionId != activeRecordingId)) {
      return;
    }
    final phone = _wal.getSyncs().phone;
    if (phone is LocalWalSyncImpl) {
      unawaited(phone.recordCustodyReceipt(event, owner: owner, recordingSessionId: recordingSessionId).catchError(
            (Object _) => Logger.debug('event=refactor_shadow lane=L5 check=custody_commit outcome=error'),
          ));
    }
  }

  @override
  void onMessageEventReceived(MessageEvent event) {
    if (_captureControllerDisposed) return;
    if (event is ConversationSessionEvent) {
      notifyListeners();
      return;
    }

    if (event is ConversationProcessingStartedEvent) {
      _lastServerClose =
          (id: event.memory.id, at: DateTime.now(), previewWords: _previewWords, previewSession: _previewSession);
      // Keep the placeholder transition idempotent even when this ID was returned by Process Now.
      externalActions.removeProcessingConversation(OptimisticProcessingPlaceholder.id);
      externalActions.addProcessingConversation(event.memory);
      _onConversationProcessingStarted(event.memory.id);
      return;
    }

    if (event is ConversationEvent) {
      event.memory.isNew = true;
      externalActions.removeProcessingConversation(OptimisticProcessingPlaceholder.id);
      try {
        ClientTelemetry.instance.noteProcessingRowLeft(
          id: event.memory.id,
          lifecycleOk: true,
          lifecycleStatus: event.memory.status.name,
        );
      } catch (_) {}
      externalActions.removeProcessingConversation(event.memory.id);
      _processConversationCreated(event.memory, event.messages.cast<ServerMessage>());
      final close = _pendingConversationCloses.remove(event.memory.id);
      if (close != null) {
        close.fallback?.cancel();
        unawaited(_confirmClosedConversation(close, event.memory));
      }
      return;
    }

    if (event is LastConversationEvent) {
      _handleLastConvoEvent(event.memoryId);
      return;
    }

    if (event is SpeakerLabelSuggestionEvent) {
      _handleSpeakerLabelSuggestionEvent(event);
      return;
    }

    if (event is TranslationEvent) {
      _handleTranslationEvent(event.segments);
      return;
    }

    if (event is SegmentsDeletedEvent) {
      _handleSegmentsDeletedEvent(event);
      return;
    }

    if (event is MessageServiceStatusEvent) {
      if (event.status == 'ready' || event.status == 'mobile_batch_admission') {
        final localPreview = _localPreview.verdict(
          granted: event.localPreview,
          ready: event.status == 'ready',
          liveWordsFallback: event.liveWordsFallback && !_capture.readModel.phoneOwnsCapture,
          socketDeclared: _socket?.localPreview == true,
          // A refusal streams the held frames, in order, before any new one.
          send: _sendPendantToSocket,
        );
        _mobileStandardBatch?.authorize(localPreview);
        if (Platform.isAndroid && localPreview) {
          // Native capture may outlive Flutter. Kotlin checks the owner and expiry before admission.
          unawaited(_preferences.saveString('nativeLocalPreviewGrantUid', _preferences.uid));
          unawaited(
            _preferences.saveInt(
              'nativeLocalPreviewGrantExpiresAtMs',
              _now().add(const Duration(hours: 24)).millisecondsSinceEpoch,
            ),
          );
        }
        if (event.status == 'mobile_batch_admission') {
          // Absent means the server wants no silence end from this phone.
          _captureEnd.silenceSeconds = event.endSilenceSeconds;
          return;
        }
      }
      // Handle freemium threshold event via status field
      if (event.status == 'freemium_threshold_reached') {
        // Parse as FreemiumThresholdReachedEvent for consistent handling
        final thresholdEvent = FreemiumThresholdReachedEvent.fromJson({'status_text': event.statusText});
        _handleFreemiumThresholdReached(thresholdEvent);
        return;
      }

      // The backend sends stt_failed immediately before it closes the socket.
      // Keep this terminal state separate from the connection-scoped status
      // list so the user can see the outage while the reconnect loop runs.
      if (event.status == 'stt_failed') {
        _terminalTranscriptionFailure = event;
      } else if (event.status == 'ready') {
        _terminalTranscriptionFailure = null;
      }

      _transcriptionServiceStatuses.add(event);
      _transcriptionServiceStatuses = List.from(_transcriptionServiceStatuses);
      notifyListeners();
      return;
    }

    if (event is FreemiumThresholdReachedEvent) {
      _handleFreemiumThresholdReached(event);
      return;
    }

    if (event is SttCapLiveHeldEvent) {
      if (liveHeldAudio.apply(event)) notifyListeners();
      return;
    }

    if (event is PhotoProcessingEvent) {
      final tempId = event.tempId;
      final permanentId = event.photoId;
      final photoIndex = photos.indexWhere((p) => p.id == tempId);
      if (photoIndex != -1) {
        photos[photoIndex].id = permanentId;
        _segmentsPhotosVersion++;
        notifyListeners();
      }
      return;
    }

    if (event is PhotoDescribedEvent) {
      final photoId = event.photoId;
      final description = event.description;
      final discarded = event.discarded;
      final photoIndex = photos.indexWhere((p) => p.id == photoId);
      if (photoIndex != -1) {
        photos[photoIndex].description = description;
        photos[photoIndex].discarded = discarded;
        _segmentsPhotosVersion++;
        notifyListeners();
      }
      return;
    }
  }

  Future<void> forceProcessingCurrentConversation(
      {bool manualFinish = false, String? liveConversationId, int? pendantEndPacket, DateTime? tappedAt}) async {
    // Every End, whatever the experiments: the instant it was asked for, taken before any wait below (a
    // finish that came through the coordinator brings its own, from before it queued). It goes with the
    // request for measurement only (X-Omi-End-Tapped-At); nothing on this phone reads it.
    final endTappedAt = tappedAt ?? DateTime.now();
    final endedAtNow = DateTime.now();
    final parkedTail = _lockedPark.beforeEnd();
    // This End is for what is open at the tap. It can wait (parked tail, barrier, disk) through a
    // reconnect, which replaces the capture but not the conversation; it is dropped only when a later
    // End or offline cut took over, or that conversation is already closed or replaced.
    final ordinal = ++_endOrdinal;
    final closedAtTap = _closedServerRecordings.toSet();
    var target = liveConversationId ?? _conversation?.id ?? verifiedLiveServerRecordingId;
    if (target != null && closedAtTap.contains(target)) target = null;
    // Saved until the request settles, so an app restart does not lose it.
    _finishFromLastRun = null;
    unawaited(_preferences.saveString(_pendingFinishKey, target ?? ''));
    void forget() {
      if (target != null && _preferences.getString(_pendingFinishKey) == target) {
        unawaited(_preferences.saveString(_pendingFinishKey, ''));
      }
    }

    bool superseded() {
      if (ordinal != _endOrdinal) return true;
      // Never the phone's recording id: a pendant reconnect mints a new one for the same conversation.
      final open = _conversation?.id;
      final replaced = target == null
          ? _closedServerRecordings.any((id) => !closedAtTap.contains(id))
          : hasClosedServerRecording(target) || (liveConversationId == null && open != null && open != target);
      if (replaced) forget();
      return replaced;
    }

    // Reliability experiment end_checkpoint: the End is a barrier in the audio. Wait (bounded) until
    // its closing pendant packet has left this phone, then name the End and its lane so the server
    // finalizes only once that audio is transcribed. It also stamps the End time below.
    final checkpoint = ReliabilityExperiments.enabled('end_checkpoint');
    // Reliability experiment end_open_conversation: the End happened now, not when the request leaves
    // (it waits for the disk below). Seal the speech file still being written so the audio up to this
    // moment is published, and send the moment with the request. Off: neither happens.
    var endedAt = checkpoint || ReliabilityExperiments.enabled('end_open_conversation') ? endedAtNow : null;
    EndCheckpoint? retry;
    if (endedAt != null && (checkpoint || ExperimentalDesign.enabled)) {
      final unanswered = _unansweredEndAt;
      final sameBoundary = !checkpoint ||
          (_unansweredEndAudioRevision == _endAudioRevision &&
              _unansweredEndWindow == liveConversationId &&
              (pendantEndPacket == null || pendantEndPacket == _unansweredEndCheckpoint?.targetPacket));
      if (sameBoundary && unanswered != null && endedAt.difference(unanswered) < _endResendWindow) {
        endedAt = unanswered;
        if (checkpoint) retry = _unansweredEndCheckpoint;
      }
      _unansweredEndAt = endedAt;
    }
    EndCheckpoint? end;
    EndLane? endLane;
    if (checkpoint && endedAt != null) {
      final barrierStarted = _now();
      if (retry != null) {
        end = retry;
        endLane = await retry.reached;
      } else {
        end = EndCheckpoint.at(endedAt, pendantMarker: pendantEndPacket, lastReceivedPacket: _livePendantPacket);
        _unansweredEndCheckpoint = end;
        _unansweredEndAudioRevision = _endAudioRevision;
        _unansweredEndWindow = liveConversationId;
        endLane = await _closeEndBarrier(end);
      }
      if (lifetime.isClosed || superseded()) {
        if (identical(_unansweredEndCheckpoint, end)) {
          _unansweredEndAt = null;
          _unansweredEndCheckpoint = null;
        }
        return;
      }
      // One line per End in the shared debug log: which barrier, which lane, how long the phone waited.
      unawaited(DebugLogManager.logEvent('end_checkpoint', {
        'end_id': end.endId,
        'barrier': end.barrier.wire,
        'lane': endLane.wire,
        'wait_ms': _now().difference(barrierStarted).inMilliseconds,
      }));
    } else if (endedAt != null) {
      _mobileStandardBatch?.sealForEnd();
    }
    if (parkedTail != null) {
      await parkedTail; // Parked audio uploads before forwarding End.
      if (lifetime.isClosed || superseded()) {
        if (end != null && identical(_unansweredEndCheckpoint, end)) {
          _unansweredEndAt = null;
          _unansweredEndCheckpoint = null;
        }
        return;
      }
    }
    // Reliability experiment live_words_cascade: the same instant cuts the live words, and the words shown
    // up to it go with the request. Off: null, and the live words are left as they are.
    final liveTail = endedAt == null ? null : liveWordsOnEnd?.call(endedAt);
    final recordingSessionId = activeRecordingId;
    final close = _admitConversationClose(processNow: true);
    _pendingProcessCloses.add(close);
    _observeHomeClose(close);
    final placeholderOwner = ++_processingPlaceholderOwner;
    var requestAdmitted = false;
    final confirmedProcessing = _firstCaptureProcess;
    final showManualFinish = manualFinish || confirmedProcessing;
    final placeholder = OptimisticProcessingPlaceholder.conversation(
      targetConversationId: _conversation?.id,
    );
    final actions = externalActions;
    final sourceId = verifiedLiveServerRecordingId ?? _conversation?.id;
    try {
      // Publish the skeleton before waiting for disk, preserving immediate Process Now feedback.
      if (showManualFinish) {
        final openSourceId = sourceId != null && hasClosedServerRecording(sourceId) ? null : sourceId;
        actions.onManualFinishStarted(placeholder, openSourceId,
            liveConversationId: liveConversationId, captureId: recordingSessionId);
      }
      actions.addProcessingConversation(placeholder);
      _finalizeGate.markFinalized();
      externalActions.onLiveFinalized();
      // Reliability experiment end_open_conversation: the cut is already taken and the server keeps the End
      // at its instant, so the request leaves after [endDiskWait] even while the file queue is held. A
      // drain that fails later is reported by the close's own stamp.
      await (endedAt == null ? close.snapshot : close.snapshot.timeout(endDiskWait, onTimeout: () => null));
      if (lifetime.isClosed || !_closeStoreIsCurrent(close) || superseded()) {
        // A matching server close may already have bound this cut during the drain.
        close.bind(null);
        if (showManualFinish) actions.onManualFinishSettled(placeholder, null, showFailure: false);
        if (placeholderOwner == _processingPlaceholderOwner) {
          externalActions.removeProcessingConversation(OptimisticProcessingPlaceholder.id);
        }
        return;
      }
      _resetLiveConversationWindow();
      final Future<InProgressProcessOutcome> request = _processInProgressOutcomeOverride != null
          ? _processInProgressOutcomeOverride!()
          : _processInProgressConversationOverride != null
              ? _processInProgressConversationOverride!().then((result) =>
                  InProgressProcessOutcome(response: result, absence: result == null ? ProcessAbsence.transport : null))
              : processInProgressConversationOutcome(
                  liveConversationId: liveConversationId,
                  endedAt: endedAt,
                  endTappedAt: endTappedAt,
                  liveTail: liveTail,
                  endId: end?.endId,
                  endLane: endLane,
                  endBarrier: end?.barrier,
                  sendRequest: _processRequestSender);
      requestAdmitted = true;
      if (confirmedProcessing) _lastProcessRequest = request;
      _processInFlight = request.then((_) {}, onError: (_) {});
      request.then<void>((outcome) async {
        forget();
        // Bind before any asynchronous publication and before awaiting the ordered stamp slot.
        final saved = outcome.response?.conversation;
        final conversationId = saved?.id;
        if (endedAt != null && outcome.absence != ProcessAbsence.transport) {
          // Answered: a later End is a new one. Accepted (anything but "audio not received"): the
          // live words of the ended conversation leave the screens of the next one.
          if (_unansweredEndAt == endedAt) {
            _unansweredEndAt = null;
            _unansweredEndCheckpoint = null;
          }
          if (saved?.status != ConversationStatus.in_progress) liveWordsOnEndAccepted?.call(endedAt);
        }
        close.bind(conversationId);
        _pendingProcessCloses.remove(close);
        if (!_closeStoreIsCurrent(close) || _captureControllerDisposed) return;
        if (saved != null) {
          // Always remembered: a later processing-started event for this id must not cut again.
          final closed = saved.status != ConversationStatus.in_progress;
          _rememberConversationClose(saved.id, closed: closed);
          if (closed && saved.id == verifiedLiveServerRecordingId) notifyListeners();
        }
        if (showManualFinish) actions.onManualFinishSettled(placeholder, outcome, showFailure: !confirmedProcessing);
        // After the manual-finish bookkeeping, so the provider already knows which window this End closed.
        if (saved != null) actions.onEndAccepted(saved, liveConversationId: liveConversationId);
        await OptimisticProcessingPlaceholder.applyProcessResult(
          result: outcome.response,
          absence: outcome.absence,
          actions: externalActions,
          onCreated: _processConversationCreated,
          // A manual v3 finish that reports its own failure owns the user copy; keep analytics here.
          onNoConversation: (absence) => _onProcessProducedNoConversation(absence,
              finishOwnsCopy: showManualFinish && !confirmedProcessing && actions.v3FinishFeedbackEnabled),
          removePlaceholder: placeholderOwner == _processingPlaceholderOwner,
        );
        if (close.sessionStartSeconds > 0 && conversationId != null) {
          if (saved != null && close.phone is LocalWalSyncImpl) {
            await _confirmSessionTranscript(close.sessionStartSeconds, saved, close.segmentArrivals,
                close: close,
                needsRepair: close.needsRepair,
                allowTranscriptCoverageFallback: close.customStt,
                allowOnDeviceLiveCoverage: close.onDeviceLiveStt);
          } else {
            unawaited(_autoSyncSessionWals());
          }
        }
      }).catchError((Object error, StackTrace stack) async {
        forget();
        close.bind(null);
        _pendingProcessCloses.remove(close);
        if (!_closeStoreIsCurrent(close) || _captureControllerDisposed) return;
        if (showManualFinish) {
          actions.onManualFinishSettled(placeholder, null, showFailure: !confirmedProcessing);
        }
        await OptimisticProcessingPlaceholder.handleFailure(
          actions: externalActions,
          removePlaceholder: placeholderOwner == _processingPlaceholderOwner,
          error: error,
          stack: stack,
          report: (message, trace) => PlatformManager.instance.crashReporter.reportCrash(message, trace),
        );
      });
    } catch (_) {
      forget();
      close.bind(null);
      if (showManualFinish) {
        // The detail button is still available to retry a failed local drain.
        actions.onManualFinishSettled(placeholder, null,
            showFailure: !confirmedProcessing && liveConversationId == null);
      }
      if (placeholderOwner == _processingPlaceholderOwner) {
        actions.removeProcessingConversation(
          OptimisticProcessingPlaceholder.id,
        );
      }
      rethrow;
    } finally {
      if (!requestAdmitted) _pendingProcessCloses.remove(close);
    }
  }

  Future<void> _reportDetachedCaptureError(String operation, Object error, StackTrace stack) =>
      OptimisticProcessingPlaceholder.reportDetachedFailure(operation, error, stack,
          (message, trace) => PlatformManager.instance.crashReporter.reportCrash(message, trace));

  /// Bind newly captured safety copies to the source recording before any conversation closes.
  void _bindSafetyWalRecordingSession() {
    final phone = _wal.getSyncs().phone;
    // Test doubles implement a narrower phone sync. Production phone storage
    // is [LocalWalSyncImpl], which copies this id onto each new safety WAL.
    if (phone is! LocalWalSyncImpl) return;
    phone.setActiveRecordingSessionId(activeRecordingId);
  }

  Future<void> _autoSyncSessionWals({WakeTrigger trigger = WakeTrigger.cooldownElapsed}) async {
    final token = _sessionOwner?.token;
    // Follow new slots admitted while a prior one was settling. No stamp closure calls this.
    while (true) {
      final pending = _pendingFinalizeAndStamp;
      if (pending != null) await pending;
      if (identical(pending, _pendingFinalizeAndStamp)) break;
    }
    if (_captureControllerDisposed) return;
    if (!_captureSessionIsCurrent(token)) return;
    final owner = _sessionOwner;
    if (owner != null) {
      await owner.requestRecovery(trigger);
      return;
    }
    // Staged default constructor still has no owner; C2's five wake sites and
    // Home FGS remain until those cuts. Do not claim sole recovery ownership.
    await RecordingTransferCoordinator.instance.wake(trigger);
  }

  Future<void> _processConversationCreated(ServerConversation? conversation, List<ServerMessage> messages) async {
    if (conversation == null) return;

    // Star the conversation if it was marked for starring
    if (_starUnnamed || _starWhenCreated.contains(conversation.id)) {
      Logger.debug("Conversation was marked for starring, applying star");
      _starUnnamed = false;
      _starWhenCreated.add(conversation.id);
      // The mark stays until the server has the star; a star it did not save is not shown.
      if (await starRequest(conversation.id, true)) {
        conversation.starred = true;
        _starWhenCreated.remove(conversation.id);
      }
    }

    externalActions.upsertConversation(conversation);
    _deliveredExplanationGeneration = _captureExplanationGeneration;
    PlatformManager.instance.analytics.conversationCreated(conversation,
        recordingDevice: conversation.source == ConversationSource.phone ? null : _sessionRecordingDevice);
    if (conversation.discarded) {
      _announceNoConversation(
        EmptyRecordingReason.discarded,
        facts: RecordingCompletionFacts(
          source: conversation.source?.name ?? _recordingTelemetry.completionFacts()?.source ?? 'omi',
          durationSeconds: conversation.getDurationInSeconds(),
          transcriptObserved: conversation.transcriptSegments.isNotEmpty,
        ),
        conversationSource: conversation.source,
      );
      return;
    }
    // A kept conversation answers this capture. Upsert already cleared Home.
  }

  void _markCaptureStarted({String? evidence}) {
    if (!_recordingTelemetry.markStarted(evidence: evidence)) return;
    _captureExplanationGeneration++;
    _announcedNoConversationGeneration = null;
  }

  bool get _conversationDeliveredForCurrentCapture => _deliveredExplanationGeneration == _captureExplanationGeneration;

  ConversationSource? _sessionConversationSource() {
    if (_recordingTelemetry.completionFacts()?.source == 'phone_mic_live') return ConversationSource.phone;
    final raw = conversationSourceForDeviceType(_sessionRecordingDevice?.type ?? _recordingDevice?.type);
    if (raw == null) return null;
    for (final source in ConversationSource.values) {
      if (source.name == raw) return source;
    }
    return null;
  }

  void _onProcessProducedNoConversation(ProcessAbsence absence, {bool finishOwnsCopy = false}) {
    if (_conversationDeliveredForCurrentCapture) return;
    switch (absence) {
      case ProcessAbsence.emptyBody:
        _announceNoConversation(EmptyRecordingReason.emptyDeleted, showUserCopy: !finishOwnsCopy);
      case ProcessAbsence.notFound:
        if (externalActions.v3FinishFeedbackEnabled) return;
        // POST /v1/conversations returns 404 both when nothing was captured and
        // when the conversation was already finalized. Let the conversation-created
        // path set [_deliveredExplanationGeneration] before treating this as empty.
        final generation = _captureExplanationGeneration;
        _scheduling.once(Duration.zero, () {
          if (lifetime.isClosed) return;
          if (_deliveredExplanationGeneration == generation) return;
          if (_announcedNoConversationGeneration == generation) return;
          _announceNoConversation(EmptyRecordingReason.emptyDeleted);
        });
      case ProcessAbsence.transport:
        _announceNoConversation(EmptyRecordingReason.nullResult, showUserCopy: false);
    }
  }

  void _announceNoConversation(
    EmptyRecordingReason reason, {
    RecordingCompletionFacts? facts,
    ConversationSource? conversationSource,
    bool showUserCopy = true,
  }) {
    if (_announcedNoConversationGeneration == _captureExplanationGeneration) return;
    final resolved = facts ?? _recordingTelemetry.completionFacts();
    try {
      var showCopy = showUserCopy;
      if (reason == EmptyRecordingReason.discarded) {
        final claim = externalActions.claimDiscardedOnlyExplanation();
        if (claim == DiscardedOnlyClaim.notDiscardedOnly) return;
        showCopy = claim == DiscardedOnlyClaim.shown;
      } else if (showCopy) {
        externalActions.showEmptyRecordingExplanation();
      }
      _announcedNoConversationGeneration = _captureExplanationGeneration;
      PlatformManager.instance.analytics.recordingProducedNoConversation(
        source: recordingSurfaceForSession(
          conversationSource: conversationSource,
          deviceSource: _sessionConversationSource(),
          telemetrySource: resolved?.source,
        ),
        durationSeconds: resolved?.durationSeconds ?? 0,
        transcriptObserved: resolved?.transcriptObserved ?? false,
        reason: reason,
      );
      if (!showCopy || suppressShortCaptureNotice) return;
      final ctx = globalNavigatorKey.currentContext;
      if (ctx != null) {
        AppSnackbar.showSnackbar(
          reason == EmptyRecordingReason.discarded ? ctx.l10n.discardedOnlyRecording : ctx.l10n.tooShortDesc,
        );
      }
    } catch (error) {
      Logger.debug('empty recording explanation failed: $error');
    }
  }

  Future<void> _handleLastConvoEvent(String memoryId) async {
    bool conversationExists = externalActions.hasConversation(memoryId);
    if (conversationExists) {
      return;
    }
    ServerConversation? conversation = await getConversationById(memoryId);
    if (conversation != null) {
      Logger.debug("Adding last conversation to conversations: $memoryId");
      externalActions.upsertConversation(conversation);
    } else {
      Logger.debug("Failed to fetch last conversation: $memoryId");
    }
  }

  void _handleTranslationEvent(List<TranscriptSegment> translatedSegments) {
    try {
      if (translatedSegments.isEmpty) return;

      Logger.debug("Received ${translatedSegments.length} translated segments");

      // Update the segments with the translated ones
      _trackTranscriptUpdates(translatedSegments, translation: true);
      retainManualLiveLabels(segments, translatedSegments, _manualSpeakerDefaults);
      var remainSegments = TranscriptSegment.updateSegments(segments, translatedSegments);
      if (remainSegments.isNotEmpty) {
        Logger.debug("Adding ${remainSegments.length} new translated segments");
      }

      _dropExcludedLabels();
      _segmentsPhotosVersion++;
      notifyListeners();
    } catch (e) {
      Logger.debug("Error handling translation event: $e");
    }
  }

  void _handleSegmentsDeletedEvent(SegmentsDeletedEvent event) {
    if (event.segmentIds.isEmpty) return;

    for (final read in _transcriptReads.values) {
      read.deleted.addAll(event.segmentIds);
      for (final id in event.segmentIds) {
        read.replaced.remove(id);
      }
    }
    segments.removeWhere((segment) => event.segmentIds.contains(segment.id));
    suggestionsBySegmentId.removeWhere((key, value) => event.segmentIds.contains(key));
    taggingSegmentIds.removeWhere((id) => event.segmentIds.contains(id));
    hasTranscripts = segments.isNotEmpty;
    _segmentsPhotosVersion++;
    notifyListeners();
  }

  @override
  ServerConversation? get speakerAssignmentConversation => _conversation;
  @override
  bool get speakerAssignmentClosed => lifetime.isClosed;
  @override
  Object get speakerAssignmentIdentity =>
      (_preferences.uid, _sessionOwner?.token.generation, _sessionOwner?.token.identity);
  @override
  void speakerLabelsChanged() => _segmentsPhotosVersion++;
  @override
  void publishSpeakerAssignment(int speakerId, String finalPersonId, String personName, List<String> targets,
      bool applyToSpeaker, int generation) {
    targets.forEach(_clearedLinesAtEpoch.remove);
    final anchor = segments.where((line) => targets.contains(line.id)).firstOrNull;
    final voiceKey = anchor?.recordingVoice ?? speakerId;
    if (applyToSpeaker) {
      _manualSpeakerDefaults[voiceKey] = finalPersonId;
    } else {
      _manualSpeakerDefaults.remove(voiceKey);
    }
    if (_socket?.state == SocketServiceState.connected &&
        !OnDeviceTranscriptionController.instance.shouldKeepAudioLocal) {
      _socket?.send(
        jsonEncode({
          'type': 'speaker_assigned',
          'speaker_id': speakerId,
          'person_id': finalPersonId,
          'person_name': personName,
          'segment_ids': targets,
        }),
      );
    }
    suggestionsBySegmentId.removeWhere((key, value) => targets.contains(key));
  }

  @override
  Future<bool> excludeSpeakerFromConversation(int speakerId, List<String> segmentIds, {bool lineOnly = false}) async {
    final conversationId = speakerAssignmentConversation?.id;
    final sessionId = activeCaptureSessionId;
    if (segmentIds.isEmpty || conversationId == null || speakerAssignmentClosed) return false;
    // Speech placed with no voice is only its own line: its speaker id can be a real voice's too.
    final line = segments.where((s) => s.id == segmentIds.first && s.isUnplacedSpeech).firstOrNull;
    // The sheet was opened on such a line and it is gone: there is nothing left to answer about.
    if (lineOnly && line == null) return false;
    bool excluded(TranscriptSegment s) => line == null ? s.speakerId == speakerId : s.id == line.id;
    final targets = [
      for (final segment in segments)
        if (excluded(segment)) segment.id,
    ];
    if (targets.isEmpty) return false;
    taggingSegmentIds = [...taggingSegmentIds, ...targets];
    speakerLabelsChanged();
    if (!speakerAssignmentClosed) notifyListeners();
    try {
      final saved = line == null
          ? await _excludeMediaSpeaker(conversationId, targets)
          : await _excludeLine(conversationId, line, SpeakerRejection.notAPerson) is ApiSuccess<ServerConversation>;
      if (!saved) return false;
      if (_conversation?.id != conversationId || activeCaptureSessionId != sessionId) return true;
      if (line == null) {
        _excludedSpeakers.add(speakerId);
        // The acknowledgement is itself a decision event: bump the epoch so
        // any refresh that starts afterwards is strictly newer and may retire
        // this exclusion, while one already in flight (requestEpoch recorded
        // earlier) stays fenced.
        _excludedAtEpoch[speakerId] = ++_snapshotEpoch;
        _manualSpeakerDefaults.remove(speakerId);
      } else {
        _clearedLinesAtEpoch[line.id] = ++_snapshotEpoch;
      }
      for (final voice in {
        for (final segment in segments)
          if (excluded(segment)) segment.recordingVoice,
      }) {
        _manualSpeakerDefaults.remove(voice);
      }
      for (final segment in segments) {
        if (excluded(segment)) {
          segment.isUser = false;
          segment.personId = null;
          segment.speakerLabelSource = null;
        }
      }
      _segmentsPhotosVersion++;
      if (_socket?.state == SocketServiceState.connected) {
        _socket?.send(
          jsonEncode({
            'type': 'speaker_assigned',
            'speaker_id': speakerId,
            'person_id': null,
            'assign_type': 'not_a_person',
            'person_name': '',
            'segment_ids': targets,
          }),
        );
      }
      suggestionsBySegmentId
          .removeWhere((key, value) => targets.contains(key) || (line == null && value.speakerId == speakerId));
      return true;
    } catch (_) {
      return false;
    } finally {
      final remaining = List<String>.of(taggingSegmentIds);
      for (final id in targets) {
        remaining.remove(id);
      }
      taggingSegmentIds = remaining;
      if (!speakerAssignmentClosed) notifyListeners();
    }
  }

  Future<bool> _excludeMediaSpeaker(String conversationId, List<String> segmentIds) async {
    if (_excludeSpeaker != null) return _excludeSpeaker!(conversationId, segmentIds);
    final result = await executeApi<ServerConversation>(
      request: ApiRequest(
        url: '${Env.apiBaseUrl}v1/conversations/${Uri.encodeComponent(conversationId)}/segments/assign-bulk',
        method: 'PATCH',
        body: jsonEncode({'segment_ids': segmentIds, 'assign_type': 'not_a_person'}),
      ),
      decode: (body) => ServerConversation.fromJson(jsonDecode(body) as Map<String, dynamic>),
    );
    return result is ApiSuccess<ServerConversation>;
  }

  @override
  void onSegmentReceived(List<TranscriptSegment> newSegments) {
    if (newSegments.any((segment) => segment.text.trim().isNotEmpty)) {
      _liveRecovery.recoveredSilentSocket = false;
      _armUplinkSilence();
    }
    _processNewSegmentReceived(newSegments);
  }

  void onConnectionStateChanged(bool isConnected) {
    _isConnected = isConnected;
    if (isConnected) _kickLiveRecovery('connectivity_restored');
    notifyListeners();
  }

  // ============== Freemium: Threshold Notification ==============

  /// Handle freemium threshold reached: Notify user based on required action
  void _handleFreemiumThresholdReached(FreemiumThresholdReachedEvent event) {
    if (!_freemiumThreshold.handle(event)) return;

    // Update usage provider to reflect approaching limit
    externalActions.refreshSubscription();

    notifyListeners();
  }

  /// Callback for external components to reset their freemium session state
  VoidCallback? onFreemiumSessionReset;

  /// Reset freemium threshold state (e.g., when credits reset or on new session)
  void resetFreemiumThresholdState() {
    _freemiumThreshold.reset();
    // Notify external handlers (e.g., FreemiumSwitchHandler)
    onFreemiumSessionReset?.call();
    notifyListeners();
  }

  /// Check if credits were restored and reset threshold state
  Future<void> checkCreditsAndResetThresholdIfNeeded() async {
    await externalActions.fetchSubscription();
    if (externalActions.isOutOfCredits == false && _freemiumThreshold.reached) {
      Logger.debug('[Freemium] Credits restored! Resetting threshold state.');
      resetFreemiumThresholdState();
    }
  }

  void setIsWalSupported(bool value) {
    _isWalSupported = value;
    notifyListeners();
  }

  /// Apply the device-reported mute (or local fallback) as the reconnect
  /// pause bit. Device state wins when present (issue #5054).
  @visibleForTesting
  Future<bool> applyReconnectMute({required bool? deviceMuted}) async {
    final paused = DeviceMuteSync.resolveReconnectPaused(
      deviceMuted: deviceMuted,
      localMuted: isPaused,
    );
    final wasPaused = isPaused;
    if (paused != wasPaused) await _setCaptureMuted(paused);
    _reportMuteToggled(CaptureMuteSource.pendantState, wasPaused: wasPaused);
    // Null is also a link that could not be read; the later rounds ask again.
    if (deviceMuted == true) checkPausedReminder();
    return isPaused;
  }

  /// A connected pendant left paused for hours: one reminder, and Resume on Home. Asked when the
  /// pendant reconnects and, while it is linked, when the app returns to the foreground and on the
  /// sync watchdog's rounds. Not while the pendant has not confirmed the pause ([pausePending]):
  /// it may still record, or a Resume is on its way.
  void checkPausedReminder() {
    if (_captureControllerDisposed || !isPaused || pausePending || silencePaused) return;
    if (!PendantAbsence.isPendant(_recordingDevice)) return;
    final owner = _capture.stagedReadModel;
    if (owner.phoneOwnsCapture || owner.callActive) return;
    if (PausedPendantReminder.instance.check(pausedSince: _preferences.pausedSince, now: _now())) notifyListeners();
  }

  /// Pause whichever source is live. The live page, the Home capture card and the quick actions
  /// all call this, so the rule for what a pause does lives in one place.
  Future<void> pauseCapture({CaptureMuteSource source = CaptureMuteSource.other}) =>
      _pauseReporting(const PauseCaptureRequested(), source);

  /// Resume the source [pauseCapture] paused.
  Future<void> resumeCapture({CaptureMuteSource source = CaptureMuteSource.other}) =>
      _resumeStartingIdlePendant(const ResumeCaptureRequested(), source);

  Future<void> pauseDeviceRecording({CaptureMuteSource source = CaptureMuteSource.other}) =>
      _pauseReporting(const DevicePauseRequested(), source);

  Future<void> resumeDeviceRecording({CaptureMuteSource source = CaptureMuteSource.other}) =>
      _resumeStartingIdlePendant(const DeviceResumeRequested(), source);

  // -- Capture coordinator wiring -------------------------------------------------------------

  Future<void> _dispatchLogged(CaptureEvent event) async {
    if (_captureControllerDisposed) return;
    final outcome = await _dispatchWithResumeFence(event);
    if (outcome.failed) {
      Logger.error('[CaptureProvider] ${event.runtimeType} failed: ${outcome.error}\n${outcome.stackTrace}');
    }
  }

  CaptureEnvironment _readCaptureEnvironment() => CaptureEnvironment(
        now: _now,
        accountId: _preferences.uid,
        appSuspended: _appSuspended,
        policyMuted: _preferences.capturePolicy.muted,
        silencePaused: silencePaused,
        uplinkSilenceExpired: _uplinkSilence.expired,
        paused: isPaused,
        pendantMuteKnown: _pendantMute != null,
        pendantAnswers: _askedPendantId != null,
        batchModeEnabled: _preferences.batchModeEnabled,
        batchModeSuspendedForOnboarding: _preferences.batchModeSuspendedForOnboarding,
        deviceSupportsTranscribeLater: deviceSupportsTranscribeLater,
        networkConnected: _connectivity.isConnected,
        signedIn: _auth.isSignedIn,
        phoneMicSupportsBatch: false,
        transcriptReady: _transcriptServiceReady,
        socketConnected: _socket?.state == SocketServiceState.connected,
        deviceServiceReady: recordingDeviceServiceReady,
        callActive: _omiCallActive,
        callEpoch: _callCaptureEpoch,
        deviceRecording: recordingState == RecordingState.deviceRecord,
        systemAudioRecording: recordingState == RecordingState.systemAudioRecord,
        micCapturing: _microphone != null,
        systemSurfaceRecordingId: activeRecordingId,
        systemSurfaceConversationRevision: _systemSurfaceConversationRevision,
      );

  CaptureEffectPorts _buildCapturePorts() => CaptureEffectPorts(
        writePolicy: (muted) async {
          final revision = await _setCaptureMuted(muted);
          return PolicyWriteOutcome(revision: revision, superseded: _preferences.capturePolicy.revision != revision);
        },
        stopBleStream: ({bool disableNativeBackground = false}) =>
            _closeBleStream(disableNativeBackground: disableNativeBackground),
        startBleStream: () => _initiateDeviceAudioStreaming(activeRecordingId),
        openSocket: (spec) async {
          if (spec.ensureOnly && _canReuseTranscriptionSocket && _socketRouteCurrent) return;
          await _initiateWebsocket(
            audioCodec: spec.codec,
            sampleRate: spec.sampleRate,
            force: spec.force,
            source: spec.source,
          );
        },
        closeSocket: (reason, {bool userStop = false}) async => _socket?.stop(reason: reason, userStop: userStop),
        startNativeMic: (_) => _openMicrophone(),
        stopNativeMic: _drainMicrophone,
        setNativeWriterGate: _nativeWriterGate.setGate,
        finalizeWal: () => _wal.getSyncs().phone.finalizeCurrentSession(),
        rollSession: (identity) async => _rollCaptureSession(identity),
        mintRecordingId: (sessionKey, telemetrySource, requestOrigin) {
          _recordingTelemetry.complete(reason: 'session_roll');
          return _recordingTelemetry.prepare(source: telemetrySource, requestOrigin: requestOrigin);
        },
        checkPhonePermission: () async {
          final intent = _micIntent;
          final uid = _preferences.uid;
          if (!_phoneEnabled) return false;
          if (!await _requestMicrophone()) {
            _micPermissionDenied = intent == _micIntent && uid == _preferences.uid;
            return false;
          }
          return intent == _micIntent &&
              _micCallEpoch == _callCaptureEpoch &&
              !_captureControllerDisposed &&
              !_omiCallActive &&
              _phoneEnabled &&
              uid == _preferences.uid &&
              _capture.stagedReadModel.state.active?.accountId == uid;
        },
        readSnapshot: () => _preferences.getString(_captureSnapshotKey),
        persistSnapshot: (encoded) => _preferences.saveString(_captureSnapshotKey, encoded),
        runStage: _runCaptureStage,
      );

  Future<Object?> _runCaptureStage(CaptureStage stage) => _captureControllerDisposed
      ? Future<Object?>.value(null)
      : switch (stage) {
          UpdateRecordingDeviceStage() => Future.sync(() => _updateRecordingDeviceBody(stage.device)),
          ReconnectObservationStage() => Future.sync(() => _recordingTelemetry.reconnectOutcome(stage.outcome)),
          BindUnparkedRecordingStage() => _bindUnparkedRecording(stage.previousId),
          ResolveDeviceMuteStage() => _resolveDeviceMute(),
          StartDeviceSessionStage() => _startDeviceSessionBody(
              deviceRequested: stage.deviceRequested,
              promptLocation: stage.promptLocation,
              deferForCall: stage.deferForCall,
            ),
          StopDeviceSessionStage() => _stopDeviceSessionBody(cleanDevice: stage.cleanDevice),
          SilencePauseMarkerStage() => _preferences.saveBool(_silencePausedKey, stage.paused),
          PersistDeviceMuteStage() => _writeDeviceMute(stage.muted),
          AskPendantMuteStage() => _askPendantMute(stage.paused),
          DeliverPendantPauseStage() => _deliverPauseBesideOwner(),
          RefreshPendantMuteStage() => _refreshPendantMute(),
          PauseDeviceTailStage() => _pauseDeviceTailBody(),
          ResumeDeviceTailStage() => _resumeDeviceTailBody(),
          SuspendPendantStage() => _suspendPendantBody(reason: stage.reason, wasPaused: stage.wasPaused),
          ConvertCallSuspensionStage() => _convertCallSuspensionBody(),
          ResumeSuspendedPendantStage() => _resumeSuspendedPendantBody(wasPaused: stage.wasPaused),
          ClearPhoneRestoreMarkerStage() => stage.owner == null
              ? _clearPhoneRestoreMarker()
              : _preferences.saveString(_microphoneRestoreKey(stage.owner!), ''),
          WritePhoneRestoreMarkerStage() => _writeMicrophoneRestore(stage.mutedBefore),
          RecordingMarkStage() => Future.sync(() => updateRecordingState(stage.state)),
          DeviceStopTelemetryStage() => _deviceStopTelemetryBody(cleanDevice: stage.cleanDevice),
          ProcessConversationStage() => _processConversationBody(stage.liveConversationId, stage.tappedAt),
          SocketClosedStage() => _socketClosedBody(stage.closeCode, stage.generation),
          SocketConnectedStage() => _socketConnectedBody(stage.generation),
          SocketErrorStage() => _socketErrorBody(stage.error),
          ReconnectSystemAudioStage() => _reconnectSystemAudioBody(),
          ReconnectDeviceStage() => _reconnectDeviceCaptureBody(testingProbe: stage.testingProbe),
          BatchModeStage() => _setBatchModeBody(enabled: stage.enabled),
          TranscriptionSettingsStage() => _transcriptionSettingsChangedBody(),
          RecordProfileStage() => _resetState(),
          OnboardingBatchStage() =>
            stage.suspended ? _suspendBatchForOnboardingBody() : _restoreBatchAfterOnboardingBody(),
          StartPhoneSessionStage() => _startMicrophoneSession(),
          StopPhoneLiveStage() => _finishMicrophoneInput(stage.reason),
          ReconnectPhoneStage() => _connectMicrophoneSocket(),
          FlushPhoneFramesStage() => _drainMicrophone(),
          ProbeStallStage() => Future<void>.value(),
          StopPhonePolicyRestoreStage() => _restoreMicrophonePolicy(stage.mutedBefore),
          DiscardPhoneLiveStage() ||
          StopPhoneBatchStage() ||
          MicInterruptionStage() ||
          RestartLiveMicStage() ||
          RestartBatchMicStage() ||
          StartPhoneBatchStage() =>
            throw UnsupportedError('Phone capture was retired'),
        };

  /// Only a person's Finish gets here, from the app or a system surface: Home shows both as Finishing.
  Future<void> _processConversationBody(String? liveConversationId, DateTime? tappedAt) async {
    await forceProcessingCurrentConversation(
        manualFinish: true, liveConversationId: liveConversationId, tappedAt: tappedAt);
    await _processInFlight;
  }
}

class _TranscriptionSocketSkipped implements Exception {
  const _TranscriptionSocketSkipped();
}
