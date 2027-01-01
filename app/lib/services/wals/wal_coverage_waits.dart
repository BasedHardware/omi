// Persists exact-file coverage retry pacing across restarts. The WAL ledger
// remains the authority for audio bytes and their final disposition.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:path_provider/path_provider.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/hot_path.dart';

Future<({String raw, bool compacted})> _compactCoverageFiles(String path) => WalCoverageFileStore._compactFiles(path);

String? _mergeLegacyCoverage((String, String) args) => WalCoverageFileStore._mergeLegacy(args.$1, args.$2);

List<int> _utf8EncodeCoverage(String value) => utf8.encode(value);

String _jsonEncodeCoverage(Map<String, Object?> json) => jsonEncode(json);

typedef CoverageWait = ({int firstMs, int dueMs, int nextRecoveryMs, bool retain});

/// Account-scoped pacing for exact sealed files. A bundle ticket is only a
/// reusable hint, and never moves a member's first observation forward.
class WalCoverageWaits {
  /// [encode] serializes a save (default: synchronous [jsonEncode]); production
  /// runs it off the UI isolate. [ready] completes once the store can answer
  /// [_read] for that key from its durable copy; every mutation awaits it.
  WalCoverageWaits(
    this._now,
    this._read,
    this._write, {
    Future<String> Function(Map<String, Object?> json)? encode,
    Future<void> Function(String key)? ready,
    Future<bool>? Function(String key, List<Object?> ops)? append,
    Future<void> Function(String key)? purgeOwner,
    Future<void> Function()? purgeAll,
  })  : _encode = encode ?? _encodeHere,
        _ready = ready,
        _append = append,
        _purgeOwner = purgeOwner,
        _purgeAll = purgeAll;

  final DateTime Function() _now;
  final String Function(String key) _read;
  final Future<bool> Function(String key, String value) _write;
  final Future<String> Function(Map<String, Object?> json) _encode;
  final Future<void> Function(String key)? _ready;
  // Appends one save's changed rows (`[kind, key, value]` ops) to a delta log,
  // or returns null when the store has no log: then the whole index is written.
  final Future<bool>? Function(String key, List<Object?> ops)? _append;
  final Future<void> Function(String key)? _purgeOwner;
  final Future<void> Function()? _purgeAll;
  // Saves land in call order: an off-isolate encode must never let an older
  // index overwrite a newer one.
  Future<void> _saveChain = Future.value();
  final _ownerPurgeEpoch = <String, int>{};
  int _allPurgeEpoch = 0;

  int _epochFor(String key) => _allPurgeEpoch + (_ownerPurgeEpoch[key] ?? 0);

  static Future<String> _encodeHere(Map<String, Object?> json) async => jsonEncode(json);

  /// Completes once [owner]'s stored waits are readable from their durable copy.
  Future<void> ready(String owner) async {
    final ready = _ready;
    if (ready != null && owner.isNotEmpty) await ready(_ownerKey(owner));
  }

  /// Drops [owner]'s in-memory index and deletes its durable coverage files.
  /// Serialized on [_saveChain] so an already-queued save cannot resurrect them.
  Future<void> purgeOwner(String owner) {
    if (owner.isEmpty) return Future.value();
    final key = _ownerKey(owner);
    _ownerPurgeEpoch[key] = (_ownerPurgeEpoch[key] ?? 0) + 1;
    _indexes.remove(key);
    final result = _saveChain.then((_) async {
      _indexes.remove(key);
      await _purgeOwner?.call(key);
    });
    _saveChain = result.then((_) {}, onError: (Object _) {});
    return result;
  }

  /// Drops every in-memory index and deletes all durable coverage files.
  Future<void> purgeAll() {
    _allPurgeEpoch++;
    _indexes.clear();
    final result = _saveChain.then((_) async {
      _indexes.clear();
      await _purgeAll?.call();
    });
    _saveChain = result.then((_) {}, onError: (Object _) {});
    return result;
  }

  /// One drain turn's view of [owner]'s waits: the index is resolved once, so
  /// per-WAL checks do no storage read, owner hashing or raw comparison.
  WalCoverageTurn turn(String owner) {
    if (owner.isEmpty) return WalCoverageTurn.none;
    final index = _load(owner);
    if (index.files.isEmpty) return WalCoverageTurn.none;
    return WalCoverageTurn._(index, _nowMs);
  }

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

