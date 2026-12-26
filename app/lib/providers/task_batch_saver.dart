import 'dart:async';
import 'dart:math';

/// Saves one field of many tasks (their order or their indent) shortly after the person stops
/// changing it.
///
/// A save the server did not take keeps its values and is tried again a few times; a value changed
/// meanwhile wins. After the last try [onNotSaved] is called once and the values stay in [unsaved]:
/// the list keeps showing them, and [retry] sends them after the next list read.
class TaskBatchSaver {
  TaskBatchSaver({required this.field, required this.send, required this.onSaved, required this.onNotSaved});

  static const _settle = Duration(milliseconds: 500);
  static const _retries = [Duration(seconds: 3), Duration(seconds: 15)];

  /// The server refuses a longer batch.
  static const _batchLimit = 500;

  final String field;
  final Future<bool> Function(List<Map<String, dynamic>> items) send;

  /// The server took a batch.
  final void Function() onSaved;
  final void Function() onNotSaved;

  final Map<String, int> _pending = {};
  Map<String, int> _sending = const {};
  Timer? _timer;
  int _failures = 0;
  int _generation = 0;

  /// What a list read may not have yet.
  Map<String, int> get unsaved => {..._sending, ..._pending};

  void add(Map<String, int> values) {
    _pending.addAll(values);
    _failures = 0;
    _schedule(_settle);
  }

  /// Sends the values of a failed save now instead of at the next try: the server answers again.
  void retry() {
    if (_pending.isNotEmpty && _failures > 0) _schedule(Duration.zero);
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
    _sending = const {};
    _failures = 0;
  }

  void _schedule(Duration delay) {
    _timer?.cancel();
    // One request at a time, so an older one cannot land after a newer one.
    if (_sending.isEmpty) _timer = Timer(delay, _flush);
  }

  List<Map<String, dynamic>> _items(Map<String, int> values) => [
        for (final MapEntry(key: id, :value) in values.entries) {'id': id, field: value},
      ];

  Future<void> _flush() async {
    if (_pending.isEmpty) return;
    final generation = _generation;
    final batch = Map.fromEntries(_pending.entries.take(_batchLimit));
    batch.keys.forEach(_pending.remove);
    _sending = batch;
    var saved = false;
    try {
      saved = await send(_items(batch));
    } catch (_) {} // omi-ux-allow: silent-catch -- retried below, then reported through onNotSaved
    if (generation != _generation) return;
    _sending = const {};

    if (saved) {
      _failures = 0;
      onSaved();
      if (_pending.isNotEmpty) _schedule(Duration.zero);
      return;
    }
    batch.forEach((id, value) => _pending.putIfAbsent(id, () => value));
    final tries = _failures++;
    if (tries < _retries.length) return _schedule(_retries[tries]);
    if (tries == _retries.length) onNotSaved();
  }
}
