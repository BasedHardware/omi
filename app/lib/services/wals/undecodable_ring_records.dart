// Which pendant ring records that do not decode the phone may keep as raw bytes
// and release (PENDANT_RING_CUSTODY.md §11). Owned by one ring reader.
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/debug_log_manager.dart';

class UndecodableRingRecords {
  /// Kill switch. On by default: only an explicit true leaves the record, and
  /// everything behind it, on the pendant.
  static const killSwitchFlag = 'mobile-ring-raw-record-off';

  /// A decoder bug or an unknown format must not empty the pendant into raw files.
  static const maxKeptPerConnection = 3;

  @visibleForTesting
  static bool Function(String)? readFlag;

  @visibleForTesting
  static void Function(Map<String, dynamic>)? reporter;

  static bool get enabled {
    try {
      return !(readFlag ?? AnalyticsManager().isBooleanFeatureEnabledCached)(killSwitchFlag);
    } catch (_) {
      return true;
    }
  }

  ({Object read, String device, int ringId, int seq, Uint8List record})? _seen;
  (Object, int)? _connection;
  int _kept = 0;
  bool _capReported = false;

  void forget() => _seen = null;

  /// Whether the record may be kept now: an earlier READ of the pendant returned
  /// the same bytes for it, and this connection has not kept too many. Anything
  /// else remembers the record and refuses it. [read] identifies one READ command.
  bool confirms(
      {required Object read,
      required (Object, int) connection,
      required String device,
      required int ringId,
      required int seq,
      required Uint8List record,
      String? firmware}) {
    if (_connection != connection) {
      _connection = connection;
      _kept = 0;
      _capReported = false;
    }
    final seen = _seen;
    final same = seen != null &&
        !identical(seen.read, read) &&
        seen.device == device &&
        seen.ringId == ringId &&
        seen.seq == seq &&
        listEquals(seen.record, record);
    if (!same) {
      _seen = (read: read, device: device, ringId: ringId, seq: seq, record: Uint8List.fromList(record));
      return false;
    }
    if (_kept < maxKeptPerConnection) return true;
    if (!_capReported) {
      _capReported = true;
      _report('session_cap', firmware);
    }
    return false;
  }

  /// [count] records are durable on the phone.
  void noteKept(int count, String? firmware) {
    _kept += count;
    _report('kept', firmware);
  }

  /// Counts only: never a byte, position or identity of the record.
  void _report(String outcome, String? firmware) {
    final fields = <String, dynamic>{'outcome': outcome, 'kept_this_connection': _kept, 'firmware': firmware};
    try {
      if (reporter case final report?) return report(fields);
      DebugLogManager.logEvent('undecodable_ring_record', fields);
      AnalyticsManager().track('Undecodable Ring Record', properties: fields);
    } catch (_) {
      // Reporting cannot change custody.
    }
  }
}
