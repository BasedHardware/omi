// Persists exact-file coverage retry pacing across restarts. The WAL ledger
// remains the authority for audio bytes and their final disposition.
import 'dart:convert';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';

typedef CoverageWait = ({int firstMs, int dueMs, int nextRecoveryMs, bool retain});

/// Account-scoped pacing for exact sealed files. A bundle ticket is only a
/// reusable hint, and never moves a member's first observation forward.
class WalCoverageWaits {
  WalCoverageWaits(this._now, this._read, this._write);

  final DateTime Function() _now;
  final String Function(String key) _read;
  final Future<bool> Function(String key, String value) _write;

  static const header = 'x-omi-wal-coverage';
  static const recoveryHeader = 'x-omi-wal-coverage-recovery';
  static final recoveryGrantPattern = RegExp(r'^[0-9]{10}\.[0-9a-f]{64}$');
  static const maxWait = Duration(minutes: 30);
  static const recoveryAfter = Duration(hours: 24);
  static const _recoveryCaptureAge = Duration(days: 28);
  static final _captureStamp = RegExp(r'_([0-9]{13}|[0-9]{10}(?:\.[0-9]+)?)\.bin$');

  static int recoveryAt(String name, int firstMs) {
    final stamp = _captureStamp.firstMatch(name)?.group(1);
    final capture = double.tryParse(stamp ?? '');
    final afterWait = firstMs + recoveryAfter.inMilliseconds;
    if (capture == null) return afterWait;
    final captureMs = capture > 10000000000 ? capture.floor() : (capture * 1000).floor();
    return min(afterWait, captureMs + _recoveryCaptureAge.inMilliseconds);
  }

  static String _key(Object value) => sha256.convert(utf8.encode(jsonEncode(value))).toString();

  static String bundleKey(String device, String url, List<Map<String, String>> claims) =>
      _key([device, url, ...claims.map(_fileKey).toList()..sort()]);

  static String _fileKey(Map<String, String> claim) => _key([claim['name'], claim['sha256']]);
  // The sync drain checks every WAL's pacing on each batch turn; these hashes
  // are pure, so each name is hashed once per process (bounded).
  static final _nameKeys = <String, String>{};
  static final _ownerKeys = <String, String>{};
  static String _memoKey(Map<String, String> memo, String value, String Function() compute) {
    final known = memo[value];
    if (known != null) return known;
    if (memo.length >= 8192) memo.clear();
    return memo[value] = compute();
  }

  static String _nameKey(String name) => _memoKey(_nameKeys, name, () => _key(name));
  static String _ownerKey(String owner) => _memoKey(_ownerKeys, owner, () => 'walCoverageWaitsV1.${_key(owner)}');

  static final _ticketPattern = RegExp(r'^[0-9]{10}\.[0-9a-f]{64}\.[0-9a-f]{64}\.[0-9]{1,10}\.[0-9a-f]{64}$');

  String? _cachedKey;
  String? _cachedRaw;
  _CoverageIndex? _cachedIndex;

  int get _nowMs => _now().millisecondsSinceEpoch;

  bool validTicket(String? ticket) {
    if (ticket == null || !_ticketPattern.hasMatch(ticket)) return false;
    final remainingMs = int.parse(ticket.substring(0, 10)) * 1000 - _nowMs;
    return remainingMs > 0 && remainingMs <= const Duration(minutes: 90).inMilliseconds;
  }

  static final _emptyIndex = _CoverageIndex(const {}, const {});

  /// Zero-allocation basename matching `Uri.file(filePath).pathSegments.last`
  /// for POSIX and Windows paths (spaces, `%`, relative paths, trailing
  /// separators, `.` / `..`), without allocating a `Uri` or `List<String>`.
  static String basename(String filePath) {
    final len = filePath.length;
    if (len == 0) return '';
    var start = 0;
    for (var i = len - 1; i >= 0; i--) {
      final c = filePath.codeUnitAt(i);
      if (c == 0x2F || c == 0x5C) {
        start = i + 1;
        break;
      }
    }
    if (start == len) return '';
    final segLen = len - start;
    if (segLen == 1 && filePath.codeUnitAt(start) == 0x2E) return '';
    if (segLen == 2 && filePath.codeUnitAt(start) == 0x2E && filePath.codeUnitAt(start + 1) == 0x2E) return '';
    return start == 0 ? filePath : filePath.substring(start);
  }

  _CoverageIndex _load(String owner) {
    if (owner.isEmpty) return _emptyIndex;
    final key = _ownerKey(owner);
    final raw = _read(key);
    if (_cachedKey == key && _cachedRaw == raw && _cachedIndex != null) return _cachedIndex!;
    _cachedKey = key;
    _cachedRaw = raw;
    return _cachedIndex = _decode(raw);
  }

