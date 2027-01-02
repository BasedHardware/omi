import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/http/shared.dart' as http;
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/sockets/listen_reconnect.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/capture_committed_event.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/experiments/wal_source_positions.dart';
import 'package:omi/services/on_device/on_device_usage.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/sockets/on_device_apple_provider.dart';
import 'package:omi/services/sockets/on_device_whisper_provider.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/transcript_payload.dart';
import 'package:omi/services/sockets/transcription_service.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/hard_secret_detector.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/reliability_experiments.dart';

export 'package:omi/utils/audio/audio_transcoder.dart';
export 'package:omi/services/sockets/composite_transcription_socket.dart';
export 'package:omi/services/sockets/pure_polling.dart';
export 'package:omi/services/sockets/pure_streaming_stt.dart';
export 'package:omi/models/stt_response_schema.dart';
export 'package:omi/models/stt_result.dart';
export 'package:omi/services/sockets/transcription_polling_service.dart';

abstract interface class ITransctiptSegmentSocketServiceListener {
  void onMessageEventReceived(MessageEvent event);

  void onSegmentReceived(List<TranscriptSegment> segments);

  void onError(Object err);

  void onConnected();

  void onClosed([int? closeCode]);
}

abstract interface class ListenCustodyReceiptListener {
  /// Receives a validated receipt with the owner and recording ID of its originating socket.
  void onCustodyReceipt(
    TranscriptSegmentSocketService socket,
    MessageEvent event, {
    required String owner,
    String? recordingSessionId,
  });
}

class SpeechProfileTranscriptSegmentSocketService extends TranscriptSegmentSocketService {
  SpeechProfileTranscriptSegmentSocketService.create(
    super.sampleRate,
    super.codec,
    super.language, {
    super.source,
    super.customSttMode,
    super.onboardingMode,
    super.geolocation,
    super.clientConversationId,
    super.speechProfileRedo,
  }) : super.create(includeSpeechProfile: false);
}

class ConversationTranscriptSegmentSocketService extends TranscriptSegmentSocketService {
  ConversationTranscriptSegmentSocketService.create(
    super.sampleRate,
    super.codec,
    super.language, {
    super.source,
    super.customSttMode,
    super.geolocation,
    super.clientConversationId,
  }) : super.create(includeSpeechProfile: true);
}

class CustomSttTranscriptSegmentSocketService extends TranscriptSegmentSocketService {
  CustomSttTranscriptSegmentSocketService.create(
    super.sampleRate,
    super.codec,
    super.language, {
    super.source,
    super.geolocation,
    super.clientConversationId,
    super.includeSpeechProfile = true,
  }) : super.create(customSttMode: true);
}

enum SocketServiceState { connected, disconnected }

class TranscriptSegmentSocketService implements IPureSocketListener {
  late IPureSocket _socket;
  final Map<Object, ITransctiptSegmentSocketServiceListener> _listeners = {};

  /// Access to the underlying socket (for composite service creation)
  IPureSocket get socket => _socket;

  /// Sends a control message to the user's Custom live STT service, if that is what this socket
  /// talks to (CompositeTranscriptionSocket.sendProviderControl). False otherwise.
  bool sendProviderControl(Map<String, dynamic> message) {
    final socket = _socket;
    return socket is CompositeTranscriptionSocket && socket.sendProviderControl(message);
  }

  /// Tells a Custom live STT service the Omi device button was pressed (`state`: 1 single tap,
  /// 2 double tap; 3 long press and 5 release on older firmware). See custom-stt.mdx.
  bool sendButtonEvent(int state, DateTime at) =>
      sendProviderControl({'type': 'ButtonEvent', 'state': state, 'timestamp': at.millisecondsSinceEpoch});

  ListenReconnect? get _report => switch (_socket) {
        PureSocket socket => socket.reconnect,
        _ => null,
      };

  void observeSourceAudio() => _report?.audio();

  SocketServiceState get state =>
      _socket.status == PureSocketStatus.connected ? SocketServiceState.connected : SocketServiceState.disconnected;

