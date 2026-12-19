import 'package:omi/services/sockets/local_stt_failure.dart';
import 'dart:async';
import 'dart:collection';
import 'dart:convert';

import 'package:clock/clock.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/custom_stt_log_service.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/hard_secret_detector.dart';
import 'package:omi/utils/logger.dart';

const customLiveCaptureFixEnabled = bool.fromEnvironment('OMI_CUSTOM_LIVE_CAPTURE_FIX', defaultValue: true);

class CompositeTranscriptionSocket implements IPureSocket {
  final IPureSocket primarySocket;
  final IPureSocket secondarySocket;

  final String? suggestedTranscriptType;
  final String? sttProvider;
  final bool forwardRawAudioToSecondary;

  /// When true, a secondary (Omi backend) socket that fails to connect, closes
  /// or errors no longer tears down the primary (custom STT) socket. The
  /// composite stays connected on the primary, retries the secondary in the
  /// background with backoff, and reports [secondaryDegraded] meanwhile.
  ///
  /// While degraded, nothing reaches Omi: raw audio and suggested transcripts
  /// for that window are not sent. Callers that mark audio as synced on send
  /// must check [secondaryDegraded] so the durable copy is kept for later sync.
  final bool keepPrimaryWhenSecondaryFails;
  final Duration secondaryRetryInitialDelay;
  final Duration secondaryRetryMaxDelay;

  PureSocketStatus _status = PureSocketStatus.notConnected;
  IPureSocketListener? _listener;

  late final _PrimarySocketListener _primaryListener;
  late final _SecondarySocketListener _secondaryListener;

  bool _secondaryDegraded = false;
  Timer? _secondaryRetryTimer;
  late Duration _nextSecondaryRetryDelay;
  int _secondaryRetryAttempts = 0;
  bool _secondaryRetryInFlight = false;

  /// Suggested transcript messages held while Omi reconnects when the user
  /// opted out of sending raw audio to Omi.
  final Queue<String> _pendingSuggestedTranscripts = Queue<String>();
  int _pendingSuggestedTranscriptCharacters = 0;

  /// Bound transcript-only buffering during a long backend outage (about
  /// 8 MiB in UTF-16); raw audio is never stored in this queue.
  static const int _maxPendingSuggestedTranscriptCharacters = 4 * 1024 * 1024;

  /// Bumped whenever degraded state is cleared (connect, stop, disconnect,
  /// primary teardown, restore). A background retry that started in an older
  /// epoch must not act on the current one when its connect finally returns.
  int _degradedEpoch = 0;

  /// True while the composite is connected on the primary only (see
  /// [keepPrimaryWhenSecondaryFails]).
  bool get secondaryDegraded => _secondaryDegraded;

  CompositeTranscriptionSocket({
    required this.primarySocket,
    required this.secondarySocket,
    this.suggestedTranscriptType = 'suggested_transcript',
    this.sttProvider,
    this.forwardRawAudioToSecondary = true,
    this.keepPrimaryWhenSecondaryFails = false,
    this.secondaryRetryInitialDelay = const Duration(seconds: 5),
    this.secondaryRetryMaxDelay = const Duration(seconds: 60),
  }) {
    _nextSecondaryRetryDelay = secondaryRetryInitialDelay;
    _primaryListener = _PrimarySocketListener(this);
    _secondaryListener = _SecondarySocketListener(this);

    primarySocket.setListener(_primaryListener);
    secondarySocket.setListener(_secondaryListener);
  }

  @override
  PureSocketStatus get status => _status;

  @override
  void setListener(IPureSocketListener listener) {
    _listener = listener;
  }

