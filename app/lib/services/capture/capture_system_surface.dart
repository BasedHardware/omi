import 'dart:async';

import 'package:flutter/widgets.dart' show AppLifecycleListener, AppLifecycleState, WidgetsBinding;
import 'package:provider/provider.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/capture/capture_controller.dart';
import 'package:omi/services/capture/capture_lifetime.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/utils/logger.dart';

abstract interface class CaptureSystemSurfaceSink {
  Future<void> start(Future<Map<String, Object?>> Function(Map<String, Object?>) action);
  Future<void> publish(Map<String, Object?> snapshot);
  Future<void> close();
}

/// Projects the existing capture owner into an OS presentation. Owns only the
/// presentation clock and delivery, never audio, recovery, or mute authority.
class CaptureSystemSurface {
  CaptureSystemSurface(this.capture, this.sink, {DateTime Function()? now, int Function()? pendantBattery})
      : _now = now ?? DateTime.now,
        _pendantBattery = pendantBattery ?? _shownPendantBattery;

  final CaptureController capture;
  final CaptureSystemSurfaceSink sink;
  final DateTime Function() _now;

  /// The pendant's shown battery percent, or -1 when there is none.
  final int Function() _pendantBattery;
  String? _recordingId;
  int? _conversationRevision;
  DateTime? _anchor;
  DateTime? _pausedAt;
  String? _lastFingerprint;
  // What the card showed when an action on it failed. The native card marks the
  // same failure; it stays until that state changes or a later action succeeds.
  String? _failedState;
  bool _closed = false;
  bool _busy = false;
  bool _ready = false;
  CaptureOwned? _listener;
  AppLifecycleListener? _lifecycle;
  Timer? _heartbeat;
  Timer? _hourMark;
  Future<void> _delivery = Future.value();

  Future<void> start() async {
    _listener = capture.lifetime.listenTo(capture, _changed);
    capture.lifetime.own(close);
    _lifecycle = AppLifecycleListener(onStateChange: (_) => _changed());
    try {
      await sink.start(_act);
      if (_closed) return;
      _ready = true;
      _changed(force: true);
    } catch (error) {
      Logger.debug('Live Activity unavailable: $error');
      await close();
    }
  }

  Map<String, Object?> get snapshot {
    final id = capture.activeRecordingId;
    final revision = capture.systemSurfaceConversationRevision;
    final state = capture.recordingState;
    final active = id != null &&
        (state == RecordingState.record ||
            state == RecordingState.deviceRecord ||
            state == RecordingState.pause ||
            state == RecordingState.interrupted ||
            (state == RecordingState.initialising && _anchor != null && id == _recordingId));
    // Only a user pause offers Resume. Connecting and interruptions recover on
    // their own; they freeze the clock but still offer Pause for privacy. An Omi
    // call holds the pendant in the pause state without a user pause; like a phone
    // call holding the mic, it is an interruption that offers neither.
    final heldForCall = capture.pendantPausedForCall;
    final userPaused = capture.isPaused || (state == RecordingState.pause && !heldForCall);
    final interrupted = state == RecordingState.interrupted || heldForCall;
    final connecting = state == RecordingState.initialising;
    // Until a pendant's audio is verified the app claims neither Listening nor a running time
    // (CaptureIngressHealth), so the card names the pendant without either, and its clock stops:
    // waiting for audio is not capture time. A confirmed-subscription quiet verifies, so silence
    // keeps the clock; only a wait or an exhausted recovery stops it.
    final phone = capture.liveCaptureSource == 'phone';
    final unverified = !phone && !capture.pendantCaptureVerified;
    // Native recovery is exhausted and audio still is not arriving: a failure the
    // reader can act on (reconnect), not a wait. The island warns at once.
    final noAudio = !phone && capture.pendantCaptureActionRequired;
    final paused = userPaused || interrupted || connecting || unverified || noAudio;
    final now = _now();
    if (id != _recordingId || revision != _conversationRevision) {
      _recordingId = id;
      _conversationRevision = revision;
      _anchor = null;
      _pausedAt = null;
    }
    if (active) {
      _anchor ??= now;
      if (paused) {
        _pausedAt ??= now;
      } else if (_pausedAt != null) {
        _anchor = _anchor!.add(now.difference(_pausedAt!));
        _pausedAt = null;
      }
    }
    final batch = capture.systemSurfaceBatchCapture;
    final status = !active
        ? 'ended'
        : userPaused
            // The pendant may still record until it confirms the pause: no Paused claim.
            ? (capture.pausePending ? 'reconnecting' : 'paused')
            : interrupted
                ? 'interrupted'
                : noAudio
                    ? 'noAudio'
                    : connecting
                        ? 'connecting'
                        : unverified
                            ? 'unverified'
                            : batch
                                ? 'recording'
                                : capture.transcriptServiceReady
                                    ? 'listening'
                                    : 'reconnecting';
    return {
      'recordingId': id ?? '',
      'conversationRevision': revision,
      'active': active,
      'status': status,
      'source': phone ? 'phone' : 'pendant',
      'startedAt': _anchor == null ? 0.0 : _anchor!.millisecondsSinceEpoch / 1000,
      'elapsed': _anchor == null ? 0 : (_pausedAt ?? now).difference(_anchor!).inSeconds.clamp(0, 2147483647),
      'paused': paused,
      'canPause': active && !capture.isCallActive && !heldForCall,
      'canFinish': active && (phone || batch || capture.segments.isNotEmpty || capture.photos.isNotEmpty),
      'busy': _busy,
      'actionFailed': _failedState != null,
    };
  }

