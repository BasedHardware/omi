import 'dart:async';
import 'dart:ui' show FramePhase, FrameTiming;

import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';

import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:uuid/uuid.dart';

enum AppSessionStartKind { coldStart, foreground }

/// Owns the mobile app-session boundary.
///
/// A cold launch starts one session. A later session is started only after the
/// app has first entered the background, so repeated `resumed` callbacks do
/// not inflate the retention denominator.
class AppSessionTelemetry {
  AppSessionTelemetry({
    AnalyticsManager? analytics,
    String Function()? createSessionId,
  })  : _analytics = analytics ?? AnalyticsManager(),
        _createSessionId = createSessionId ?? const Uuid().v4;

  final AnalyticsManager _analytics;
  final String Function() _createSessionId;
  bool _isBackgrounded = false;
  bool _coldStartRecorded = false;
  void Function(int?)? _pendingColdStart;

  // Use raster wall time, not the later instant at which Flutter delivers the batch.
  static Future<int?> iosFirstFrameMs() async {
    final finish = Completer<int>();
    void onTimings(List<FrameTiming> frames) {
      if (!finish.isCompleted && frames.isNotEmpty) {
        finish.complete(frames.first.timestampInMicroseconds(FramePhase.rasterFinishWallTime));
      }
    }

    SchedulerBinding.instance.addTimingsCallback(onTimings);
    try {
      final start = await const MethodChannel('com.omi/launch')
          .invokeMethod<int>('processStartMicros')
          .timeout(const Duration(seconds: 1));
      if (start == null) return null;
      final micros = await finish.future.timeout(const Duration(minutes: 3));
      return micros < start ? null : (micros - start) ~/ Duration.microsecondsPerMillisecond;
    } on TimeoutException {
      return null;
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    } finally {
      SchedulerBinding.instance.removeTimingsCallback(onTimings);
    }
  }

  void recordColdStart({Future<int?>? firstFrameMs}) {
    if (_coldStartRecorded) return;
    _coldStartRecorded = true;
    _emit(AppSessionStartKind.coldStart, firstFrameMs);
  }

  void recordBackgrounded() {
    _pendingColdStart?.call(null);
    _isBackgrounded = true;
    _analytics.setForeground(false);
  }

  void recordResumed() {
    if (!_isBackgrounded) return;
    _isBackgrounded = false;
    _emit(AppSessionStartKind.foreground);
  }

  void _emit(AppSessionStartKind kind, [Future<int?>? firstFrameMs]) {
    final sessionId = _createSessionId();
    _analytics.setSessionContext(sessionId);
    if (firstFrameMs == null) {
      _track(kind, sessionId);
      return;
    }
    final epoch = AnalyticsManager.identityEpoch;
    // Preserve session ordering if the app backgrounds before its first frame.
    _pendingColdStart = (ms) {
      _pendingColdStart = null;
      if (epoch == AnalyticsManager.identityEpoch) _track(kind, sessionId, ms);
    };
    unawaited(firstFrameMs.then((ms) => _pendingColdStart?.call(ms)));
  }

  void _track(AppSessionStartKind kind, String sessionId, [int? ms]) {
    _analytics.track(
      'App Session Started',
      properties: {
        'app_session_id': sessionId,
        'start_kind': kind.name,
        if (ms != null && ms >= 0) 'process_to_first_frame_ms': ms,
      },
    );
  }
}
