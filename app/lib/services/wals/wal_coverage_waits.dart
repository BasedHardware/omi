// Persists exact-file coverage retry pacing across restarts. The WAL ledger
// remains the authority for audio bytes and their final disposition.
import 'dart:convert';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:omi/utils/hot_path.dart';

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

  static String _key(Object value) {
    keyHashesForTesting++;
    return sha256.convert(utf8.encode(jsonEncode(value))).toString();
  }

  /// SHA-256 keys computed so far, for tests.
  @visibleForTesting
  static int keyHashesForTesting = 0;

  static String bundleKey(String device, String url, List<Map<String, String>> claims) =>
      _key([device, url, ...claims.map(_fileKey).toList()..sort()]);

  static String _fileKey(Map<String, String> claim) => _key([claim['name'], claim['sha256']]);
  // Writers hash a claim's name to its stored key; these hashes are pure, so
  // each name is hashed once per process (bounded). Drain lookups never hash.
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
  // What this object last wrote: reading it back keeps the index in memory.
  String? _writtenRaw;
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
    final cached = _cachedIndex;
    if (_cachedKey == key && cached != null) {
      if (raw == _cachedRaw) return cached;
      // Our own save read back: the in-memory index already holds it, so the
      // drain never rebuilds the index (or its name map) after a save.
      if (raw == _writtenRaw) {
        _cachedRaw = raw;
        _writtenRaw = null;
        return cached;
      }
    }
    _cachedKey = key;
    _cachedRaw = raw;
    _writtenRaw = null;
    return _cachedIndex = _decode(raw);
  }

  /// Stored indexes decoded so far, for tests.
  @visibleForTesting
  static int decodesForTesting = 0;

  _CoverageIndex _decode(String raw) {
    decodesForTesting++;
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
                  entry.key: _TrackedFile(
                    id,
                    (
                      firstMs: first,
                      dueMs: due,
                      nextRecoveryMs: _nextRecovery(entry.value as Map<dynamic, dynamic>),
                      retain: (entry.value as Map<dynamic, dynamic>)['retain'] == true,
                    ),
                    // Older builds stored no name; lookup learns it on the first match.
                    switch ((entry.value as Map<dynamic, dynamic>)['name']) {
                      String name => name,
                      _ => null
                    },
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

  @hotPath
  bool isPacedFilePath(String owner, String? filePath) {
    if (filePath == null || filePath.isEmpty || owner.isEmpty) return false;
    final index = _load(owner);
    if (index.files.isEmpty) return false;
    // Past the latest due or recovery time no wait can pace anything: answer
    // without the basename, hash or capture-stamp parse.
    if (_nowMs >= index.pacedUntilMs) return false;
    return _isPacedIn(index, basename(filePath));
  }

  @hotPath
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
      index.put(claim, (
        firstMs: first,
        dueMs: min(proposedDue, bound),
        nextRecoveryMs: previous?.nextRecoveryMs ?? 0,
        retain: previous?.retain ?? false,
      ));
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
    index.put(claim, (
      firstMs: wait.firstMs,
      dueMs: wait.dueMs,
      nextRecoveryMs: _nowMs + recoveryAfter.inMilliseconds,
      retain: false,
    ));
    return _save(owner, index);
  }

  Future<void> retainLocally(String owner, Map<String, String> claim) async {
    if (owner.isEmpty) return;
    final index = _load(owner);
    final wait = index.waitFor(claim);
    if (wait == null) return;
    index.put(claim, (firstMs: wait.firstMs, dueMs: wait.dueMs, nextRecoveryMs: wait.nextRecoveryMs, retain: true));
    await _save(owner, index);
  }

  Future<void> clear(String owner, List<Map<String, String>> claims, String key) async {
    if (owner.isEmpty || claims.isEmpty) return;
    final index = _load(owner);
    var changed = index.tickets.remove(key) != null;
    for (final claim in claims) {
      if (index.waitFor(claim) != null) {
        index.remove(claim['name']!);
        changed = true;
      }
    }
    if (changed) await _save(owner, index);
  }

  Future<bool> _save(String owner, _CoverageIndex index) async {
    final raw = jsonEncode({
      'files': {
        for (final entry in index.files.entries)
          entry.key: {
            'id': entry.value.id,
            'first': entry.value.wait.firstMs,
            'due': entry.value.wait.dueMs,
            if (entry.value.wait.nextRecoveryMs > 0) 'nextRecovery': entry.value.wait.nextRecoveryMs,
            if (entry.value.wait.retain) 'retain': true,
            if (entry.value.name case final name?) 'name': name,
          },
      },
      'tickets': index.tickets,
    });
    if (identical(index, _cachedIndex)) _writtenRaw = raw;
    try {
      return await _write(_ownerKey(owner), raw);
    } catch (_) {
      // Keep the pacing hint in memory if preferences are unavailable.
      return false;
    }
  }
}

