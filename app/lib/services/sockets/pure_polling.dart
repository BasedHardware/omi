import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:clock/clock.dart';
import 'package:omi/models/stt_result.dart';
import 'package:omi/services/on_device/on_device_usage.dart';
import 'package:omi/services/sockets/local_stt_failure.dart';
import 'package:omi/services/custom_stt_log_service.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/utils/audio/audio_transcoder.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/logger.dart';

enum PurePollingStatus { notConnected, connecting, connected, disconnected }

class AudioPollingConfig {
  final Duration bufferDuration;
  final int minBufferSizeBytes;
  final String? serviceId;
  final IAudioTranscoder? transcoder;
  // Ceiling on how much unflushed audio we hold in memory
  // while the custom STT endpoint is unreachable. ~10 minutes of 16kHz/16-bit
  // mono PCM (32000 B/s); oldest frames are dropped past this to keep memory
  // bounded during a long outage instead of buffering forever.
  final int maxBufferBytes;
  // Most audio one request carries. A backlog kept through an outage drains oldest first in
  // requests of this size, instead of as one upload past the provider's size limit.
  final Duration maxRequestAudio;
  // How long stop() waits, in all, for the provider to answer for the last words.
  static const defaultStopDrainLimit = Duration(seconds: 15);
  final Duration stopDrainLimit;

  const AudioPollingConfig({
    this.bufferDuration = const Duration(seconds: 3),
    this.minBufferSizeBytes = 8000,
    this.serviceId,
    this.transcoder,
    this.maxBufferBytes = 19200000,
    this.maxRequestAudio = const Duration(seconds: 60),
    this.stopDrainLimit = defaultStopDrainLimit,
  });
}

/// Why a polling socket is buffering, as the recording screen names it.
enum SttBufferingReason {
  /// The endpoint did not answer, or answered with a server error. Audio is kept and retried.
  unreachable,

  /// The endpoint said the key or address is wrong (401, 402, 403, 404). Audio is kept.
  checkKey,

  /// The provider refused a piece of audio, which is not sent again.
  refused,

  /// The phone is too warm to transcribe on device right now. Audio is kept.
  phoneWarm,
}

/// What polling does with the audio of a failed provider call.
enum SttFailureKind {
  /// Send the same audio again later: a server error, a rate limit, a phone too hot to decode.
  retryable,

  /// The endpoint or its credentials are wrong (401, 402, 403, 404). The audio is kept and the
  /// endpoint is asked again only once per [PurePollingSocket.maxRetryBackoff].
  needsAttention,

  /// The provider refused this audio, or answered 200 with a body the schema cannot read. The
  /// audio is never sent again: a second copy of a billed or malformed request helps nobody.
  rejected,
}

/// A provider failure polling can act on. Carries no response body and no transcript text.
class SttProviderFailure implements Exception {
  const SttProviderFailure(this.kind, this.reason, {this.statusCode, this.retryAfter});

  /// Classifies an HTTP status that is not a success. [retryAfterHeader] is the Retry-After value.
  factory SttProviderFailure.fromStatus(int statusCode, {String? retryAfterHeader}) {
    final seconds = int.tryParse(retryAfterHeader?.trim() ?? '');
    final retryAfter = seconds != null && seconds > 0 ? Duration(seconds: seconds) : null;
    final kind = switch (statusCode) {
      401 || 402 || 403 || 404 => SttFailureKind.needsAttention,
      408 || 425 || 429 => SttFailureKind.retryable,
      >= 500 => SttFailureKind.retryable,
      _ => SttFailureKind.rejected,
    };
    return SttProviderFailure(kind, 'http_$statusCode', statusCode: statusCode, retryAfter: retryAfter);
  }

  /// [reason] of an on-device decode deferred because the phone is hot.
  static const phoneHotReason = 'phone_hot';

  final SttFailureKind kind;
  final String reason;
  final int? statusCode;
  final Duration? retryAfter;

  @override
  String toString() => 'Transcription request failed ($reason, ${kind.name})';
}