  /// False while a custom-STT composite that forwards raw audio to Omi runs
  /// without its Omi connection (see
  /// [CompositeTranscriptionSocket.keepPrimaryWhenSecondaryFails]). Audio sent
  /// in that state never reached Omi, so it must not be marked as synced.
  ///
  /// When raw-audio forwarding is off the user has opted out of sending audio
  /// to Omi, so frames keep being marked synced as before; leaving them
  /// unsynced would queue them for a later upload the user did not consent to.
  bool get deliversToOmi {
    final socket = _socket;
    if (socket is! CompositeTranscriptionSocket) return true;
    return !socket.secondaryDegraded || !socket.forwardRawAudioToSecondary;
  }

  int sampleRate;
  BleAudioCodec codec;
  String language;
  bool includeSpeechProfile;
  String? source;
  bool customSttMode;
  String? sttConfigId;
  final String? clientConversationId;

  late final AuthSessionSnapshot? _listenOwner;
  late final bool audioCustodyEnabled;

  bool hasCurrentListenOwner(String uid) {
    final owner = _listenOwner;
    return owner != null && owner.ownerUid == uid && AuthService.instance.isSessionSnapshotCurrent(owner);
  }

  bool onboardingMode;
  bool speechProfileRedo;
  Geolocation? geolocation;

  /// This socket declared `local_preview=enabled`: the phone renders an
  /// on-device preview and the server may defer the cloud stream.
  bool localPreview;

  ConversationSessionEvent? _liveRecording;
  ConversationSessionEvent? get liveRecording => _liveRecording;

  /// Reports foreground / live-transcript visibility to the server while connected.
  VoidCallback? _clientStateListener;
  Timer? _clientStateHeartbeat;

  TranscriptSegmentSocketService.create(
    this.sampleRate,
    this.codec,
    this.language, {
    this.includeSpeechProfile = false,
    this.source,
    this.customSttMode = false,
    this.sttConfigId,
    this.onboardingMode = false,
    this.speechProfileRedo = false,
    this.geolocation,
    this.clientConversationId,
    this.localPreview = false,
    ListenReconnect? reconnect,
    AuthSessionSnapshot? custodyOwner,
  }) {
    final uid = SharedPreferencesUtil().uid;
    _listenOwner = custodyOwner ?? (localPreview ? captureListenOwner(uid) : null);
    var params = '?language=$language&sample_rate=$sampleRate&codec=$codec&uid=$uid'
        '&include_speech_profile=$includeSpeechProfile&stt_service=${SharedPreferencesUtil().transcriptionModel}'
        '&conversation_timeout=${SharedPreferencesUtil().conversationSilenceDuration}';

    if (source != null && source!.isNotEmpty) {
      params += '&source=${Uri.encodeComponent(source!)}';
    }

    if (clientConversationId != null && clientConversationId!.isNotEmpty) {
      params += '&client_conversation_id=${Uri.encodeComponent(clientConversationId!)}';
    }

    if (customSttMode) {
      params += '&custom_stt=enabled';
    }

    if (onboardingMode) {
      params += '&onboarding=enabled';
    }

    if (speechProfileRedo) {
      params += '&speech_profile_redo=enabled';
    }

    if (localPreview) {
      params += '&local_preview=enabled';
    }

    // Enable server-side speaker auto-assignment (backward compatibility flag)
    params += '&speaker_auto_assign=enabled';

    // The backend may auto-create a new person when it detects a name.
    params += '&create_speakers=true';

    if (SharedPreferencesUtil().vadGateEnabled) {
      params += '&vad_gate=enabled';
    }

    final baseUrl = Env.apiBaseUrl!.replaceFirst('https://', 'wss://').replaceFirst('http://', 'ws://');
    var url = '${baseUrl}v4/listen$params';

    // Conversation Listen is mono. Multichannel phone calls use their own transport.
    audioCustodyEnabled = !customSttMode &&
        custodyOwner != null &&
        hasCurrentListenOwner(uid) &&
        // Use the same authority check as buildHeaders for runtime overrides.
        // ignore: invalid_use_of_visible_for_testing_member
        (!Env.hasApiBaseUrlOverride || http.shouldAttachOmiCredentials(url));
    if (audioCustodyEnabled) {
      url += '&audio_custody=1';
      if (ReliabilityExperiments.enabled('shared_capture_receipts')) url += '&capture_receipts=1';
    }

    _socket = PureSocket(
      url,
      reconnect: reconnect,
      headersProvider: audioCustodyEnabled
          ? () => http.buildHeaders(
                requireAuthCheck: true,
                url: url,
                forWebSocket: true,
                sessionSnapshot: custodyOwner,
                canSend: () => hasCurrentListenOwner(SharedPreferencesUtil().uid),
              )
          : null,
      extraHeaders: {if (geolocation != null) 'X-Omi-Conversation-Geolocation': jsonEncode(geolocation!.toJson())},
    );
    _socket.setListener(this);
  }

