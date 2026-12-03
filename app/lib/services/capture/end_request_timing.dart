/// Owns the one timing line an End writes to the app's debug log (`end_request_timing`).
///
/// Measurement only, for every End and independent of any experiment: milliseconds from the tap to
/// the request being handed to the network, to the phone having written the ended conversation's
/// files and file list (the drain), and to the answer. It never changes what the End does, never
/// throws into it, and carries no user content.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';

import 'package:omi/utils/debug_log_manager.dart';

class EndRequestTiming {
  /// [asked] is [now] read at the tap, before any work; [drain] is the close's file write.
  EndRequestTiming(Future<Object?> drain, {required int asked}) : _asked = asked {
    // One listener records the result, so [_drain] never completes before the result is known.
    _drain = drain.then<void>((cut) {
      _drainResult = cut == null ? 'none' : 'ok';
    }, onError: (Object _) {
      _drainResult = 'error';
    }).whenComplete(() => _drainMs = _clock.elapsedMilliseconds - _asked);
  }

  static final Stopwatch _clock = Stopwatch()..start();

  /// Milliseconds on the timing clock (monotonic).
  static int get now => _clock.elapsedMilliseconds;

  @visibleForTesting
  static void Function(Map<String, Object?> timing)? observerForTesting;

  final int _asked;
  late final Future<void> _drain;
  int? _drainMs;
  var _drainResult = 'pending';

  /// Call when the request is handed to the network. [answer] names how it ended, never its content.
  /// The line is written once the answer and the drain are both in (a drain is given 30 s).
  void sent(Future<String> answer, {required bool endedAtSent}) {
    final sentMs = _clock.elapsedMilliseconds - _asked;
    final sentBeforeDrain = _drainMs == null;
    unawaited(answer.then<String>((result) => result, onError: (Object _) => 'error').then((result) async {
      final answerMs = _clock.elapsedMilliseconds - _asked;
      await _drain.timeout(const Duration(seconds: 30), onTimeout: () {});
      final timing = <String, Object?>{
        'tap_to_send_ms': sentMs,
        'tap_to_drain_ms': _drainMs,
        'tap_to_answer_ms': answerMs,
        'drain': _drainResult,
        'sent_before_drain': sentBeforeDrain,
        'answer': result,
        'ended_at_sent': endedAtSent,
      };
      observerForTesting?.call(timing);
      await DebugLogManager.logEvent('end_request_timing', timing);
    }).catchError((Object _) {}));
  }
}