  @override
  Future<bool> connect() async {
    if (_status == PureSocketStatus.connecting || _status == PureSocketStatus.connected) {
      return false;
    }

    CustomSttLogService.instance.info('Composite', 'Connecting both sockets...');
    _status = PureSocketStatus.connecting;
    _clearPendingSuggestedTranscripts();
    // A reused composite must not carry degraded state (or a stale retry
    // timer) from a previous session.
    _clearDegraded();

    final List<bool> results;
    try {
      results = await Future.wait([primarySocket.connect(), secondarySocket.connect()]);
    } catch (error, trace) {
      final primaryOk = primarySocket.status == PureSocketStatus.connected;
      final secondaryOk = secondarySocket.status == PureSocketStatus.connected;

      if (primaryOk && secondaryOk) {
        _status = PureSocketStatus.connected;
        _clearDegraded();
        onConnected();
        _flushPendingSuggestedTranscripts();
        return true;
      }

      if (primaryOk && !secondaryOk && keepPrimaryWhenSecondaryFails) {
        _continueWithPrimary('connect_error');
        return true;
      }

      try {
        await _disconnectBothQuietly();
      } catch (disconnectError) {
        CustomSttLogService.instance.warning('Composite', 'Error cleaning up after connect failure: $disconnectError');
      }
      _status = PureSocketStatus.notConnected;
      _clearDegraded();
      Error.throwWithStackTrace(error, trace);
    }

    final primaryOk = results[0] && primarySocket.status == PureSocketStatus.connected;
    final secondaryOk = results[1] && secondarySocket.status == PureSocketStatus.connected;

    if (primaryOk && secondaryOk) {
      _status = PureSocketStatus.connected;
      _clearDegraded();
      CustomSttLogService.instance.info('Composite', 'Both sockets connected');
      DebugLogManager.logEvent('composite_socket_connected', {
        'primary_status': primarySocket.status.toString(),
        'secondary_status': secondarySocket.status.toString(),
        'forward_raw_audio_to_secondary': forwardRawAudioToSecondary,
      });
      onConnected();
      _flushPendingSuggestedTranscripts();
      return true;
    }

    if (primaryOk && !secondaryOk && keepPrimaryWhenSecondaryFails) {
      _continueWithPrimary('connect_failed');
      return true;
    }

    // Either failed - disconnect both and fail
    CustomSttLogService.instance.error('Composite', 'Connection failed - primary: $primaryOk, secondary: $secondaryOk');
    DebugLogManager.logWarning('composite_socket_connect_failed', {
      'primary_ok': primaryOk,
      'secondary_ok': secondaryOk,
      'primary_status': primarySocket.status.toString(),
      'secondary_status': secondarySocket.status.toString(),
    });
    await _disconnectBothQuietly();
    _status = PureSocketStatus.notConnected;
    return false;
  }

  /// Disconnect both sockets without triggering composite callbacks
  Future<void> _disconnectBothQuietly() async {
    _clearPendingSuggestedTranscripts();
    await Future.wait([primarySocket.disconnect(), secondarySocket.disconnect()]);
  }

  void _clearPendingSuggestedTranscripts() {
    _pendingSuggestedTranscripts.clear();
    _pendingSuggestedTranscriptCharacters = 0;
  }

  void _continueWithPrimary(String reason) {
    _status = PureSocketStatus.connected;
    CustomSttLogService.instance.warning('Composite', 'Primary connected, Omi socket failed - continuing on primary');
    DebugLogManager.logWarning('composite_socket_connected_primary_only', {
      'primary_status': primarySocket.status.toString(),
      'secondary_status': secondarySocket.status.toString(),
      'reason': reason,
    });
    _enterDegraded(reason);
    onConnected();
  }

  @override
  Future disconnect() async {
    CustomSttLogService.instance.info('Composite', 'Disconnecting...');
    DebugLogManager.logEvent('composite_socket_disconnecting', {});

    // Mark disconnected before touching the children: their disconnect()
    // fires onClosed, which would otherwise hit _onSocketClosed while the
    // composite still looks connected and trigger a spurious
    // "socket closed unexpectedly" teardown on top of this intentional one.
    _status = PureSocketStatus.disconnected;
    _clearDegraded();
    await _disconnectBothQuietly();

    onClosed();
  }

  @override
  Future stop() async {
    CustomSttLogService.instance.info('Composite', 'Stopping...');
    DebugLogManager.logEvent('composite_socket_stopping', {});

    // Same ordering requirement as disconnect().
    _status = PureSocketStatus.disconnected;
    _clearDegraded();
    _clearPendingSuggestedTranscripts();
    await Future.wait([primarySocket.stop(), secondarySocket.stop()]);
  }

