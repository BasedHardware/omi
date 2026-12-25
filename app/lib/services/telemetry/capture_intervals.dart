// Prospective, account-scoped counters for the private chunk report. No audio,
// file names, device identifiers or transport handles enter this buffer.
import 'dart:async';
import 'dart:convert';

class CaptureIntervals {
  static CaptureIntervals? active;
  static const _fields = [
    'start_ms',
    'end_ms',
    'ble_frames',
    'persisted_frames',
    'upload_attempts',
    'receipts',
    'pending_ranges',
    'pending_wals',
  ];
  static const _limit = 192;
  final String owner;
  final int consent;
  final bool Function() eligible;
  final int Function() now;
  final int? Function() pendingRanges;
  final int? Function() pendingWals;
  final Future<bool> Function(String) save;
  final _rows = <List<int?>>[];
  int? _start;
  bool _listening = false;
  int _received = 0;
  int _persisted = 0;
  bool _merge = false;

  CaptureIntervals({
    required this.owner,
    required this.consent,
    required this.eligible,
    required this.now,
    required this.pendingRanges,
    required this.pendingWals,
    required this.save,
    required String saved,
  }) {
    if (saved.isEmpty) return;
    try {
      final data = jsonDecode(saved);
      if (data['consent'] != consent) return;
      var previous = consent;
      for (final raw in data['rows'] as List) {
        final row = List<int?>.from(raw as List);
        if (row.length != _fields.length ||
            row[0]! < previous ||
            row[1]! <= row[0]! ||
            row[1]! - row[0]! > 600000 ||
            row.sublist(3, 6).contains(null) ||
            row.skip(2).whereType<int>().any((n) => n < 0 || n > 2147483647) ||
            _rows.length >= _limit) {
          throw const FormatException();
        }
        previous = row[1]!;
        _rows.add(row);
      }
    } catch (_) {
      _rows.clear();
    }
  }

  // The BLE hot path does no I/O. A continuation is not another frame.
  void receivedFrame(String uid) {
    if (uid == owner && _listening) _received++;
  }

  void journaledFrame(String uid) {
    if (uid == owner && _listening) _persisted++;
  }

  void listen(String uid, bool listening) {
    if (uid != owner) return;
    final at = now();
    checkpoint(at: at);
    if (_listening != listening) _merge = false;
    _listening = listening && eligible();
    _start = _listening ? at : null;
  }

  void transfer(String uid, {int persisted = 0, int attempts = 0, int receipts = 0}) {
    if (uid != owner) return;
    _persisted += persisted;
    checkpoint(attempts: attempts, receipts: receipts);
  }

  // The existing 15-second continuity check witnesses silent intervals. Never
  // extend an observation of zero across a suspended timer or a cold restart.
  void checkpoint({int? at, int attempts = 0, int receipts = 0, bool boundary = false}) {
    try {
      final end = at ?? now();
      final start = _start;
      final received = _received;
      final persisted = _persisted;
      _received = _persisted = 0;
      _start = _listening ? end : null;
      if (!eligible() || end <= consent) {
        _merge = false;
        _start = null;
        _listening = false;
        return;
      }
      final observed = _listening && start != null && end > start && end - start <= 30000;
      if (received + persisted + attempts + receipts == 0 && !observed) {
        if (start != end || boundary) _merge = false;
        return;
      }
      final ble = observed || received > 0 ? received : null;
      final last = _rows.lastOrNull;
      if (last != null && last[1]! > end) return;
      final from = start != null && start < end && end - start <= 300000 ? start : end - 1;
      final merge = last != null &&
          (last[1] == end ||
              (_merge &&
                  last[1]! <= from &&
                  from - last[1]! <= 30000 &&
                  end - last[0]! <= 300000 &&
                  (last[2] == null) == (ble == null) &&
                  (observed || !_listening)));
      final row = merge ? last : <int?>[from, end, ble == null ? null : 0, 0, 0, 0, null, null];
      row[1] = end;
      if (ble != null) row[2] = (row[2] ?? 0) + ble;
      row[3] = row[3]! + persisted;
      row[4] = row[4]! + attempts;
      row[5] = row[5]! + receipts;
      row[6] = _snapshot(pendingRanges);
      row[7] = _snapshot(pendingWals);
      if (!merge) _rows.add(row);
      _merge = !boundary;
      _rows.removeWhere((r) => end - r[0]! > const Duration(days: 1).inMilliseconds);
      if (_rows.length > _limit) _rows.removeAt(0);
      unawaited(save(jsonEncode({'consent': consent, 'rows': _rows})).catchError((Object _) => false));
    } catch (_) {
      // A failed observation must never affect capture, retirement or replay.
    }
  }

  int? _snapshot(int? Function() read) {
    try {
      return read();
    } catch (_) {
      return null;
    }
  }

  List<Map<String, int>> intervals(int since, int until) => !eligible()
      ? []
      : [
          for (final row in _rows)
            if (row[0]! >= since && row[1]! <= until && until - row[0]! <= const Duration(days: 1).inMilliseconds)
              {
                for (final (i, value) in row.indexed)
                  if (value != null) _fields[i]: value
              },
        ];
}
