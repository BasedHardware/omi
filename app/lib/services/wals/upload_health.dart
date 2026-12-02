import 'package:flutter/foundation.dart';

/// Why the last upload attempt did not go through. Pacing (a 503 with a retry deadline, a 429,
/// a recording-scoped wait) is expected backpressure and is never recorded here.
enum UploadFailureKind { server, network, auth }

/// Whether uploads are actually going through. Observation only: it never decides custody,
/// retries, deletion or what is uploaded; the status line reads it so a server or account error
/// is named as one instead of reading as audio "waiting on the phone".
///
/// In memory: after a restart uploads must fail again before the status says so, which only
/// delays an error line by a few attempts and never hides audio.
class UploadHealth extends ChangeNotifier {
  UploadHealth({DateTime Function()? clock}) : _clock = clock ?? DateTime.now;

  static UploadHealth instance = UploadHealth();

  /// Consecutive failed attempts before the status names a failure.
  static const failedAttemptsBeforeFailing = 3;

  /// How long those failures must span, so one short outage never reads as broken.
  static const failingAfter = Duration(minutes: 10);

  final DateTime Function() _clock;
  int _consecutiveFailures = 0;
  DateTime? _firstFailureAt;
  UploadFailureKind? _lastFailure;
  DateTime? _lastAcceptedAt;

  int get consecutiveFailures => _consecutiveFailures;
  UploadFailureKind? get lastFailure => _lastFailure;
  DateTime? get lastAcceptedAt => _lastAcceptedAt;

  /// True while uploads are failing: any authentication refusal since the last accepted upload,
  /// or [failedAttemptsBeforeFailing] failures in a row spanning at least [failingAfter].
  bool failing([DateTime? now]) {
    if (_lastFailure == null) return false;
    if (_lastFailure == UploadFailureKind.auth) return true;
    final first = _firstFailureAt;
    return _consecutiveFailures >= failedAttemptsBeforeFailing &&
        first != null &&
        (now ?? _clock()).difference(first) >= failingAfter;
  }

  void recordAccepted() {
    final wasFailing = failing();
    _consecutiveFailures = 0;
    _firstFailureAt = null;
    _lastFailure = null;
    _lastAcceptedAt = _clock();
    if (wasFailing) notifyListeners();
  }

  void recordFailure(UploadFailureKind kind) {
    final wasFailing = failing();
    _consecutiveFailures++;
    _firstFailureAt ??= _clock();
    _lastFailure = kind;
    if (wasFailing != failing()) notifyListeners();
  }

  @visibleForTesting
  void resetForTesting() {
    _consecutiveFailures = 0;
    _firstFailureAt = null;
    _lastFailure = null;
    _lastAcceptedAt = null;
  }
}