  TranscriptSegmentSocketService.withSocket(
    this.sampleRate,
    this.codec,
    this.language,
    IPureSocket socket, {
    this.includeSpeechProfile = false,
    this.source,
    this.customSttMode = false,
    this.sttConfigId,
    this.onboardingMode = false,
    this.speechProfileRedo = false,
    this.geolocation,
    this.clientConversationId,
    this.localPreview = false,
  }) {
    _listenOwner = null;
    audioCustodyEnabled = false;
    _socket = socket;
    _socket.setListener(this);
  }

  static AuthSessionSnapshot? captureListenOwner(String uid) {
    if (uid.isEmpty) return null;
    try {
      return AuthService.instance.captureSessionSnapshot(expectedUid: uid);
    } catch (_) {
      // Without auth proof, do not opt into custody receipts or bind a local preview.
      return null;
    }
  }

  void subscribe(Object context, ITransctiptSegmentSocketServiceListener listener) {
    _listeners.remove(context.hashCode);
    _listeners.putIfAbsent(context.hashCode, () => listener);
  }

  void unsubscribe(Object context) {
    _listeners.remove(context.hashCode);
  }

  Future start() async {
    bool ok = await _socket.connect();
    if (!ok) {
      Logger.debug("Can not connect to websocket");
      await DebugLogManager.logWarning('transcription_socket_connect_failed', {
        'url': Env.apiBaseUrl?.replaceAll('https', 'wss') ?? 'null',
        'sample_rate': sampleRate,
        'codec': codec.toString(),
        'language': language,
      });
    }
  }

  int _binaryAudioBytesSent = 0;
  int get binaryAudioBytesSent => _binaryAudioBytesSent;

  bool _stoppedIntentionally = false;
  bool get stoppedIntentionally => _stoppedIntentionally;

  /// [userStop]: the user tapped Stop. The server then finalizes the conversation
  /// on close instead of holding it open for a reconnect. Drops must not set it.
  Future stop({String? reason, bool userStop = false}) async {
    _stoppedIntentionally = true;
    _liveRecording = null;
    _detachClientState();
    if (userStop) _sendUserStopReason();
    final cause = switch (reason) {
      'device disconnected' => 'bluetooth',
      'device capture paused' => 'user',
      'microphone interrupted' => 'local',
      _ => userStop ? 'user' : 'local',
    };
    _report?.retire(cause: cause);
    await _socket.stop();
    _listeners.clear();

    if (reason != null) {
      Logger.debug(reason);
      await DebugLogManager.logInfo('transcription_socket_stopped', {'reason': reason});
    }
  }

  Future send(dynamic message) async {
    final List<int>? audioFrame = message is List<int> ? message : null;
    final connectedOnEntry = audioFrame != null && _socket.status == PureSocketStatus.connected;
    _socket.send(message);
    if (connectedOnEntry && _socket.status == PureSocketStatus.connected && deliversToOmi) {
      _binaryAudioBytesSent += audioFrame.length;
    }
    return;
  }

