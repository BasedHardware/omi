import 'package:omi/services/devices/connectors/device_connection.dart';

/// Hourly pendant ring measures for the SCA-4753 fleet snapshot.
///
/// Built only from fresh ring INFO readings (read/write pointers, capacity,
/// `dropped`). The app's displayed on-device amount is never an input here: it
/// has shown 0 s while about 500k packets were unread. Numbers only; device
/// and ring ids are used to pair readings and never leave the phone.
class PendantRingObserver {
  PendantRingObserver({DateTime Function()? clock}) : _clock = clock ?? DateTime.now;

  static final PendantRingObserver instance = PendantRingObserver();

  /// Readings further apart than this are a gap (reconnect, background), not
  /// an interval: nothing is attributed across them.
  static const maxIntervalSeconds = 600;

  /// A reading older than this does not describe the ring now.
  static const freshSeconds = 900;

  /// Below this much measured time a rate or share is noise, not a sample.
  static const minMeasuredSeconds = 60;

  final DateTime Function() _clock;

  /// Whether a ring read is running now (wired to the ring sync).
  bool Function()? isReading;

  /// Whether the app is in the foreground with phone audio waiting to upload.
  bool Function()? foregroundWithPhoneBacklog;

  _Reading? _last;
  double _unreadSeconds = 0, _readSeconds = 0, _netPackets = 0;
  double _fgSeconds = 0, _fgNetPackets = 0;
  bool _droppedIncreased = false, _fullObserved = false;
  int _transfersStarted = 0, _transfersAbandoned = 0, _transfersCompleted = 0;

  void noteInfo(String deviceId, RingInfo info) {
    final now = _clock();
    final reading = _Reading(
        '$deviceId:${info.ringId}', now, info, isReading?.call() ?? false, foregroundWithPhoneBacklog?.call() ?? false);
    final previous = _last;
    _last = reading;
    if (info.capacityPackets > 0 && info.unreadPackets >= info.capacityPackets) _fullObserved = true;
    if (previous == null || previous.key != reading.key) return;
    final before = previous.info;
    // A write pointer that moved backwards is a reset ring: no interval spans it.
    if (info.writeSeq < before.writeSeq || info.readSeq < before.readSeq) return;
    if (info.droppedPackets > before.droppedPackets) _droppedIncreased = true;
    final seconds = now.difference(previous.at).inMilliseconds / 1000;
    if (seconds <= 0 || seconds > maxIntervalSeconds || before.unreadPackets <= 0) return;
    final drained = (before.unreadPackets - info.unreadPackets).toDouble();
    _unreadSeconds += seconds;
    _netPackets += drained;
    if (previous.reading) _readSeconds += seconds;
    if (previous.foregroundBacklog) {
      _fgSeconds += seconds;
      _fgNetPackets += drained;
    }
  }

  void noteDisconnected(String deviceId) {
    if (_last?.key.startsWith('$deviceId:') ?? false) _last = null;
  }

  void transferStarted() => _transfersStarted++;

  void transferFinished({required bool completed}) => completed ? _transfersCompleted++ : _transfersAbandoned++;

  /// Returns this hour's measures and starts the next hour. The latest reading
  /// is kept so the next hour's first interval can begin from it.
  PendantRingHour takeHour() {
    final now = _clock();
    final last = _last;
    final fresh = last != null && now.difference(last.at).inSeconds <= freshSeconds ? last.info : null;
    final hour = PendantRingHour(
      fillRatio: fresh == null || fresh.capacityPackets <= 0
          ? null
          : (fresh.unreadPackets / fresh.capacityPackets).clamp(0.0, 1.0).toDouble(),
      freshUnreadPackets: fresh?.unreadPackets,
      readShare: _unreadSeconds >= minMeasuredSeconds ? (_readSeconds / _unreadSeconds).clamp(0.0, 1.0) : null,
      netDrainPacketsPerSecond: _unreadSeconds >= minMeasuredSeconds ? _netPackets / _unreadSeconds : null,
      foregroundBacklogDrainPacketsPerSecond: _fgSeconds >= minMeasuredSeconds ? _fgNetPackets / _fgSeconds : null,
      droppedIncreased: _droppedIncreased,
      fullObserved: _fullObserved,
      transfersStarted: _transfersStarted,
      transfersAbandoned: _transfersAbandoned,
      transfersCompleted: _transfersCompleted,
    );
    _unreadSeconds = _readSeconds = _netPackets = _fgSeconds = _fgNetPackets = 0;
    _droppedIncreased = _fullObserved = false;
    _transfersStarted = _transfersAbandoned = _transfersCompleted = 0;
    return hour;
  }

  void reset() {
    _last = null;
    takeHour();
  }
}

class _Reading {
  _Reading(this.key, this.at, this.info, this.reading, this.foregroundBacklog);
  final String key;
  final DateTime at;
  final RingInfo info;
  final bool reading;
  final bool foregroundBacklog;
}

class PendantRingHour {
  const PendantRingHour({
    this.fillRatio,
    this.freshUnreadPackets,
    this.readShare,
    this.netDrainPacketsPerSecond,
    this.foregroundBacklogDrainPacketsPerSecond,
    this.droppedIncreased = false,
    this.fullObserved = false,
    this.transfersStarted = 0,
    this.transfersAbandoned = 0,
    this.transfersCompleted = 0,
  });

  /// Unread ÷ capacity from a fresh INFO reading; null without one.
  final double? fillRatio;
  final int? freshUnreadPackets;

  /// Share of connected seconds with unread data during which a read ran.
  final double? readShare;

  /// Net decrease in unread packets per second while unread data existed;
  /// negative when the ring filled faster than it was read.
  final double? netDrainPacketsPerSecond;

  /// The same, counting only foreground seconds with phone audio waiting.
  final double? foregroundBacklogDrainPacketsPerSecond;
  final bool droppedIncreased;
  final bool fullObserved;
  final int transfersStarted;
  final int transfersAbandoned;
  final int transfersCompleted;

  bool get observedRing =>
      fillRatio != null ||
      readShare != null ||
      droppedIncreased ||
      fullObserved ||
      transfersStarted + transfersAbandoned + transfersCompleted > 0;
}
