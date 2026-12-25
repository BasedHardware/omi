import 'dart:async';
import 'dart:math';

import 'package:omi/utils/logger.dart';

/// Saves one field of many tasks (their order or their indent) shortly after the reader stops
/// changing it.
///
/// A save the server did not take keeps its values and is tried again a few times; a value the
/// reader changed meanwhile wins. When the last try fails they are dropped and [onLost] is called,
/// so a change that will not survive a reload is never silent.
class TaskBatchSaver {
  TaskBatchSaver({required this.field, required this.send, required this.onLost});

  static const _settle = Duration(milliseconds: 500);
  static const _retries = [Duration(seconds: 3), Duration(seconds: 15)];

  /// The server refuses a longer batch.
  static const _batchLimit = 500;

  final String field;
  final Future<bool> Function(List<Map<String, dynamic>> items) send;
  final void Function() onLost;

  final Map<String, int> _pending = {};
  Timer? _timer;
  bool _sending = false;
  int _failures = 0;
  int _generation = 0;

  void add(Map<String, int> values) {
    _pending.addAll(values);
    _failures = 0;
    _schedule(_settle);
  }

  /// Sends what is still waiting, once, when nobody is left to retry or to be told.
  void close() {
    final last = _items(_pending);
    clear();
    for (var start = 0; start < last.length; start += _batchLimit) {
      unawaited(send(last.sublist(start, min(start + _batchLimit, last.length))));
    }
  }

  void clear() {
    _generation++;
    _timer?.cancel();
    _pending.clear();
    _failures = 0;
    _sending = false;
  }

  void _schedule(Duration delay) {
    _timer?.cancel();
    // One request at a time, so an older one cannot land after a newer one.
    if (!_sending) _timer = Timer(delay, _flush);
  }

  List<Map<String, dynamic>> _items(Map<String, int> values) => [
        for (final MapEntry(key: id, :value) in values.entries) {'id': id, field: value},
      ];

  Future<void> _flush() async {
    if (_pending.isEmpty) return;
    final generation = _generation;
    final batch = Map.fromEntries(_pending.entries.take(_batchLimit));
    batch.keys.forEach(_pending.remove);
    _sending = true;
    var saved = false;
    try {
      saved = await send(_items(batch));
    } catch (e) {
      // omi-ux-allow: silent-catch -- retried below, then reported through onLost
      Logger.debug('Task $field save failed: ${e.runtimeType}');
    }
    if (generation != _generation) return;
    _sending = false;

    if (saved) {
      _failures = 0;
      if (_pending.isNotEmpty) _schedule(Duration.zero);
      return;
    }
    batch.forEach((id, value) => _pending.putIfAbsent(id, () => value));
    if (_failures == _retries.length) {
      clear();
      onLost();
      return;
    }
    _schedule(_retries[_failures++]);
  }
}
