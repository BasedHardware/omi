import 'dart:math';

import 'package:omi/utils/analytics/registry/events.g.dart';

/// Which files a 503 refused, and how long the accepted ones had waited since their first refusal. Sums only,
/// for one event a day. The upload pacing owns and stores this, and never reads it to decide anything.
class WalRefusalRecovery {
  static const _buckets = [
    Duration(minutes: 10),
    Duration(hours: 1),
    Duration(hours: 6),
    Duration(days: 1),
    Duration(days: 3),
  ];

  /// A refused file is offered again within a day. One that was not has left the phone, or cannot be sent.
  static const _offered = Duration(days: 2);

  /// Refused files, by the ledger's hashed key. True while every refusal was for that recording alone.
  final Map<String, bool> _refused = {};
  final List<int> _waits = List.filled(_buckets.length + 1, 0);
  int _recordingOnly = 0;
  int _longestMs = 0;

  void refused(String id, {required bool recordingOnly}) => _refused[id] = (_refused[id] ?? true) && recordingOnly;

  bool has(String id) => _refused.containsKey(id);

  void forget(String id) => _refused.remove(id);

  void accepted(String id, int waitedMs) {
    final recordingOnly = _refused.remove(id);
    if (recordingOnly == null) return;
    final waited = max(0, waitedMs);
    final bucket = _buckets.indexWhere((limit) => waited < limit.inMilliseconds);
    _waits[bucket < 0 ? _buckets.length : bucket]++;
    if (recordingOnly) _recordingOnly++;
    _longestMs = max(_longestMs, waited);
  }

  int get _recovered => _waits.fold(0, (sum, count) => sum + count);

  bool get hasSums => _recovered > 0;

  /// The sums since the last call, which start again at zero, and the files that still wait. Null for neither.
  WalRefusalRecoveryDaily? take(DateTime now, Map<String, ({int deadlineMs, int baseSeconds, int firstMs})> waits) {
    final nowMs = now.millisecondsSinceEpoch;
    var waiting = 0;
    int? oldestMs;
    for (final id in _refused.keys) {
      final wait = waits[id];
      if (wait == null || wait.deadlineMs < nowMs - _offered.inMilliseconds) continue;
      waiting++;
      oldestMs = max(oldestMs ?? 0, nowMs - wait.firstMs);
    }
    final recovered = _recovered;
    final event = recovered + waiting == 0
        ? null
        : WalRefusalRecoveryDaily(
            recoveredCount: recovered,
            recordingWaitCount: _recordingOnly,
            waitUnder10mCount: _waits[0],
            wait10To60mCount: _waits[1],
            wait1To6hCount: _waits[2],
            wait6To24hCount: _waits[3],
            wait1To3dCount: _waits[4],
            waitOver3dCount: _waits[5],
            longestWaitMinutes: recovered == 0 ? null : _longestMs ~/ Duration.millisecondsPerMinute,
            stillWaitingCount: waiting,
            oldestWaitingHours: oldestMs == null ? null : oldestMs ~/ Duration.millisecondsPerHour,
          );
    _waits.fillRange(0, _waits.length, 0);
    _recordingOnly = _longestMs = 0;
    return event;
  }

  void clear() {
    _refused.clear();
    _waits.fillRange(0, _waits.length, 0);
    _recordingOnly = _longestMs = 0;
  }

  Map<String, Object> toJson() => {
        if (_refused.isNotEmpty) 'refused503': {for (final entry in _refused.entries) entry.key: entry.value ? 1 : 0},
        if (hasSums) 'recovered503': [_recordingOnly, _longestMs, ..._waits],
      };

  /// [known] drops a file whose wait was not stored.
  void load(Map<dynamic, dynamic> stored, bool Function(String id) known) {
    if (stored['refused503'] case final Map<String, dynamic> refused) {
      for (final entry in refused.entries) {
        if (known(entry.key)) _refused[entry.key] = entry.value == 1;
      }
    }
    if (stored['recovered503'] case [int recordingOnly, int longestMs, ...final waits]
        when waits.length == _waits.length && waits.every((count) => count is int && count >= 0)) {
      _recordingOnly = recordingOnly;
      _longestMs = longestMs;
      _waits.setAll(0, waits.cast<int>());
    }
  }
}
