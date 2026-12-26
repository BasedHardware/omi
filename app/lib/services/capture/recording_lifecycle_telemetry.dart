import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/devices/connectors/limitless_realtime_health.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:uuid/uuid.dart';
import 'package:omi/utils/logger.dart';

typedef RecordingTelemetryEmitter = void Function(String eventName, Map<String, dynamic> properties);
typedef RecordingIdFactory = String Function();
typedef RecordingClock = DateTime Function();

/// Where a pendant audio start last stopped or waited. A closed set: the wire
/// names are the `failure_step` values on [RecordingLifecycleTelemetry.startFailedEvent].
enum RecordingStartStep {
  syncFenced('sync_fenced'),
  noDevice('no_device'),
  pendantSuspended('pendant_suspended'),
  pendantNotOwner('pendant_not_owner'),
  callActive('call_active'),
  noConnection('no_connection'),
  deviceChanged('device_changed'),
  captureMuted('capture_muted'),
  capturePolicyChanged('capture_policy_changed'),
  audioSubscribeFailed('audio_subscribe_failed'),

  /// The audio subscription is installed and no audio has been confirmed yet.
  awaitingAudio('awaiting_audio');

  const RecordingStartStep(this.wireName);
  final String wireName;
}

/// Owns the analytics identity and timing for one mobile capture session.
///
/// [RecordingLifecycleTelemetry.requestedEvent] is capture-session preparation.
/// It is minted before audio exists, including when a session rolls, so it is
/// not by itself the user-attempt funnel. `request_origin` records only proven
/// caller intent:
/// - `explicit_user` for a user start (`PhoneStartRequested`) or an explicit
///   Transcribe Later start (`PhoneBatchStartRequested(auto: false)`).
/// - `automatic_roll` when a batch-mode change rolls an in-progress phone session.
/// - `unknown` for device connect, handoff resume, offline fallback, and every
///   path that does not prove intent. Do not invent user intent.
///
/// Preparing a session mints the ID early enough to send it to `/v4/listen`,
/// but does not claim that recording started until the capture source confirms
/// it is producing audio.
class RecordingLifecycleTelemetry {
  RecordingLifecycleTelemetry({
    RecordingTelemetryEmitter? emitter,
    RecordingIdFactory? idFactory,
    RecordingClock? clock,
    int Function()? identityEpoch,
  })  : _emitter = emitter ?? _emitProductionEvent,
        _idFactory = idFactory ?? _defaultId,
        _clock = clock ?? DateTime.now,
        _identityEpoch = identityEpoch ?? (() => AnalyticsManager.identityEpoch);

  static const String requestedEvent = 'Recording Requested';
  static const String startedEvent = 'Recording Started';
  static const String completedEvent = 'Recording Completed';
  static const String startFailedEvent = 'Recording Start Failed';

  final RecordingTelemetryEmitter _emitter;
  final RecordingIdFactory _idFactory;
  final RecordingClock _clock;

  final int Function() _identityEpoch;
  int? _ownerEpoch;
  DateTime? _preparedAt;
  bool _audioObserved = false;
  bool _transcriptObserved = false;
  bool _customLiveEligible = false;
  bool _customLiveDetectionObserved = false;
  int _audioBytes = 0;
  int _socketBytes = 0;
  int _socketErrors = 0;
  int _connections = 0;
  RecordingStartStep? _startStep;

  /// Remembers where the pendant audio start for this recording stopped, so a
  /// later start failure names the step instead of failing silently. The last
  /// attempt wins. [recordingId] is the recording the attempt began under: an
  /// attempt that outlives it, or that began with none, writes nothing. The
  /// step carries no ids and never changes capture behavior.
  void noteStartStep(RecordingStartStep step, {required String? recordingId}) {
    if (recordingId == null || recordingId != _recordingId || _source?.startsWith('pendant') != true) return;
    _startStep = step;
  }