/// The reason the recording screen shows for [failure]. Anything not classified (a network error,
/// a timeout) reads as unreachable.
SttBufferingReason bufferingReasonFor(SttProviderFailure? failure) {
  if (failure == null) return SttBufferingReason.unreachable;
  if (failure.reason == SttProviderFailure.phoneHotReason) return SttBufferingReason.phoneWarm;
  return switch (failure.kind) {
    SttFailureKind.needsAttention => SttBufferingReason.checkKey,
    SttFailureKind.rejected => SttBufferingReason.refused,
    SttFailureKind.retryable => SttBufferingReason.unreachable,
  };
}

abstract class ISttProvider {
  Future<SttTranscriptionResult?> transcribe(Uint8List audioData, {double audioOffsetSeconds = 0});

  void dispose();
}

class PurePollingSocket implements IPureSocket {
  Timer? _bufferFlushTimer;

  final AudioPollingConfig config;
  final ISttProvider sttProvider;
  final OnDeviceUsageTracker? onDeviceUsage;

  PurePollingStatus _status = PurePollingStatus.notConnected;
  PurePollingStatus get pollingStatus => _status;

  @override
  PureSocketStatus get status {
    switch (_status) {
      case PurePollingStatus.notConnected:
        return PureSocketStatus.notConnected;
      case PurePollingStatus.connecting:
        return PureSocketStatus.connecting;
      case PurePollingStatus.connected:
        return PureSocketStatus.connected;
      case PurePollingStatus.disconnected:
        return PureSocketStatus.disconnected;
    }
  }

  IPureSocketListener? _listener;

  @override
  void setListener(IPureSocketListener listener) {
    _listener = listener;
  }

  final List<Uint8List> _audioFrames = [];
  // The request that is out, if any. One at a time.
  Future<bool>? _running;
  bool _stopping = false;
  bool _incomplete = false;
  bool get transcriptIncomplete => _incomplete;
  LocalSttFailure? localFailure;
  DateTime? _nextRecoveryProbe;
  int _connectionGeneration = 0;
  double _audioOffsetSeconds = 0;

  // Local buffering state, exposed so the recording UI can
  // show "offline, buffering" instead of silently sitting on "Listening"
  // while transcribe() keeps failing. Set on the first failed flush after a
  // success, cleared on the next successful one.
  DateTime? _bufferingSince;
  int _consecutiveFailures = 0;

  /// Longest wait between two attempts while the provider keeps failing.
  static const maxRetryBackoff = Duration(seconds: 60);

  // Timer flushes wait until this passes after a failure. flushNow() and disconnect() do not.
  DateTime? _nextAttemptAt;
  final DateTime Function() _now;

  SttBufferingReason _bufferingReason = SttBufferingReason.unreachable;

  DateTime? get bufferingSince => _bufferingSince;

  /// Why the latest attempt failed, while [isBuffering]; null otherwise.
  SttBufferingReason? get bufferingReason => _bufferingSince == null ? null : _bufferingReason;
  int get consecutiveFailures => _consecutiveFailures;
  bool get isBuffering => _bufferingSince != null;
  int get bufferedBytes => _totalBufferBytes;

  PurePollingSocket({required this.config, required this.sttProvider, this.onDeviceUsage, DateTime Function()? now})
      : _now = now ?? DateTime.now;

  @override
  Future<bool> connect() async {
    if (_status == PurePollingStatus.connecting || _status == PurePollingStatus.connected) {
      return false;
    }

    final serviceId = config.serviceId ?? 'Polling';
    CustomSttLogService.instance.info(serviceId, 'Connecting...');
    _status = PurePollingStatus.connecting;
    _incomplete = false;
    _stopping = false;
    _nextAttemptAt = null; // A reconnect is a fresh start for the provider too.

    try {
      _status = PurePollingStatus.connected;
      CustomSttLogService.instance.info(serviceId, 'Connected');
      DebugLogManager.logEvent('polling_socket_connected', {
        'service_id': serviceId,
        'buffer_duration_ms': config.bufferDuration.inMilliseconds,
        'min_buffer_bytes': config.minBufferSizeBytes,
      });
      onConnected();

      _startBufferFlushTimer();
      return true;
    } catch (e) {
      CustomSttLogService.instance.error(serviceId, 'Connection error: $e');
      DebugLogManager.logWarning('polling_socket_connect_error', {'service_id': serviceId, 'error': e.toString()});
      _status = PurePollingStatus.notConnected;
      return false;
    }
  }

