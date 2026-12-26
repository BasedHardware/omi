import 'package:omi/services/sockets/local_stt_failure.dart';
import 'dart:async';
import 'dart:collection';
import 'dart:convert';

import 'package:clock/clock.dart';

import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/custom_stt_log_service.dart';
import 'package:omi/services/sockets/pure_polling.dart';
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
  DateTime? _secondaryRetryAt;
  late Duration _nextSecondaryRetryDelay;
  int _secondaryRetryAttempts = 0;
  Future<void>? _secondaryRetry;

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

  /// How long [stop] waits, in all, for the primary's last transcript before closing the Omi socket.
  final Duration stopDrainLimit;
  Future<void>? _stopping;
  bool _incomplete = false;
  bool get transcriptIncomplete =>
      _incomplete || (primarySocket is PurePollingSocket && (primarySocket as PurePollingSocket).transcriptIncomplete);
  // When the recorder has been released, this socket must not serve another account or capture.
  bool Function()? _acceptsFinalWords;
  DateTime? _deadlineAt;
  void prepareForStop(DateTime tappedAt, bool Function() current) {
    _acceptsFinalWords = current;
    _deadlineAt = tappedAt.add(stopDrainLimit);
  }

  bool _drainingPrimary = false;
  // A successful socket send only queues bytes. Listen echoes saved segments
  // before we can safely request a summary. Never replay an unacknowledged
  // direct send on another connection.
  String? _lastWords;

  /// Text is all Omi gets, so Stop reconnects for the words it did not take: the audio may not be
  /// sent instead. What is left when Stop ends is lost.
  bool get _keepsUnsentText => keepPrimaryWhenSecondaryFails && !forwardRawAudioToSecondary;

  /// Waiting text that was sent over a connection only just made. Omi reads nothing before its own
  /// set-up is done, so this counts as taken once it answers with a transcript, or once the
  /// connection has lasted [_settle].
  final List<String> _unconfirmed = [];
  Timer? _settled;

  /// Wakes [stop] when waiting text was taken, put back, or could not be sent.
  Completer<void>? _stopWake;
  static const _settle = Duration(seconds: 10);

  CompositeTranscriptionSocket({
    required this.primarySocket,
    required this.secondarySocket,
    this.suggestedTranscriptType = 'suggested_transcript',
    this.sttProvider,
    this.forwardRawAudioToSecondary = true,
    this.keepPrimaryWhenSecondaryFails = false,
    this.secondaryRetryInitialDelay = const Duration(seconds: 5),
    this.secondaryRetryMaxDelay = const Duration(seconds: 60),
    this.stopDrainLimit = AudioPollingConfig.defaultStopDrainLimit,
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
    _stopping = null;
    _acceptsFinalWords = null;
    _deadlineAt = null;
    _incomplete = false;
    _lastWords = null;
    _dropUnsentTranscripts();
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
    _dropUnsentTranscripts();
    await Future.wait([primarySocket.disconnect(), secondarySocket.disconnect()]);
  }

  void _dropUnsentTranscripts() {
    final lost = _unconfirmed.length + _pendingSuggestedTranscripts.length;
    _confirm();
    _pendingSuggestedTranscripts.clear();
    _pendingSuggestedTranscriptCharacters = 0;
    if (lost > 0) {
      _incomplete = true;
      CustomSttLogService.instance
          .warning('Composite', 'Session ended with $lost transcript message(s) Omi did not take');
    }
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
  Future<void> stop() => _stopping ??= _stop();

  Future<void> _stop() async {
    CustomSttLogService.instance.info('Composite', 'Stopping...');
    DebugLogManager.logEvent('composite_socket_stopping', {});

    // Same ordering requirement as disconnect().
    _status = PureSocketStatus.disconnected;

    // Stopping the primary transcribes what it still buffers. Those are the last words the user
    // said, so the Omi socket stays open for them, but never holds Stop up for a stalled provider.
    _drainingPrimary = _keepsUnsentText || secondarySocket.status == PureSocketStatus.connected;
    if (!_keepsUnsentText) _clearDegraded();
    final deadline = Completer<void>();
    final deadlineAt = _deadlineAt ??= clock.now().add(stopDrainLimit);
    final remaining = deadlineAt.difference(clock.now());
    final limit = Timer(remaining, deadline.complete);
    if (_secondaryDegraded) unawaited(_retrySecondary());
    try {
      final primary = primarySocket;
      final stopped = primary is PurePollingSocket ? primary.stop(deadline: deadlineAt) : primary.stop();
      await Future.any([stopped, deadline.future]);
    } catch (e) {
      _incomplete = true;
      CustomSttLogService.instance.warning('Composite', 'Primary did not stop cleanly: $e');
    }
    // One more try for the words that are left, within the same limit. A connection that is lost
    // again puts its words back, so look again after each wake, for as long as a try can still come.
    if (_secondaryDegraded && _pendingSuggestedTranscripts.isNotEmpty) unawaited(_retrySecondary());
    while (!deadline.isCompleted &&
        (_lastWords != null || _unconfirmed.isNotEmpty || _pendingSuggestedTranscripts.isNotEmpty)) {
      final nextTryIsTooLate = _secondaryDegraded && _secondaryRetry == null && _secondaryRetryAt!.isAfter(deadlineAt);
      if (nextTryIsTooLate) break;
      final wake = _stopWake = Completer<void>();
      await Future.any([wake.future, deadline.future]);
    }
    if (deadline.isCompleted || !clock.now().isBefore(deadlineAt) || _acceptsFinalWords?.call() == false) {
      _incomplete = true;
    }
    _lastWords = null;
    _acceptsFinalWords = null;
    _drainingPrimary = false;
    _clearDegraded();
    _dropUnsentTranscripts();
    try {
      // Closing the transport shares the same deadline as the recognizer.
      await Future.any([secondarySocket.stop(), deadline.future]);
    } finally {
      limit.cancel();
    }
  }

  void _enterDegraded(String reason) {
    if (_secondaryDegraded) return;
    _secondaryDegraded = true;
    for (final message in _unconfirmed.reversed) {
      _pendingSuggestedTranscripts.addFirst(message);
      _pendingSuggestedTranscriptCharacters += message.length;
    }
    _confirm();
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
    _degradedEpoch++;
    _secondaryRetry = null;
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
    _secondaryRetryAt = clock.now().add(delay);
    _secondaryRetryTimer = Timer(delay, () => unawaited(_retrySecondary()));
  }

  bool get _forwards =>
      _status == PureSocketStatus.connected ||
      (_drainingPrimary && clock.now().isBefore(_deadlineAt!) && (_acceptsFinalWords?.call() ?? true));

  /// Joins the attempt that is under way.
  Future<void> _retrySecondary() {
    if (!_forwards || !_secondaryDegraded) return Future.value();
    return _secondaryRetry ??= _connectSecondary(_degradedEpoch);
  }

  Future<void> _connectSecondary(int epoch) async {
    _secondaryRetryAttempts++;
    bool ok = false;
    try {
      ok = await Future.sync(secondarySocket.connect);
    } catch (e) {
      CustomSttLogService.instance.warning('Composite', 'Omi socket retry error: $e');
    } finally {
      if (epoch == _degradedEpoch) _secondaryRetry = null;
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
    _wakeStop();
  }

  void _wakeStop() {
    _stopWake?.complete();
    _stopWake = null;
  }

  /// Called when either socket closes unexpectedly
  void _onSocketClosed(String name, int? closeCode) {
    if (_status != PureSocketStatus.connected) {
      if (name == 'Secondary') _onSecondaryLostWhileStopping('closed:${closeCode ?? -1}');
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

  /// The words that are still coming are kept too.
  void _onSecondaryLostWhileStopping(String reason) {
    if (_drainingPrimary && _keepsUnsentText) _enterDegraded(reason);
  }

  /// Called when either socket errors
  void _onSocketError(String name, Object err, StackTrace trace) {
    if (_status != PureSocketStatus.connected) {
      if (name == 'Secondary') _onSecondaryLostWhileStopping('error');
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
    if (!_forwards || (_secondaryDegraded && forwardRawAudioToSecondary)) {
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
        if (_drainingPrimary && _acceptsFinalWords != null && segments is List && segments.isNotEmpty) {
          _lastWords = segments.last['text'] as String?;
        }
        secondarySocket.send(encoded);
        if (_unconfirmed.isNotEmpty) _awaitConfirmation(encoded);
      }
    } catch (e) {
      _incomplete = true;
      CustomSttLogService.instance.error('Composite', 'Error forwarding transcript: $e');
    }
  }

  void _queueSuggestedTranscript(String message) {
    final length = message.length;
    if (length > _maxPendingSuggestedTranscriptCharacters) {
      _incomplete = true;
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
      _incomplete = true;
      CustomSttLogService.instance
          .warning('Composite', 'Omi transcript buffer limit reached; dropped $dropped old message(s)');
    }
  }

  void _flushPendingSuggestedTranscripts() {
    while (_forwards &&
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
      _pendingSuggestedTranscripts.removeFirst();
      _pendingSuggestedTranscriptCharacters -= message.length;
      _awaitConfirmation(message);
    }
  }

  void _awaitConfirmation(String message) {
    _unconfirmed.add(message);
    _settled ??= Timer(_settle, _confirm);
  }

  void _confirm() {
    _unconfirmed.clear();
    _settled?.cancel();
    _settled = null;
    _wakeStop();
  }

  void _onSecondaryMessage(dynamic message) {
    if (message is String && message.startsWith('[')) {
      final words = _lastWords;
      if (words != null) {
        try {
          final rows = jsonDecode(message);
          if (rows is List &&
              rows.any(
                  (row) => row is Map && row['text'] is String && (row['text'] as String).trim().endsWith(words))) {
            _lastWords = null;
          }
        } on FormatException {
          // The ordinary listener reports malformed server messages.
        }
      }
      _confirm();
    }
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