  // Decoded indexes by owner key. An appended save leaves the stored raw
  // unchanged, so the in-memory index (which holds the change) stays the
  // answer, also across an owner switch and back.
  final _indexes = <String, _CachedIndex>{};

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
    final cached = _indexes[key];
    if (cached != null) {
      if (identical(raw, cached.raw) || raw == cached.raw) return cached.index;
      // Our own save read back: the in-memory index already holds it, so the
      // drain never rebuilds the index (or its name map) after a save.
      if (raw == cached.written) {
        cached
          ..raw = raw
          ..written = null;
        return cached.index;
      }
    }
    if (_indexes.length >= 8 && cached == null) {
      // An appended save never changes the stored raw: hand every changed
      // index back to the store before dropping it, or a return to that owner
      // would decode the raw without this session's waits and reservations.
      for (final MapEntry(key: evicted, value: entry) in _indexes.entries) {
        if (!entry.dirty) continue;
        unawaited(_write(evicted, jsonEncode(_json(entry.index))).then((_) {}, onError: (Object _) {}));
      }
      _indexes.clear();
    }
    final index = _decode(raw);
    _indexes[key] = _CachedIndex(raw, index);
    return index;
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
                      _ => null,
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
  bool _isPacedIn(_CoverageIndex index, String name) => _isPacedAt(index, name, _nowMs);

  static bool _isPacedAt(_CoverageIndex index, String name, int now) {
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
    final ownerKey = _ownerKey(owner);
    final epoch = _epochFor(ownerKey);
    if (_ready != null) await ready(owner);
    if (_epochFor(ownerKey) != epoch) return;
    final index = _load(owner);
    final now = _nowMs;
    final delay = min(max(1, retrySeconds), maxWait.inSeconds);
    final ops = <Object?>[];
    for (final claim in claims) {
      final previous = index.waitFor(claim);
      final first = previous?.firstMs ?? now;
      final bound = recoveryAt(claim['name']!, first);
      final proposedDue = now + delay * 1000;
      ops.add(
        index.put(claim, (
          firstMs: first,
          dueMs: min(proposedDue, bound),
          nextRecoveryMs: previous?.nextRecoveryMs ?? 0,
          retain: previous?.retain ?? false,
        )),
      );
    }
    index.tickets.removeWhere((ticketKey, value) {
      if (validTicket(value)) return false;
      ops.add(['t', ticketKey, null]);
      return true;
    });
    if (ticket != null && validTicket(ticket)) {
      index.tickets[key] = ticket;
      ops.add(['t', key, ticket]);
    }
    await _save(owner, index, ops);
  }

  /// Checkpoint before requesting a grant so restart and lost responses cannot
  /// cause another full recovery send in the same day.
  Future<bool> reserveRecovery(String owner, Map<String, String> claim) async {
    if (owner.isEmpty) return false;
    final ownerKey = _ownerKey(owner);
    final epoch = _epochFor(ownerKey);
    if (_ready != null) await ready(owner);
    if (_epochFor(ownerKey) != epoch) return false;
    final index = _load(owner);
    final name = claim['name']!;
    final wait = index.waitFor(claim);
    if (wait == null || !recoveryDue(owner, name) || isPaced(owner, name)) return false;
    final op = index.put(claim, (
      firstMs: wait.firstMs,
      dueMs: wait.dueMs,
      nextRecoveryMs: _nowMs + recoveryAfter.inMilliseconds,
      retain: false,
    ));
    return _save(owner, index, [op]);
  }

  Future<void> retainLocally(String owner, Map<String, String> claim) async {
    if (owner.isEmpty) return;
    final ownerKey = _ownerKey(owner);
    final epoch = _epochFor(ownerKey);
    if (_ready != null) await ready(owner);
    if (_epochFor(ownerKey) != epoch) return;
    final index = _load(owner);
    final wait = index.waitFor(claim);
    if (wait == null) return;
    final op = index.put(claim, (
      firstMs: wait.firstMs,
      dueMs: wait.dueMs,
      nextRecoveryMs: wait.nextRecoveryMs,
      retain: true,
    ));
    await _save(owner, index, [op]);
  }

