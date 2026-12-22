import 'dart:async';
import 'dart:isolate';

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

  /// Start only the local read during bootstrap. Even the SDK constructor
  /// probes native state synchronously, so keep it off the UI isolate.
  static Future<PatchUpdates?> prepare({
    required void Function(int) onRunningPatch,
    required void Function(Object) onError,
    Future<ShorebirdUpdater> Function()? createUpdater,
  }) async {
    try {
      final updater = await (createUpdater?.call() ?? Isolate.run(ShorebirdUpdater.new));
      if (!updater.isAvailable) return null;
      final updates = PatchUpdates(updater: updater, onRunningPatch: onRunningPatch, onError: onError);
      await updates._reportCurrent();
      return updates;
    } catch (error) {
      onError(error);
      return null;
    }
  }

  Future<void> _reportCurrent() async {
    if (_reported) return;
    try {
      final current = await updater.readCurrentPatch().timeout(const Duration(seconds: 2));
      onRunningPatch(current?.number ?? 0);
      _reported = true;
    } catch (error) {
      onError(error);
    }
  }

  void resume() {
    if (!updater.isAvailable || _timer != null) return;
    _schedule();
  }

  void pause() {
    _timer?.cancel();
    _timer = null;
  }

  void _schedule() {
    final now = _now();
    final last = _lastCheck;
    if (last != null && !now.isBefore(last)) {
      // A brief trip to the background must not restart the full interval.
      final remaining = interval - now.difference(last);
      if (remaining > Duration.zero) {
        _timer = Timer(remaining, _schedule);
        return;
      }
    }
    _timer = Timer(interval, _schedule);
    if (_busy) return;
    _lastCheck = now;
    unawaited(_refresh(first: last == null));
  }

  Future<void> _refresh({required bool first}) async {
    _busy = true;
    try {
      await _reportCurrent();
      if (first || _timer == null) return;
      final status = await updater.checkForUpdate();
      if (_timer != null && status == UpdateStatus.outdated) await updater.update();
    } catch (error) {
      onError(error);
    } finally {
      _busy = false;
    }
  }
}
