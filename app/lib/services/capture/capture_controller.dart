// Realtime capture execution engine: socket streaming, STT/codec configuration,
// permissions, geolocation, and recording-preserving recovery for live sessions.
//
// Async work that can outlive a session checks a generation token and effects cross the
// explicit seams in capture_seams.dart, because stale callbacks after stop or
// device/account switches were the recurring capture-corruption incidents. The
// ownership reducer lives in capture_coordinator.dart; this controller executes
// (OWNERSHIP.md).
import 'package:omi/services/capture/capture_speaker_assignment.dart';
import 'package:omi/models/voice_question_result.dart';
import 'package:omi/services/capture/live_held_audio_state.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/capture/local_stt_custody.dart';
import 'package:omi/services/freemium_transcription_service.dart';
import 'package:omi/services/sockets/local_stt_failure.dart';
import 'dart:async';

import 'package:omi/services/capture/uplink_silence_timer.dart';
import 'package:omi/services/wals/sync_wake_scope.dart';
import 'dart:convert';
import 'dart:io';

import 'package:omi/utils/analytics/analytics_manager.dart' show AnalyticsManager;
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

import 'package:flutter_provider_utilities/flutter_provider_utilities.dart';
import 'package:path_provider/path_provider.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:omi/services/capture/capture_evidence_identity.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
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
import 'package:omi/services/capture/capture_coordinator.dart';
import 'package:omi/services/capture/custom_live_audio_recovery_policy.dart';
import 'package:omi/services/capture/capture_end.dart';
import 'package:omi/services/capture/capture_liveness_watchdog.dart';
import 'package:omi/services/capture/calendar_capture_gap_monitor.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/capture_lifetime.dart';
import 'package:omi/services/capture/capture_metrics_tracker.dart';
import 'package:omi/services/capture/device_mute_sync.dart';
import 'package:omi/services/capture/conversation_source_for_device.dart';
import 'package:omi/services/capture/conversation_location_capture.dart';
import 'package:omi/services/capture/native_batch_geolocation.dart';
import 'package:omi/services/capture/native_ble_stream_config.dart';
import 'package:omi/services/capture/freemium_threshold_tracker.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/capture/recording_lifecycle_telemetry.dart';
import 'package:omi/backend/http/shared.dart' show accountDeletionWebSocketCloseCode;
import 'package:omi/services/telemetry/client_telemetry.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/capture_session_owner.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/experiments/custom_live_audio_recovery_flag.dart';
import 'package:omi/services/capture/capture_continuity_monitor.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/capture/capture_start_errors.dart';
import 'package:omi/services/capture/finish_outcome.dart';
import 'package:omi/services/capture/live_finalize_gate.dart';
import 'package:omi/services/capture/optimistic_processing.dart';
import 'package:omi/services/capture/speaker_suggestions.dart';
import 'package:omi/services/experiments/client_refactor_flags.dart';
import 'package:omi/services/capture/manual_live_labels.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/sync_health_watchdog.dart';
import 'package:omi/services/voice_playback/omi_voice_playback_service.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/services/sockets/transcription_service.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/capture/capture_ingress_health.dart';
import 'package:omi/services/audio_sources/ble_device_source.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/limitless_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';
import 'package:omi/services/audio_sources/phone_mic_source.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/services/wals/mobile_standard_batch.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/live_preview/live_words_coordinator.dart';
import 'package:omi/services/live_preview/local_preview_admission.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/batch_recording.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/image/image_utils.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/services/battery_widget_service.dart';
import 'package:omi/utils/debug_log_manager.dart';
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

part 'capture_speaker_events.dart';
part 'capture_transcript_snapshot.dart';
part 'capture_uplink_policy.dart';
part 'capture_live_recovery.dart';
part 'capture_continuity_watch.dart';
part 'capture_phone_discard.dart';
part 'capture_voice_questions.dart';
part 'capture_conversation_custody.dart';

enum _VoiceCommandTrigger { toggle, legacyLongPress }

class _CaptureSocketEventListener implements ITransctiptSegmentSocketServiceListener, ListenCustodyReceiptListener {
  const _CaptureSocketEventListener({required this.controller, required this.socket, required this.generation});

  final CaptureController controller;
  final TranscriptSegmentSocketService socket;
  final int generation;

  bool get _isCurrent => controller._isCurrentSocketListener(socket, generation);

  @override
  void onMessageEventReceived(MessageEvent event) {
    if (_isCurrent) controller.onMessageEventReceived(event);
  }

  @override
  void onSegmentReceived(List<TranscriptSegment> segments) {
    if (_isCurrent) controller.onSegmentReceived(segments);
  }

  @override
  void onError(Object err) {
    if (_isCurrent) controller.onError(err);
  }

  @override
  void onConnected() => controller._onSocketConnected(socket, generation);

  @override
  void onClosed([int? closeCode]) => controller._onSocketClosed(socket, generation, closeCode);

  @override
  void onCustodyReceipt(
    TranscriptSegmentSocketService socket,
    MessageEvent event, {
    required String owner,
    String? recordingSessionId,
  }) {
    if (_isCurrent) {
      controller.onCustodyReceipt(socket, event, owner: owner, recordingSessionId: recordingSessionId);
    }
  }
}