  Future<void> clear(String owner, List<Map<String, String>> claims, String key) async {
    if (owner.isEmpty || claims.isEmpty) return;
    final ownerKey = _ownerKey(owner);
    final epoch = _epochFor(ownerKey);
    if (_ready != null) await ready(owner);
    if (_epochFor(ownerKey) != epoch) return;
    final index = _load(owner);
    final ops = <Object?>[
      if (index.tickets.remove(key) != null) ['t', key, null],
    ];
    for (final claim in claims) {
      if (index.waitFor(claim) != null) ops.add(['f', index.remove(claim['name']!), null]);
    }
    if (ops.isNotEmpty) await _save(owner, index, ops);
  }

  /// Stored form of one tracked file, shared by full saves and delta ops.
  static Map<String, Object?> _row(_TrackedFile file) => {
        'id': file.id,
        'first': file.wait.firstMs,
        'due': file.wait.dueMs,
        if (file.wait.nextRecoveryMs > 0) 'nextRecovery': file.wait.nextRecoveryMs,
        if (file.wait.retain) 'retain': true,
        if (file.name case final name?) 'name': name,
      };

  /// Full saves encoded so far (each copies the whole index), for tests.
  @visibleForTesting
  static int fullSavesForTesting = 0;

  static Map<String, Object?> _json(_CoverageIndex index) => {
        'files': {for (final entry in index.files.entries) entry.key: _row(entry.value)},
        'tickets': Map<String, String>.of(index.tickets),
      };

  /// Persists [ops], the rows this mutation changed in [index], after every
  /// earlier save: a store with a delta log appends only those rows; otherwise
  /// [index] is encoded and written whole. Deciding in order keeps an append
  /// from landing before an earlier whole write that would replace its log.
  /// The returned future completes once this exact change is durable (or failed).
  Future<bool> _save(String owner, _CoverageIndex index, List<Object?> ops) {
    final key = _ownerKey(owner);
    final cached = _indexes[key];
    if (cached != null && identical(index, cached.index)) cached.dirty = true;
    final result = _saveChain.then((_) async {
      try {
        final append = _append?.call(key, ops);
        if (append != null) return await append;
        fullSavesForTesting++;
        final raw = await _encode(_json(index));
        final current = _indexes[key];
        if (current != null && identical(index, current.index)) current.written = raw;
        return await _write(key, raw);
      } catch (_) {
        // Keep the pacing hint in memory if storage is unavailable.
        return false;
      }
    });
    _saveChain = result.then((_) {}, onError: (Object _) {});
    return result;
  }
}

/// [WalCoverageWaits.turn]: one fixed clock and index for a synchronous drain
/// turn. Never hold one across an await.
class WalCoverageTurn {
  WalCoverageTurn._(this._index, this._nowMs);

  static final none = WalCoverageTurn._(null, 0);

  final _CoverageIndex? _index;
  final int _nowMs;

  /// Whether any file is tracked for the owner.
  bool get hasAny => _index != null;

  /// [WalCoverageWaits.isPaced] for a file's basename [name].
  bool isPaced(String name) {
    final index = _index;
    if (index == null || name.isEmpty || _nowMs >= index.pacedUntilMs) return false;
    return WalCoverageWaits._isPacedAt(index, name, _nowMs);
  }

  /// The next time [name]'s pacing or daily recovery can change by itself, or null when neither will.
  int? nextChangeAt(String name) {
    final index = _index;
    final known = index == null || name.isEmpty ? null : index.lookup(name);
    if (known == null) return null;
    final wait = known.wait;
    final times = [known.recoveryAtMs, wait.dueMs, wait.nextRecoveryMs].where((at) => at > _nowMs);
    return times.isEmpty ? null : times.reduce(min);
  }

  /// [WalCoverageWaits.recoveryDue] for a file's basename [name].
  bool recoveryDue(String name) {
    final index = _index;
    if (index == null || name.isEmpty) return false;
    final known = index.lookup(name);
    return known != null && _nowMs >= known.recoveryAtMs;
  }
}