  /// S1 optional source unit. WebSocket ordering binds this control record to
  /// exactly the next binary frame; the server verifies its byte digest.
  void sendEvidenceFrame(WalFrame frame) {
    final root = frame.captureRoot;
    final ordinal = frame.sourceFramePosition;
    final epoch = frame.sourceClockEpoch;
    if (root == null || ordinal == null || epoch == null) {
      send(frame.payload);
      return;
    }
    if (_socket.status != PureSocketStatus.connected) return;
    final evidence = jsonEncode({
      'type': 'capture_evidence_frame',
      'version': 1,
      'capture_root': root,
      'clock_epoch': epoch,
      'source_frame': ordinal,
      if (frame.ringMark != null && WalSourcePositions.enabled) 'ring_mark': frame.ringMark,
      if (frame.micSampleStart != null && WalSourcePositions.enabled) ...{
        'mic_sample': frame.micSampleStart,
        'mic_epoch': frame.micEpoch
      },
      'byte_length': frame.payload.length,
    });
    final socket = _socket;
    if (socket is CompositeTranscriptionSocket) {
      socket.sendEvidenceAudioFrame(evidence, frame.payload);
    } else {
      socket.send(evidence);
      if (socket.status != PureSocketStatus.connected) return;
      socket.send(frame.payload);
    }
    if (_socket.status == PureSocketStatus.connected && deliversToOmi) {
      _binaryAudioBytesSent += frame.payload.length;
    }
  }

  /// Best-effort: a failed send never blocks the close.
  void _sendUserStopReason() {
    if (_socket.status != PureSocketStatus.connected) return;
    try {
      _socket.send(jsonEncode(const {'type': 'finalization_reason', 'reason': 'user_stop'}));
    } catch (e) {
      Logger.debug('finalization_reason send failed: $e');
    }
  }

  /// End barriers must resolve in the same turn, before more audio is sent.
  bool trySendControl(String message) {
    final socket = _socket;
    bool available() =>
        socket.status == PureSocketStatus.connected &&
        !(socket is CompositeTranscriptionSocket && socket.secondaryDegraded);
    if (!available()) return false;
    socket.send(message);
    return available();
  }

  Future sendText(String message) async {
    _socket.send(message);
    return;
  }

  Future requestFirstOnboardingQuestion() async {
    await sendText(jsonEncode({'type': 'start_onboarding'}));
  }

  void _sendClientState() {
    if (_socket.status != PureSocketStatus.connected) return;
    final state = ListenClientState.instance.value.toJson();
    if (!customSttMode && !onboardingMode) state['mobile_batch_capability_v1'] = true;
    _socket.send(jsonEncode(state));
  }

  void _attachClientState() {
    _detachClientState();
    final listener = _sendClientState;
    _clientStateListener = listener;
    ListenClientState.instance.addListener(listener);
    _sendClientState();
    _clientStateHeartbeat = Timer.periodic(const Duration(seconds: 60), (_) => _sendClientState());
  }

  void _detachClientState() {
    _clientStateHeartbeat?.cancel();
    _clientStateHeartbeat = null;
    final listener = _clientStateListener;
    if (listener != null) ListenClientState.instance.removeListener(listener);
    _clientStateListener = null;
  }

  @override
  void onClosed([int? closeCode]) {
    _liveRecording = null;
    _detachClientState();
    _listeners.forEach((k, v) {
      v.onClosed(closeCode);
    });
    DebugLogManager.logEvent('transcription_socket_closed', {'close_code': closeCode ?? -1});
  }

  @override
  void onError(Object err, StackTrace trace) {
    _listeners.forEach((k, v) {
      v.onError(err);
    });
    DebugLogManager.logError(err, trace, 'transcription_socket_error');
  }

