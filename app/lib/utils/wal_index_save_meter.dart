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
    _emit('wal_index_save', fields);
  }

  /// A save that was not acknowledged, or a worker that ended. [reason] is the error's own text with every path
  /// cut out: what kind of failure, never which file.
  static void failed(String what, Object reason, {int? waitMicros}) {
    final text = '$reason'.replaceAll(RegExp(r"path = '[^']*'|/[^\s',)]+"), '<path>');
    _emit('wal_index_save_failed', {
      'what': what,
      if (waitMicros != null) 'wait_ms': (waitMicros / 100).round() / 10,
      'reason': text.length > 200 ? text.substring(0, 200) : text,
    });
  }

  static void _emit(String type, Map<String, Object?> fields) {
    final sink = sinkForTesting;
    if (sink != null) {
      sink(type, fields);
    } else {
      DebugLogManager.logEvent(type, fields).ignore();
    }
  }
}