/// Durable home of [WalCoverageWaits] outside `SharedPreferences`: per owner
/// key under [directory], a JSON base file plus an append-only NDJSON delta
/// log. A save appends one flushed line holding only the rows it changed
/// ([append]); it never copies or encodes the whole index. [ready] replays the
/// log onto the base (a torn trailing line from a crash is ignored, and every
/// op is an absolute row, so a replay is idempotent), then compacts: the base
/// is replaced atomically (temp + rename) before the log is deleted. The log is
/// also compacted after [maxDeltaLines] appends. Compaction runs on a worker
/// isolate that reads and writes the files itself; a failed compaction (a full
/// disk) still answers the merged index. The in-memory index is authoritative
/// after [ready] loads it, so reads never touch disk or `NSUserDefaults`.
/// Legacy preferences rows are merged under the file's rows on every load, and
/// removed from preferences only once a base file holds them; until then saves
/// are whole writes that fall back to preferences. Files that cannot be read
/// are never replaced: that session paces and saves through preferences.
class WalCoverageFileStore {
  WalCoverageFileStore(
    this._directory, {
    required String Function(String key) legacyRead,
    required Future<bool> Function(String key, String value) legacyWrite,
    required Future<bool> Function(String key) legacyRemove,
  })  : _legacyRead = legacyRead,
        _legacyWrite = legacyWrite,
        _legacyRemove = legacyRemove;

  final Future<String> Function() _directory;
  final String Function(String key) _legacyRead;
  final Future<bool> Function(String key, String value) _legacyWrite;
  final Future<bool> Function(String key) _legacyRemove;

  final _memory = <String, String>{};
  final _loading = <String, Future<void>>{};
  Future<String?>? _resolving;
  // Set once [_resolve] settles: whether saves can go to the delta log.
  bool _resolved = false;
  String? _root;
  final _deltaLines = <String, int>{};
  // Keys whose last append failed and may have left a partial line.
  final _tornLogs = <String>{};
  // Keys whose legacy preferences rows no base file holds yet: no delta
  // appends, and preferences keep every save the file could not take.
  final _unmigrated = <String>{};
  // Keys whose files could not be read this session: never written over.
  final _unreadable = <String>{};
  // Monotonic purge generations so an in-flight load or queued write never
  // resurrects an owner's files after sign-out or account deletion.
  final _purgeEpoch = <String, int>{};
  int _purgeAllEpoch = 0;
  Future<void> _writes = Future.value();

  static Future<void> Function()? _clearAllHandler;

  /// Registers the active file-backed store's purge callback so sign-out clears
  /// both in-memory caches and on-disk files through the same serialized queue.
  static void registerClearAllHandler(Future<void> Function()? handler) {
    _clearAllHandler = handler;
  }

  /// Purges all file-backed coverage waits on sign-out or account reset, even if
  /// the lazy coverage singleton was never initialized during this process.
  static Future<void> purgeAllActiveOrDisk({Future<String?> Function()? directory}) async {
    final handler = _clearAllHandler;
    try {
      if (handler != null) {
        await handler();
        return;
      }
      if (directory == null && Platform.environment.containsKey('FLUTTER_TEST')) return;
      final root = directory != null ? directory() : getApplicationDocumentsDirectory().then((d) => d.path);
      await _purgeFiles(await root.timeout(const Duration(seconds: 5)), null);
    } catch (error) {
      _reportPurgeFailure(handler == null ? 'directory' : 'active', error);
    }
  }

  static void _reportPurgeFailure(String phase, Object error) {
    DebugLogManager.logEvent('wal_coverage_purge_failed', {'phase': phase, 'error': error.runtimeType.toString()});
  }

  static Future<void> _purgeFiles(String? root, String? key) async {
    try {
      if (root == null) throw StateError('Documents unavailable');
      await compute(_deleteFiles, (root, key), debugLabel: 'wal_coverage_purge');
    } catch (error) {
      _reportPurgeFailure(key == null ? 'all' : 'owner', error);
    }
  }

