import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/wal_index_worker.dart';

/// Reports what each save of the recorded-audio index cost: how long the caller waited, how long the write
/// took, how many rows and bytes it wrote and how many rows the index holds. Counts only; never a file name
/// or row content. Saves per minute follow from the lines' own times.
abstract final class WalIndexSaveMeter {
  static void Function(String type, Map<String, Object?> fields)? sinkForTesting;

  static void record(WalIndexWrite write, {int? waitMicros}) {
    final fields = <String, Object?>{
      'kind': write.kind,
      if (waitMicros != null) 'wait_ms': (waitMicros / 100).round() / 10,
      'write_ms': (write.micros / 100).round() / 10,
      'bytes': write.bytes,
      'rows': write.rows,
      'total_rows': write.total,
    };
    final sink = sinkForTesting;
    if (sink != null) {
      sink('wal_index_save', fields);
    } else {
      DebugLogManager.logEvent('wal_index_save', fields).ignore();
    }
  }
}