  void _enterDegraded(String reason) {
    if (_secondaryDegraded) return;
    _resetAnswerWatch();
    _secondaryDegraded = true;
    _secondaryRetryAttempts = 0;
    _nextSecondaryRetryDelay = secondaryRetryInitialDelay;
    CustomSttLogService.instance.warning(
      'Composite',
      'Omi socket unavailable ($reason) - keeping custom STT live, retrying Omi in ${_nextSecondaryRetryDelay.inSeconds}s',
    );
    DebugLogManager.logWarning('composite_secondary_degraded', {'reason': reason});
    _scheduleSecondaryRetry();
  }

  void _clearDegraded() {
    _resetAnswerWatch();
    _degradedEpoch++;
    _secondaryRetryInFlight = false;
    _secondaryRetryTimer?.cancel();
    _secondaryRetryTimer = null;
    _secondaryDegraded = false;
    _secondaryRetryAttempts = 0;
    _nextSecondaryRetryDelay = secondaryRetryInitialDelay;
  }

  void _scheduleSecondaryRetry() {
    _secondaryRetryTimer?.cancel();
    final delay = _nextSecondaryRetryDelay;
    final doubled = delay * 2;
    _nextSecondaryRetryDelay = doubled > secondaryRetryMaxDelay ? secondaryRetryMaxDelay : doubled;
    _secondaryRetryTimer = Timer(delay, () => unawaited(_retrySecondary()));
  }

  Future<void> _retrySecondary() async {
    if (_status != PureSocketStatus.connected || !_secondaryDegraded || _secondaryRetryInFlight) return;
    final epoch = _degradedEpoch;
    _secondaryRetryInFlight = true;
    _secondaryRetryAttempts++;
    bool ok = false;
    try {
      ok = await secondarySocket.connect();
    } catch (e) {
      CustomSttLogService.instance.warning('Composite', 'Omi socket retry error: $e');
    } finally {
      if (epoch == _degradedEpoch) _secondaryRetryInFlight = false;
    }

    if (epoch != _degradedEpoch) {
      // The composite was stopped, restarted or torn down while this retry was
      // pending. A newer session owns the secondary now; only clean up a
      // connection nobody will use.
      final idle = _status != PureSocketStatus.connected && _status != PureSocketStatus.connecting;
      if (ok && idle) await secondarySocket.disconnect();
      return;
    }

    // A connect that raced with another attempt can report false while the
    // socket is in fact connected; trust the socket's own status.
    if (secondarySocket.status == PureSocketStatus.connected) {
      CustomSttLogService.instance.info('Composite', 'Omi socket restored after $_secondaryRetryAttempts attempt(s)');
      DebugLogManager.logEvent('composite_secondary_restored', {'attempts': _secondaryRetryAttempts});
      _clearDegraded();
      _flushPendingSuggestedTranscripts();
      return;
    }
    _scheduleSecondaryRetry();
  }

  /// Called when either socket closes unexpectedly
  void _onSocketClosed(String name, int? closeCode) {
    if (_status != PureSocketStatus.connected) {
      return; // Already handling disconnection
    }

    if (name == 'Secondary' && keepPrimaryWhenSecondaryFails) {
      _enterDegraded('closed:${closeCode ?? -1}');
      return;
    }

    CustomSttLogService.instance.warning(
      'Composite',
      '$name socket closed (code: $closeCode), disconnecting composite',
    );
    DebugLogManager.logEvent('composite_socket_child_closed', {'child_socket': name, 'close_code': closeCode ?? -1});

    _status = PureSocketStatus.disconnected;
    _clearDegraded();
    _disconnectBothQuietly();
    onClosed(closeCode);
  }

  /// Called when either socket errors
  void _onSocketError(String name, Object err, StackTrace trace) {
    if (_status != PureSocketStatus.connected) {
      return;
    }

    if (err is LocalSttFailure) {
      onError(err, trace); // Keep both sockets and capture custody alive for setup recovery.
      return;
    }
    if (name == 'Secondary' && keepPrimaryWhenSecondaryFails) {
      CustomSttLogService.instance.warning('Composite', 'Secondary socket error: $err');
      _enterDegraded('error');
      return;
    }

    CustomSttLogService.instance.error('Composite', '$name socket error: $err');
    DebugLogManager.logError(err, trace, 'composite_socket_child_error', {'child_socket': name});

    _status = PureSocketStatus.disconnected;
    _clearDegraded();
    _disconnectBothQuietly();
    onError(err, trace);
  }

  bool get _routesOmiControls => customLiveCaptureFixEnabled && sttProvider == SttProvider.customLive.name;