  static Future<void> _deleteFiles((String, String?) request) async {
    Future<void> remove(FileSystemEntity target) async {
      try {
        await target.delete(recursive: target is Directory);
      } on PathNotFoundException {
        // A previous cleanup may already have removed this file.
      }
    }

    final (root, key) = request;
    if (key == null) return remove(Directory('$root/$folder'));
    final path = _pathFor(root, key);
    await Future.wait([remove(File(path)), remove(File(_deltaPath(path))), remove(File('$path.tmp'))]);
  }

  int _epochFor(String key) => _purgeAllEpoch + (_purgeEpoch[key] ?? 0);

  void _clearKeyState(String key) {
    _memory.remove(key);
    _deltaLines.remove(key);
    _tornLogs.remove(key);
    _unmigrated.remove(key);
    _unreadable.remove(key);
  }

  void _clearAllState() {
    _memory.clear();
    _deltaLines.clear();
    _tornLogs.clear();
    _unmigrated.clear();
    _unreadable.clear();
  }

  /// Delta lines a log may hold before it is compacted into its base file.
  static const maxDeltaLines = 256;

  /// Delta lines appended and compactions run so far, for tests.
  @visibleForTesting
  int appendsForTesting = 0;
  @visibleForTesting
  int compactionsForTesting = 0;

  /// File loads and preferences reads so far, for tests.
  @visibleForTesting
  int diskReadsForTesting = 0;
  @visibleForTesting
  int legacyReadsForTesting = 0;

  static const folder = 'wal_coverage_waits';

  static String _pathFor(String root, String key) => '$root/$folder/$key.json';

  // Never hangs a caller: without a documents directory in time, the waits
  // stay on preferences, their old home.
  Future<String?> _resolve() => _resolving ??= _directory()
          .timeout(const Duration(seconds: 5))
          .then<String?>((dir) => dir, onError: (Object _) => null)
          .then((root) {
        _root = root;
        _resolved = true;
        return root;
      });

  /// Loads [key] from its file (or migrates its legacy preferences value).
  /// [WalCoverageWaits] awaits this before every mutation and the drain before
  /// its turns, so no save is ever built from an unloaded index.
  Future<void> ready(String key) {
    if (_memory.containsKey(key)) return Future.value();
    return _loading[key] ??= _load(key).whenComplete(() {
      _loading.remove(key);
    });
  }

  Future<void> _load(String key) async {
    final epoch = _epochFor(key);
    final root = await _resolve();
    if (_epochFor(key) != epoch || _memory.containsKey(key)) return;
    legacyReadsForTesting++;
    final legacy = _legacyRead(key);
    if (root == null) {
      // Preferences stay the home: every write still comes through here.
      _memory[key] = legacy;
      return;
    }
    diskReadsForTesting++;
    final String raw;
    try {
      final path = _pathFor(root, key);
      if (await File(_deltaPath(path)).exists()) {
        // Replay and compact on a worker: only the path crosses isolates.
        compactionsForTesting++;
        final compacted = await compute(_compactCoverageFiles, path, debugLabel: 'wal_coverage_waits_compact');
        raw = compacted.raw;
        // If compaction couldn't replace the log, it may end in an unterminated
        // torn line: start the next append on a fresh line.
        if (!compacted.compacted && _epochFor(key) == epoch) _tornLogs.add(key);
      } else {
        final file = File(path);
        raw = await file.exists() ? _text(await file.readAsBytes()) : '';
      }
    } catch (_) {
      // Unreadable (e.g. locked): leave the files and preferences as they are.
      // This session paces from preferences and saves there; the next load
      // merges both.
      if (_epochFor(key) != epoch || _memory.containsKey(key)) return;
      _unreadable.add(key);
      _memory[key] = legacy;
      return;
    }
    if (_epochFor(key) != epoch || _memory.containsKey(key)) return;
    if (legacy.isEmpty) {
      _memory[key] = raw;
      return;
    }
    final merged = kIsWeb || raw.length + legacy.length < 64 * 1024
        ? _mergeLegacy(raw, legacy)
        : await compute(_mergeLegacyCoverage, (raw, legacy), debugLabel: 'wal_coverage_waits_merge');
    if (_epochFor(key) != epoch || _memory.containsKey(key)) return;
    if (merged == null) {
      // The file already holds every legacy row (a crash between the file
      // write and the preferences removal).
      _memory[key] = raw;
      unawaited(_legacyRemove(key).then((_) {}, onError: (Object _) {}));
      return;
    }
    // Preferences keep the legacy rows until a base file holds them.
    _memory[key] = merged;
    _unmigrated.add(key);
    unawaited(write(key, merged));
  }

