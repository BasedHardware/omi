import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'package:omi/utils/off_ui_isolate.dart';

/// Durable, owner-scoped proof that the phone already holds Watch audio.
/// Absence/corruption of proof can only keep a recovery copy, never discard it.
class WatchLiveCoverage {
  WatchLiveCoverage(this.directory, {DateTime Function()? now}) : _now = now ?? DateTime.now;
  final Future<Directory> Function() directory;
  final DateTime Function() _now;
  Future<void> _tail = Future.value();
  static const ttl = Duration(days: 7);

  Future<Map<String, List<(double, double)>>> _read({bool serverReachable = true}) async {
    try {
      final file = File('${(await directory()).path}/watch_live_coverage.json');
      if (!await file.exists()) return {};
      final raw = await file.readAsString();
      final decoded =
          await offUiIsolate(() => jsonDecode(raw) as Map<String, dynamic>, size: raw.length, threshold: 16 * 1024);
      final cutoff = _now().millisecondsSinceEpoch / 1000 - ttl.inSeconds;
      // Version 1 counted transport sends as proof; version 2 counted unconfirmed,
      // refused, and transcript-only live WALs as server-reachable; never trust either for deletion.
      // Version 3 also inferred a completed upload from two timestamps. Keep its
      // local ranges for deferral, but rebuild server coverage from audio proof.
      if (decoded['version'] != 4 && (serverReachable || decoded['version'] != 3)) return {};
      final buckets = decoded[serverReachable ? 'reachable' : 'durable'] as Map<String, dynamic>;
      return buckets.map((owner, value) => MapEntry(
          owner,
          (value as List)
              .map((r) => ((r[0] as num).toDouble(), (r[1] as num).toDouble()))
              .where((r) => r.$2 > cutoff && r.$2 > r.$1)
              .map((r) => (max(r.$1, cutoff), r.$2))
              .toList()));
    } catch (_) {
      return {};
    }
  }

  Future<void> record(String owner, double start, double end, {required bool serverReachable}) =>
      recordMany([(owner, start, end, serverReachable)]);

  Future<void> recordMany(
    List<(String, double, double, bool)> records, {
    List<(String, double, double)> pruneDurable = const [],
  }) {
    final work = _tail.then((_) async {
      if (records.isEmpty && pruneDurable.isEmpty) return;
      final payload = <String, dynamic>{'version': 4};
      for (final reachable in [false, true]) {
        final all = await _read(serverReachable: reachable);
        final cutoff = _now().millisecondsSinceEpoch / 1000 - ttl.inSeconds;
        if (!reachable && pruneDurable.isNotEmpty) {
          for (final prune in pruneDurable) {
            final existing = all[prune.$1];
            if (existing == null || existing.isEmpty || prune.$3 <= prune.$2) continue;
            all[prune.$1] = _subtractInterval(existing, prune.$2, prune.$3);
          }
        }
        for (final record in records) {
          final (owner, start, end, canReachServer) = record;
          if (owner.isEmpty || end <= start || end <= cutoff || (reachable && !canReachServer)) continue;
          all.putIfAbsent(owner, () => []).add((max(start, cutoff), end));
        }
        for (final owner in all.keys.toList()) {
          final ranges = all[owner]!..sort((a, b) => a.$1.compareTo(b.$1));
          final merged = <(double, double)>[];
          for (final r in ranges) {
            if (merged.isNotEmpty && r.$1 <= merged.last.$2) {
              final last = merged.removeLast();
              merged.add((last.$1, max(last.$2, r.$2)));
            } else {
              merged.add(r);
            }
          }
          if (merged.isEmpty) {
            all.remove(owner);
          } else {
            all[owner] = merged;
          }
        }
        payload[reachable ? 'reachable' : 'durable'] =
            all.map((k, v) => MapEntry(k, v.map((r) => [r.$1, r.$2]).toList()));
      }
      final file = File('${(await directory()).path}/watch_live_coverage.json');
      final tmp = File('${file.path}.tmp');
      await tmp.writeAsString(await _encode(payload), flush: true);
      await tmp.rename(file.path);
    });
    _tail = work.catchError((_) {});
    return work;
  }

  // Static, so the worker receives only [payload]: next to `_tail` the closure
  // would also carry this object's pending future, which cannot cross isolates.
  static Future<String> _encode(Map<String, dynamic> payload) =>
      offUiIsolate(() => jsonEncode(payload), size: payload.toString().length, threshold: 16 * 1024);

  static List<(double, double)> _subtractInterval(List<(double, double)> ranges, double pStart, double pEnd) {
    final remaining = <(double, double)>[];
    for (final r in ranges) {
      if (r.$2 <= pStart || r.$1 >= pEnd) {
        remaining.add(r);
      } else {
        if (r.$1 < pStart) remaining.add((r.$1, pStart));
        if (r.$2 > pEnd) remaining.add((pEnd, r.$2));
      }
    }
    return remaining;
  }

  Future<bool> covers(String owner, double start, double end, {bool serverReachable = true}) async {
    await _tail;
    if (end <= start) return false;
    final ranges = (await _read(serverReachable: serverReachable))[owner] ?? [];
    return intervalCovered(ranges, start, end);
  }

  /// Time overlap can defer an upload, but can never prove the files identical.
  static bool intervalCovered(List<(double, double)> ranges, double start, double end) {
    if (!start.isFinite || !end.isFinite || end <= start || ranges.isEmpty) return false;
    final sorted = List<(double, double)>.of(ranges)..sort((a, b) => a.$1.compareTo(b.$1));
    var frontier = start;
    for (final r in sorted) {
      if (!r.$1.isFinite || !r.$2.isFinite || r.$1 > frontier) return false;
      frontier = max(frontier, r.$2);
      if (frontier >= end) return true;
    }
    return false;
  }
}