  void _startBufferFlushTimer() {
    _bufferFlushTimer?.cancel();
    _bufferFlushTimer = Timer.periodic(config.bufferDuration, (_) {
      _flushBuffer();
    });
  }

  void setAudioOffset(double offsetSeconds) {
    _audioOffsetSeconds = offsetSeconds;
  }

  double get audioOffset => _audioOffsetSeconds;

  // The request that last failed, kept exactly as it was sent. A retry sends these bytes again
  // instead of transcoding the frames a second time: an Opus decoder's state has moved past them,
  // so a second decode would not produce the same audio. Counted in the buffer; turned back into
  // plain frames only when the buffer is over its cap and the oldest audio has to go.
  ({List<Uint8List> frames, Uint8List audio})? _retry;

  // Bytes in [_audioFrames], kept as a running total: send() checks the cap on every frame.
  int _frameBytes = 0;

  int get _totalBufferBytes => _frameBytes + (_retry?.frames.fold<int>(0, (sum, frame) => sum + frame.length) ?? 0);

  /// Sends the oldest buffered audio once. Returns true only when the provider accepted it.
  /// [force] skips the wait a failure set; the timer never forces. [last] says no more audio is
  /// coming, so a piece too small to be worth a request of its own goes out too.
  Future<bool> _flushBuffer({bool force = false, bool last = false}) async {
    if ((_audioFrames.isEmpty && _retry == null) || _status != PurePollingStatus.connected || _running != null) {
      return false;
    }

    if (_totalBufferBytes < config.minBufferSizeBytes && !(last && _tailIsAudible)) return false;

    final nextAttemptAt = _nextAttemptAt;
    if (!force && nextAttemptAt != null && _now().isBefore(nextAttemptAt)) return false;

    return _running = _sendOldest().whenComplete(() => _running = null);
  }

  /// Providers refuse audio shorter than a tenth of a second. Formats with no source clock are sent.
  bool get _tailIsAudible {
    if (_retry != null) return true;
    final seconds = _sourceSeconds(_audioFrames);
    return seconds == 0 || seconds >= 0.1;
  }