  @override
  void onMessage(event) {
    // Decode json
    dynamic jsonEvent;
    try {
      jsonEvent = jsonDecode(event);
    } on FormatException {
      // The exception quotes the frame, which can be transcript text.
      DebugLogManager.logWarning('transcription_socket_parse_error', {if (event is String) 'length': event.length});
    }
    if (jsonEvent == null) {
      Logger.debug('transcription_socket_parse_error${event is String ? ' (length=${event.length})' : ''}');
      return;
    }

    // Transcript segments
    if (jsonEvent is List) {
      final segments = parseTranscriptSegments(_dropSecretSegments(jsonEvent));
      if (segments.isEmpty) {
        return;
      }
      _listeners.forEach((k, v) {
        v.onSegmentReceived(segments);
      });
      return;
    }

    // Message event
    if (jsonEvent is Map<String, dynamic> && jsonEvent.containsKey('type')) {
      final event = parseTranscriptEvent(jsonEvent);
      if (event == null) return;
      if (jsonEvent['type'] == 'audio_custody' || jsonEvent['type'] == 'capture_committed') {
        _dispatchCustodyReceipt(event);
        return;
      }
      if (event is ConversationSessionEvent) {
        if (event.inProgress) {
          _liveRecording = event;
        } else if (_liveRecording?.recordingId == event.recordingId &&
            _liveRecording?.clientSessionId == event.clientSessionId) {
          _liveRecording = null;
        }
      }
      _listeners.forEach((k, v) {
        v.onMessageEventReceived(event);
      });
      return;
    }

    // Key names and type only: the values can be transcript text.
    final shape = <String, Object?>{
      'type': jsonEvent.runtimeType.toString(),
      if (jsonEvent is Map) 'keys': jsonEvent.keys.map((k) => k.toString()).toList()..sort(),
    };
    Logger.debug('transcription_socket_unhandled_message: $shape');
    DebugLogManager.logInfo('transcription_socket_unhandled_message', shape);
  }

  void _dispatchCustodyReceipt(MessageEvent event) {
    final owner = _listenOwner?.ownerUid;
    if (!audioCustodyEnabled ||
        owner == null ||
        _stoppedIntentionally ||
        state != SocketServiceState.connected ||
        !hasCurrentListenOwner(SharedPreferencesUtil().uid)) {
      return;
    }
    final String? claimedRecordingId;
    switch (event) {
      case AudioCustodyEvent(owner: final receiptOwner, :final clientSessionId, :final recordingSessionId)
          when receiptOwner == owner:
        claimedRecordingId = clientSessionId ?? recordingSessionId;
      case CaptureCommittedEvent(channel: 'mono', :final audioCustody, :final recordingSessionId)
          when audioCustody == null || audioCustody.owner == owner:
        claimedRecordingId = audioCustody?.clientSessionId ?? recordingSessionId;
      default:
        return;
    }
    if (clientConversationId != null && claimedRecordingId != null && claimedRecordingId != clientConversationId) {
      return;
    }
    for (final listener in _listeners.values) {
      if (listener case ListenCustodyReceiptListener custodyListener) {
        custodyListener.onCustodyReceipt(this, event, owner: owner, recordingSessionId: clientConversationId);
      }
    }
  }

  List<dynamic> _dropSecretSegments(List<dynamic> segments) {
    final kept = <dynamic>[];
    final categories = <String>{};
    var droppedCount = 0;
    for (final segment in segments) {
      final text = segment is Map ? segment['text']?.toString() : null;
      if (text != null && HardSecretDetector.contains(text)) {
        categories.addAll(HardSecretDetector.categories(text));
        droppedCount += 1;
        continue;
      }
      kept.add(segment);
    }
    if (droppedCount > 0) {
      final sortedCategories = categories.toList()..sort();
      unawaited(
        DebugLogManager.logEvent('hard_secret_artifact_dropped', {
          'source': 'transcription_socket',
          'artifact_type': 'transcript_segment',
          'dropped_count': droppedCount,
          'categories': sortedCategories,
        }),
      );
    }
    return kept;
  }

  @override
  void onConnected() {
    _binaryAudioBytesSent = 0;
    _stoppedIntentionally = false;
    _attachClientState();
    if (state != SocketServiceState.connected) {
      _detachClientState();
      return;
    }
    _listeners.forEach((k, v) {
      v.onConnected();
    });
    DebugLogManager.logEvent('transcription_socket_connected', {
      'sample_rate': sampleRate,
      'codec': codec.toString(),
      'language': language,
      'include_speech_profile': includeSpeechProfile,
    });
  }
}

class TranscriptSocketServiceFactory {
  TranscriptSocketServiceFactory._();

