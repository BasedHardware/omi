import 'dart:async';

import 'package:shorebird_code_push/shorebird_code_push.dart';

/// The engine handles cold starts. Long-running foreground sessions can also
/// download a patch, but only a natural process restart may activate it.
class PatchUpdates {
  PatchUpdates({
    required this.updater,
    required this.onRunningPatch,
    required this.onError,
    DateTime Function()? now,
  }) : _now = now ?? DateTime.now;

  final ShorebirdUpdater updater;
  final void Function(int) onRunningPatch;
  final void Function(Object) onError;
  final DateTime Function() _now;
  static const interval = Duration(minutes: 15);
  Timer? _timer;
  DateTime? _lastCheck;
  bool _busy = false;
  bool _reported = false;

  void resume() {
    if (!updater.isAvailable || _timer != null) return;
    _timer = Timer.periodic(interval, (_) => unawaited(_refresh()));
    unawaited(_refresh());
  }

  void pause() {
    _timer?.cancel();
    _timer = null;
  }

  Future<void> _refresh() async {
    if (_busy) return;
    final now = _now();
    final last = _lastCheck;
    if (last != null && !now.isBefore(last) && now.difference(last) < interval) return;
    _lastCheck = now;
    _busy = true;
    try {
      if (!_reported) {
        final current = await updater.readCurrentPatch();
        onRunningPatch(current?.number ?? 0);
        _reported = true;
      }
      if (last == null || _timer == null) return;
      final status = await updater.checkForUpdate();
      if (_timer != null && status == UpdateStatus.outdated) await updater.update();
    } catch (error) {
      onError(error);
    } finally {
      _busy = false;
    }
  }
}