  @override
  void send(dynamic message) {
    if (_status != PureSocketStatus.connected) {
      return;
    }
    if (!_routesOmiControls || message is List<int>) {
      primarySocket.send(message);
    }
    if (_secondaryDegraded) {
      return;
    }
    if (forwardRawAudioToSecondary || message is! List<int>) {
      secondarySocket.send(message);
    }
  }

  /// Source evidence describes the next binary frame on the Omi connection.
  /// Keep the pair together and honor the same raw-audio consent as [send].
  void sendEvidenceAudioFrame(String evidence, List<int> audio) {
    if (_status != PureSocketStatus.connected) return;
    primarySocket.send(audio);
    if (_status == PureSocketStatus.connected && !_secondaryDegraded && forwardRawAudioToSecondary) {
      secondarySocket.send(evidence);
      secondarySocket.send(audio);
    }
  }

  void _onPrimaryMessage(dynamic message) {
    _forwardAsSuggestedTranscript(message);
  }

  void _forwardAsSuggestedTranscript(dynamic message) {
    if (_status != PureSocketStatus.connected || (_secondaryDegraded && forwardRawAudioToSecondary)) {
      return;
    }

    try {
      dynamic segments = message is String ? jsonDecode(message) : message;
      if (segments is List) {
        final filterResult = _dropSecretSegments(segments);
        segments = filterResult.segments;
        if (filterResult.droppedCount > 0) {
          unawaited(
            DebugLogManager.logEvent('hard_secret_artifact_dropped', {
              'source': 'custom_stt_primary',
              'artifact_type': 'transcript_segment',
              'dropped_count': filterResult.droppedCount,
              'categories': filterResult.categories,
            }),
          );
        }
        if (segments.isEmpty) {
          return;
        }
      }

      final payload = <String, dynamic>{'type': suggestedTranscriptType, 'segments': segments};

      if (sttProvider != null) {
        payload['stt_provider'] = sttProvider;
      }

      final encoded = jsonEncode(payload);
      if (_secondaryDegraded) {
        _queueSuggestedTranscript(encoded);
      } else {
        secondarySocket.send(encoded);
        _noteSuggestedTranscriptSent();
      }
    } catch (e) {
      CustomSttLogService.instance.error('Composite', 'Error forwarding transcript: $e');
    }
  }

  void _queueSuggestedTranscript(String message) {
    final length = message.length;
    if (length > _maxPendingSuggestedTranscriptCharacters) {
      CustomSttLogService.instance.warning('Composite', 'Omi transcript buffer skipped an oversized message');
      return;
    }

    var dropped = 0;
    while (_pendingSuggestedTranscripts.isNotEmpty &&
        _pendingSuggestedTranscriptCharacters + length > _maxPendingSuggestedTranscriptCharacters) {
      _pendingSuggestedTranscriptCharacters -= _pendingSuggestedTranscripts.removeFirst().length;
      dropped++;
    }
    _pendingSuggestedTranscripts.addLast(message);
    _pendingSuggestedTranscriptCharacters += length;
    if (dropped > 0) {
      CustomSttLogService.instance
          .warning('Composite', 'Omi transcript buffer limit reached; dropped $dropped old message(s)');
    }
  }

  void _flushPendingSuggestedTranscripts() {
    while (_status == PureSocketStatus.connected &&
        !_secondaryDegraded &&
        secondarySocket.status == PureSocketStatus.connected &&
        _pendingSuggestedTranscripts.isNotEmpty) {
      final message = _pendingSuggestedTranscripts.first;
      try {
        secondarySocket.send(message);
      } catch (error, trace) {
        _onSocketError('Secondary', error, trace);
        return;
      }
      _noteSuggestedTranscriptSent();
      _pendingSuggestedTranscripts.removeFirst();
      _pendingSuggestedTranscriptCharacters -= message.length;
    }
  }

  /// Omi answers suggested transcripts with a segment list within seconds. Text left unanswered
  /// means the Omi leg is stuck even though its socket looks open, so only that leg is restarted.
  static const unansweredTranscriptTimeout = Duration(seconds: 30);
  static const omiLegRestartSpacing = Duration(seconds: 60);