  /// Codecs supported by custom STT providers
  static const List<BleAudioCodec> _customSttSupportedCodecs = [
    BleAudioCodec.pcm8,
    BleAudioCodec.pcm16,
    BleAudioCodec.opus,
    BleAudioCodec.opusFS320,
  ];

  /// Check if a codec is supported for custom STT
  static bool isCodecSupportedForCustomStt(BleAudioCodec codec) {
    return _customSttSupportedCodecs.contains(codec);
  }

  static bool shouldBlockUnsupportedCodecFallback(
    BleAudioCodec codec,
    CustomSttConfig? config, {
    bool allowanceOnDevice = false,
  }) {
    if (isCodecSupportedForCustomStt(codec)) return false;
    if (allowanceOnDevice) return true;
    if (config == null || !config.isEnabled) return false;
    return !config.sendRawAudioToOmi;
  }

  /// Create default Omi transcription service
  static TranscriptSegmentSocketService createDefault(
    int sampleRate,
    BleAudioCodec codec,
    String language, {
    bool includeSpeechProfile = true,
    String? source,
    String? sttConfigId,
    Geolocation? geolocation,
    String? clientConversationId,
    bool localPreview = false,
    ListenReconnect? reconnect,
    AuthSessionSnapshot? custodyOwner,
  }) {
    return TranscriptSegmentSocketService.create(
      sampleRate,
      codec,
      language,
      includeSpeechProfile: includeSpeechProfile,
      source: source,
      sttConfigId: sttConfigId ?? 'omi:default',
      geolocation: geolocation,
      clientConversationId: clientConversationId,
      localPreview: localPreview,
      reconnect: reconnect,
      custodyOwner: custodyOwner,
    );
  }

  /// Create speech profile transcription service
  static TranscriptSegmentSocketService createSpeechProfile(
    int sampleRate,
    BleAudioCodec codec,
    String language, {
    String? source,
  }) {
    return SpeechProfileTranscriptSegmentSocketService.create(sampleRate, codec, language, source: source);
  }

  /// Speech-profile (onboarding-question) socket transcribed on-device.
  ///
  /// Fallback for when the backend's streaming STT is unavailable. The
  /// question flow and progress only need *some* transcript to arrive, and the
  /// backend already accepts client-supplied `suggested_transcript` segments in
  /// custom-STT mode (routers/listen/receiver.py) and feeds them to the
  /// OnboardingHandler exactly like server-side STT output. Raw audio follows
  /// the same forwarding setting as the conversation composite (a local-only
  /// config keeps raw audio off the Omi socket; suggested transcripts still
  /// reach the backend and keep its session clock alive); the voice print
  /// itself is computed from the WAV the client uploads at finalize(), never
  /// from the transcript, so a locally transcribed session yields the same
  /// profile.
  static TranscriptSegmentSocketService createSpeechProfileOnDevice(
    int sampleRate,
    BleAudioCodec codec,
    String language,
    CustomSttConfig config, {
    String? source,
    bool speechProfileRedo = false,
  }) {
    final primarySocket = _createPollingSocket(sampleRate, codec, config);
    final secondaryService = SpeechProfileTranscriptSegmentSocketService.create(
      sampleRate,
      codec,
      language,
      source: source,
      customSttMode: true,
      onboardingMode: true,
      speechProfileRedo: speechProfileRedo,
    );
    final compositeSocket = CompositeTranscriptionSocket(
      primarySocket: primarySocket,
      secondarySocket: secondaryService.socket,
      sttProvider: config.provider.name,
      forwardRawAudioToSecondary: config.sendRawAudioToOmi,
    );
    return TranscriptSegmentSocketService.withSocket(
      sampleRate,
      codec,
      language,
      compositeSocket,
      source: source,
      customSttMode: true,
      sttConfigId: config.sttConfigId,
      onboardingMode: true,
      speechProfileRedo: speechProfileRedo,
    );
  }