  Future<bool> _sendOldest() async {
    if (localFailure != null) {
      if (!localFailure!.canProbeRecovery || sttProvider is! RecoverableLocalSttProvider) return false;
      if (_nextRecoveryProbe != null && DateTime.now().isBefore(_nextRecoveryProbe!)) return false;
      final recoveryGeneration = _connectionGeneration;
      try {
        _nextRecoveryProbe = DateTime.now().add(const Duration(seconds: 30));
        if (!await (sttProvider as RecoverableLocalSttProvider).isReadyToRetry()) return false;
        if (recoveryGeneration != _connectionGeneration || _status != PurePollingStatus.connected) return false;
        localFailure = null;
        onConnected();
      } catch (_) {
        return false;
      }
    }
    final generation = _connectionGeneration;

    final retry = _retry;
    _retry = null;
    final frames = retry?.frames ?? _takeRequestFrames();

    Uint8List audioData;

    if (retry != null) {
      audioData = retry.audio;
    } else if (config.transcoder != null) {
      try {
        audioData = config.transcoder!.transcodeFrames(frames);
      } catch (e, trace) {
        _incomplete = true;
        Logger.debug("[Polling] Transcoding error: $e");
        onError(e, trace);
        return false;
      }
    } else {
      final totalLength = frames.fold<int>(0, (sum, frame) => sum + frame.length);
      audioData = Uint8List(totalLength);
      int offset = 0;
      for (final frame in frames) {
        audioData.setRange(offset, offset + frame.length, frame);
        offset += frame.length;
      }
    }

    final serviceId = config.serviceId ?? 'Polling';
    final audioStartSeconds = _audioOffsetSeconds;
    try {
      // Providers own deadlines and resource cleanup. Timing out only this
      // Future would release the processing flag while recognition is still
      // running, allowing the next flush to submit the same audio again.
      final result = await sttProvider.transcribe(audioData, audioOffsetSeconds: audioStartSeconds);
      if (generation != _connectionGeneration) return false;
      _bufferingSince = null;
      _consecutiveFailures = 0;
      _nextAttemptAt = null;
      // send() trims newer audio past the cap while a slow request is out; that skipped time stays.
      final trimmedSeconds = _audioOffsetSeconds - audioStartSeconds;
      // The next request starts where this one's audio ended, silence included. Providers that
      // report no end time are moved by the source duration actually sent: the last segment's end
      // would place everything after a quiet stretch too early, more so now that a backlog is
      // split into several requests. Formats with no source clock keep the segment-end fallback.
      final sentSeconds = _sourceSeconds(frames);
      if (result?.audioEndSeconds != null) {
        _audioOffsetSeconds = result!.audioEndSeconds! + trimmedSeconds;
      } else if (sentSeconds > 0) {
        _audioOffsetSeconds = audioStartSeconds + sentSeconds + trimmedSeconds;
      }
      if (result != null && result.isNotEmpty) {
        if (result.segments.isNotEmpty && result.audioEndSeconds == null && sentSeconds == 0) {
          _audioOffsetSeconds = result.segments.last.end;
        }
        final segmentsJson =
            result.segments.where((s) => s.text.trim().isNotEmpty).map((s) => s.toTranscriptSegmentJson()).toList();
        if (segmentsJson.isNotEmpty) {
          onMessage(jsonEncode(segmentsJson));
          final audioMs = (((result.audioEndSeconds ?? result.segments.last.end) - audioStartSeconds) * 1000).round();
          onDeviceUsage?.record(audioMs: audioMs, segmentCount: segmentsJson.length);
        }
      }
      return true;
    } catch (e, trace) {
      if (generation != _connectionGeneration) return false;
      CustomSttLogService.instance.error(serviceId, 'Transcription error: $e');
      DebugLogManager.logError(e, trace, 'polling_socket_transcription_error', {'service_id': serviceId});
      _consecutiveFailures++;
      _bufferingSince ??= _now();
      final failure = e is SttProviderFailure ? e : null;
      _bufferingReason = bufferingReasonFor(failure);
      if (failure?.kind == SttFailureKind.rejected) {
        _dropRejectedFrames(frames, failure!);
      } else if (_audioOffsetSeconds != audioStartSeconds) {
        // The cap already dropped newer audio while this request was out, so this older audio
        // goes too: kept, it would be sent again with a start time past the dropped stretch.
        _dropOverCapRequest(frames);
      } else {
        _retry = (frames: frames, audio: audioData);
        _trimToCap();
      }
      if (e is LocalSttFailure) {
        localFailure = e;
        _nextRecoveryProbe = DateTime.now().add(const Duration(seconds: 30));
        onError(e, trace); // Local setup is actionable, not a disconnect.
      } else {
        _nextAttemptAt = _now().add(_retryDelay(failure));
      }
      // Do NOT call onError()/propagate this as a fatal
      // socket error here. sttProvider.transcribe() already retries
      // transient failures internally; a failure this far up means the STT
      // endpoint is genuinely unreachable right now. The old behavior
      // reported this as a fatal error, which CompositeTranscriptionSocket
      // treated as "tear down both sockets" — killing the healthy
      // raw-audio/secondary channel too and forcing a full reconnect every
      // time custom STT hiccuped. Instead: keep the frames buffered above
      // (capped by maxBufferBytes) and let the next timer tick retry, so a
      // transient outage is invisible and a real one just keeps buffering
      // until the endpoint comes back.
      return false;
    }
  }