  static String _text(List<int> bytes) => utf8.decode(bytes, allowMalformed: true);

  static ({Map<String, Object?> files, Map<String, Object?> tickets})? _parse(String raw) {
    if (raw.isEmpty) return null;
    try {
      final json = jsonDecode(raw);
      if (json is Map && json['files'] is Map && json['tickets'] is Map) {
        return (
          files: Map<String, Object?>.from(json['files'] as Map),
          tickets: Map<String, Object?>.from(json['tickets'] as Map),
        );
      }
    } on FormatException {
      // A lost pacing hint leaves the original file in the WAL ledger.
    }
    return null;
  }

  /// [raw] merged with [legacy]: adds missing rows, and for same-digest file
  /// rows keeps the earliest `first`, latest `due`/`nextRecovery`, and sticky
  /// `retain` so a preferences-fallback reservation survives restart. Returns
  /// null when [legacy] adds nothing.
  static String? _mergeLegacy(String raw, String legacy) {
    final old = _parse(legacy);
    if (old == null) return null;
    final base = _parse(raw);
    final files = base?.files ?? {}, tickets = base?.tickets ?? {};
    var changed = false;
    for (final MapEntry(:key, :value) in old.files.entries) {
      final existing = files[key];
      if (existing == null) {
        files[key] = value;
        changed = true;
        continue;
      }
      if (existing is Map && value is Map && existing['id'] != null && existing['id'] == value['id']) {
        final merged = _mergeFileRow(existing, value);
        if (merged != null) {
          files[key] = merged;
          changed = true;
        }
      }
    }
    for (final MapEntry(:key, :value) in old.tickets.entries) {
      if (tickets.containsKey(key)) continue;
      tickets[key] = value;
      changed = true;
    }
    return changed ? jsonEncode({'files': files, 'tickets': tickets}) : null;
  }

  static Map<String, Object?>? _mergeFileRow(Map<dynamic, dynamic> current, Map<dynamic, dynamic> legacy) {
    final curFirst = current['first'] is int ? current['first'] as int : 0;
    final oldFirst = legacy['first'] is int ? legacy['first'] as int : 0;
    final first = curFirst > 0 && oldFirst > 0 ? min(curFirst, oldFirst) : (curFirst > 0 ? curFirst : oldFirst);

    final curDue = current['due'] is int ? current['due'] as int : 0;
    final oldDue = legacy['due'] is int ? legacy['due'] as int : 0;
    final due = max(curDue, oldDue);

    final curNext = current['nextRecovery'] is int ? current['nextRecovery'] as int : 0;
    final oldNext = legacy['nextRecovery'] is int ? legacy['nextRecovery'] as int : 0;
    final nextRecovery = max(curNext, oldNext);

    final curRetain = current['retain'] == true;
    final retain = curRetain || legacy['retain'] == true;

    final curName = current['name'] is String ? current['name'] as String : null;
    final name = curName ?? (legacy['name'] is String ? legacy['name'] as String : null);

    if (first == curFirst && due == curDue && nextRecovery == curNext && retain == curRetain && name == curName) {
      return null;
    }
    return {
      'id': current['id'],
      'first': first,
      'due': due,
      if (name != null) 'name': name,
      if (nextRecovery > 0) 'nextRecovery': nextRecovery,
      if (retain) 'retain': true,
    };
  }

  /// Synchronous read for [WalCoverageWaits]: memory only. Until [ready] has
  /// loaded [key], this answers from preferences without caching it.
  String read(String key) {
    final known = _memory[key];
    if (known != null) return known;
    unawaited(ready(key));
    legacyReadsForTesting++;
    return _legacyRead(key);
  }

  static String _deltaPath(String path) => '${path.substring(0, path.length - 5)}.jsonl';