  /// Main entry point: Create transcription service from CustomSttConfig
  /// Uses config.isLive to decide between streaming and polling sockets
  static TranscriptSegmentSocketService createFromCustomConfig(
    int sampleRate,
    BleAudioCodec codec,
    String language,
    CustomSttConfig config, {
    String? source,
    Geolocation? geolocation,
    String? clientConversationId,
  }) {
    if (!config.isEnabled) {
      return createDefault(
        sampleRate,
        codec,
        language,
        source: source,
        geolocation: geolocation,
        clientConversationId: clientConversationId,
      );
    }

    final sttConfigId = config.sttConfigId;
    final effectiveLang = config.effectiveLanguage;
    final effectiveModel = config.effectiveModel;
    Logger.debug(
      "[STTFactory] Creating socket: provider=${config.provider.name}, isLive=${config.isLive}, lang=$effectiveLang, model=$effectiveModel",
    );

    // Create primary socket based on isLive/isPolling
    final primarySocket = config.isLive
        ? _createStreamingSocket(sampleRate, codec, config)
        : _createPollingSocket(sampleRate, codec, config);

    // Wrap with composite service (primary STT + Omi backend)
    return _createCompositeService(
      sampleRate,
      codec,
      effectiveLang,
      primarySocket: primarySocket,
      source: source,
      geolocation: geolocation,
      sttConfigId: sttConfigId,
      sttProvider: config.provider.name,
      forwardRawAudioToSecondary: config.sendRawAudioToOmi,
      clientConversationId: clientConversationId,
    );
  }

  /// S19: synthesized freemium local mode is unnamed. User Custom STT keeps
  /// today's speech-profile request on the Omi secondary socket.
  static bool includeSpeechProfileForCustomSecondary(String? sttConfigId) {
    return sttConfigId != 'freemium:on-device';
  }

  /// Create streaming WebSocket for live STT
  static IPureSocket _createStreamingSocket(int sampleRate, BleAudioCodec codec, CustomSttConfig config) {
    final transcoder = AudioTranscoderFactory.createToRawPcm(sourceCodec: codec, sampleRate: sampleRate);

    // Special case: Gemini Live has unique protocol (setup message, base64 audio)
    if (config.provider == SttProvider.geminiLive) {
      return GeminiStreamingSttSocket(
        apiKey: config.apiKey ?? '',
        model:
            config.effectiveModel.isNotEmpty ? config.effectiveModel : 'gemini-2.5-flash-native-audio-preview-12-2025',
        language: config.effectiveLanguage,
        sampleRate: sampleRate,
        transcoder: transcoder,
      );
    }

    // Deepgram Live and other streaming providers
    final requestConfig = config.requestConfig;
    final url = requestConfig['url'] ?? config.effectiveUrl;
    final headers =
        requestConfig['headers'] != null ? Map<String, String>.from(requestConfig['headers']) : (config.headers ?? {});
    final params =
        requestConfig['params'] != null ? Map<String, String>.from(requestConfig['params']) : (config.params ?? {});

    // Build WebSocket URL with query params
    final wsUrl = _buildUrlWithParams(url, params);

    return PureStreamingSttSocket(
      config: StreamingSttConfig.schemaBased(
        wsUrl: wsUrl,
        schema: config.schema,
        headers: headers,
        transcoder: transcoder,
        serviceId: config.provider.name,
        sendKeepAlive: config.provider == SttProvider.deepgramLive,
        keepAliveInterval: const Duration(seconds: 8),
      ),
    );
  }