  /// Counts capture observations, never inferred loss or server persistence.
  void observeAudio(int bytes) {
    if (_recordingId == null || bytes <= 0) return;
    _audioBytes += bytes;
    if (_audioObserved) return;
    _audioObserved = true;
    _milestone('audio');
  }

  void observeSent(int bytes) {
    if (_recordingId != null && bytes > 0) _socketBytes += bytes;
  }

  void observeTranscript() {
    if (_recordingId == null || _transcriptObserved) return;
    _transcriptObserved = true;
    _milestone('transcript');
  }

  void observeSocketError() {
    if (_recordingId != null) _socketErrors++;
  }

  void observeConnected() {
    if (_recordingId != null) _connections++;
  }

  void _milestone(String stage) => _emit('Recording Observation', {
        'recording_id': _recordingId,
        'recording_source': _source,
        'stage': stage,
        'since_prepare_ms':
            _preparedAt == null ? 0 : (_clock().difference(_preparedAt!).inMilliseconds).clamp(0, 2147483647),
      });

  String? _recordingId;
  String? _source;
  DateTime? _startedAt;
  bool _startedEmitted = false;
  RecordingCompletionFacts? _lastCompletion;

  String? get recordingId => _recordingId;

  /// Facts for the live session, or the session that most recently completed.
  RecordingCompletionFacts? completionFacts() {
    if (_recordingId != null && _startedEmitted && _startedAt != null && _source != null) {
      return RecordingCompletionFacts(
        source: _source!,
        durationSeconds: _wholeSeconds(_startedAt!),
        transcriptObserved: _transcriptObserved,
      );
    }
    return _lastCompletion;
  }

  /// When this recording started capturing, or null before it has.
  DateTime? get startedAt => _startedAt;

  static String _defaultId() => const Uuid().v4();

  static void _emitProductionEvent(String eventName, Map<String, dynamic> properties) {
    AnalyticsManager().track(eventName, properties: properties);
  }

  String prepare({required String source, String requestOrigin = 'unknown'}) {
    if (_recordingId != null) return _recordingId!;
    _recordingId = _idFactory();
    _ownerEpoch = _identityEpoch();
    _preparedAt = _clock();
    _source = source;
    _emit(requestedEvent, {
      'recording_id': _recordingId,
      'recording_source': _source,
      'request_origin': _requestOrigin(requestOrigin),
    });
    return _recordingId!;
  }

  static String _requestOrigin(String origin) => switch (origin) {
        'explicit_user' || 'automatic_roll' || 'unknown' => origin,
        _ => 'unknown',
      };

  void subscriptionFailed() => _emit('Recording Subscription Failed', {
        'recording_id': _recordingId,
        'recording_source': _source,
      });

  /// Identity continuity only; this observation proves no audio gap recovery.
  void reconnectOutcome(String outcome) => _milestone(outcome);

  void observeCustomLiveAudioEligibility() {
    if (_recordingId == null || _customLiveEligible) return;
    _customLiveEligible = true;
    _milestone('custom_live_audio_detection_eligible');
  }

  void observeCustomLiveAudioDetection({required bool enabled}) {
    if (_recordingId == null || _customLiveDetectionObserved) return;
    _customLiveDetectionObserved = true;
    _milestone(enabled ? 'custom_live_audio_detection_enabled' : 'custom_live_audio_detection_disabled');
  }

  void observeCustomLiveAudioStall(LimitlessRealtimeHealthOutcome outcome) =>
      _milestone('custom_live_audio_stall_${outcome.name}');

  /// The pendant stores sound that does not reach the phone, and asking for it again did not help.
  void pendantAudioMissing() => _milestone('pendant_audio_missing');

  void captureGap({required String reason, required String phase}) => _emit('Capture Gap Detected', {
        'recording_id': _recordingId,
        'recording_source': _source,
        'reason': reason,
        'phase': phase,
      });

  bool markStarted({String? evidence}) {
    if (_recordingId == null || _source == null || _startedEmitted) return false;
    _startedAt = _clock();
    _startedEmitted = true;
    _emit(startedEvent, {
      if (evidence != null) 'capture_evidence': evidence,
      'recording_id': _recordingId,
      'recording_source': _source,
    });
    return true;
  }