class CaptureController extends ChangeNotifier
    with MessageNotifierMixin, CaptureSpeakerAssignment
    implements ITransctiptSegmentSocketServiceListener, ListenCustodyReceiptListener, LiveWordsCapture {
  static const MethodChannel _nativeBleTranscriptChannel = MethodChannel('com.friend.ios/native_ble_transcript');
  static const int _maxInProgressConversationRefreshAttempts = 30;
  static const Duration _inProgressConversationRefreshInterval = Duration(seconds: 2);

  final ConversationLocationCapture _conversationLocationCapture;
  final Future<void> Function()? _inProgressConversationLoader;
  final Future<BleAudioCodec> Function(String deviceId)? _audioCodecLoader;
  final Future<bool> Function()? _microphonePermissionRequester;
  // Controllable external boundaries (capture_seams.dart). Null means the
  // production default: the shared singletons, wall clock, and dart:async
  // timers — identical behavior to before these seams existed.
  final IWalService? _walServiceOverride;
  final IMicRecorderService? _phoneMicRecorderOverride;
  final bool? _phoneMicBatchSupportedOverride;
  final CaptureAuthBoundary? _authOverride;
  final DateTime Function()? _nowOverride;
  final CaptureScheduling? _schedulingOverride;
  final CaptureBleListeners? _bleListeners;
  final CaptureConversationSocketOpen? _openSocketOverride;
  final CaptureSessionOwner? _sessionOwner;
  final SharedPreferencesUtil _preferences;
  final IMicRecorderService? _phoneMicBatchRecorder;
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
  late final NativeBatchGeolocationPreferenceFence _phoneBatchGeolocationPreference =
      NativeBatchGeolocationPreferenceFence(writer: _writePhoneBatchGeolocationPreference);
  final RecordingLifecycleTelemetry _recordingTelemetry;
  final Future<bool?> Function(String deviceId)? _deviceMuteReader;
  final Future<void> Function(String deviceId, bool muted)? _deviceMuteWriter;
  int _captureExplanationGeneration = 0;
  int? _deliveredExplanationGeneration;
  int? _announcedNoConversationGeneration;
  final CalendarCaptureGapMonitor? _calendarGapMonitor;
  MobileStandardBatch? _mobileStandardBatch;
  bool _mobileStandardBatchAllowed = false;
  bool _mobileBatchOwnsSocketAudio = false;

  /// End-of-recording clock for pendant audio the batch lane journals. Fed by
  /// the lane's VAD; reports through [captureEndReporter] when one is installed.
  final CaptureEndDetector _captureEnd = CaptureEndDetector();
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
    lane.onSpeech = _captureEnd.speech;
    lane.authorize(_mobileStandardBatchAllowed, localPreview: _localPreview.admitted);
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
      _localPreview.preserveForAccountChange(frames, _mobileStandardBatch, activeRecordingId);
  LivePreviewController? get livePreview => _localPreview.preview;
  bool get localPreviewAdmitted => _localPreview.admitted;

  // Reliability experiment vendor_recognizer_on_opened_app (lib/services/live_preview/live_words_coordinator.dart).
  // Routing keeps reading [localPreviewAdmitted]; only what the screens show reads [liveWordsShown].

  /// Live words can show: the server granted the on-phone preview, or, under the experiment, capture
  /// is active with the app in front. Without the experiment this equals [localPreviewAdmitted].
  bool get liveWordsShown => localPreviewAdmitted || _liveWordsInFront;
  bool _liveWordsInFront = false;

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
  static const _endResendWindow = Duration(minutes: 2);

  @override
  void showLiveWordsInFront(bool value) {
    if (_liveWordsInFront == value) return;
    _liveWordsInFront = value;
    if (!_captureControllerDisposed) notifyListeners();
  }

  void installLivePreview(LivePreviewController preview) {
    if (_captureControllerDisposed) return preview.dispose();
    lifetime.own(_localPreview.install(preview, _deviceAudioListeners, _phoneMicAudioListeners));
    lifetime.listenTo(preview, _checkLocalPreviewEngine);
  }

  final CaptureLivenessWatchdog _livenessWatchdog = CaptureLivenessWatchdog();
  bool _livenessCheckRunning = false;
  int _livenessEpoch = 0;
  bool _appSuspended = false;
  DateTime? _appSuspendedAt;
  DateTime? _appResumedAt;
  Timer? _calendarGapTimer;
  Timer? _captureHealthTimer;
  Timer? _continuityTimer;

  final _captureEvidenceIdentity = CaptureEvidenceIdentity();
  bool? _customLiveAudioRecoveryKillSwitchEnabled;
  int _customLiveAudioRecoveryFlagIdentityEpoch = -1;
  int _customLiveAudioRecoveryFlagGeneration = 0;
  bool _customLiveAudioRecoveryFlagRefreshInFlight = false;
  int _customLiveAudioRecoveryFlagFetchRetriesForEpoch = 0;
  bool _customLiveAudioRecoveryFlagUnresolvedRetriesExhausted = false;
  String? _customLiveAudioRecoveryFlagRecordingId;
  Timer? _customLiveAudioRecoveryFlagRetryTimer;
  bool _limitlessCustomLiveWatchRestartPending = false;

  String get _captureEvidenceRoot {
    final sync = _wal.getSyncs().phone;
    return _captureEvidenceIdentity.rootFor(sync, sync.captureEvidenceGeneration, _preferences.uid);
  }

  @override
  CaptureExternalActions externalActions;
  final Future<bool> Function(String, List<String>)? _excludeSpeaker;
  DeviceOnboardingProvider? deviceOnboardingProvider;

  // Cache refresh for backend-created persons
  Future<void>? _peopleRefreshFuture;

  TranscriptSegmentSocketService? _socket;
  int _socketEventGeneration = 0;
  static const _silencePausedKey = 'uplinkSilencePaused';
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

  static const Duration _rejectedTokenRefreshInterval = Duration(seconds: 30);
  DateTime? _lastRejectedTokenRefreshAt;
  DateTime? _keepAliveLastExecutedAt;
  bool _keepAliveReconnectInFlight = false;
  Timer? _inProgressConversationRefreshTimer;
  int _inProgressConversationRefreshAttempts = 0;
  bool _isRefreshingInProgressConversation = false;

  IWalService get _wal => _walServiceOverride ?? ServiceManager.instance().wal;

  /// Audio taps for a caller that needs the sound itself (onboarding's dictation enrolls the voice
  /// and meters the level): phone-mic PCM16 16 kHz mono, and the pendant's encoded packets.
  void Function(List<int> pcm)? phoneMicAudioTap;
  void Function(List<int> packet)? deviceAudioTap;

  // Extra tap listeners (the live preview); the slots above stay onboarding's.
  final _phoneMicAudioListeners = AudioTapListeners();
  final _deviceAudioListeners = AudioTapListeners();
  void addPhoneMicAudioListener(void Function(List<int> pcm) listener) => _phoneMicAudioListeners.add(listener);
  void removePhoneMicAudioListener(void Function(List<int> pcm) listener) => _phoneMicAudioListeners.remove(listener);
  void addDeviceAudioListener(void Function(List<int> packet) listener) => _deviceAudioListeners.add(listener);
  void removeDeviceAudioListener(void Function(List<int> packet) listener) => _deviceAudioListeners.remove(listener);

  /// Set by a first-run step that explains a short capture itself: holds the generic notice.
  bool suppressShortCaptureNotice = false;

  /// The conversation-capture recorder. Resolves an injected override first so
  /// deterministic scenarios can drive the real pipeline through the production
  /// decision path, then falls back to the shared service manager.
  IMicRecorderService get _phoneMic => _phoneMicRecorderOverride ?? ServiceManager.instance().phoneMic;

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

  // Phone mic WAL: buffer for splitting variable-sized PCM chunks into fixed-size frames
  bool _phoneMicWalActive = false;

  // True while a phone-mic Transcribe Later (batch) session is running: the
  // native recorder writes .bin files directly, so no socket/WAL/AudioSource is
  // active. Distinct from the Live phone-mic path (_phoneMicWalActive).
  bool get _phoneMicBatchActive => _capture.stagedReadModel.phoneBatchSession;

  bool get isPhoneMicBatchRecording => _capture.readModel.phoneBatchSession;

  bool _isLoadingInProgressConversation = false;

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
    ConversationLocationCapture? conversationLocationCapture,
    Future<void> Function()? inProgressConversationLoader,
    Future<BleAudioCodec> Function(String deviceId)? audioCodecLoader,
    Future<bool> Function()? microphonePermissionRequester,
    IMicRecorderService? phoneMicBatchRecorder,
    RecordingLifecycleTelemetry? recordingTelemetry,
    Future<bool> Function(String deviceId, int level)? speakerHaptic,
    IWalService? walService,
    IMicRecorderService? phoneMicRecorder,
    bool? phoneMicBatchSupported,
    CaptureConnectivityBoundary? connectivity,
    CaptureAuthBoundary? authBoundary,
    DateTime Function()? now,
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
        externalActions = externalActions ?? const NoopCaptureExternalActions(),
        _conversationLocationCapture = conversationLocationCapture ?? ConversationLocationCapture(),
        _inProgressConversationLoader = inProgressConversationLoader,
        _audioCodecLoader = audioCodecLoader,
        _microphonePermissionRequester = microphonePermissionRequester,
        _phoneMicBatchRecorder = phoneMicBatchRecorder,
        _recordingTelemetry = recordingTelemetry ?? RecordingLifecycleTelemetry(),
        _speakerHaptic = speakerHaptic,
        _walServiceOverride = walService,
        _phoneMicRecorderOverride = phoneMicRecorder,
        _phoneMicBatchSupportedOverride = phoneMicBatchSupported,
        _connectivity = connectivity ?? CaptureConnectivityBoundary.production(),
        _authOverride = authBoundary,
        _nowOverride = now,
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
    _syncCaptureHealthTimer(null);
    _installIngressByteObserver();
    _installLiveRecovery();
    lifetime.listenTo(AnalyticsManager.identityChanges, _onCustomLiveAudioFlagContextChanged);
    lifetime.listenTo(AnalyticsManager.settledIdentity, _onCustomLiveAudioFlagContextChanged);
    lifetime.listenTo(AnalyticsManager.trackingConsent, _onCustomLiveAudioFlagContextChanged);
    final omiCall = _omiCallState;
    if (omiCall != null) {
      omiCall.addListener(_onOmiCallStateChanged);
      lifetime.own(() => omiCall.removeListener(_onOmiCallStateChanged));
    }
    lifetime.own(() {
      ble.removeBatchRecordingFinalizedListener(_onOfflineRecordingFinalized);
      _bleBytesStream?.cancel();
      _audioSubscriptionErrors?.cancel();
      _blePhotoStream?.cancel();
      _bleButtonStream?.cancel();
    });
  }

  Future<void> _setCaptureForegroundRequired(bool required) async {
    final owner = _sessionOwner;
    if (owner == null) return;
    await owner.setForegroundRequired(required);
  }

  // True while the audio session is interrupted (phone call, Siri, alarm).
  // On iOS the native recorder detects and recovers interruptions itself and
  // reports them via onInterruption; Dart only mirrors the state so the UI and
  // the socket keepalive stay in sync — it never restarts capture for them.
  bool get _micInterrupted => _capture.stagedReadModel.micInterrupted;

  void _onMicInterruption(bool began) {
    unawaited(_dispatchLogged(MicInterruptionChanged(began: began)));
  }

  Future<void> _micInterruptionBody(bool began) async {
    if (began) {
      updateRecordingState(RecordingState.interrupted);
    } else if (_capture.stagedReadModel.phase == CapturePhase.phoneBatchLive) {
      // Batch has no onRecording callback to restore the state; native already
      // resumed, so flip back to record here.
      updateRecordingState(RecordingState.record);
    }
    // On end (Live), native capture has already resumed; onRecording restores
    // RecordingState.record once frames flow again.
    notifyListeners();
  }

  bool _phoneMicRestartInFlight = false;
  bool _phoneMicBatchRestartInFlight = false;

  /// The CheckPhonePermission preflight's grant, consumed by the next phone
  /// start stage so the OS permission is requested exactly once per start.
  bool _prefetchedMicPermission = false;

  Future<bool> _requestMicrophonePermission() async =>
      await _microphonePermissionRequester?.call() ?? (await Permission.microphone.request()).isGranted;

  Future<Object?> _restartPhoneMicRecording() async {
    if (_phoneMicRestartInFlight || _capture.readModel.phase != CapturePhase.phoneLive) return null;
    _phoneMicRestartInFlight = true;
    final token = _sessionOwner?.token;
    try {
      _phoneMic.stop();
      if (_capture.readModel.phase != CapturePhase.phoneLive) return null;
      // Re-assert interrupted so the recorder's stop callback doesn't overwrite it.
      updateRecordingState(RecordingState.interrupted);
      // _activeSource is cleared if the user manually stopped — bail in that case.
      if (_activeSource is! PhoneMicSource) return null;
      // Frames may have arrived while the first WAL boundary awaited disk.
      // Drain the stopped source's final tail before replacing PhoneMicSource.
      // The liveness recovery stage already finalized its WAL boundary. A
      // healthy socket reconnect must not split its current retention window.
      // Never apply this microphone recovery to a pendant.
      final sessionKey = _capture.state.active?.sessionKey;
      _flushPhoneFrames();
      if (!_captureSessionIsCurrent(token) || _capture.state.active?.sessionKey != sessionKey) return null;
      final revision = _preferences.capturePolicy.revision;
      if (_phoneMicPaused || !_admitsCapture(revision)) {
        return CaptureStageFailure(StateError('phone mic restart refused: capture not admitted'));
      }
      // Use _resumeMicRecording (not streamRecording) to preserve existing socket/segments.
      await _resumeMicRecording();
      return null;
    } catch (e, st) {
      Logger.error('[CaptureProvider] _restartPhoneMicRecording failed: $e\n$st');
      return CaptureStageFailure(e);
    } finally {
      _phoneMicRestartInFlight = false;
    }
  }

  // Restarts mic only — preserves existing socket and conversation segments.
  Future<void> _resumeMicRecording() async {
    if (_phoneMicPaused) return;
    final revision = _preferences.capturePolicy.revision;
    if (!_admitsCapture(revision)) return;
    updateRecordingState(RecordingState.initialising);
    _activeSource = PhoneMicSource();
    _phoneMicWalActive = true;
    await _phoneMic.start(
      onByteReceived: (bytes) {
        if (!_admitsCapture(revision)) return;
        _phoneMicAudioListeners.emit(bytes, phoneMicAudioTap);
        _recordingTelemetry.observeAudio(bytes.length);
        if (bytes.isNotEmpty) _livenessWatchdog.observeFrame(_now());
        final frames = _activeSource?.processBytes(bytes) ?? [];
        for (final frame in frames) {
          final positioned = _wal.getSyncs().phone.onFrameCaptured(frame, captureRoot: _captureEvidenceRoot);
          if (_socket?.state == SocketServiceState.connected &&
              !OnDeviceTranscriptionController.instance.shouldKeepAudioLocal) {
            if (positioned.captureRoot != null) {
              _socket?.sendEvidenceFrame(positioned);
            } else {
              _socket?.send(frame.payload);
            }
            _recordingTelemetry.observeSent(frame.payload.length);
            if (_socket?.deliversToOmi ?? false) _wal.getSyncs().phone.markFrameSynced(frame.syncKey);
          }
        }
      },
      onRecording: () {
        if (!_admitsCapture(revision)) return;
        updateRecordingState(RecordingState.record);
      },
      onStop: () {
        if (!_micInterrupted && !_phoneMicPaused) {
          updateRecordingState(RecordingState.stop);
        }
      },
      onInitializing: () {
        updateRecordingState(RecordingState.initialising);
      },
      onStalled: _onMicStalled,
      onInterruption: _onMicInterruption,
    );
  }

  void _syncCaptureHealthTimer(CaptureCoordinatorState? state) {
    if (state?.phase != CapturePhase.phoneLive) {
      _captureHealthTimer?.cancel();
      _captureHealthTimer = null;
      _livenessWatchdog.reset();
      return;
    }
    _captureHealthTimer ??= lifetime.periodic(const Duration(seconds: 15), (_) {
      unawaited(_checkCaptureLiveness());
    });
  }

  bool get _calendarCaptureOwns => _capture.state.phoneOwns || _capture.state.pendantOwns || _capture.state.callActive;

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

  Future<void> _checkCaptureLiveness() async {
    if (_captureControllerDisposed || _appSuspended || _livenessCheckRunning) return;
    final failure = _livenessWatchdog.check(
      _capture.state,
      _now(),
      socketReady: _socket?.state == SocketServiceState.connected && _transcriptServiceReady,
      observationEpoch: _livenessEpoch,
    );
    if (failure == null) return;
    _livenessCheckRunning = true;
    try {
      _recordingTelemetry.captureGap(reason: failure.reason.name, phase: _capture.readModel.phase.name);
      await _dispatchLogged(failure);
    } catch (e) {
      Logger.debug('[CaptureProvider] liveness recovery failed: ${e.runtimeType}');
    } finally {
      _livenessCheckRunning = false;
    }
  }

  void _onMicStalled() {
    unawaited(_dispatchLogged(const NativeMicStalled()));
  }

  Future<Object?> _micStalledBody() async {
    if (recordingState == RecordingState.record ||
        recordingState == RecordingState.initialising ||
        recordingState == RecordingState.stop) {
      updateRecordingState(RecordingState.interrupted);
    }
    if (recordingState == RecordingState.interrupted) {
      return _restartPhoneMicRecording();
    }
    return null;
  }

  /// Foreground return hook for phone-mic capture (#4706).
  ///
  /// Native `appBecameActive` owns dead-engine rebuild. Dart only soft-rearms
  /// the stall clock so suspended timers don't false-trigger stop→start (which
  /// would race native recovery and restart a healthy session).
  void onAppLifecycleChanged(AppLifecycleState state) {
    if (_captureControllerDisposed) return;
    if (state == AppLifecycleState.resumed) {
      onAppResumed();
      return;
    }
    if (!_appSuspended) {
      _appSuspended = true;
      _appSuspendedAt = _now();
      _appResumedAt = null;
      _invalidateLivenessObservations();
      _syncCalendarGapTimer();
    }
  }

  void _invalidateLivenessObservations() {
    _livenessEpoch++;
    _livenessWatchdog.reset();
    _captureInstance?.clearPendingLivenessFailures();
  }

  void onAppResumed() {
    if (_captureControllerDisposed) return;
    _appSuspended = false;
    _appResumedAt = _now();
    // Do this before enqueueing foreground work: the queue may be blocked.
    _invalidateLivenessObservations();
    _syncCalendarGapTimer();
    unawaited(_resumeSilenceLogged());
    unawaited(_dispatchLogged(const AppForegrounded()));
    _recoverCaptureOnResume();
  }

  Future<void> _probeStallBody() async {
    if (_phoneMicRestartInFlight) return;
    _phoneMic.probeStallAfterForeground();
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
  bool _limitlessCustomLiveSocketUnavailable = false;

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

  /// Whether the capture has seen the server close this exact recording.
  bool hasClosedServerRecording(String recordingId) => _closedServerRecordings.contains(recordingId);

  // Identifies a conversation boundary within a continuous recording. This is
  // presentation/action identity, not another capture authorization generation.
  int _systemSurfaceConversationRevision = 0;
  int get systemSurfaceConversationRevision => _systemSurfaceConversationRevision;
  // Committed coordinator ownership, as the live page reads it.
  bool get systemSurfacePhoneCapture => _capture.readModel.liveOwnerName == 'phone';
  bool get systemSurfaceBatchCapture => _capture.readModel.phoneBatchSession || _capture.readModel.pendantBatchSession;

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
        event = FinishRequested(target: target);
      default:
        throw ArgumentError.value(action, 'action');
    }
    final outcome = await _dispatchWithResumeFence(event);
    outcome.throwIfFailed();
    // Refused because capture shut down, or applied after the card's recording changed.
    if (!outcome.admitted || outcome.result is StaleSystemSurfaceTarget) throw StateError('Recording changed');
  }

  @visibleForTesting
  set testSessionStartSeconds(int v) => _sessionStartSeconds = v;

  @visibleForTesting
  set testCustomLiveAudioRecoveryFlagRecordingId(String? value) => _customLiveAudioRecoveryFlagRecordingId = value;

  /// Unix timestamp (seconds) when the current offline/batch device-recording
  /// session started. Set only in offline mode (the websocket path that sets
  /// [_sessionStartSeconds] is skipped there); drives the "captured so far"
  /// timer on the offline capture card. 0 when not offline-recording.
  int _offlineSessionStartSeconds = 0;
  int? get offlineRecordingStartedAt => _offlineSessionStartSeconds == 0 ? null : _offlineSessionStartSeconds;

  /// Wall-clock seconds when the current recording was muted, or null when not
  /// muted — the "captured so far" timer freezes at this point.
  int? _offlineMuteStartedAt;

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

  /// Only durable stamping is ordered here; confirmation/recovery runs outside the chain.
  Future<void>? _pendingFinalizeAndStamp;

  /// When each live segment of the open conversation last arrived, in phone seconds. The saved
  /// transcript counts from the server's start, so these anchor it to the phone's own clock.
  final Map<String, int> _segmentArrivals = {};

  /// Set in onClosed() when the socket drops during active device recording.
  /// Consumed in _initiateWebsocket() to trigger onNetworkSocketReconnected()
  /// on the device connection (e.g. Limitless re-sends enable-data-stream).
  bool _socketReconnectPending = false;
  bool _sessionTransportInterrupted = false;
  bool _socketCloseQueued = false;

  /// How many transcription socket attempts are running, per configuration.
  /// The keep-alive timer's callback is async, so a tick could start the same
  /// attempt again before the previous one finished and open a duplicate
  /// /v4/listen session (issue #11305). Only an identical repeat is dropped:
  /// an attempt with different parameters is a new intent (starting phone mic,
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

  /// Decision epoch as of now; lets hermetic scenarios construct installs
  /// whose request predates a given exclusion acknowledgement.
  @visibleForTesting
  int get debugSnapshotEpoch => _snapshotEpoch;

  bool hasTranscripts = false;

  StreamSubscription? _bleBytesStream;
  StreamSubscription? _blePhotoStream;

  get bleBytesStream => _bleBytesStream;

  StreamSubscription? _bleButtonStream;
  DateTime? _voiceCommandSession;
  _VoiceCommandTrigger? _voiceCommandTrigger;
  DateTime? _lastVoiceCommandAutoSubmitAt;
  List<List<int>> _commandBytes = [];
  int _voiceCommandSubmissionGeneration = 0;
  bool _voiceCommandStartedDuringOnboarding = false;
  bool _isProcessingButtonEvent = false; // Guard to prevent overlapping button operations
  final LiveFinalizeGate _finalizeGate = LiveFinalizeGate();
  Timer? _voiceCommandTimeoutTimer; // 15s auto-end timer for voice questions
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
          _syncCaptureHealthTimer(state);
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

  /// The pendant is paused until the phone recording that took over from it finishes.
  bool get pendantPausedForPhone => _capture.readModel.pendantSuspendedForPhone;

  /// The pendant is paused for an Omi phone call and resumes when the call ends.
  bool get pendantPausedForCall => _capture.readModel.pendantSuspendedForCall;

  /// The phone recording is paused: the microphone is released, but the socket and the recording
  /// id (so the conversation) are kept for resume.
  bool get _phoneMicPaused => _capture.stagedReadModel.phonePaused;
  bool get isPhoneMicPaused => _capture.readModel.phonePaused;

  /// The pendant is capturing Transcribe Later (batch) audio, live or paused —
  /// the phone cannot take over until it stops.
  bool get isPendantBatchRecording => _capture.readModel.pendantBatchSession;

  static const _phoneRestorePendingKey = 'capturePhoneRestorePending';
  static const _phoneRestoreMutedKey = 'capturePhoneRestoreMuted';

  /// Persisted while a phone recording is live, so a process death mid-recording (or mid-pause)
  /// cannot leave the next launch muted: startup restores the policy the recording began from.
  Future<void> _writePhoneRestoreMarker(bool mutedBefore) async {
    await _preferences.saveBool(_phoneRestoreMutedKey, mutedBefore);
    await _preferences.saveBool(_phoneRestorePendingKey, true);
  }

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
  /// finish made no request (a phone Transcribe Later recording).
  Future<InProgressProcessOutcome> finishCaptureWithOutcome({String? liveConversationId}) async {
    _lastProcessRequest = null;
    _firstCaptureProcess = true;
    try {
      if (liveConversationId == null) {
        await finishCapture();
      } else {
        await _requestFinish(FinishRequested(liveConversationId: liveConversationId));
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

  /// The active source: 'phone' for the microphone, the pendant's source (e.g. 'omi'), or null.
  /// Derived solely from committed coordinator ownership, never recordingState.
  String? get liveCaptureSource => switch (_capture.readModel.liveOwnerName) {
        'phone' => ConversationSource.phone.name,
        'pendant' => _getConversationSourceFromDevice() ?? ConversationSource.omi.name,
        _ => null,
      };

  /// When the live recording started (it keeps counting through a pause), or null.
  DateTime? get liveCaptureStartedAt =>
      _usesNativeIngress ? (pendantCaptureVerified ? _verifiedIngressStartedAt : null) : _recordingTelemetry.startedAt;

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

  bool get pendantCaptureVerified {
    if (!CaptureIngressHealth.hideUnverifiedListening || !_usesNativeIngress) return true;
    return _ingressPort!.ingressHealth(_recordingDevice!.id)?.verifiedAt(_now()) ?? false;
  }

  /// Native recovery is exhausted while the pendant still owes audio: the link
  /// is there but no confirmed subscription ever delivered sound, and no
  /// automatic repair is left. The one ingress state surfaces may present as a
  /// failure with a reconnect action; every other unverified moment is a wait.
  bool get pendantCaptureActionRequired {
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
  /// the in-flight target read `_capture.stagedReadModel.phoneOwnsCapture`.
  bool get _phoneOwnsCapture => _capture.readModel.phoneOwnsCapture;

  @override
  bool get isPaused => _preferences.deviceMuted;
  bool get isCallActive => _capture.readModel.micInterrupted;

  // Flag to star the conversation when it ends
  bool _starOngoingConversation = false;
  bool get isConversationMarkedForStarring => _starOngoingConversation;

  void markConversationForStarring() {
    _starOngoingConversation = true;
    notifyListeners();
  }

  void unmarkConversationForStarring() {
    _starOngoingConversation = false;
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

  // having a connected device or using the phone's mic for recording.
  // Includes `interrupted` so the keep-alive/reconnect path keeps running
  // while the phone mic is in a transiently-broken state (e.g., iOS audio
  // session interruption after an incoming call).
  bool get recordingDeviceServiceReady =>
      _recordingDevice != null ||
      recordingState == RecordingState.record ||
      recordingState == RecordingState.interrupted ||
      recordingState == RecordingState.systemAudioRecord;

  /// Injected capture-session owner. Null on the default production constructor.
  @protected
  CaptureSessionOwner? get sessionOwner => _sessionOwner;

  bool _captureSessionIsCurrent(CaptureSessionToken? token) {
    final owner = _sessionOwner;
    if (owner == null) return true;
    return token != null && owner.isCurrent(token);
  }

  bool _deviceIdentityStale(int? revision) => revision != null && _deviceIdentityRevision != revision;

  void _rollCaptureSession(String identity) {
    _liveSocketIdentity = null;
    _mobileStandardBatchAllowed = false;
    _mobileStandardBatch?.authorize(false);
    if (activeRecordingId case final id?) onMobileBatchCaptureEnded?.call(id);
    _localPreview.end(send: _openSocketSender);
    _captureEvidenceIdentity.reset();
    // A pending retry carries the session token it was scheduled for. Retire
    // it with that session, but keep attempt history and the shared cooldown so
    // the next session still respects the authorization rate limit.
    _liveRecovery.kickTimer?.cancel();
    _liveRecovery.kickTimer = null;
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
    // The phone's recording owns the capture session; a pendant (dis)connecting under it must
    // not roll that session or reset its timer.
    final phoneOwns = _capture.stagedReadModel.phoneOwnsCapture;
    if (!phoneOwns) _rollCaptureSession(next?.id ?? 'none');
    _deviceIdentityRevision++;
    _recordingDevice = next;
    _syncContinuityWatch();
    if (next == null && !phoneOwns) _endOfflineSession();
    notifyListeners();
  }

  void updateRecordingDevice(BtDevice? device, {String? reconnectDeviceId}) {
    if (_captureControllerDisposed) return;
    _deviceIdentityRevision++;
    if (_testingReconnectProbeDepth > 0 &&
        _capture.readModel.phase == CapturePhase.idle &&
        !_capture.readModel.callActive) {
      _rollCaptureSession(device?.id ?? 'none');
    }
    _recordingDevice = _recordingDevicePreservingNormalizedType(device);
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
    _conversation = null;
    taggingSegmentIds = [];
    liveHeldAudio.reset();
    _sessionStartSeconds = rearmLive ? _nowSeconds : 0;
    _conversationWindowRevision++;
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

  // The phone microphone can capture Transcribe Later (batch) audio where a
  // native recorder module exists — iOS (AVAudioEngine) and Android (AudioRecord).
  static bool get phoneMicSupportsTranscribeLater => Platform.isIOS || Platform.isAndroid;

  /// [phoneMicSupportsTranscribeLater] with a scenario override: on hosts that
  /// are not the phone app itself (e.g. deterministic Dart test runners), batch
  /// support is a property of the injected device source, not the host OS.
  bool get _phoneMicSupportsBatch => _phoneMicBatchSupportedOverride ?? phoneMicSupportsTranscribeLater;

  Future<bool> setBatchMode(bool enabled) async {
    final outcome = await _capture.dispatch(BatchModeSetRequested(enabled: enabled));
    outcome.throwIfFailed();
    return outcome.result as bool? ?? outcome.admitted;
  }

  Future<Object?> _setBatchModeBody({required bool enabled, required CaptureTransport? rolledPhoneMode}) async {
    if (_preferences.batchModeEnabled == enabled) return true;
    // With batch on the realtime socket is suppressed for every device type, so a
    // device without a batch capture path would record nothing at all.
    if (enabled && _recordingDevice != null && !deviceSupportsTranscribeLater) {
      Logger.debug('[setBatchMode] refused: ${_recordingDevice?.type} has no Transcribe Later support');
      return false;
    }
    _preferences.batchModeEnabled = enabled;
    PlatformManager.instance.analytics.transcribeLaterToggled(enabled: enabled);
    final docs = await getApplicationDocumentsDirectory();
    await _preferences.saveString('batchAudioDir', docs.path);
    // Only re-enable native streaming when turning batch OFF, a device with a
    // native BLE route is connected, and background mode is opted in.
    final enableNativeStreaming = _shouldEnableNativeBackgroundStreaming;
    await _preferences.saveBool('nativeBleStreamingEnabled', enableNativeStreaming);
    await _applyLimitlessRealtimeSuppression(enabled);
    notifyListeners();
    // A phone-mic session's mode is fixed at start, so a mid-session toggle
    // must roll the session into a fresh one — otherwise _resetState() tears
    // the socket down under a still-running Live session (no transcript, audio
    // silently diverted to the offline WAL) and the UI keeps the Live card.
    // A paused phone recording keeps the mode it started in; rolling it would restart capture
    // under the pause's mute and strand it. The new mode applies to the next recording.
    // A failed roll is reported so the transition fails closed instead of
    // publishing a new owner under hardware that never started.
    if (rolledPhoneMode != null) {
      try {
        if (rolledPhoneMode == CaptureTransport.batch) {
          await _stopPhoneBatchBody(reason: 'mode_changed');
        } else {
          await _stopPhoneLiveBody(reason: 'mode_changed');
        }
      } catch (e, st) {
        Logger.error('[CaptureProvider] mode-switch session roll failed: $e\n$st');
        return CaptureStageFailure(e);
      }
      return true;
    }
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

  /// Called when transcription settings are changed (e.g., custom STT provider)
  /// This resets the socket connection to use the new configuration
  Future<void> onTranscriptionSettingsChanged() async {
    final outcome = await _capture.dispatch(const TranscriptionSettingsChanged());
    outcome.throwIfFailed();
  }

  Future<void> _transcriptionSettingsChangedBody() async {
    Logger.debug("Transcription settings changed, refreshing socket connection...");
    _refreshLimitlessCustomLiveWatch();
    await _reconcileNativeBackgroundStreamingPolicy();

    final device = _recordingDevice;
    final stagedPhase = _capture.stagedReadModel.phase;
    final pendantStreamPhase = stagedPhase == CapturePhase.pendantLive || stagedPhase == CapturePhase.pendantPaused;
    if (device != null && pendantStreamPhase && _pendantSuspension == null) {
      if (isPaused) return;
      final deviceRevision = _deviceIdentityRevision;
      await _socket?.stop(reason: 'transcription settings changed');
      BleAudioCodec codec = await _getAudioCodec(device.id);
      if (_recordingDevice?.id != device.id ||
          _deviceIdentityStale(deviceRevision) ||
          _pendantSuspension != null ||
          _capture.stagedReadModel.phase != stagedPhase ||
          _capture.stagedReadModel.callActive) {
        return;
      }
      await _initiateWebsocket(audioCodec: codec, force: true, source: _getConversationSourceFromDevice());
      return;
    }

    if (recordingState == RecordingState.record || (_phoneMicPaused && !_phoneMicBatchActive)) {
      await _socket?.stop(reason: 'transcription settings changed');
      await _initiateWebsocket(
        audioCodec: BleAudioCodec.pcm16,
        sampleRate: 16000,
        force: true,
        source: ConversationSource.phone.name,
      );
      return;
    }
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
  }) async {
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
      final configuration = '$audioCodec|$effectiveSampleRate|$effectiveChannels|$isPcm|$source';
      final sessionToken = owner.token;
      try {
        final socket = await owner.connect<TranscriptSegmentSocketService>(
          configuration: configuration,
          open: () async {
            final opened = await _openTranscriptionSocket(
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
        '$audioCodec|$effectiveSampleRate|$effectiveChannels|$isPcm|$source|${_recordingTelemetry.recordingId}';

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
  }) async {
    final socket = await _openTranscriptionSocket(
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
  }) async {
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
    final previewAllowed = _localPreview.preview?.requestAllowed() ?? Future.value(false);
    final decision = await SttModeResolver.instance.decide(persistedCustomStt: customSttConfig, codec: codec);
    if (!_captureSessionIsCurrent(sessionToken) || _deviceIdentityStale(deviceRevision)) return null;

    Logger.debug(
      'STT mode: path=${decision.path.name} reason=${decision.reason} '
      'custom=${customSttConfig.isEnabled} provider=${customSttConfig.provider}',
    );

    LocalSttCustody.selectedLocalRoute =
        decision.allowanceOnDevice || decision.customSttConfig?.provider == SttProvider.onDeviceWhisper;
    _transcribingOnPhoneAtCap = decision.path == SttResolvedPath.onDevice;
    _transcribingOnPhone = !decision.blockSocket && decision.customSttConfig?.provider == SttProvider.onDeviceWhisper;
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

    // Check codec compatibility for custom STT - fallback to default if incompatible.
    // On-device allowance never falls back to a billed Omi socket (S17).
    CustomSttConfig? effectiveConfig = decision.customSttConfig;
    if (effectiveConfig != null && !TranscriptSocketServiceFactory.isCodecSupportedForCustomStt(codec)) {
      if (TranscriptSocketServiceFactory.shouldBlockUnsupportedCodecFallback(
        codec,
        effectiveConfig,
        allowanceOnDevice: decision.allowanceOnDevice,
      )) {
        Logger.warning('[CustomSTT] Codec $codec is unsupported; refusing Omi fallback (${decision.reason})');
        await _abandonTranscriptionSocket(reason: 'unsupported custom STT codec');
        if (!_captureSessionIsCurrent(sessionToken)) return null;
        await _reconcileNativeBackgroundStreamingPolicy();
        notifyListeners();
        _startKeepAliveServices();
        return null;
      }
      Logger.debug('[CustomSTT] Codec $codec not supported, falling back to Omi');
      effectiveConfig = null;
    }

    // Ask for the on-device preview only when this capture's routing can
    // journal pendant audio; the server decides admission (batch lane etc.).
    final allowed = await previewAllowed.catchError((Object _) => true);
    if (!_captureSessionIsCurrent(sessionToken) || _deviceIdentityStale(deviceRevision)) return null;
    final refusal = allowed
        ? _localPreviewRefusal(codec, customStt: effectiveConfig != null)
        : LocalPreviewClientRefusal.killSwitch;
    final localPreview = _localPreview.preview != null && refusal == null && !_localPreview.engineUnavailableForCapture;
    if (refusal != null) _localPreview.preview?.clientRefused(refusal.wireName, midSession: false);
    _localPreview.language = language;

    if (_fenceUplinkForSync()) return null;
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
    if (!_captureSessionIsCurrent(sessionToken) || _deviceIdentityStale(deviceRevision)) {
      await socket?.stop(reason: 'stale transcription socket attempt');
      return null;
    }
    return socket;
  }

  Future<void> _releaseStaleTranscriptionSocket(TranscriptSegmentSocketService socket) async {
    if (identical(_socket, socket)) {
      _socket?.unsubscribe(this);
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
    if (_deviceIdentityStale(deviceRevision)) {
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
      _socket = socket;
      _liveSocketIdentity = (uid: _preferences.uid, recordingId: activeRecordingId, token: sessionToken);
      _lastPublishedSocketCustomStt = socket.customSttMode;
      _localPreview.socketPublished(declared: socket.localPreview, send: _sendPendantToSocket);
      _beginWedgeSession(socket);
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
      _limitlessCustomLiveSocketUnavailable = false;
      _refreshLimitlessCustomLiveWatch(restartWatch: true);
    }

    if (!_captureSessionIsCurrent(sessionToken) || _deviceIdentityStale(deviceRevision)) {
      await _releaseStaleTranscriptionSocket(socket);
      return;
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
        ? _wedgeMonitor.onCaptureSessionConnected(deviceId: _recordingDevice!.id, source: socket.source ?? '')
        : -1;
    _wedgeSession = (socket: socket, handle: handle);
    if (_mobileBatchOwnsSocketAudio && handle >= 0) _wedgeMonitor.setTranscriptExpected(handle, false);
  }

  bool _isHardwareCaptureSocket(TranscriptSegmentSocketService socket) {
    final device = _recordingDevice;
    if (device == null || socket.state != SocketServiceState.connected) return false;
    if (_phoneOwnsCapture || _pendantSuspension != null || isPaused || _preferences.batchModeEnabled) return false;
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

  // Start a 15s timeout timer for voice commands - auto-ends if user forgets to tap again
  void _startVoiceCommandTimeout(String deviceId) {
    _voiceCommandTimeoutTimer?.cancel();
    _voiceCommandTimeoutTimer = _scheduling.once(const Duration(seconds: 15), () {
      debugPrint("Voice command timeout - auto-ending session after 15s");
      if (_voiceCommandSession != null) {
        _endVoiceCommandSession(deviceId, autoSubmitted: true);
      }
    });
  }

  // End voice command session and process the collected audio
  void _endVoiceCommandSession(String deviceId, {bool autoSubmitted = false}) {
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
    unawaited(_processVoiceCommandBytes(deviceId, data, allowWhenDisabled: allowWhenDisabled));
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

  Future streamButton(String deviceId) async {
    Logger.debug('streamButton in capture_provider');
    final previous = _bleButtonStream;
    final listener = await _getBleButtonListener(
      deviceId,
      onButtonReceived: (List<int> value) {
        final snapshot = List<int>.from(value);
        if (snapshot.length < 4) {
          _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.invalidButtonPayload);
          return;
        }
        final buttonState = ByteData.view(
          Uint8List.fromList(snapshot.sublist(0, 4).reversed.toList()).buffer,
        ).getUint32(0);
        Logger.debug("device button $buttonState");
        _handleButtonEvent(deviceId, buttonState);
      },
    );
    // Without this a shared log cannot tell "pendant button never subscribed" from "never pressed".
    unawaited(DebugLogManager.logEvent('pendant_button_listener', {'subscribed': listener != null}));
    _bleButtonStream = lifetime.takeSubscription(previous, listener);
  }

  @visibleForTesting
  void handleButtonEventForTesting(String deviceId, int buttonState) {
    _handleButtonEvent(deviceId, buttonState);
  }

  void _handleButtonEvent(String deviceId, int buttonState) {
    unawaited(DebugLogManager.logEvent('pendant_button_event', {'state': buttonState}));
    // Only an admitted capture transition may move the question UI. Raw
    // presses can be ignored (auto-submit grace / a reply already pending).
    final tutorial = deviceOnboardingProvider;
    if (tutorial?.isOnboardingActive == true) {
      if (tutorial!.currentStep != DeviceOnboardingProvider.askQuestionStep) {
        tutorial.onButtonEvent(buttonState);
        return;
      }
      if (buttonState != 1 || tutorial.questionSent) return;
      // A question started before the tutorial is not this step's question.
      if (_voiceCommandSession != null && !_voiceCommandStartedDuringOnboarding) cancelActiveVoiceSession();
    }

    // Omi button actions are disabled by the user: skip action handling but
    // onboarding (handled above) still receives button events regardless.
    if (_omiButtonActionsDisabled && deviceOnboardingProvider?.isOnboardingActive != true) {
      _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.actionsDisabled);
      return;
    }

    // double tap
    if (buttonState == 2) {
      Logger.debug("Double tap detected");

      // Guard: ignore if already processing a button event
      if (_isProcessingButtonEvent) {
        Logger.debug("Double tap: already processing, ignoring");
        return;
      }

      int doubleTapAction = SharedPreferencesUtil().doubleTapAction;

      if (doubleTapAction == 1) {
        // Pause/resume recording
        Logger.debug("Double tap: toggling pause/mute");
        _isProcessingButtonEvent = true;
        if (isPaused) {
          PlatformManager.instance.analytics.omiDoubleTap(feature: 'unmute');
          resumeDeviceRecording().then((_) {
            _isProcessingButtonEvent = false;
          }).catchError((e) {
            Logger.debug("Error resuming device recording: $e");
            _isProcessingButtonEvent = false;
          });
        } else {
          PlatformManager.instance.analytics.omiDoubleTap(feature: 'mute');
          pauseDeviceRecording().then((_) {
            _isProcessingButtonEvent = false;
          }).catchError((e) {
            Logger.debug("Error pausing device recording: $e");
            _isProcessingButtonEvent = false;
          });
        }
      } else if (doubleTapAction == 2) {
        // Star ongoing conversation (doesn't end it)
        Logger.debug("Double tap: marking conversation for starring");
        if (!_starOngoingConversation) {
          markConversationForStarring();
          PlatformManager.instance.analytics.omiDoubleTap(feature: 'star_conversation');
          HapticFeedback.mediumImpact();
        } else {
          // Toggle off if already marked
          unmarkConversationForStarring();
          PlatformManager.instance.analytics.omiDoubleTap(feature: 'unstar_conversation');
          HapticFeedback.lightImpact();
        }
      } else {
        // End conversation and process (default)
        if (!_finalizeGate.allowsDoubleTap) return;
        Logger.debug("Double tap: processing conversation");
        PlatformManager.instance.analytics.omiDoubleTap(feature: 'process_conversation');
        HapticFeedback.lightImpact(); // The tap's only feedback on the phone until the processing row.
        unawaited(
          forceProcessingCurrentConversation(manualFinish: true).catchError(
            (Object error, StackTrace stack) => _reportDetachedCaptureError(
              'capture_process_now',
              error,
              stack,
            ),
          ),
        );
      }
      return;
    }

    // Single tap (buttonState == 1) - toggle voice question mode
    // Tap once to start, tap again to end
    if (buttonState == 1) {
      debugPrint("Single tap detected");
      if (_voiceCommandSession == null) {
        final autoSubmittedAt = _lastVoiceCommandAutoSubmitAt;
        if (autoSubmittedAt != null && _now().difference(autoSubmittedAt) <= _voiceCommandAutoSubmitGrace) {
          _recordPendantVoiceQuestionDrop(PendantVoiceQuestionDroppedReason.autoEndGrace);
          return;
        }
        // Start voice question session (new toggle mode)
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
        _playSpeakerHaptic(deviceId, 1);
        unawaited(DebugLogManager.logEvent('pendant_voice_question', {'phase': 'started'}));
      } else {
        debugPrint("Ending voice question session (toggle mode)");
        _endVoiceCommandSession(deviceId);
      }
      return;
    }

    // Legacy support: start long press (for voice commands) - older firmware
    if (buttonState == 3 && _voiceCommandSession == null) {
      debugPrint("Legacy: Long press start detected");
      _voiceCommandSession = _now();
      _voiceCommandTrigger = _VoiceCommandTrigger.legacyLongPress;
      _commandBytes = [];
      _voiceCommandStartedDuringOnboarding = deviceOnboardingProvider?.isOnboardingActive == true;

      _startVoiceCommandTimeout(deviceId);
      _playSpeakerHaptic(deviceId, 1);
    }

    // Legacy support: release (end voice command) - older firmware
    // End on release if a voice command session is active
    if (buttonState == 5 &&
        _voiceCommandSession != null &&
        _voiceCommandTrigger == _VoiceCommandTrigger.legacyLongPress) {
      _endVoiceCommandSession(deviceId);
    }
  }

  Future<bool> streamAudioToWs(String deviceId, BleAudioCodec codec, {int? deviceRevision}) async {
    final revision = _preferences.capturePolicy.revision;
    if (!_admitsCapture(revision) || _omiCallActive || _deviceIdentityStale(deviceRevision)) return false;
    Logger.debug('streamAudioToWs in capture_provider');
    _localPreview.pendantCodec = codec;
    final subscription = await _getBleAudioBytesListener(
      deviceId,
      onAudioBytesReceived: (List<int> value) {
        if (_captureControllerDisposed ||
            !_admitsCapture(revision) ||
            _omiCallActive ||
            _recordingDevice?.id != deviceId) {
          return;
        }
        final snapshot = List<int>.from(value);
        if (snapshot.isEmpty || snapshot.length < 3) return;
        _deviceAudioListeners.emit(snapshot, deviceAudioTap);
        CaptureContinuityMonitor.instance.onFrameInCustody();

        _metrics.addBleBytes(snapshot.length);
        _recordingTelemetry.observeAudio(snapshot.length);
        // Pendant audio arriving on the phone is sync-activity evidence for
        // the stall watchdog: the bytes are now on this phone's WAL (#15501).
        SyncHealthWatchdog.instance.recordSyncActivity(source: 'ble_audio');

        final source = _activeSource;
        final frames = source?.processBytes(snapshot) ?? [];
        // A BLE packet has one headerless payload. WAL, upload and command
        // buffering can share these owned bytes without another full copy.
        final blePayload = source is BleDeviceSource && frames.length == 1 ? frames.single.payload : null;

        bool voiceCommandSupported = _recordingDevice != null
            ? (_recordingDevice?.type == DeviceType.omi || _recordingDevice?.type == DeviceType.openglass)
            : false;
        // Once Omi button actions are disabled, stop collecting command audio so
        // a session missed by cancelActiveVoiceSession cannot keep buffering
        // frames that would be submitted later. Interactive onboarding still
        // receives command audio (its step-1 session runs while disabled).
        final collectCommandAudio = !_omiButtonActionsDisabled || deviceOnboardingProvider?.isOnboardingActive == true;
        if (_voiceCommandSession != null && voiceCommandSupported && collectCommandAudio) {
          final payload = blePayload ?? source?.getSocketPayload(snapshot) ?? snapshot.sublist(3);
          _commandBytes.add(payload);
        }

        _checkLocalPreviewGate(codec);

        // Batch routing happens before either ordinary WAL or WS ownership.
        // A visibility switch never replays previously batched frames live.
        if (blePayload != null && _mobileStandardBatch != null) {
          final batched = _mobileStandardBatch!.route(
            blePayload,
            codec: codec,
            realtimeConsumer: OnDeviceTranscriptionController.instance.shouldKeepAudioLocal ||
                // Command audio is already copied into _commandBytes above; a
                // local-preview session keeps journaling it like any frame.
                (_voiceCommandSession != null && !_localPreview.admitted) ||
                deviceOnboardingProvider?.isOnboardingActive == true ||
                _socket?.customSttMode == true ||
                _preferences.batchModeEnabled ||
                !_preferences.autoSyncOfflineRecordings ||
                _recordingDevice?.type != DeviceType.omi,
            geolocation: _sessionGeolocation,
            recordingSessionId: activeRecordingId,
            deviceId: deviceId,
            packetCounter: snapshot[0] | (snapshot[1] << 8),
            fragmentIndex: snapshot[2],
          );
          // No wall timer: the silence end is checked as packets arrive.
          if (batched) _reportCaptureEnd(_captureEnd.packet(activeRecordingId, DateTime.now()));
          if (batched != _mobileBatchOwnsSocketAudio) {
            _mobileBatchOwnsSocketAudio = batched;
            final handle = _wedgeSession?.handle;
            if (handle != null && handle >= 0) _wedgeMonitor.setTranscriptExpected(handle, !batched);
          }
          if (batched) return;
        }

        // Local safety copy. A connected socket proves only that send() accepted
        // bytes locally; it does not prove the server produced a transcript.
        // Keep pendant frames durable until a ConversationEvent confirms a
        // transcript. In batch mode the native layer owns the file instead.
        var checkWalSupported = !_preferences.batchModeEnabled &&
            (_recordingDevice?.type == DeviceType.omi || _recordingDevice?.type == DeviceType.openglass) &&
            codec.isOpusSupported();
        if (checkWalSupported != _isWalSupported) {
          setIsWalSupported(checkWalSupported);
        }

        // Process bytes through audio source and feed to WAL
        WalFrame? positionedFrame;
        // Confirmed custody: only frames the safety WAL actually kept may be
        // held off the socket by the local-preview paths.
        var walAccepted = false;
        if (_isWalSupported) {
          final phone = _wal.getSyncs().phone;
          walAccepted = frames.isNotEmpty && phone is LocalWalSyncImpl;
          for (final frame in frames) {
            final positioned = phone.onFrameCaptured(frame, captureRoot: _captureEvidenceRoot);
            if (frames.length == 1) positionedFrame = positioned;
            if (phone is LocalWalSyncImpl && !phone.lastFrameAccepted) walAccepted = false;
          }
        }

        // Send WS. A local-preview socket may hold the frame until its verdict.
        if (_socket?.state == SocketServiceState.connected &&
            !OnDeviceTranscriptionController.instance.shouldKeepAudioLocal) {
          _localPreview.routePendant(
            HeldPendantFrame(
                blePayload ?? source?.getSocketPayload(snapshot) ?? snapshot, positionedFrame, walAccepted, _now()),
            socketDeclared: _socket?.localPreview == true,
            send: _sendPendantToSocket,
          );
        }
      },
    );
    if (!_admitsCapture(revision) || _omiCallActive || _deviceIdentityStale(deviceRevision)) {
      await subscription?.cancel();
      return false;
    }
    if (subscription == null) return false;
    _startMetricsTracking();
    _bleBytesStream = lifetime.takeSubscription(_bleBytesStream, subscription);
    notifyListeners();
    return true;
  }

  LocalPreviewClientRefusal? _localPreviewRefusal(BleAudioCodec codec, {required bool customStt}) =>
      localPreviewClientRefusal(
        omiPendant: _recordingDevice?.type == DeviceType.omi,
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
    _localPreview.refuseForSocket(send: _sendPendantToSocket);
    _mobileStandardBatch?.dropLocalPreview();
  }

  void _checkLocalPreviewEngine() => _localPreview.refuseUnavailableEngine(
      sendControl: (reason) =>
          _socket?.sendText(jsonEncode({'type': 'local_preview_engine_unavailable', 'reason': reason.wireName})),
      send: _sendPendantToSocket,
      dropLocalPreview: () => _mobileStandardBatch?.dropLocalPreview());

  /// The pendant sender while a transcription socket is still connected.
  void Function(HeldPendantFrame frame)? get _openSocketSender =>
      _socket?.state == SocketServiceState.connected ? _sendPendantToSocket : null;

  void _sendPendantToSocket(HeldPendantFrame frame) {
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
  }

  Future<void> _resetState() async {
    Logger.debug('resetState');
    await _cleanupCurrentState();
    final staged = _capture.stagedReadModel;
    if (_pendantSuspension != null || staged.phoneOwnsCapture || staged.callActive || _omiCallActive) {
      notifyListeners();
      return;
    }

    // Always try to stream audio if a device is present
    await _ensureDeviceSocketConnection();
    if (_omiCallActive) return;
    await _initiateDeviceAudioStreaming();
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

  Future<bool> _playSpeakerHaptic(String deviceId, int level) async {
    if (_speakerHaptic != null) return _speakerHaptic!(deviceId, level);
    var connection = await _ensureDeviceConnection(deviceId);
    if (connection == null) {
      return false;
    }
    return connection.performPlayToSpeakerHaptic(level);
  }

  Future<StreamSubscription?> _getBleAudioBytesListener(
    String deviceId, {
    required void Function(List<int>) onAudioBytesReceived,
  }) async {
    var connection = await _ensureDeviceConnection(deviceId);
    if (connection == null) {
      return Future.value(null);
    }
    if (_fenceUplinkForSync()) return null;
    return await connection.getBleAudioBytesListener(onAudioBytesReceived: onAudioBytesReceived);
  }

  Future<StreamSubscription?> _getBleButtonListener(
    String deviceId, {
    required void Function(List<int>) onButtonReceived,
  }) async {
    var connection = await _ensureDeviceConnection(deviceId);
    if (connection == null) {
      return Future.value(null);
    }
    return connection.getBleButtonListener(onButtonReceived: onButtonReceived);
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
    var language = _preferences.hasSetPrimaryLanguage ? _preferences.userPrimaryLanguage : "multi";
    final customSttConfig = _preferences.customSttConfig;
    final decision = await SttModeResolver.instance.decide(persistedCustomStt: customSttConfig, codec: codec);
    if (_deviceIdentityStale(deviceRevision)) return;
    LocalSttCustody.selectedLocalRoute =
        decision.allowanceOnDevice || decision.customSttConfig?.provider == SttProvider.onDeviceWhisper;
    _transcribingOnPhoneAtCap = decision.path == SttResolvedPath.onDevice;
    _transcribingOnPhone = !decision.blockSocket && decision.customSttConfig?.provider == SttProvider.onDeviceWhisper;
    _localSetupFailure = decision.blockSocket && decision.allowanceOnDevice
        ? LocalSttFailure(
            FreemiumTranscriptionService().appleReadiness?.status ?? 'unavailable',
            canProbeRecovery: true,
          )
        : null;
    if (decision.blockSocket) {
      await _abandonTranscriptionSocket(reason: 'stt mode blocked: ${decision.reason}');
      return;
    }
    final sttConfigId = decision.socketIdentity;

    if (language != _socket?.language ||
        codec != _socket?.codec ||
        !_canReuseTranscriptionSocket ||
        _socket?.sttConfigId != sttConfigId) {
      await _initiateWebsocket(audioCodec: codec, force: true, source: _getConversationSourceFromDevice());
    }
  }

  Future<void> _initiateDeviceAudioStreaming() async {
    if (_fenceUplinkForSync()) return;
    final device = _recordingDevice;
    final staged = _capture.stagedReadModel;
    if (device == null || _pendantSuspension != null || !staged.pendantOwns || staged.callActive || _omiCallActive) {
      return;
    }
    final deviceId = device.id;
    if (deviceId.isEmpty) {
      return;
    }
    final deviceRevision = _deviceIdentityRevision;
    final connection = await _ensureDeviceConnection(deviceId);
    if (connection == null || _deviceIdentityStale(deviceRevision)) return;
    final codec = await _getAudioCodec(deviceId);
    if (_recordingDevice?.id != deviceId ||
        _deviceIdentityStale(deviceRevision) ||
        _pendantSuspension != null ||
        !_capture.stagedReadModel.pendantOwns ||
        _capture.stagedReadModel.callActive) {
      return;
    }
    await _wal.getSyncs().phone.configureDeviceAudio(codec, deviceId, device);
    if (_deviceIdentityStale(deviceRevision) || _omiCallActive) return;
    await _saveNativeBleStreamConfig(device, codec);
    if (_deviceIdentityStale(deviceRevision) || !_capture.stagedReadModel.pendantOwns) return;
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
    if (_deviceIdentityStale(deviceRevision)) return;
    final deviceModel = pd.modelNumber.isNotEmpty ? pd.modelNumber : "Omi";
    if (device.type == DeviceType.omi || device.type == DeviceType.openglass) {
      _activeSource = BleDeviceSource(codec: codec, deviceId: deviceId, deviceModel: deviceModel);
    }
    _wal.getSyncs().phone.setDeviceInfo(deviceId, deviceModel);

    await streamButton(deviceId);
    if (_deviceIdentityStale(deviceRevision)) return;
    final priorBytesStream = _bleBytesStream;
    final foregroundAudioReady = await streamAudioToWs(deviceId, codec, deviceRevision: deviceRevision);
    if (_recordingDevice?.id != deviceId) {
      final installed = _bleBytesStream;
      if (installed != null && !identical(installed, priorBytesStream)) {
        _bleBytesStream = null;
        await installed.cancel();
      }
      return;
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
    if (_deviceIdentityStale(deviceRevision)) return;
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
    _limitlessCustomLiveSocketUnavailable = false;
    _limitlessCustomLiveWatchRestartPending = false;
  }

  void _cancelCustomLiveAudioFlagRetry() {
    _customLiveAudioRecoveryFlagGeneration++;
    _customLiveAudioRecoveryFlagIdentityEpoch = -1;
    _customLiveAudioRecoveryFlagRefreshInFlight = false;
    _customLiveAudioRecoveryFlagFetchRetriesForEpoch = 0;
    _customLiveAudioRecoveryFlagUnresolvedRetriesExhausted = false;
    _customLiveAudioRecoveryFlagRetryTimer?.cancel();
    _customLiveAudioRecoveryFlagRetryTimer = null;
    _customLiveAudioRecoveryKillSwitchEnabled = null;
    _customLiveAudioRecoveryFlagRecordingId = null;
    _limitlessCustomLiveWatchRestartPending = false;
  }

  void _refreshLimitlessCustomLiveWatch({bool refreshKillSwitch = true, bool restartWatch = false}) {
    final connection = _limitlessAudioConnection;
    if (connection == null) return;
    if (restartWatch) _limitlessCustomLiveWatchRestartPending = true;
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
      _cancelCustomLiveAudioFlagRetry();
      return;
    }
    bool isCurrent() {
      final capture = _capture.stagedReadModel;
      final currentSession = capture.state.active;
      final currentConfig = _preferences.customSttConfig;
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
          _preferences.batchModeEnabled ||
          !currentConfig.isEnabled ||
          currentConfig.provider != SttProvider.customLive) {
        return false;
      }
      return true;
    }

    if (!isCurrent()) {
      _limitlessCustomLiveWatchRestartPending = false;
      connection.stopCustomLiveAudioWatch();
      return;
    }
    if (_customLiveAudioRecoveryFlagRecordingId != recordingId) {
      _customLiveAudioRecoveryFlagRecordingId = recordingId;
      _limitlessCustomLiveWatchRestartPending = false;
      _resetCustomLiveAudioFlagResolution();
    }
    if (refreshKillSwitch) _refreshCustomLiveAudioKillSwitch();
    _recordingTelemetry.observeCustomLiveAudioEligibility();
    final recoveryGate = _customLiveAudioRecoveryGate;
    if (recoveryGate == CustomLiveAudioRecoveryGate.pending) {
      connection.stopCustomLiveAudioWatch();
      return;
    }
    if (recoveryGate == CustomLiveAudioRecoveryGate.disabled) {
      connection.stopCustomLiveAudioWatch();
      _recordingTelemetry.observeCustomLiveAudioDetection(enabled: false);
      return;
    }
    connection.watchCustomLiveAudio(
      captureIsCurrent: () => isCurrent() && !_customLiveAudioRecoveryKilled,
      reactivationIsCurrent: () => isCurrent() && _socket?.state == SocketServiceState.connected,
      onEnabled: () => _recordingTelemetry.observeCustomLiveAudioDetection(enabled: true),
      report: (outcome) {
        if (activeRecordingId == recordingId) {
          _recordingTelemetry.observeCustomLiveAudioStall(outcome);
        }
      },
      restart: _limitlessCustomLiveWatchRestartPending,
    );
    _limitlessCustomLiveWatchRestartPending = false;
    if (_socket?.state != SocketServiceState.connected) {
      _limitlessCustomLiveSocketUnavailable = true;
    }
  }

  void _onCustomLiveAudioFlagContextChanged() {
    _resetCustomLiveAudioFlagResolution();
    _refreshLimitlessCustomLiveWatch();
    // The watch may be temporarily ineligible (pause, suspension, or call),
    // but flag-context changes still need to restart the capture-scoped kill
    // switch cadence. The normal watch refresh reads it only when eligible.
    if (_customLiveAudioRecoveryFlagRecordingId != null) _refreshCustomLiveAudioKillSwitch();
  }

  void _resetCustomLiveAudioFlagResolution() {
    _customLiveAudioRecoveryFlagGeneration++;
    _customLiveAudioRecoveryFlagIdentityEpoch = -1;
    _customLiveAudioRecoveryFlagRefreshInFlight = false;
    _customLiveAudioRecoveryFlagFetchRetriesForEpoch = 0;
    _customLiveAudioRecoveryFlagUnresolvedRetriesExhausted = false;
    _customLiveAudioRecoveryFlagRetryTimer?.cancel();
    _customLiveAudioRecoveryFlagRetryTimer = null;
    _customLiveAudioRecoveryKillSwitchEnabled = null;
  }

  void _refreshCustomLiveAudioKillSwitch() {
    if (!AnalyticsManager.canResolveBooleanFeatureFlags || _customLiveAudioRecoveryFlagRefreshInFlight) return;
    final identityEpoch = AnalyticsManager.identityEpoch;
    if (_customLiveAudioRecoveryFlagIdentityEpoch == identityEpoch) return;
    _customLiveAudioRecoveryFlagIdentityEpoch = identityEpoch;
    _customLiveAudioRecoveryFlagRefreshInFlight = true;
    final generation = _customLiveAudioRecoveryFlagGeneration;
    unawaited(() async {
      var refreshFailed = false;
      final enabled = await AnalyticsManager().resolvedBooleanFeatureFlag(
        CustomLiveAudioRecoveryFlag.killSwitchFlag,
        refresh: true,
        missingIsUnresolved: true,
        onRefreshFailure: () => refreshFailed = true,
        refreshTimeout: const Duration(seconds: 1),
      );
      if (_captureControllerDisposed || generation != _customLiveAudioRecoveryFlagGeneration) return;
      _customLiveAudioRecoveryFlagRefreshInFlight = false;
      if (identityEpoch != AnalyticsManager.identityEpoch) {
        _customLiveAudioRecoveryFlagIdentityEpoch = -1;
        _scheduleCustomLiveAudioFlagRetry(
          generation,
          AnalyticsManager.identityEpoch,
          delay: const Duration(seconds: 1),
        );
        return;
      }
      if (refreshFailed) {
        // Keep the last successful result across refresh failures. A new
        // capture or flag-context change clears it before its scoped read. A
        // cached kill still needs the bounded retry so a remote disable is
        // observed promptly; the retry never clears that confirmed kill.
        if (_customLiveAudioRecoveryFlagFetchRetriesForEpoch == 0) {
          _customLiveAudioRecoveryFlagFetchRetriesForEpoch = 1;
          _scheduleCustomLiveAudioFlagRetry(generation, identityEpoch, delay: const Duration(seconds: 1));
        } else {
          _customLiveAudioRecoveryFlagIdentityEpoch = -1;
          _customLiveAudioRecoveryFlagFetchRetriesForEpoch = 0;
          _customLiveAudioRecoveryFlagUnresolvedRetriesExhausted = true;
          _scheduleCustomLiveAudioFlagRetry(
            generation,
            identityEpoch,
            delay: const Duration(minutes: 5),
            resetFetchRetries: true,
          );
        }
        _refreshLimitlessCustomLiveWatch(refreshKillSwitch: false);
        return;
      }
      _customLiveAudioRecoveryFlagFetchRetriesForEpoch = 0;
      _customLiveAudioRecoveryKillSwitchEnabled = enabled;
      if (enabled == null) {
        // A successful lookup with no key confirms that no kill is configured.
        _customLiveAudioRecoveryFlagUnresolvedRetriesExhausted = true;
      } else {
        _customLiveAudioRecoveryFlagUnresolvedRetriesExhausted = false;
      }
      _scheduleCustomLiveAudioFlagRetry(
        generation,
        identityEpoch,
        delay: const Duration(minutes: 5),
        resetFetchRetries: true,
      );
      _refreshLimitlessCustomLiveWatch(refreshKillSwitch: false);
    }());
  }

  void _scheduleCustomLiveAudioFlagRetry(
    int generation,
    int identityEpoch, {
    required Duration delay,
    bool resetFetchRetries = false,
  }) {
    if (_customLiveAudioRecoveryFlagRetryTimer != null) return;
    _customLiveAudioRecoveryFlagRetryTimer = _scheduling.once(delay, () {
      _customLiveAudioRecoveryFlagRetryTimer = null;
      if (_captureControllerDisposed ||
          generation != _customLiveAudioRecoveryFlagGeneration ||
          identityEpoch != AnalyticsManager.identityEpoch) {
        return;
      }
      if (activeRecordingId != _customLiveAudioRecoveryFlagRecordingId) {
        // This can be a transient admission window during a session transition.
        // Let the next eligible pass fetch again instead of leaving this
        // identity epoch permanently marked as already refreshed.
        _customLiveAudioRecoveryFlagIdentityEpoch = -1;
        return;
      }
      _customLiveAudioRecoveryFlagIdentityEpoch = -1;
      if (resetFetchRetries) {
        _customLiveAudioRecoveryFlagFetchRetriesForEpoch = 0;
      }
      _refreshCustomLiveAudioKillSwitch();
      if (activeRecordingId == _customLiveAudioRecoveryFlagRecordingId &&
          !_customLiveAudioRecoveryFlagRefreshInFlight &&
          _customLiveAudioRecoveryFlagRetryTimer == null) {
        _scheduleCustomLiveAudioFlagRetry(
          generation,
          identityEpoch,
          delay: const Duration(minutes: 5),
          resetFetchRetries: true,
        );
      }
    });
  }

  CustomLiveAudioRecoveryGate get _customLiveAudioRecoveryGate {
    return resolveCustomLiveAudioRecoveryGate(
      buildEnabled: customLiveCaptureFixEnabled,
      flagReadContextAvailable: AnalyticsManager.canResolveBooleanFeatureFlags,
      cachedKillSwitchEnabled: _customLiveAudioRecoveryKillSwitchEnabled,
      unresolvedRetryExhausted: _customLiveAudioRecoveryFlagUnresolvedRetriesExhausted,
    );
  }

  bool get _customLiveAudioRecoveryKilled => _customLiveAudioRecoveryGate != CustomLiveAudioRecoveryGate.enabled;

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

    await _preferences.saveString(
      'nativeBleStreamConfig',
      jsonEncode(
        buildNativeBleStreamConfig(
          deviceId: device.id,
          codec: codec.toString(),
          sampleRate: mapCodecToSampleRate(codec),
          source: _getConversationSourceFromDevice(),
          apiBaseUrl: Env.apiBaseUrl ?? 'https://api.omiapi.com/',
          serviceUuid: audioTarget.key,
          characteristicUuid: audioTarget.value,
          deviceType: device.type.name,
          geolocation: _sessionGeolocation,
        ),
      ),
    );
    // Batch (offline) capture: tell the native writer where to store .bin files
    // and ensure the native realtime socket is disabled while batch mode is on
    // (batch mode takes precedence over background streaming).
    final batchMode = _preferences.batchModeEnabled;
    final docsDir = await getApplicationDocumentsDirectory();
    await _preferences.saveString('batchAudioDir', docsDir.path);

    await _preferences.saveBool('nativeBleForegroundReady', false);
    await _preferences.saveBool('nativeBleStreamingEnabled', _shouldEnableNativeBackgroundStreaming);
    Logger.debug(
      '[batch] config saved: batchMode=$batchMode dir=${docsDir.path} '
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

  void clearUserData() {
    _retireConversationClosures(accountChanged: true);
    _sessionStartSeconds = 0;
    _conversationWindowRevision++;
    _segmentArrivals.clear();
    _liveSocketIdentity = null;
    if (_captureInstance != null) unawaited(_dispatchLogged(const CaptureIdentityChanged()));
    _mobileStandardBatchAllowed = false;
    _mobileStandardBatch?.authorize(false);
    _localPreview.end(send: _openSocketSender, preserveForAccountChange: _preserveSuppressedForAccountChange);
    _captureEvidenceIdentity.reset();
    segments = [];
    photos = [];
    hasTranscripts = false;
    _transcriptionServiceStatuses = [];
    _terminalTranscriptionFailure = null;
    suggestionsBySegmentId = {};
    _manualSpeakerDefaults.clear();
    _excludedSpeakers.clear();
    taggingSegmentIds = [];
    notifyListeners();
  }

  void _startMetricsTracking() {
    _metrics.start();
  }

  void _stopMetricsTracking() {
    _metrics.stop();
  }

  /// Triggers a metrics calculation for testing.
  /// This allows verifying that notifyListeners is gated by _metricsNotifyEnabled.
  @visibleForTesting
  void calculateMetricsForTesting() {
    _metrics.calculateForTesting();
  }

  Future _closeBleStream({bool disableNativeBackground = false}) async {
    _uplinkSilence.cancel();
    await _audioSubscriptionErrors?.cancel();
    _audioSubscriptionErrors = null;
    await _setIngressAuthorized(false);
    await _cancelUplinkAudio();
    await _blePhotoStream?.cancel();
    await _bleButtonStream?.cancel();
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
    _cancelCustomLiveAudioFlagRetry();
    _clearIngressByteObserver();
    _uplinkSilence.cancel();
    _captureControllerDisposed = true;
    _retireConversationClosures(accountChanged: false);
    _reconnectGraceTimer?.cancel();
    _reconnectGraceTimer = null;
    _captureHealthTimer?.cancel();
    _captureHealthTimer = null;
    _calendarGapTimer?.cancel();
    _calendarGapTimer = null;
    unawaited(_setIngressAuthorized(false));
    _captureInstance?.dispose();
    _rollCaptureSession('disposed');
    unawaited(_setCaptureForegroundRequired(false));
    _phoneBatchGeolocationPreference.invalidateSession();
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
    _continuityTimer?.cancel();
    _continuityTimer = null;
    unawaited(_sessionOwner?.close());
    unawaited(lifetime.close());
    super.dispose();
  }

  void _publishCaptureChange() => notifyListeners();

  void updateRecordingState(RecordingState state) {
    recordingState = state;
    if (state == RecordingState.stop) _localPreview.end(send: _openSocketSender);
    if (state == RecordingState.deviceRecord) _reconcileTranscriptionKeepAlive();
    notifyListeners();
  }

  Future<Geolocation?> _captureSessionLocation({bool uploadCompatibility = true, bool promptIfDenied = true}) async {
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

  Future<void> _writePhoneBatchGeolocationPreference(Geolocation? geolocation) async {
    if (geolocation == null) {
      await _preferences.remove('phoneBatchGeolocation');
    } else {
      await _preferences.saveString('phoneBatchGeolocation', jsonEncode(geolocation.toJson()));
    }
  }

  Future<void> _capturePhoneBatchSessionLocation(int batchGeneration) async {
    final geolocation = await _captureSessionLocation(uploadCompatibility: false);
    if (geolocation == null || !_phoneMicBatchActive || !_phoneBatchGeolocationPreference.isCurrent(batchGeneration)) {
      return;
    }
    await _phoneBatchGeolocationPreference.writeIfCurrent(batchGeneration, geolocation);
    if (_phoneMicBatchActive && _phoneBatchGeolocationPreference.isCurrent(batchGeneration)) {
      await _conversationLocationCapture.uploadCompatibilitySnapshot(geolocation);
    }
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

  /// Set when the last phone start was refused because the microphone permission is denied.
  bool _phoneStartMicDenied = false;

  /// Throws [MicPermissionDenied] when the microphone is blocked, so the record button can say so
  /// and offer Open Settings instead of a generic error (ux-contract §15, §17.8).
  streamRecording({bool resumeCapture = true}) async {
    _phoneStartMicDenied = false;
    final outcome = await _capture.dispatch(PhoneStartRequested(resumePolicy: resumeCapture));
    outcome.throwIfFailed();
    if (outcome.result != true) {
      if (_phoneStartMicDenied) throw MicPermissionDenied();
      throw StateError('phone recording start refused');
    }
  }

  Future<Object?> _startPhoneSessionBody({required CaptureTransport mode}) async {
    final revision = _preferences.capturePolicy.revision;
    // Returning null here would publish a phone owner whose mic never opened.
    if (!_admitsCapture(revision)) return const CaptureStageFailure('not_admitted');
    await _setCaptureForegroundRequired(true);
    if (_sessionOwner != null && !_sessionOwner!.foregroundRunning) {
      return const CaptureStageFailure('foreground_not_running');
    }
    _sessionRecordingDevice = null;
    // Drain any tail from the preceding phone session before replacing its
    // location. A stale session snapshot must never be applied to a later WAL.
    await _wal.getSyncs().phone.finalizeCurrentSession();
    _bindSafetyWalRecordingSession();
    _rollCaptureSession('phone');
    _clearSessionLocation();
    // Mode is fixed for the whole session at start. On iOS and Android the phone
    // mic can capture Transcribe Later (batch) audio: explicitly when the user
    // enabled it, or automatically as an offline fallback when there is no
    // network. Both write .bin files natively instead of opening the realtime socket.
    if (mode == CaptureTransport.batch) {
      return _startPhoneMicBatchBody(auto: !_preferences.batchModeEnabled);
    }

    updateRecordingState(RecordingState.initialising);
    final micPermissionGranted = _prefetchedMicPermission || await _requestMicrophonePermission();
    _prefetchedMicPermission = false;
    if (!micPermissionGranted) {
      Logger.error('[CaptureProvider] microphone permission denied, not starting phone mic');
      _phoneStartMicDenied = true;
      await _setCaptureForegroundRequired(false);
      _clearSessionLocation();
      updateRecordingState(RecordingState.stop);
      _recordingTelemetry.failStart(failureClass: 'permission_denied');
      return const CaptureStageFailure('permission_denied');
    }

    await changeAudioRecordProfile(audioCodec: BleAudioCodec.pcm16, sampleRate: 16000);

    _activeSource = PhoneMicSource();
    _phoneMicWalActive = true;
    await _wal.getSyncs().phone.onAudioCodecChanged(BleAudioCodec.pcm16);
    _wal.getSyncs().phone.setDeviceInfo('phone-mic', 'Phone Microphone');
    setIsWalSupported(true);

    try {
      await _phoneMic.start(
        onByteReceived: (bytes) {
          if (!_admitsCapture(revision)) return;
          _phoneMicAudioListeners.emit(bytes, phoneMicAudioTap);
          _recordingTelemetry.observeAudio(bytes.length);
          if (bytes.isNotEmpty) _livenessWatchdog.observeFrame(_now());
          // Process through AudioSource for frame splitting and sync key generation
          final frames = _activeSource?.processBytes(bytes) ?? [];

          for (final frame in frames) {
            final positioned = _wal.getSyncs().phone.onFrameCaptured(frame, captureRoot: _captureEvidenceRoot);

            if (_socket?.state == SocketServiceState.connected &&
                !OnDeviceTranscriptionController.instance.shouldKeepAudioLocal) {
              if (positioned.captureRoot != null) {
                _socket?.sendEvidenceFrame(positioned);
              } else {
                _socket?.send(frame.payload);
              }
              _recordingTelemetry.observeSent(frame.payload.length);
              if (_socket?.deliversToOmi ?? false) _wal.getSyncs().phone.markFrameSynced(frame.syncKey);
            }
          }
        },
        onRecording: () {
          if (!_admitsCapture(revision)) return;
          updateRecordingState(RecordingState.record);
          _markCaptureStarted();
          if (!_transcriptServiceReady) _kickLiveRecovery('phone_capture_started');
        },
        onStop: () {
          if (!_micInterrupted && !_phoneMicPaused) {
            updateRecordingState(RecordingState.stop);
          }
        },
        onInitializing: () {
          updateRecordingState(RecordingState.initialising);
        },
        onStalled: _onMicStalled,
        onInterruption: _onMicInterruption,
      );
      // Product: recording is the tap; location is metadata. Do not hold
      // RecordingState.initialising for the OS location dialog, and do not
      // prompt location before the microphone. The async capture still stamps
      // the recording-owned WAL snapshot and then updates the compatibility
      // cache when the grant/fix lands.
      unawaited(_captureSessionLocation());
    } catch (e, st) {
      // Typed native failures (permission_denied, engine_start_failed, ...) or
      // mic contention — fail visibly instead of recording silence.
      Logger.error('[CaptureProvider] phone mic start failed: $e\n$st');
      _activeSource = null;
      _phoneMicWalActive = false;
      await _setCaptureForegroundRequired(false);
      _clearSessionLocation();
      updateRecordingState(RecordingState.stop);
      await _socket?.stop(reason: 'phone mic start failed');
      _recordingTelemetry.failStart(failureClass: 'capture_unavailable');
      return CaptureStageFailure(e);
    }
    return null;
  }

  /// Stops the phone recording. A user stop restores what the recording started from: a pendant
  /// it took over from resumes (unless [resumeHandedOffPendant] is false, when the caller resumes
  /// it after processing), and otherwise the capture policy returns to its value at start.
  /// Returns false when a newer capture intent superseded this stop before it tore anything down.
  Future<bool> stopStreamRecording({String reason = 'user_stopped', bool resumeHandedOffPendant = true}) async {
    final outcome = await _capture.dispatch(
      PhoneStopRequested(
        reason: reason,
        userStop: reason == 'user_stopped',
        resumeSuspendedPendant: resumeHandedOffPendant,
      ),
    );
    outcome.throwIfFailed();
    return outcome.result as bool? ?? outcome.admitted;
  }

  Future<bool> _stopPhoneLiveBody({required String reason}) async {
    await _setCaptureForegroundRequired(false);
    // Flush remaining phone mic WAL buffer before stopping
    if (_phoneMicWalActive) {
      _flushPhoneFrames();
      _phoneMicWalActive = false;
    }
    // Invalidate before native/WAL teardown so in-flight work cannot publish.
    _rollCaptureSession('stopped');
    await _cleanupCurrentState(disableNativeBackground: true);
    _phoneMic.stop();
    await _wal.getSyncs().phone.finalizeCurrentSession();
    updateRecordingState(RecordingState.stop);
    await _socket?.stop(reason: 'stop stream recording', userStop: reason == 'user_stopped');
    _recordingTelemetry.complete(reason: reason);
    await _clearPhoneRestoreMarker();
    return true;
  }

  /// Undo on Home's recording bar: end the phone's live recording and keep nothing of it; see
  /// [_CapturePhoneDiscard]. Returns false when there was no live phone recording to discard.
  Future<bool> discardPhoneRecording() => _discardPhoneRecording();

  /// Discarded recordings whose server delete is running now; tests await it.
  @visibleForTesting
  Future<void> get pendingDiscardDeletes => Future.wait(_phoneDiscard.deletes.toList());

  Future<bool> _stopPhoneBatchBody({required String reason}) async {
    await _setCaptureForegroundRequired(false);
    _phoneMic.stop();
    _phoneBatchGeolocationPreference.invalidateSession();
    _endOfflineSession();
    _rollCaptureSession('stopped');
    await _cleanupCurrentState();
    updateRecordingState(RecordingState.stop);
    _recordingTelemetry.complete(reason: reason);
    return true;
  }

  Future<void> _stopPhonePolicyRestoreBody({
    required bool? mutedBefore,
    required bool pendantResumeFollows,
    required bool userStop,
  }) async {
    if (!userStop) return;
    if (!pendantResumeFollows && mutedBefore == false && isPaused) {
      // Nothing is live after this stop, so the mute written above only retired the recording's
      // callbacks. Give the next source (a pendant connecting later) an unmuted policy.
      await _setCaptureMuted(false);
    }
  }

  /// Finish the live capture: the one stop for the live page and the Home button. A phone
  /// recording is stopped and processed before a pendant it took over from resumes, so the
  /// processing request reaches the phone's conversation, not the pendant's next one.
  Future<void> finishCapture() => _requestFinish(const FinishRequested());

  Future<void> _requestFinish(FinishRequested event) async {
    final outcome = await _capture.dispatch(event);
    outcome.throwIfFailed();
  }

  // -- Pendant suspension ------------------------------------------------------

  Future<void> _suspendPendantBody({required SuspendReason reason, required bool wasPaused}) async {
    final hadContent = segments.isNotEmpty || photos.isNotEmpty;
    _keepAliveTimer?.cancel();
    _keepAliveTimer = null;
    _socketReconnectPending = false;
    _activeSource = null;
    if (reason == SuspendReason.phone) {
      // The pendant's conversation ends here; the phone's is a new one. Process it before the
      // phone's socket makes a new conversation the in-progress one, and close the pendant's
      // recording so the phone mints its own id (its client conversation id on /v4/listen).
      if (hadContent) {
        await forceProcessingCurrentConversation();
        await _processInFlight;
      }
      _recordingTelemetry.complete(reason: 'user_stopped');
    } else {
      // A call keeps the pendant's conversation; audio simply pauses around it.
      updateRecordingState(RecordingState.pause);
    }
    notifyListeners();
  }

  Future<void> _convertCallSuspensionBody() async {
    _recordingTelemetry.complete(reason: 'user_stopped');
  }

  Future<void> _resumeSuspendedPendantBody({required bool wasPaused}) async {
    if (_recordingDevice == null) {
      notifyListeners();
      return;
    }
    if (wasPaused) {
      updateRecordingState(RecordingState.pause);
      notifyListeners();
      return;
    }
    await _ensureDeviceSocketConnection();
    await _initiateDeviceAudioStreaming();
  }

  @visibleForTesting
  Future<void> get pendingSourceSwitch => _capture.pendingDrain;

  bool get _omiCallActive {
    final state = _omiCallState?.value;
    return state == PhoneCallState.connecting || state == PhoneCallState.ringing || state == PhoneCallState.active;
  }

  void _onOmiCallStateChanged() {
    if (!_captureControllerDisposed && _omiCallActive) _callCaptureEpoch++;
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
    // Conditions are re-read when the queued step runs: a phone handoff may have run first.
    unawaited(_dispatchLogged(const CallStateChanged()));
  }

  /// Start a phone-mic Transcribe Later (batch) session. Native opus-encodes and
  /// writes WAL-compatible .bin files; no socket, WAL, or AudioSource is used
  /// (_activeSource stays null). [auto] selects the file marker: false = explicit
  /// Transcribe Later, true = automatic offline fallback.
  Future<Object?> _startPhoneMicBatchBody({required bool auto}) async {
    updateRecordingState(RecordingState.initialising);
    final micPermissionGranted = _prefetchedMicPermission || await _requestMicrophonePermission();
    _prefetchedMicPermission = false;
    if (!micPermissionGranted) {
      Logger.error('[CaptureProvider] microphone permission denied, not starting phone mic batch');
      _phoneStartMicDenied = true;
      await _setCaptureForegroundRequired(false);
      _clearSessionLocation();
      updateRecordingState(RecordingState.stop);
      _recordingTelemetry.failStart(failureClass: 'permission_denied');
      return const CaptureStageFailure('permission_denied');
    }

    await _cleanupCurrentState();

    // Clear the shared native handoff before the new recorder can open a file.
    // The fenced writer prevents a late result from the prior session from
    // restoring stale coordinates after this clear.
    final batchLocationGeneration = _phoneBatchGeolocationPreference.beginSession();
    await _phoneBatchGeolocationPreference.writeIfCurrent(batchLocationGeneration, null);

    // batchAudioDir may never have been written if batch was chosen via the
    // offline auto-switch (setBatchMode was never called with batch on).
    final docs = await getApplicationDocumentsDirectory();
    await _preferences.saveString('batchAudioDir', docs.path);
    await _preferences.saveBool('phoneBatchAuto', auto);
    if (_preferences.batchCutRequested) _preferences.batchCutRequested = false;

    // Offline-session bookkeeping drives the capture-card timer (mirrors
    // _initiateDeviceAudioStreaming); _onOfflineRecordingFinalized resets it on
    // each native file rotation.
    _offlineSessionStartSeconds = _nowSeconds;
    _offlineMuteStartedAt = isPaused ? _nowSeconds : null;

    try {
      await (_phoneMicBatchRecorder ?? _phoneMic).startBatch(
        onStop: () {
          if (!_micInterrupted && !_phoneMicBatchRestartInFlight) {
            updateRecordingState(RecordingState.stop);
          }
        },
        onInterruption: _onMicInterruption,
        onBatchStalled: _onBatchStalled,
        onError: _onBatchCaptureError,
      );
      updateRecordingState(RecordingState.record);
      // Product: recording is the tap; location is metadata. Start native audio
      // before showing an OS location prompt. Native writers retry the bounded
      // preference while the file is open, so a later fix still gets a sidecar.
      unawaited(_capturePhoneBatchSessionLocation(batchLocationGeneration));
      _markCaptureStarted();
    } catch (e, st) {
      // No socket to clean in batch — fail visibly instead of recording nothing.
      Logger.error('[CaptureProvider] phone mic batch start failed: $e\n$st');
      _phoneBatchGeolocationPreference.invalidateSession();
      _clearSessionLocation();
      _endOfflineSession();
      updateRecordingState(RecordingState.stop);
      _recordingTelemetry.failStart(failureClass: 'capture_unavailable');
      return CaptureStageFailure(e);
    }
    return null;
  }

  @visibleForTesting
  Future<void> startPhoneMicBatchForTesting({bool auto = false}) async {
    final outcome = await _capture.dispatch(PhoneBatchStartRequested(auto: auto));
    outcome.throwIfFailed();
  }

  /// Batch liveness watchdog escalation: the native progress feed went silent, so
  /// tear the session down and start a fresh one. Never routes through the Live
  /// restart path (_restartPhoneMicRecording), which assumes a socket/WAL.
  Future<void> _onBatchStalled() async {
    unawaited(_dispatchLogged(const NativeMicStalled()));
  }

  Future<Object?> _batchStalledBody() async {
    if (_phoneMicBatchRestartInFlight || _capture.readModel.phase != CapturePhase.phoneBatchLive) return null;
    _phoneMicBatchRestartInFlight = true;
    try {
      _phoneMic.stop();
      if (_capture.readModel.phase != CapturePhase.phoneBatchLive) return null;
      _prefetchedMicPermission = false;
      final result = await _startPhoneMicBatchBody(auto: _preferences.phoneBatchAuto);
      if (result is CaptureStageFailure) return result;
      return null;
    } catch (e, st) {
      Logger.error('[CaptureProvider] _onBatchStalled restart failed: $e\n$st');
      return CaptureStageFailure(e);
    } finally {
      _phoneMicBatchRestartInFlight = false;
    }
  }

  Future<void> _onBatchCaptureError(String code, String message) async {
    Logger.error('[CaptureProvider] batch capture error $code: $message');
    if (code == 'batch_storage_full') {
      // The flag is written natively; reload so the Dart prefs cache sees it
      // before the UI re-reads it on notify.
      await SharedPreferencesUtil.reload();
      notifyListeners();
    }
  }

  Future streamDeviceRecording({BtDevice? device}) async {
    Logger.debug("streamDeviceRecording $device");
    _liveRecovery.deviceStoppedByCaller = false;
    if (SyncWakeScope.syncOnly) {
      if (device != null) updateRecordingDevice(device);
      _deferDeviceStartPastSyncPass();
      return;
    }
    final outcome = await _capture.dispatch(DeviceStartRequested(device: device));
    outcome.throwIfFailed();
  }

  Future<Object?> _startDeviceSessionBody(
      {required bool deviceRequested, required bool promptLocation, bool deferForCall = false}) async {
    final callEpoch = _callCaptureEpoch;
    if (deviceOnboardingProvider == null && _preferences.batchModeSuspendedForOnboarding) {
      await _restoreBatchAfterOnboardingBody();
    }
    _sessionRecordingDevice = _recordingDevice;

    // Product: recording is the tap; location is metadata. Do not block
    // device connect/start on the OS location dialog. Location still PATCHes
    // when the grant/fix lands and stamps the recording-owned WAL snapshot.
    // HomePage calls this with device == null on every entry — check-only so
    // a fresh install cannot hit deniedForever before the user records.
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
    await _resetState();

    if (deferForCall && (_omiCallActive || callEpoch != _callCaptureEpoch)) return null;
    if (deviceRequested) _commitMutedStartAsPaused();
    if (recordingState == RecordingState.deviceRecord || recordingState == RecordingState.pause) {
      if (!_usesNativeIngress || _ingressPort?.supportsIngressHealth == false) _markCaptureStarted();
    } else if (deviceRequested) {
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
    _cancelCustomLiveAudioFlagRetry();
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
    final closedGeneration = ++_socketEventGeneration;
    _mobileStandardBatchAllowed = false;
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

    // Reflect the transcription pipeline break in recordingState. Before this
    // change the UI kept reading "record" while the socket was dead, which
    // looked like active capture to the user (issue #6499). Only flip when we
    // were actively phone-mic recording — device/system-audio flows have their
    // own state lanes.
    if (recordingState == RecordingState.record) {
      updateRecordingState(RecordingState.interrupted);
      final ctx = globalNavigatorKey.currentContext;
      if (ctx != null) {
        AppSnackbar.showSnackbar(ctx.l10n.transcriptionPausedReconnecting, duration: const Duration(seconds: 3));
      }
    }

    // Mark that a device-recording session was interrupted by a network drop.
    // _initiateWebsocket() will call onNetworkSocketReconnected() on the device
    // connection so it can re-enable streaming (e.g. Limitless re-sends the
    // enable-data-stream command after its BLE audio times out).
    if (recordingState == RecordingState.deviceRecord) {
      _socketReconnectPending = true;
      _limitlessCustomLiveSocketUnavailable = true;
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

  Future<void> _reconnectPhoneCaptureBody() async {
    final token = _sessionOwner?.token;
    if (!_captureSessionIsCurrent(token)) return;
    if (_capture.stagedReadModel.phase == CapturePhase.phoneLive ||
        recordingState == RecordingState.record ||
        recordingState == RecordingState.interrupted ||
        recordingState == RecordingState.systemAudioRecord) {
      await _initiateWebsocket(
        audioCodec: BleAudioCodec.pcm16,
        sampleRate: 16000,
        source: ConversationSource.phone.name,
      );
    }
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
    if (recordingState == RecordingState.deviceRecord) {
      _limitlessCustomLiveSocketUnavailable = true;
    }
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
    Object? failure;
    final stagedPhase = _capture.stagedReadModel.phase;
    final stagedLive = stagedPhase == CapturePhase.phoneLive || stagedPhase == CapturePhase.pendantLive;
    if (stagedPhase == CapturePhase.pendantLive &&
        recordingState == RecordingState.deviceRecord &&
        _limitlessCustomLiveSocketUnavailable &&
        !_socketReconnectPending) {
      _limitlessCustomLiveSocketUnavailable = false;
      _refreshLimitlessCustomLiveWatch(restartWatch: true);
    }
    if (stagedLive && recordingState == RecordingState.interrupted && !_micInterrupted && !_phoneMicPaused) {
      if (_activeSource is PhoneMicSource) {
        failure = await _restartPhoneMicRecording();
      } else {
        updateRecordingState(
          stagedPhase == CapturePhase.pendantLive ? RecordingState.deviceRecord : RecordingState.record,
        );
      }
    }
    notifyListeners();
    return failure;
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
    // stay identical across sequential phone-mic stop/next-start.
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

  bool get _canRefreshInProgressConversation =>
      recordingDeviceServiceReady ||
      recordingState == RecordingState.initialising ||
      recordingState == RecordingState.interrupted ||
      recordingState == RecordingState.pause ||
      recordingState == RecordingState.deviceRecord;

  void _startInProgressConversationRefresh() {
    if (!_canRefreshInProgressConversation || segments.isNotEmpty || photos.isNotEmpty) return;
    // The socket calls this on every connect. If a cycle is already running, leave it
    // alone: restarting it resets the attempt counter, so a connection that reconnects
    // more often than the give-up window keeps this polling
    // GET /v1/conversations?...&statuses=in_progress forever instead of ever
    // reaching the cap.
    if (_inProgressConversationRefreshTimer?.isActive ?? false) return;

    _stopInProgressConversationRefresh();
    _inProgressConversationRefreshAttempts = 0;
    _inProgressConversationRefreshTimer = _scheduling.periodic(_inProgressConversationRefreshInterval, (_) {
      _refreshInProgressConversationTick();
    });
  }

  @visibleForTesting
  void startInProgressConversationRefreshForTesting() => _startInProgressConversationRefresh();

  @visibleForTesting
  bool get inProgressConversationRefreshActiveForTesting => _inProgressConversationRefreshTimer?.isActive ?? false;

  @visibleForTesting
  int get inProgressConversationRefreshAttemptsForTesting => _inProgressConversationRefreshAttempts;

  void _stopInProgressConversationRefresh() {
    _inProgressConversationRefreshTimer?.cancel();
    _inProgressConversationRefreshTimer = null;
    _inProgressConversationRefreshAttempts = 0;
    _isRefreshingInProgressConversation = false;
  }

  Future<void> _refreshInProgressConversationTick() async {
    if (_isRefreshingInProgressConversation) return;
    if (!_canRefreshInProgressConversation ||
        segments.isNotEmpty ||
        photos.isNotEmpty ||
        _inProgressConversationRefreshAttempts >= _maxInProgressConversationRefreshAttempts) {
      _stopInProgressConversationRefresh();
      return;
    }

    _inProgressConversationRefreshAttempts++;
    _isRefreshingInProgressConversation = true;
    try {
      await _drainNativeBleTranscriptMessages();
      if (segments.isEmpty && photos.isEmpty) {
        await _loadInProgressConversation();
      }
    } finally {
      _isRefreshingInProgressConversation = false;
    }

    if (segments.isNotEmpty ||
        photos.isNotEmpty ||
        _inProgressConversationRefreshAttempts >= _maxInProgressConversationRefreshAttempts) {
      _stopInProgressConversationRefresh();
    }
  }

  Future<void> _drainNativeBleTranscriptMessages() async {
    if (!Platform.isAndroid) return;

    List<String>? messages;
    try {
      messages = await _nativeBleTranscriptChannel.invokeListMethod<String>('drain');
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

  Future _loadInProgressConversation({bool Function()? stillCurrent}) async {
    if (_inProgressConversationLoader != null) {
      await _inProgressConversationLoader!();
      return;
    }
    // Record the epoch at request start: a refresh whose request predates an
    // exclusion acknowledgement may carry the old manual label, so its install
    // must not retire that exclusion even though it lands later.
    final requestEpoch = ++_snapshotEpoch;
    final result = inProgressConversationFetchForTesting != null
        ? await inProgressConversationFetchForTesting!()
        : await getConversationsResult(statuses: [ConversationStatus.in_progress], limit: 1);
    // A failed fetch is not an authoritative "no active conversation": the
    // lossy wrapper used to convert transport/auth failure into an empty list,
    // and installing null then cleared the live transcript, photos,
    // suggestions and exclusions mid-capture. Skip the install instead and
    // leave the current state standing.
    if (!result.ok) return;
    // The request may have straddled a stop/replace: installing a snapshot
    // that landed after the session ended would mutate a later session's
    // state, so the caller's session guard decides.
    if (stillCurrent != null && !stillCurrent()) return;
    applyInProgressConversation(result.items.isNotEmpty ? result.items.first : null, requestEpoch: requestEpoch);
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
    if (_conversation?.id != nextConversation?.id) {
      suggestionsBySegmentId.clear();
      _manualSpeakerDefaults.clear();
      _excludedSpeakers.clear();
      _excludedAtEpoch.clear();
    } else if (nextConversation != null) {
      retainManualLiveLabels(segments, nextConversation.transcriptSegments, _manualSpeakerDefaults);
    }
    _snapshotEpoch++;
    final startedAt = requestEpoch ?? _snapshotEpoch;
    _conversation = nextConversation;
    if (_conversation != null) {
      segments = List<TranscriptSegment>.of(_conversation!.transcriptSegments)
        ..sort((a, b) => a.start.compareTo(b.start));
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
            retire = cluster.isNotEmpty &&
                cluster.every((segment) =>
                    segment.speakerLabelSource == 'manual' &&
                    (segment.isUser || (segment.personId?.isNotEmpty ?? false)));
          }
          if (retire) {
            _excludedSpeakers.remove(speakerId);
            _excludedAtEpoch.remove(speakerId);
          }
        }
        for (final segment in segments) {
          if (_excludedSpeakers.contains(segment.speakerId)) {
            segment.isUser = false;
            segment.personId = null;
            segment.speakerLabelSource = null;
          }
        }
      }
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
        // Local preview counts only on a socket that asked for it and with a
        // preview model installed; absent/false is today's cloud transcript.
        final localPreview = _localPreview.verdict(
          granted: event.localPreview,
          socketDeclared: _socket?.localPreview == true,
          // A refusal streams the held frames, in order, before any new one.
          send: _sendPendantToSocket,
        );
        _mobileStandardBatchAllowed = event.mobileStandardBatch;
        _mobileStandardBatch?.authorize(event.mobileStandardBatch, localPreview: localPreview);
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

  Future<void> forceProcessingCurrentConversation({bool manualFinish = false, String? liveConversationId}) async {
    // Reliability experiment end_open_conversation: the End happened now, not when the request leaves
    // (it waits for the disk below). Seal the speech file still being written so the audio up to this
    // moment is published, and send the moment with the request. Off: neither happens.
    var endedAt = ReliabilityExperiments.enabled('end_open_conversation') ? DateTime.now() : null;
    if (endedAt != null && ExperimentalDesign.enabled) {
      final unanswered = _unansweredEndAt;
      if (unanswered != null && endedAt.difference(unanswered) < _endResendWindow) endedAt = unanswered;
      _unansweredEndAt = endedAt;
    }
    if (endedAt != null) _mobileStandardBatch?.sealForEnd();
    // Reliability experiment live_words_cascade: the same instant cuts the live words, and the words shown
    // up to it go with the request. Off: null, and the live words are left as they are.
    final liveTail = endedAt == null ? null : liveWordsOnEnd?.call(endedAt);
    final recordingSessionId = activeRecordingId;
    final conversationRevision = _systemSurfaceConversationRevision;
    final close = _admitConversationClose(processNow: true);
    _pendingProcessCloses.add(close);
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
      await close.snapshot;
      if (lifetime.isClosed ||
          !_closeStoreIsCurrent(close) ||
          recordingSessionId != activeRecordingId ||
          conversationRevision != _systemSurfaceConversationRevision) {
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
                  liveTail: liveTail,
                  sendRequest: _processRequestSender);
      requestAdmitted = true;
      if (confirmedProcessing) _lastProcessRequest = request;
      _processInFlight = request.then((_) {}, onError: (_) {});
      request.then<void>((outcome) async {
        // Bind before any asynchronous publication and before awaiting the ordered stamp slot.
        final saved = outcome.response?.conversation;
        final conversationId = saved?.id;
        if (endedAt != null && outcome.absence != ProcessAbsence.transport) {
          // Answered: a later End is a new one. Accepted (anything but "audio not received"): the
          // live words of the ended conversation leave the screens of the next one.
          if (_unansweredEndAt == endedAt) _unansweredEndAt = null;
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
                close: close, needsRepair: close.needsRepair, allowTranscriptCoverageFallback: close.customStt);
          } else {
            unawaited(_autoSyncSessionWals());
          }
        }
      }).catchError((Object error, StackTrace stack) async {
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
    if (_starOngoingConversation) {
      Logger.debug("Conversation was marked for starring, applying star");
      _starOngoingConversation = false; // Reset the flag
      conversation.starred = true;
      // Call API to star the conversation
      await setConversationStarred(conversation.id, true);
    }

    externalActions.upsertConversation(conversation);
    _deliveredExplanationGeneration = _captureExplanationGeneration;
    PlatformManager.instance.analytics.conversationCreated(conversation, recordingDevice: _sessionRecordingDevice);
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
      retainManualLiveLabels(segments, translatedSegments, _manualSpeakerDefaults);
      var remainSegments = TranscriptSegment.updateSegments(segments, translatedSegments);
      if (remainSegments.isNotEmpty) {
        Logger.debug("Adding ${remainSegments.length} new translated segments");
      }

      _segmentsPhotosVersion++;
      notifyListeners();
    } catch (e) {
      Logger.debug("Error handling translation event: $e");
    }
  }

  void _handleSegmentsDeletedEvent(SegmentsDeletedEvent event) {
    if (event.segmentIds.isEmpty) return;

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
  Future<bool> excludeSpeakerFromConversation(int speakerId, List<String> segmentIds) async {
    final conversationId = speakerAssignmentConversation?.id;
    final sessionId = activeCaptureSessionId;
    if (segmentIds.isEmpty || conversationId == null || speakerAssignmentClosed) return false;
    final targets = [
      for (final segment in segments)
        if (segment.speakerId == speakerId) segment.id,
    ];
    if (targets.isEmpty) return false;
    taggingSegmentIds = [...taggingSegmentIds, ...targets];
    speakerLabelsChanged();
    if (!speakerAssignmentClosed) notifyListeners();
    try {
      final saved = await _excludeMediaSpeaker(conversationId, targets);
      if (!saved) return false;
      if (_conversation?.id != conversationId || activeCaptureSessionId != sessionId) return true;
      _excludedSpeakers.add(speakerId);
      // The acknowledgement is itself a decision event: bump the epoch so
      // any refresh that starts afterwards is strictly newer and may retire
      // this exclusion, while one already in flight (requestEpoch recorded
      // earlier) stays fenced.
      _excludedAtEpoch[speakerId] = ++_snapshotEpoch;
      _manualSpeakerDefaults.remove(speakerId);
      for (final voice in {
        for (final segment in segments)
          if (segment.speakerId == speakerId) segment.recordingVoice,
      }) {
        _manualSpeakerDefaults.remove(voice);
      }
      for (final segment in segments) {
        if (segment.speakerId == speakerId) {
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
      suggestionsBySegmentId.removeWhere((key, value) => targets.contains(key) || value.speakerId == speakerId);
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
    // Forward to interactive device onboarding if active on transcription step
    if (deviceOnboardingProvider?.isOnboardingActive == true && deviceOnboardingProvider!.currentStep == 0) {
      deviceOnboardingProvider!.onTranscriptSegments(newSegments);
    }
    if (newSegments.any((segment) => segment.text.trim().isNotEmpty)) _armUplinkSilence();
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

  Future<DeviceMuteResolved> _resolveDeviceMute() async =>
      DeviceMuteResolved(await applyReconnectMute(deviceMuted: await _readDeviceMute()));

  Future<bool?> _readDeviceMute() async {
    final device = _recordingDevice;
    if (device == null) return null;
    try {
      if (_deviceMuteReader != null) {
        return await _deviceMuteReader!(device.id);
      }
      final connection = await _ensureDeviceConnection(device.id);
      if (connection is OmiDeviceConnection) {
        return await connection.getCaptureMuted();
      }
    } catch (e) {
      Logger.debug('Failed to read device mute: $e');
    }
    return null;
  }

  Future<void> _writeDeviceMute(bool muted) async {
    final device = _recordingDevice;
    if (device == null) return;
    if (_deviceMuteWriter != null) {
      await _deviceMuteWriter!(device.id, muted);
      return;
    }
    final connection = await _ensureDeviceConnection(device.id);
    if (connection == null) throw StateError('Capture connection unavailable');
    if (connection is OmiDeviceConnection) {
      await connection.setCaptureMuted(muted);
    }
  }

  /// Apply the device-reported mute (or local fallback) as the reconnect
  /// pause bit. Device state wins when present (issue #5054).
  @visibleForTesting
  Future<bool> applyReconnectMute({required bool? deviceMuted}) async {
    final paused = DeviceMuteSync.resolveReconnectPaused(
      deviceMuted: deviceMuted,
      localMuted: isPaused,
    );
    if (paused != isPaused) {
      await _setCaptureMuted(paused);
    }
    return isPaused;
  }

  /// Pause whichever source is live. The live page, the Home capture card and the quick actions
  /// all call this, so the rule for what a pause does lives in one place.
  Future<void> pauseCapture() async {
    final outcome = await _capture.dispatch(const PauseCaptureRequested());
    outcome.throwIfFailed();
  }

  /// Resume the source [pauseCapture] paused.
  Future<void> resumeCapture() => _resumeStartingIdlePendant(const ResumeCaptureRequested());

  /// Writes the phone source's buffered tail to the WAL and, when connected, the socket.
  void _flushPhoneFrames() {
    for (final frame in _activeSource?.flush() ?? const []) {
      final positioned = _wal.getSyncs().phone.onFrameCaptured(frame, captureRoot: _captureEvidenceRoot);
      if (_socket?.state == SocketServiceState.connected &&
          !OnDeviceTranscriptionController.instance.shouldKeepAudioLocal) {
        if (positioned.captureRoot != null) {
          _socket?.sendEvidenceFrame(positioned);
        } else {
          _socket?.send(frame.payload);
        }
        _recordingTelemetry.observeSent(frame.payload.length);
        if (_socket?.deliversToOmi ?? false) _wal.getSyncs().phone.markFrameSynced(frame.syncKey);
      }
    }
  }

  Future<void> pauseDeviceRecording() async {
    final outcome = await _capture.dispatch(const DevicePauseRequested());
    outcome.throwIfFailed();
  }

  Future<void> resumeDeviceRecording() => _resumeStartingIdlePendant(const DeviceResumeRequested());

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
        livenessEpoch: _livenessEpoch,
        appSuspended: _appSuspended,
        appSuspendedAt: _appSuspendedAt,
        appResumedAt: _appResumedAt,
        policyMuted: _preferences.capturePolicy.muted,
        silencePaused: silencePaused,
        uplinkSilenceExpired: _uplinkSilence.expired,
        paused: isPaused,
        batchModeEnabled: _preferences.batchModeEnabled,
        batchModeSuspendedForOnboarding: _preferences.batchModeSuspendedForOnboarding,
        deviceSupportsTranscribeLater: deviceSupportsTranscribeLater,
        networkConnected: _connectivity.isConnected,
        signedIn: _auth.isSignedIn,
        phoneMicSupportsBatch: _phoneMicSupportsBatch,
        transcriptReady: _transcriptServiceReady,
        socketConnected: _socket?.state == SocketServiceState.connected,
        deviceServiceReady: recordingDeviceServiceReady,
        callActive: _omiCallActive,
        callEpoch: _callCaptureEpoch,
        deviceRecording: recordingState == RecordingState.deviceRecord,
        systemAudioRecording: recordingState == RecordingState.systemAudioRecord,
        micCapturing: recordingState == RecordingState.record ||
            recordingState == RecordingState.interrupted ||
            recordingState == RecordingState.systemAudioRecord,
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
        startBleStream: () => _initiateDeviceAudioStreaming(),
        openSocket: (spec) async {
          if (spec.ensureOnly && _canReuseTranscriptionSocket) return;
          await _initiateWebsocket(
            audioCodec: spec.codec,
            sampleRate: spec.sampleRate,
            force: spec.force,
            source: spec.source,
          );
        },
        closeSocket: (reason, {bool userStop = false}) async => _socket?.stop(reason: reason, userStop: userStop),
        startNativeMic: (mode) async {
          if (mode == PhoneMicSessionMode.live) {
            await _resumeMicRecording();
          } else {
            await _startPhoneMicBatchBody(auto: mode == PhoneMicSessionMode.batchAuto);
          }
        },
        stopNativeMic: () async {
          _prefetchedMicPermission = false;
          _phoneMic.stop();
        },
        setNativeWriterGate: _nativeWriterGate.setGate,
        finalizeWal: () => _wal.getSyncs().phone.finalizeCurrentSession(),
        rollSession: (identity) async => _rollCaptureSession(identity),
        mintRecordingId: (sessionKey, telemetrySource, requestOrigin) {
          _recordingTelemetry.complete(reason: 'session_roll');
          return _recordingTelemetry.prepare(source: telemetrySource, requestOrigin: requestOrigin);
        },
        checkPhonePermission: () async {
          final granted = await _requestMicrophonePermission();
          _prefetchedMicPermission = granted;
          if (!granted) _phoneStartMicDenied = true;
          return granted;
        },
        clearPhonePermissionGrant: () => _prefetchedMicPermission = false,
        readSnapshot: () => _preferences.getString(_captureSnapshotKey),
        persistSnapshot: (encoded) => _preferences.saveString(_captureSnapshotKey, encoded),
        runStage: _runCaptureStage,
      );

  Future<Object?> _runCaptureStage(CaptureStage stage) => _captureControllerDisposed
      ? Future<Object?>.value(null)
      : switch (stage) {
          UpdateRecordingDeviceStage() => Future.sync(() => _updateRecordingDeviceBody(stage.device)),
          ReconnectObservationStage() => Future.sync(() => _recordingTelemetry.reconnectOutcome(stage.outcome)),
          ResolveDeviceMuteStage() => _resolveDeviceMute(),
          StartDeviceSessionStage() => _startDeviceSessionBody(
              deviceRequested: stage.deviceRequested,
              promptLocation: stage.promptLocation,
              deferForCall: stage.deferForCall,
            ),
          StopDeviceSessionStage() => _stopDeviceSessionBody(cleanDevice: stage.cleanDevice),
          SilencePauseMarkerStage() => _preferences.saveBool(_silencePausedKey, stage.paused),
          PersistDeviceMuteStage() => _writeDeviceMute(stage.muted),
          PauseDeviceTailStage() => _pauseDeviceTailBody(),
          ResumeDeviceTailStage() => _resumeDeviceTailBody(),
          SuspendPendantStage() => _suspendPendantBody(reason: stage.reason, wasPaused: stage.wasPaused),
          ConvertCallSuspensionStage() => _convertCallSuspensionBody(),
          ResumeSuspendedPendantStage() => _resumeSuspendedPendantBody(wasPaused: stage.wasPaused),
          StartPhoneSessionStage() => _startPhoneSessionBody(mode: stage.mode),
          WritePhoneRestoreMarkerStage() => _writePhoneRestoreMarker(stage.mutedBefore),
          ClearPhoneRestoreMarkerStage() => _clearPhoneRestoreMarker(),
          StopPhoneLiveStage() => _stopPhoneLiveBody(reason: stage.reason),
          DiscardPhoneLiveStage() => _discardPhoneLiveBody(),
          StopPhoneBatchStage() => _stopPhoneBatchBody(reason: stage.reason),
          StopPhonePolicyRestoreStage() => _stopPhonePolicyRestoreBody(
              mutedBefore: stage.mutedBefore,
              pendantResumeFollows: stage.pendantResumeFollows,
              userStop: stage.userStop,
            ),
          FlushPhoneFramesStage() => Future.sync(_flushPhoneFrames),
          RecordingMarkStage() => Future.sync(() => updateRecordingState(stage.state)),
          DeviceStopTelemetryStage() => _deviceStopTelemetryBody(cleanDevice: stage.cleanDevice),
          ProcessConversationStage() => _processConversationBody(stage.liveConversationId),
          SocketClosedStage() => _socketClosedBody(stage.closeCode, stage.generation),
          SocketConnectedStage() => _socketConnectedBody(stage.generation),
          SocketErrorStage() => _socketErrorBody(stage.error),
          ReconnectDeviceStage() => _reconnectDeviceCaptureBody(testingProbe: stage.testingProbe),
          ReconnectPhoneStage() => _reconnectPhoneCaptureBody(),
          MicInterruptionStage() => _micInterruptionBody(stage.began),
          RestartLiveMicStage() => _micStalledBody(),
          RestartBatchMicStage() => _batchStalledBody(),
          ProbeStallStage() => _probeStallBody(),
          BatchModeStage() => _setBatchModeBody(enabled: stage.enabled, rolledPhoneMode: stage.rolledPhoneMode),
          TranscriptionSettingsStage() => _transcriptionSettingsChangedBody(),
          RecordProfileStage() => _resetState(),
          OnboardingBatchStage() =>
            stage.suspended ? _suspendBatchForOnboardingBody() : _restoreBatchAfterOnboardingBody(),
          StartPhoneBatchStage() => _startPhoneMicBatchBody(auto: stage.auto),
        };

  Future<void> _processConversationBody(String? liveConversationId) async {
    await forceProcessingCurrentConversation(liveConversationId: liveConversationId);
    await _processInFlight;
  }
}

class _TranscriptionSocketSkipped implements Exception {
  const _TranscriptionSocketSkipped();
}