  /// Create polling HTTP socket for batch STT
  static IPureSocket _createPollingSocket(int sampleRate, BleAudioCodec codec, CustomSttConfig config) {
    final transcoder = AudioTranscoderFactory.createToWav(sourceCodec: codec, sampleRate: sampleRate);

    final requestConfig = config.requestConfig;
    final url = requestConfig['url'] ?? config.effectiveUrl;
    final headers =
        requestConfig['headers'] != null ? Map<String, String>.from(requestConfig['headers']) : (config.headers ?? {});
    final params =
        requestConfig['params'] != null ? Map<String, String>.from(requestConfig['params']) : (config.params ?? {});
    final audioFieldName = requestConfig['audio_field_name'] ?? config.audioFieldName ?? 'file';
    final requestType = config.effectiveRequestType;

    // Build URL with query params for raw_binary type
    final effectiveUrl = requestType == SttRequestType.rawBinary ? _buildUrlWithParams(url, params) : url;

    // Special handling for On-Device Whisper
    if (config.provider == SttProvider.onDeviceWhisper) {
      final usage = OnDeviceUsageTracker(
          route: config.identity == 'freemium:on-device' ? OnDeviceUsageRoute.allowance : OnDeviceUsageRoute.custom);
      // Use Native iOS Speech Recognition on iOS
      if (Platform.isIOS) {
        return PurePollingSocket(
          config: AudioPollingConfig(
            bufferDuration: const Duration(seconds: 5),
            minBufferSizeBytes: sampleRate * 2,
            serviceId: config.provider.name,
            transcoder: transcoder,
          ),
          sttProvider: OnDeviceAppleProvider(language: config.language ?? 'en'),
          onDeviceUsage: usage,
        );
      }

      if (config.url == null || config.url!.isEmpty) {
        throw ArgumentError("[STTFactory] OnDeviceWhisper selected but no model path provided.");
      }
      return PurePollingSocket(
        config: AudioPollingConfig(
          bufferDuration: const Duration(seconds: 5),
          minBufferSizeBytes: sampleRate * 2,
          serviceId: config.provider.name,
          transcoder: transcoder,
        ),
        sttProvider: OnDeviceWhisperProvider(modelPath: config.url ?? '', language: config.language ?? 'en'),
        onDeviceUsage: usage,
      );
    }

    return PurePollingSocket(
      config: AudioPollingConfig(
        bufferDuration: const Duration(seconds: 5),
        minBufferSizeBytes: sampleRate * 2,
        serviceId: config.provider.name,
        transcoder: transcoder,
      ),
      sttProvider: SchemaBasedSttProvider(
        apiUrl: effectiveUrl,
        schema: config.schema,
        defaultHeaders: headers,
        defaultFields: requestType == SttRequestType.rawBinary ? {} : params,
        audioFieldName: audioFieldName,
        requestType: requestType,
      ),
    );
  }

  /// Build URL with query parameters
  static String _buildUrlWithParams(String baseUrl, Map<String, String> params) {
    if (params.isEmpty) return baseUrl;
    final uri = Uri.tryParse(baseUrl);
    if (uri == null) {
      Logger.warning('[STTFactory] Invalid URL, cannot append params: $baseUrl');
      return baseUrl;
    }
    return uri.replace(queryParameters: {...uri.queryParameters, ...params}).toString();
  }

  /// Create composite service: primary STT socket + Omi backend for conversation processing
  static TranscriptSegmentSocketService _createCompositeService(
    int sampleRate,
    BleAudioCodec codec,
    String language, {
    required IPureSocket primarySocket,
    String? source,
    String? sttConfigId,
    String? sttProvider,
    required bool forwardRawAudioToSecondary,
    Geolocation? geolocation,
    String? clientConversationId,
  }) {
    final secondaryService = CustomSttTranscriptSegmentSocketService.create(
      sampleRate,
      codec,
      language,
      source: source,
      geolocation: geolocation,
      clientConversationId: clientConversationId,
      includeSpeechProfile: includeSpeechProfileForCustomSecondary(sttConfigId),
    );
    final compositeSocket = CompositeTranscriptionSocket(
      primarySocket: primarySocket,
      secondarySocket: secondaryService.socket,
      sttProvider: sttProvider,
      forwardRawAudioToSecondary: forwardRawAudioToSecondary,
      // Live custom STT keeps running through Omi socket outages; the capture
      // controller keeps WAL frames unsynced while degraded (deliversToOmi).
      keepPrimaryWhenSecondaryFails: true,
    );
    return TranscriptSegmentSocketService.withSocket(
      sampleRate,
      codec,
      language,
      compositeSocket,
      source: source,
      customSttMode: true,
      sttConfigId: sttConfigId,
      geolocation: geolocation,
      clientConversationId: clientConversationId,
    );
  }
}