  _CoverageIndex _decode(String raw) {
    if (raw.isEmpty) return _CoverageIndex({}, {});
    try {
      final json = jsonDecode(raw);
      if (json is Map<String, dynamic>) {
        final files = json['files'];
        final tickets = json['tickets'];
        if (files is Map<String, dynamic> && tickets is Map<String, dynamic>) {
          return _CoverageIndex(
            {
              for (final entry in files.entries)
                if (entry.value case {'id': String id, 'first': int first, 'due': int due} when first > 0 && due > 0)
                  entry.key: (
                    id: id,
                    wait: (
                      firstMs: first,
                      dueMs: due,
                      nextRecoveryMs: _nextRecovery(entry.value as Map<dynamic, dynamic>),
                      retain: (entry.value as Map<dynamic, dynamic>)['retain'] == true,
                    ),
                  ),
            },
            {
              for (final entry in tickets.entries)
                if (entry.value case String ticket when validTicket(ticket)) entry.key: ticket,
            },
          );
        }
      }
    } on FormatException {
      // A lost pacing hint leaves the original file in the WAL ledger.
    }
    return _CoverageIndex({}, {});
  }

  static int _nextRecovery(Map<dynamic, dynamic> value) =>
      value['nextRecovery'] is int ? value['nextRecovery'] as int : 0;

  bool hasAnyTracked(String owner) => owner.isNotEmpty && _load(owner).files.isNotEmpty;

  bool hasTrackedName(String owner, String name) {
    if (owner.isEmpty) return false;
    final index = _load(owner);
    if (index.files.isEmpty) return false;
    return index.lookup(name) != null;
  }

  bool hasTrackedFilePath(String owner, String? filePath) {
    if (filePath == null || filePath.isEmpty || owner.isEmpty) return false;
    final index = _load(owner);
    if (index.files.isEmpty) return false;
    return index.lookup(basename(filePath)) != null;
  }

  bool recoveryDue(String owner, String name) {
    if (owner.isEmpty) return false;
    final index = _load(owner);
    if (index.files.isEmpty) return false;
    final known = index.lookup(name);
    return known != null && _nowMs >= known.recoveryAtMs;
  }

  bool recoveryDueForFilePath(String owner, String? filePath) {
    if (filePath == null || filePath.isEmpty || owner.isEmpty) return false;
    final index = _load(owner);
    if (index.files.isEmpty) return false;
    final known = index.lookup(basename(filePath));
    return known != null && _nowMs >= known.recoveryAtMs;
  }

  bool isPaced(String owner, String name) {
    if (owner.isEmpty) return false;
    final index = _load(owner);
    if (index.files.isEmpty) return false;
    return _isPacedIn(index, name);
  }

  bool isPacedFilePath(String owner, String? filePath) {
    if (filePath == null || filePath.isEmpty || owner.isEmpty) return false;
    final index = _load(owner);
    if (index.files.isEmpty) return false;
    // Past the latest due or recovery time no wait can pace anything: answer
    // without the basename, hash or capture-stamp parse.
    if (_nowMs >= index.pacedUntilMs) return false;
    return _isPacedIn(index, basename(filePath));
  }

  /// Names hashed and parsed so far, for tests.
  @visibleForTesting
  static int lookupMissesForTesting = 0;

  bool _isPacedIn(_CoverageIndex index, String name) {
    final now = _nowMs;
    if (now >= index.pacedUntilMs) return false;
    final known = index.lookup(name);
    if (known == null) return false;
    final wait = known.wait;
    if (now < known.recoveryAtMs) {
      return now < wait.dueMs && wait.dueMs <= now + maxWait.inMilliseconds;
    }
    return wait.retain || (now < wait.nextRecoveryMs && wait.nextRecoveryMs <= now + recoveryAfter.inMilliseconds);
  }

  CoverageWait? waitFor(String owner, Map<String, String> claim) {
    if (owner.isEmpty) return null;
    final index = _load(owner);
    if (index.files.isEmpty) return null;
    return index.waitFor(claim);
  }

  String? ticketFor(String owner, String key) {
    if (owner.isEmpty) return null;
    final tickets = _load(owner).tickets;
    if (tickets.isEmpty) return null;
    final ticket = tickets[key];
    return validTicket(ticket) ? ticket : null;
  }