  /// [WalCoverageWaits] `append`: durable once the returned future completes
  /// with true. Null when there is no documents directory (or [key] is not
  /// loaded): then the caller writes the whole index through [write].
  Future<bool>? append(String key, List<Object?> ops) {
    final root = _root;
    if (!_resolved ||
        root == null ||
        !_memory.containsKey(key) ||
        _unmigrated.contains(key) ||
        _unreadable.contains(key)) {
      return null;
    }
    if (ops.isEmpty) return Future.value(true);
    final epoch = _epochFor(key);
    // Only the changed rows are encoded: a few hundred bytes, on any isolate.
    final line = '${jsonEncode(ops)}\n';
    final result = _writes.then((_) => _appendLine(root, key, line, epoch));
    _writes = result.then((_) {}, onError: (Object _) {});
    return result;
  }

  Future<bool> _appendLine(String root, String key, String line, int epoch) async {
    if (_epochFor(key) != epoch) return false;
    final path = _pathFor(root, key);
    try {
      final log = File(_deltaPath(path));
      await log.parent.create(recursive: true);
      // After a failed append, end any partial line first so this one parses.
      final torn = _tornLogs.remove(key);
      await log.writeAsString(torn ? '\n$line' : line, mode: FileMode.append, flush: true);
      appendsForTesting++;
    } on FileSystemException {
      _tornLogs.add(key);
      return false;
    }
    final lines = _deltaLines[key] = (_deltaLines[key] ?? 0) + 1;
    if (lines >= maxDeltaLines) {
      try {
        compactionsForTesting++;
        final compacted = await compute(_compactCoverageFiles, path, debugLabel: 'wal_coverage_waits_compact');
        if (compacted.compacted) {
          _deltaLines[key] = 0;
        } else {
          _tornLogs.add(key);
        }
      } catch (_) {
        // The base and log stay valid; the next load replays and compacts.
      }
    }
    return true;
  }

  /// Folds the delta log at `<path>l` into the base file at [path] and returns
  /// the merged index. Reads and writes the files itself, so no index crosses
  /// isolates. Each line is one save; an unreadable line (a torn append) is
  /// skipped. Throws only when a file cannot be read: a failed write (a full
  /// disk) leaves the base and log as they were and still returns the merge.
  static Future<({String raw, bool compacted})> _compactFiles(String path) async {
    final base = File(path), log = File(_deltaPath(path));
    final stored = await base.exists() ? _parse(_text(await base.readAsBytes())) : null;
    final files = stored?.files ?? {}, tickets = stored?.tickets ?? {};
    if (await log.exists()) {
      for (final line in const LineSplitter().convert(_text(await log.readAsBytes()))) {
        if (line.isEmpty) continue;
        final Object? ops;
        try {
          ops = jsonDecode(line);
        } on FormatException {
          continue; // A torn append: that save never reported durable.
        }
        if (ops is! List) continue;
        for (final op in ops) {
          if (op case [final String kind, final String key, final value] when kind == 'f' || kind == 't') {
            final target = kind == 'f' ? files : tickets;
            if (value == null) {
              target.remove(key);
            } else {
              target[key] = value;
            }
          }
        }
      }
    }
    final raw = jsonEncode({'files': files, 'tickets': tickets});
    var compacted = false;
    try {
      final tmp = File('$path.tmp');
      await tmp.parent.create(recursive: true);
      await tmp.writeAsString(raw, flush: true);
      await tmp.rename(path);
      // Only after the merged base is in place: a crash before this replays the
      // same absolute rows onto it, which changes nothing.
      if (await log.exists()) await log.delete();
      compacted = true;
    } catch (_) {
      // The base and log stay valid; a later load or compaction retries.
    }
    return (raw: raw, compacted: compacted);
  }

  /// Durable once the returned future completes with true.
  Future<bool> write(String key, String value) {
    final epoch = _epochFor(key);
    _memory[key] = value;
    final result = _writes.then((_) => _persist(key, value, epoch));
    _writes = result.then((_) {}, onError: (Object _) {});
    return result;
  }