  /// Removes the oldest frames, up to [AudioPollingConfig.maxRequestAudio], for one request.
  /// Formats without a source clock report zero seconds and go out whole, as before.
  List<Uint8List> _takeRequestFrames() {
    final transcoder = config.transcoder ?? PassThroughTranscoder();
    final limit = config.maxRequestAudio.inMicroseconds / Duration.microsecondsPerSecond;
    var seconds = 0.0;
    var count = 0;
    while (count < _audioFrames.length && (count == 0 || seconds < limit)) {
      seconds += transcoder.sourceSeconds(_audioFrames[count]);
      count++;
    }
    // A remainder too small to be sent on its own rides with this request. Left behind, the last
    // flush of a disconnect would skip it and stop() would discard it.
    var restBytes = 0;
    for (var i = count; i < _audioFrames.length && restBytes < config.minBufferSizeBytes; i++) {
      restBytes += _audioFrames[i].length;
    }
    if (restBytes < config.minBufferSizeBytes) count = _audioFrames.length;
    final frames = _audioFrames.sublist(0, count);
    _audioFrames.removeRange(0, count);
    _frameBytes -= frames.fold<int>(0, (sum, frame) => sum + frame.length);
    return frames;
  }

  double _sourceSeconds(List<Uint8List> frames) {
    final transcoder = config.transcoder ?? PassThroughTranscoder();
    var seconds = 0.0;
    for (final frame in frames) {
      seconds += transcoder.sourceSeconds(frame);
    }
    return seconds;
  }

  /// Wait before the next timer attempt: one flush interval after the first failure, doubling to
  /// [maxRetryBackoff]. A wrong endpoint or key waits the maximum at once. A Retry-After is
  /// honoured up to the same maximum.
  Duration _retryDelay(SttProviderFailure? failure) {
    if (failure?.kind == SttFailureKind.needsAttention) return maxRetryBackoff;
    final doublings = (_consecutiveFailures - 1).clamp(0, 6);
    var delay = config.bufferDuration * (1 << doublings);
    final retryAfter = failure?.retryAfter;
    if (retryAfter != null && retryAfter > delay) delay = retryAfter;
    return delay > maxRetryBackoff ? maxRetryBackoff : delay;
  }

  /// Audio the provider refused is not sent again. The timeline still moves past it so the next
  /// chunk keeps its true start time.
  void _dropRejectedFrames(List<Uint8List> frames, SttProviderFailure failure) {
    _incomplete = true;
    final droppedBytes = frames.fold<int>(0, (sum, frame) => sum + frame.length);
    _audioOffsetSeconds += _sourceSeconds(frames);
    final serviceId = config.serviceId ?? 'Polling';
    CustomSttLogService.instance.warning(
      serviceId,
      'Provider refused this audio (${failure.reason}); dropped $droppedBytes bytes without sending them again',
    );
    DebugLogManager.logWarning('polling_socket_rejected_audio', {
      'service_id': serviceId,
      'reason': failure.reason,
      'dropped_bytes': droppedBytes,
    });
  }

  /// Trims the oldest audio once the buffer, the kept retry included, exceeds
  /// [AudioPollingConfig.maxBufferBytes]. The retry is the oldest audio held, so it goes back to
  /// the front of the frames first and is trimmed frame by frame like the rest.
  void _dropOverCapRequest(List<Uint8List> frames) {
    _audioOffsetSeconds += _sourceSeconds(frames);
    _logBufferOverflow(frames.fold<int>(0, (sum, frame) => sum + frame.length));
  }

  void _trimToCap() {
    if (_totalBufferBytes <= config.maxBufferBytes) return;
    final retry = _retry;
    if (retry != null) {
      _audioFrames.insertAll(0, retry.frames);
      _frameBytes += retry.frames.fold<int>(0, (sum, frame) => sum + frame.length);
      _retry = null;
    }

    var droppedBytes = 0;
    while (_totalBufferBytes > config.maxBufferBytes && _audioFrames.isNotEmpty) {
      final dropped = _audioFrames.removeAt(0);
      _frameBytes -= dropped.length;
      droppedBytes += dropped.length;
      _audioOffsetSeconds += (config.transcoder ?? PassThroughTranscoder()).sourceSeconds(dropped);
    }
    _logBufferOverflow(droppedBytes);
  }

