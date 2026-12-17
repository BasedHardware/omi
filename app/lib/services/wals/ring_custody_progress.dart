import 'package:omi/utils/logger.dart';

/// Progress hints from pendant ring custody: a live mark was observed, or live frames became durable.
///
/// Observation only. A listener cannot change proof, persistence or ADVANCE; it re-reads custody state
/// (capture policy uses it to re-check a locked-phone park and a refused native handoff, SCA-9445).
/// Called synchronously after the state change; a throwing listener is ignored.
mixin RingCustodyProgress {
  final List<void Function(String deviceId)> _progressListeners = [];

  void addProgressListener(void Function(String deviceId) listener) => _progressListeners.add(listener);

  void removeProgressListener(void Function(String deviceId) listener) => _progressListeners.remove(listener);

  void notifyCustodyProgress(String deviceId) {
    if (_progressListeners.isEmpty) return;
    for (final listener in List.of(_progressListeners)) {
      try {
        listener(deviceId);
      } catch (e) {
        Logger.debug('RingCustodyProgress: listener failed: $e');
      }
    }
  }
}