  Future<bool> _persist(String key, String value, int epoch) async {
    if (_epochFor(key) != epoch) return false;
    final root = await _resolve();
    if (_epochFor(key) != epoch) return false;
    if (root == null || _unreadable.contains(key)) return _legacyWrite(key, value);
    try {
      final bytes = kIsWeb || value.length < 64 * 1024
          ? utf8.encode(value)
          : await compute(_utf8EncodeCoverage, value, debugLabel: 'wal_coverage_waits_utf8');
      if (_epochFor(key) != epoch) return false;
      final path = _pathFor(root, key);
      final tmp = File('$path.tmp');
      await tmp.parent.create(recursive: true);
      await tmp.writeAsBytes(bytes, flush: true);
      await tmp.rename(path);
      // A whole-index write supersedes any delta log.
      final log = File(_deltaPath(path));
      if (await log.exists()) await log.delete();
      _deltaLines[key] = 0;
    } on FileSystemException {
      // Until a base file holds the legacy rows, preferences keep this save too.
      if (!_unmigrated.contains(key)) return false;
      return _legacyWrite(key, value);
    }
    _unmigrated.remove(key);
    legacyReadsForTesting++;
    if (_legacyRead(key).isNotEmpty) {
      try {
        await _legacyRemove(key);
      } catch (_) {
        // The file is authoritative; a stale preferences copy is removed later.
      }
    }
    return true;
  }

  /// Deletes [key]'s base file, delta log, temp file, legacy preference copy,
  /// and in-memory state. Serialized after any in-flight load/write.
  Future<void> purgeOwner(String key) {
    _purgeEpoch[key] = (_purgeEpoch[key] ?? 0) + 1;
    _clearKeyState(key);
    final loading = _loading[key];
    final result = _writes.then((_) async {
      if (loading != null) {
        try {
          await loading;
        } catch (_) {}
      }
      _clearKeyState(key);
      await _purgeFiles(await _resolve(), key);
      try {
        await _legacyRemove(key);
      } catch (error) {
        _reportPurgeFailure('legacy', error);
      }
    });
    _writes = result.then((_) {}, onError: (Object _) {});
    return result;
  }

  /// Deletes every owner's files in `<root>/wal_coverage_waits` and clears all
  /// in-memory state. Serialized after any in-flight load/write.
  Future<void> purgeAll() {
    _purgeAllEpoch++;
    _clearAllState();
    final loading = List<Future<void>>.of(_loading.values);
    final result = _writes.then((_) async {
      for (final task in loading) {
        try {
          await task;
        } catch (_) {}
      }
      _clearAllState();
      await _purgeFiles(await _resolve(), null);
    });
    _writes = result.then((_) {}, onError: (Object _) {});
    return result;
  }

  /// [WalCoverageWaits] `encode` that runs [jsonEncode] off the UI isolate
  /// once the index is large enough to cost a frame.
  static Future<String> encodeOffIsolate(Map<String, Object?> json) async {
    final files = json['files'];
    if (kIsWeb || (files is Map ? files.length : 0) < 128) return jsonEncode(json);
    return compute(_jsonEncodeCoverage, json, debugLabel: 'wal_coverage_waits_encode');
  }
}

class _CachedIndex {
  _CachedIndex(this.raw, this.index);

  String raw;
  String? written;
  // A save changed [index]; an appended one never reaches [raw].
  bool dirty = false;
  final _CoverageIndex index;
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

  /// Returns the delta op that stores this row.
  List<Object?> put(Map<String, String> claim, CoverageWait wait) {
    final name = claim['name']!;
    final key = _keyByName[name] ?? WalCoverageWaits._nameKey(name);
    if (files[key] case final previous? when previous.name == null) _unnamed--;
    final file = files[key] = _TrackedFile(WalCoverageWaits._fileKey(claim), wait, name);
    _keyByName[name] = key;
    _pacedUntil = null;
    return ['f', key, WalCoverageWaits._row(file)];
  }

  /// Returns the stored key removed.
  String remove(String name) {
    final key = _keyByName.remove(name) ?? WalCoverageWaits._nameKey(name);
    if (files.remove(key) case final removed? when removed.name == null) _unnamed--;
    _pacedUntil = null;
    return key;
  }

  CoverageWait? waitFor(Map<String, String> claim) {
    if (files.isEmpty) return null;
    final name = claim['name']!;
    final state = files[_keyByName[name] ?? WalCoverageWaits._nameKey(name)];
    if (state == null) return null;
    return state.id == WalCoverageWaits._fileKey(claim) ? state.wait : null;
  }
}