  /// What the card shows, apart from the busy and failure marks. The OS draws the
  /// running time and wave; only a frozen elapsed time is significant.
  static String _stateKey(Map<String, Object?> value) {
    final key = {...value}
      ..remove('elapsed')
      ..remove('busy')
      ..remove('actionFailed');
    if (value['paused'] == true) key['elapsed'] = value['elapsed'];
    return key.toString();
  }

  static int _shownPendantBattery() {
    try {
      return globalNavigatorKey.currentContext?.read<DeviceProvider>().displayBatteryLevel ?? -1;
    } catch (_) {
      return -1;
    }
  }

  /// At or below this the native card warns about the pendant's battery (OmiCapturePresentationPolicy.swift).
  static const _lowPendantBattery = 15;

  /// Whether a card may be on screen for [value]. Healthy pendant capture shows none unless the pendant's
  /// battery is low (OmiCapturePresentationPolicy.swift); a status this does not know may show one.
  bool _mayShowCard(Map<String, Object?> value) {
    if (value['active'] != true) return false;
    if (value['source'] == 'phone') return true;
    if (!const {'listening', 'recording', 'reconnecting', 'interrupted'}.contains(value['status'])) return true;
    final battery = _pendantBattery();
    return battery >= 0 && battery <= _lowPendantBattery;
  }

  /// Runs the 30 s health refresh, which advances a card's stale deadline and retries a failed delivery,
  /// only while one can matter. In front it also lets the OS start a card, which it does only there.
  void _syncHeartbeat(Map<String, Object?> value) {
    final state = WidgetsBinding.instance.lifecycleState;
    final inFront = state == null || state == AppLifecycleState.resumed || state == AppLifecycleState.inactive;
    final needed = _lastFingerprint == null || (inFront ? value['active'] == true : _mayShowCard(value));
    if (!needed) {
      _heartbeat?.cancel();
      _heartbeat = null;
    } else {
      _heartbeat ??=
          capture.lifetime.periodic(const Duration(seconds: 30), (_) => _changed(force: true, heartbeat: true));
    }
  }

  /// [heartbeat] refreshes a running card's stale deadline. An ended card already delivered has none to
  /// refresh, so a locked phone with no capture makes no 30 s publishes.
  void _changed({bool force = false, bool heartbeat = false}) {
    // A disposed controller has no state to read.
    if (_closed || !_ready || capture.lifetime.isClosed) return;
    final value = snapshot;
    final state = _stateKey(value);
    if (_failedState != state) _failedState = null;
    value['actionFailed'] = _failedState != null;
    final key = '$state ${value['busy']} ${value['actionFailed']}';
    if (key == _lastFingerprint && (!force || (heartbeat && value['active'] != true))) {
      _syncHeartbeat(value);
      return;
    }
    _lastFingerprint = key;
    _syncHeartbeat(value);
    _armHourMark(value);
    _delivery = _delivery.then((_) async {
      if (!_closed) await sink.publish(value);
    }).catchError((Object error) {
      _lastFingerprint = null;
      if (!_closed && !capture.lifetime.isClosed) _syncHeartbeat(value);
      Logger.debug('Live Activity update failed: $error');
    });
  }

  /// The card's timer stops at the end of its range, the next full hour, until an
  /// update extends it, so a running card is republished just after each hour.
  void _armHourMark(Map<String, Object?> value) {
    _hourMark?.cancel();
    final anchor = _anchor;
    if (anchor == null || value['active'] != true || value['paused'] == true) return;
    final elapsed = _now().difference(anchor);
    final untilHour = Duration(hours: elapsed.inHours + 1) - elapsed;
    _hourMark = capture.lifetime.once(untilHour + const Duration(milliseconds: 250), () => _changed(force: true));
  }

  Future<Map<String, Object?>> _act(Map<String, Object?> request) async {
    final current = snapshot;
    // A tap on an old card targets an old recording or conversation revision.
    // Repeats are safe: pause/resume are idempotent and Finish bumps the revision.
    if (_closed ||
        current['active'] != true ||
        request['recordingId'] != current['recordingId'] ||
        request['conversationRevision'] != current['conversationRevision']) {
      throw StateError('Recording is no longer available');
    }
    try {
      if (_busy) throw StateError('A recording action is already running');
      final action = request['action'];
      final allowed = switch (action) {
        'pause' || 'resume' => current['canPause'],
        'finish' => current['canFinish'],
        // Offered by the unheard notice: only a pendant that owes audio (an
        // exhausted recovery, or a subscription never confirmed past the grace)
        // has a reconnect to perform.
        'reconnect' =>
          current['source'] == 'pendant' && (current['status'] == 'noAudio' || current['status'] == 'unverified'),
        _ => false,
      };
      if (allowed != true) throw StateError('Action is unavailable for this recording');
      _busy = true;
      _changed(force: true);
      try {
        await capture.performSystemSurfaceAction(
          action as String,
          recordingId: current['recordingId'] as String,
          conversationRevision: current['conversationRevision'] as int,
        );
      } finally {
        _busy = false;
      }
      _failedState = null;
      return snapshot;
    } catch (_) {
      // The native card marks this failure too, unless the card moved on meanwhile.
      if (!capture.lifetime.isClosed) {
        final now = snapshot;
        if (now['recordingId'] == request['recordingId'] &&
            now['conversationRevision'] == request['conversationRevision']) {
          _failedState = _stateKey(now);
        }
      }
      rethrow;
    } finally {
      _changed(force: true);
    }
  }

  Future<void> close() async {
    if (_closed) return;
    _closed = true;
    _lifecycle?.dispose();
    _heartbeat?.cancel();
    _hourMark?.cancel();
    await _listener?.release();
    await _delivery;
    try {
      await sink.close();
    } catch (error) {
      Logger.debug('Live Activity cleanup unavailable: $error');
    }
  }
}