  /// Omi may drop a segment without answering, so the newest send also gets time to be answered.
  static const _newestSendGrace = Duration(seconds: 10);
  DateTime? _unansweredSince;
  DateTime? _newestUnansweredSend;
  int _unansweredSends = 0;
  DateTime? _lastOmiLegRestart;
  Timer? _answerTimer;

  void _noteSuggestedTranscriptSent() {
    // Restart relies on the degraded retry, which only the keep-primary composite has.
    if (!keepPrimaryWhenSecondaryFails) return;
    final now = clock.now();
    _unansweredSince ??= now;
    _newestUnansweredSend = now;
    _unansweredSends++;
    _scheduleAnswerCheck();
  }

  /// One timer at the moment a restart would be due, not a poll, so a locked phone is not woken.
  void _scheduleAnswerCheck() {
    final since = _unansweredSince;
    final newest = _newestUnansweredSend;
    if (since == null || newest == null || _unansweredSends < 2) return;
    final lastRestart = _lastOmiLegRestart;
    final due = [
      since.add(unansweredTranscriptTimeout),
      newest.add(_newestSendGrace),
      if (lastRestart != null) lastRestart.add(omiLegRestartSpacing),
    ].reduce((a, b) => a.isAfter(b) ? a : b);
    final delay = due.difference(clock.now());
    _answerTimer?.cancel();
    _answerTimer = Timer(delay.isNegative ? Duration.zero : delay, _restartUnansweredOmiLeg);
  }

  void _resetAnswerWatch() {
    _unansweredSince = null;
    _newestUnansweredSend = null;
    _unansweredSends = 0;
    _answerTimer?.cancel();
    _answerTimer = null;
  }

  void _restartUnansweredOmiLeg() {
    _answerTimer = null;
    final since = _unansweredSince;
    if (_status != PureSocketStatus.connected || _secondaryDegraded || since == null) {
      _resetAnswerWatch();
      return;
    }
    final now = clock.now();
    final waited = now.difference(since);
    _lastOmiLegRestart = now;
    CustomSttLogService.instance.warning(
      'Composite',
      'Omi answered no transcript for ${waited.inSeconds}s - restarting the Omi socket, keeping custom STT live',
    );
    DebugLogManager.logWarning('composite_secondary_unanswered', {
      'waited_seconds': waited.inSeconds,
      'unanswered_sends': _unansweredSends,
    });
    _enterDegraded('unanswered');
    unawaited(secondarySocket.disconnect());
  }

  void _onSecondaryMessage(dynamic message) {
    if (message is String && message.trimLeft().startsWith('[')) _resetAnswerWatch();
    onMessage(message);
  }

  @override
  void onConnected() {
    _listener?.onConnected();
  }

  @override
  void onMessage(dynamic message) {
    _listener?.onMessage(message);
  }

  @override
  void onClosed([int? closeCode]) {
    _listener?.onClosed(closeCode);
  }

  @override
  void onError(Object err, StackTrace trace) {
    _listener?.onError(err, trace);
  }

  ({List<dynamic> segments, int droppedCount, List<String> categories}) _dropSecretSegments(List<dynamic> segments) {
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
    final sortedCategories = categories.toList()..sort();
    return (segments: kept, droppedCount: droppedCount, categories: sortedCategories);
  }
}

// Simplified listeners - just delegate to composite
class _PrimarySocketListener implements IPureSocketListener {
  final CompositeTranscriptionSocket _composite;
  _PrimarySocketListener(this._composite);

  @override
  void onConnected() => Logger.debug("[Composite/Primary] Connected");

  @override
  void onMessage(dynamic message) => _composite._onPrimaryMessage(message);

  @override
  void onClosed([int? closeCode]) => _composite._onSocketClosed('Primary', closeCode);

  @override
  void onError(Object err, StackTrace trace) => _composite._onSocketError('Primary', err, trace);
}

class _SecondarySocketListener implements IPureSocketListener {
  final CompositeTranscriptionSocket _composite;
  _SecondarySocketListener(this._composite);

  @override
  void onConnected() => Logger.debug("[Composite/Secondary] Connected");

  @override
  void onMessage(dynamic message) => _composite._onSecondaryMessage(message);

  @override
  void onClosed([int? closeCode]) => _composite._onSocketClosed('Secondary', closeCode);

  @override
  void onError(Object err, StackTrace trace) => _composite._onSocketError('Secondary', err, trace);
}