/// One tracked file, stored under `_nameKey(name)`. [name] is null only for a
/// row an older build wrote, until a lookup by that name matches it.
class _TrackedFile {
  _TrackedFile(this.id, this.wait, this.name)
      : recoveryAtMs = name == null ? null : WalCoverageWaits.recoveryAt(name, wait.firstMs);

  final String id;
  final CoverageWait wait;
  final String? name;
  final int? recoveryAtMs;
}

class _CoverageIndex {
  _CoverageIndex(this.files, this.tickets) {
    for (final MapEntry(:key, :value) in files.entries) {
      if (value.name case final name?) {
        _keyByName[name] = key;
      } else {
        _unnamed++;
      }
    }
  }

  final Map<String, _TrackedFile> files;
  final Map<String, String> tickets;

  // The drain asks about every WAL on each batch turn. Files are found by
  // name, so an untracked name costs one map miss: no hash, no stamp parse.
  final _keyByName = <String, String>{};
  // Rows from an older build carry no name. While any is left, a name is
  // hashed once to look for it, then remembered as not one of them.
  var _unnamed = 0;
  final _notUnnamed = <String>{};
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

  @hotPath
  ({CoverageWait wait, int recoveryAtMs})? lookup(String name) {
    var key = _keyByName[name];
    if (key == null) {
      if (_unnamed == 0 || _notUnnamed.contains(name)) return null;
      key = WalCoverageWaits._nameKey(name);
      final legacy = files[key];
      if (legacy == null || legacy.name != null) {
        if (_notUnnamed.length >= 65536) _notUnnamed.clear();
        _notUnnamed.add(name);
        return null;
      }
      files[key] = _TrackedFile(legacy.id, legacy.wait, name);
      _keyByName[name] = key;
      _unnamed--;
    }
    final state = files[key]!;
    return (wait: state.wait, recoveryAtMs: state.recoveryAtMs!);
  }

  void put(Map<String, String> claim, CoverageWait wait) {
    final name = claim['name']!;
    final key = _keyByName[name] ?? WalCoverageWaits._nameKey(name);
    if (files[key] case final previous? when previous.name == null) _unnamed--;
    files[key] = _TrackedFile(WalCoverageWaits._fileKey(claim), wait, name);
    _keyByName[name] = key;
    _pacedUntil = null;
  }

  void remove(String name) {
    final key = _keyByName.remove(name) ?? WalCoverageWaits._nameKey(name);
    if (files.remove(key) case final removed? when removed.name == null) _unnamed--;
    _pacedUntil = null;
  }

  CoverageWait? waitFor(Map<String, String> claim) {
    if (files.isEmpty) return null;
    final name = claim['name']!;
    final state = files[_keyByName[name] ?? WalCoverageWaits._nameKey(name)];
    if (state == null) return null;
    return state.id == WalCoverageWaits._fileKey(claim) ? state.wait : null;
  }
}
