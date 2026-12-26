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

  // Live persistence being enabled is enough to change the WAL deadline,
  // but only an actual mark or durable write can retry a blocked handoff.
  final List<void Function(String)> _liveListeners = [];

  void addLiveListener(void Function(String) listener) => _liveListeners.add(listener);
  void removeLiveListener(void Function(String) listener) => _liveListeners.remove(listener);
  void notifyLiveChanged(String deviceId) => _notify(_liveListeners, deviceId);

  // The last moment at which a frame of this connection can still be proven.
  final List<void Function(String)> _endingListeners = [];

  void addEndingListener(void Function(String) listener) => _endingListeners.add(listener);
  void removeEndingListener(void Function(String) listener) => _endingListeners.remove(listener);
  void notifyConnectionEnding(String deviceId) => _notify(_endingListeners, deviceId);
  void notifyCustodyProgress(String deviceId) => _notify(_progressListeners, deviceId);

  void _notify(List<void Function(String)> listeners, String deviceId) {
    if (listeners.isEmpty) return;
    for (final listener in List.of(listeners)) {
      try {
        listener(deviceId);
      } catch (e) {
        Logger.debug('RingCustodyProgress: listener failed: $e');
      }
    }
  }
}