  Future<void> remember(
    String owner,
    List<Map<String, String>> claims,
    String key,
    String? ticket,
    int retrySeconds,
  ) async {
    if (owner.isEmpty) return;
    final index = _load(owner);
    final now = _nowMs;
    final delay = min(max(1, retrySeconds), maxWait.inSeconds);
    for (final claim in claims) {
      final previous = index.waitFor(claim);
      final first = previous?.firstMs ?? now;
      final bound = recoveryAt(claim['name']!, first);
      final proposedDue = now + delay * 1000;
      index.files[_nameKey(claim['name']!)] = (
        id: _fileKey(claim),
        wait: (
          firstMs: first,
          dueMs: min(proposedDue, bound),
          nextRecoveryMs: previous?.nextRecoveryMs ?? 0,
          retain: previous?.retain ?? false,
        ),
      );
    }
    index.tickets.removeWhere((_, value) => !validTicket(value));
    if (ticket != null && validTicket(ticket)) index.tickets[key] = ticket;
    await _save(owner, index);
  }

  /// Checkpoint before requesting a grant so restart and lost responses cannot
  /// cause another full recovery send in the same day.
  Future<bool> reserveRecovery(String owner, Map<String, String> claim) async {
    final index = _load(owner);
    final name = claim['name']!;
    final wait = index.waitFor(claim);
    if (owner.isEmpty || wait == null || !recoveryDue(owner, name) || isPaced(owner, name)) return false;
    index.files[_nameKey(name)] = (
      id: _fileKey(claim),
      wait: (
        firstMs: wait.firstMs,
        dueMs: wait.dueMs,
        nextRecoveryMs: _nowMs + recoveryAfter.inMilliseconds,
        retain: false,
      ),
    );
    return _save(owner, index);
  }

  Future<void> retainLocally(String owner, Map<String, String> claim) async {
    if (owner.isEmpty) return;
    final index = _load(owner);
    final wait = index.waitFor(claim);
    if (wait == null) return;
    index.files[_nameKey(claim['name']!)] = (
      id: _fileKey(claim),
      wait: (firstMs: wait.firstMs, dueMs: wait.dueMs, nextRecoveryMs: wait.nextRecoveryMs, retain: true),
    );
    await _save(owner, index);
  }

  Future<void> clear(String owner, List<Map<String, String>> claims, String key) async {
    if (owner.isEmpty || claims.isEmpty) return;
    final index = _load(owner);
    var changed = index.tickets.remove(key) != null;
    for (final claim in claims) {
      if (index.waitFor(claim) != null) {
        index.files.remove(_nameKey(claim['name']!));
        changed = true;
      }
    }
    if (changed) await _save(owner, index);
  }

  Future<bool> _save(String owner, _CoverageIndex index) async {
    // Every caller has just changed index.files.
    index.invalidate();
    try {
      return await _write(
        _ownerKey(owner),
        jsonEncode({
          'files': {
            for (final entry in index.files.entries)
              entry.key: {
                'id': entry.value.id,
                'first': entry.value.wait.firstMs,
                'due': entry.value.wait.dueMs,
                if (entry.value.wait.nextRecoveryMs > 0) 'nextRecovery': entry.value.wait.nextRecoveryMs,
                if (entry.value.wait.retain) 'retain': true,
              },
          },
          'tickets': index.tickets,
        }),
      );
    } catch (_) {
      // Keep the pacing hint in memory if preferences are unavailable.
      return false;
    }
  }
}

class _CoverageIndex {
  _CoverageIndex(this.files, this.tickets);

  final Map<String, ({String id, CoverageWait wait})> files;
  final Map<String, String> tickets;

  // Per basename: its wait and recovery time, or null when untracked. The
  // drain asks about every WAL on each batch turn; this answers repeats
  // without hashing the name or parsing its capture stamp again.
  final _byName = <String, ({CoverageWait wait, int recoveryAtMs})?>{};
  int? _pacedUntil;

  /// No file is paced at or after this time (a retained file paces forever).
  int get pacedUntilMs => _pacedUntil ??= _computePacedUntil();

  int _computePacedUntil() {
    var until = 0;
    for (final state in files.values) {
      final wait = state.wait;
      if (wait.retain) return _forever;
      until = max(until, max(wait.dueMs, wait.nextRecoveryMs));
    }
    return until;
  }

  static const _forever = 0x7fffffffffffffff;

  ({CoverageWait wait, int recoveryAtMs})? lookup(String name) {
    final cached = _byName[name];
    if (cached != null || _byName.containsKey(name)) return cached;
    WalCoverageWaits.lookupMissesForTesting++;
    if (_byName.length >= 16384) _byName.clear();
    final wait = files[WalCoverageWaits._nameKey(name)]?.wait;
    return _byName[name] =
        wait == null ? null : (wait: wait, recoveryAtMs: WalCoverageWaits.recoveryAt(name, wait.firstMs));
  }

  void invalidate() {
    _byName.clear();
    _pacedUntil = null;
  }

  CoverageWait? waitFor(Map<String, String> claim) {
    if (files.isEmpty) return null;
    final state = files[WalCoverageWaits._nameKey(claim['name']!)];
    if (state == null) return null;
    return state.id == WalCoverageWaits._fileKey(claim) ? state.wait : null;
  }
}