  bool complete({String reason = 'user_stopped'}) {
    if (_recordingId == null) return false;
    if (!_startedEmitted) {
      // Undo before the mic reported running is the reader's choice, not a broken pipeline.
      reason == 'user_discarded' ? _clear() : failStart(failureClass: 'pipeline_closed');
      return false;
    }
    if (_startedAt != null && _source != null) {
      _lastCompletion = RecordingCompletionFacts(
        source: _source!,
        durationSeconds: _wholeSeconds(_startedAt!),
        transcriptObserved: _transcriptObserved,
      );
      _emit(completedEvent, {
        'recording_id': _recordingId,
        'recording_source': _source,
        'duration_seconds': _durationSeconds(_startedAt!),
        'reason': _normalizeReason(reason),
        'audio_observed': _audioObserved,
        'audio_observation_coverage':
            _source?.startsWith('phone_mic_batch') == true ? 'native_batch_unavailable' : 'dart_ingress',
        'transcript_observed': _transcriptObserved,
        'audio_bytes_observed': _audioBytes,
        'socket_bytes_submitted': _socketBytes,
        'socket_error_count': _socketErrors,
        'socket_connection_count': _connections,
      });
    }
    _clear();
    return true;
  }

  void failStart({required String failureClass}) {
    Logger.debug(
      '[Capture] start failed: failure_class=$failureClass source=$_source '
      'prepared=${_recordingId != null} started=$_startedEmitted '
      'audio_observed=$_audioObserved audio_bytes=$_audioBytes connections=$_connections',
    );
    if (_recordingId == null) return;
    if (_startedEmitted) {
      complete(reason: 'pipeline_closed');
      return;
    }
    // A recording muted on purpose never produces audio; ending it is not a failure.
    if (_startStep == RecordingStartStep.captureMuted) return _clear();
    _emit(startFailedEvent, {
      'recording_id': _recordingId,
      'recording_source': _source,
      'failure_class': _normalizeFailureClass(failureClass),
      if (_startStep != null) 'failure_step': _startStep!.wireName,
    });
    _clear();
  }

  double _durationSeconds(DateTime startedAt) {
    final milliseconds = _clock().difference(startedAt).inMilliseconds;
    return (milliseconds < 0 ? 0 : milliseconds) / 1000.0;
  }

  int _wholeSeconds(DateTime startedAt) {
    final seconds = _durationSeconds(startedAt).round();
    if (seconds < 0) return 0;
    return seconds;
  }

  void _emit(String eventName, Map<String, dynamic> properties) {
    if (_ownerEpoch != _identityEpoch()) return;
    try {
      _emitter(eventName, properties);
    } catch (_) {
      // Analytics must never change capture behavior.
    }
  }

  void _clear() {
    _recordingId = null;
    _ownerEpoch = null;
    _preparedAt = null;
    _audioObserved = false;
    _transcriptObserved = false;
    _customLiveEligible = false;
    _customLiveDetectionObserved = false;
    _audioBytes = 0;
    _socketBytes = 0;
    _socketErrors = 0;
    _connections = 0;
    _startStep = null;
    _source = null;
    _startedAt = null;
    _startedEmitted = false;
  }

  static String _normalizeReason(String reason) => switch (reason) {
        'user_stopped' ||
        'user_discarded' ||
        'custody_unconfirmed' ||
        'operator_disabled' ||
        'capture_interrupted' ||
        'interrupted' ||
        'call' ||
        'device_disconnected' ||
        'mode_changed' ||
        'pipeline_closed' =>
          reason,
        _ => 'unknown',
      };

  static String _normalizeFailureClass(String failureClass) => switch (failureClass) {
        'permission_denied' ||
        'capture_unavailable' ||
        'pipeline_unavailable' ||
        'pipeline_closed' ||
        'unknown' =>
          failureClass,
        _ => 'unknown',
      };
}