  void _logBufferOverflow(int droppedBytes) {
    if (droppedBytes <= 0) return;
    final serviceId = config.serviceId ?? 'Polling';
    CustomSttLogService.instance.warning(
      serviceId,
      'Buffer cap exceeded while transcription was behind, dropped $droppedBytes bytes of oldest audio',
    );
    _incomplete = true;
    DebugLogManager.logWarning('polling_socket_buffer_overflow', {
      'service_id': serviceId,
      'dropped_bytes': droppedBytes,
    });
  }

  @override
  Future disconnect() => _drainAndClose(joinRunning: false);

  /// One last attempt for what is buffered, a bounded request at a time, stopping at a failure.
  /// [joinRunning] first lets the request that is out finish: it holds words said just before Stop.
  /// The whole wait shares one [AudioPollingConfig.stopDrainLimit]; closing drops any later answer.
  Future<void> _drainAndClose({required bool joinRunning, DateTime? deadline}) async {
    _bufferFlushTimer?.cancel();
    final limit = deadline?.difference(clock.now()) ?? config.stopDrainLimit;
    var expired = limit <= Duration.zero;
    Future<void> drain() async {
      if (joinRunning) await _running;
      while (!expired &&
          (deadline == null || clock.now().isBefore(deadline)) &&
          await _flushBuffer(force: true, last: true)) {}
    }

    if (!expired) await drain().timeout(limit, onTimeout: () => expired = true);
    onDeviceUsage?.flush();

    _connectionGeneration++;
    _status = PurePollingStatus.disconnected;
    CustomSttLogService.instance.info(config.serviceId ?? 'Polling', 'Disconnected');
    onClosed();
  }

  @override
  Future stop({DateTime? deadline}) async {
    DebugLogManager.logEvent('polling_socket_stopping', {'service_id': config.serviceId ?? 'Polling'});
    _stopping = true;
    final ownLimit = clock.now().add(config.stopDrainLimit);
    await _drainAndClose(
        joinRunning: true, deadline: deadline != null && deadline.isBefore(ownLimit) ? deadline : ownLimit);
    if (_running != null || _retry != null || (_audioFrames.isNotEmpty && _tailIsAudible)) _incomplete = true;
    _audioFrames.clear();
    _frameBytes = 0;
    _retry = null;
    _audioOffsetSeconds = 0;
    sttProvider.dispose();
  }

  @override
  void onClosed([int? closeCode]) {
    _status = PurePollingStatus.disconnected;
    CustomSttLogService.instance.info(config.serviceId ?? 'Polling', 'Closed');
    DebugLogManager.logEvent('polling_socket_closed', {
      'service_id': config.serviceId ?? 'Polling',
      'close_code': closeCode ?? -1,
    });
    _listener?.onClosed(closeCode);
  }

  @override
  void onError(Object err, StackTrace trace) {
    CustomSttLogService.instance.error(config.serviceId ?? 'Polling', 'Error: $err');
    DebugLogManager.logError(err, trace, 'polling_socket_error', {'service_id': config.serviceId ?? 'Polling'});
    _listener?.onError(err, trace);
  }

  @override
  void onMessage(dynamic message) {
    _listener?.onMessage(message);
  }

  @override
  void onConnected() {
    _listener?.onConnected();
  }

  @override
  void send(dynamic message) {
    if (_stopping) return;
    if (message is Uint8List) {
      _audioFrames.add(message);
      _frameBytes += message.length;
      _trimToCap();
    } else if (message is List<int>) {
      _audioFrames.add(Uint8List.fromList(message));
      _frameBytes += message.length;
      _trimToCap();
    } else {
      Logger.debug("[Polling] Unsupported message type: ${message.runtimeType}");
    }
  }

  Future<void> retryLocalTranscription() async {
    _nextRecoveryProbe = null;
    if (localFailure?.canProbeRecovery == false) localFailure = null;
    // The kept request first, as it was sent, then what was captured while transcription was paused.
    while (await _flushBuffer(force: true)) {}
  }

  Future<void> flushNow() async {
    await _flushBuffer(force: true);
  }
}
