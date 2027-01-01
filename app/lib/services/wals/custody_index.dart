import 'dart:collection';

import 'live_wal_receipt.dart';
import 'wal.dart';

// Compact, read-only projection of the durable WAL index for pendant custody proofs: only the
// fields `_validateIndexedWal` reads, keyed by file name. Built once per WalFileManager.indexRevision
// (or published by the index worker for exactly the bytes it wrote); never used to mutate the index.
abstract interface class CustodyIndexRow {
  factory CustodyIndexRow.project(Wal wal) = _ProjectedRow;
  WalStatus get status;
  String? get ownerUid;
  String? get fileSha256;
  String? get liveDeviceId;
  String? get batchLiveSession;
  String get device;
  WalStorage get storage;
  int get totalFrames;
  int get storageTotalBytes;
  int? get downloadFileBytes;
  int? get downloadRingId;
  int? get downloadSeqStart;
  int? get downloadSeqEnd;
  int? get liveRingId;
  int? get liveOrdinalStart;
  int? get liveOrdinalEnd;
  String? get uploadRejectionReason;
  int get uploadRejectionStatusCode;
  bool get playbackCopy;
  String get custodyPath;
}

String _custodyBasename(String path) {
  final slash = path.lastIndexOf('/');
  return slash < 0 ? path : path.substring(slash + 1);
}

String _rowBasename(CustodyIndexRow row) => row is _ProjectedRow ? row._basename : _custodyBasename(row.custodyPath);

final class _ProjectedRow implements CustodyIndexRow {
  @override
  final WalStatus status;
  @override
  final String? ownerUid;
  @override
  final String? fileSha256;
  @override
  final String? liveDeviceId;
  @override
  final String? batchLiveSession;
  @override
  final String device;
  @override
  final WalStorage storage;
  @override
  final int totalFrames;
  @override
  final int storageTotalBytes;
  @override
  final int? downloadFileBytes;
  @override
  final int? downloadRingId;
  @override
  final int? downloadSeqStart;
  @override
  final int? downloadSeqEnd;
  @override
  final int? liveRingId;
  @override
  final int? liveOrdinalStart;
  @override
  final int? liveOrdinalEnd;
  @override
  final String? uploadRejectionReason;
  @override
  final int uploadRejectionStatusCode;
  @override
  final bool playbackCopy;
  @override
  final String custodyPath;
  final String _basename;

  _ProjectedRow(Wal wal)
      : status = wal.status,
        ownerUid = wal.ownerUid,
        fileSha256 = wal.fileSha256,
        liveDeviceId = wal.liveDeviceId,
        batchLiveSession = wal.batchLiveSession,
        device = wal.device,
        storage = wal.storage,
        totalFrames = wal.totalFrames,
        storageTotalBytes = wal.storageTotalBytes,
        downloadFileBytes = wal.downloadFileBytes,
        downloadRingId = wal.downloadRingId,
        downloadSeqStart = wal.downloadSeqStart,
        downloadSeqEnd = wal.downloadSeqEnd,
        liveRingId = wal.liveRingId,
        liveOrdinalStart = wal.liveOrdinalStart,
        liveOrdinalEnd = wal.liveOrdinalEnd,
        uploadRejectionReason = wal.uploadRejectionReason,
        uploadRejectionStatusCode = wal.uploadRejectionStatusCode,
        playbackCopy = wal.playbackCopy,
        custodyPath = wal.custodyPath,
        _basename = _custodyBasename(wal.custodyPath);
}

final class CustodyIndex {
  final List<CustodyIndexRow>? _rows;
  final Map<String, CustodyIndexRow>? _last;
  final Map<String, CustodyIndexRow>? _firstDuplicate;
  final _CustodyMirrorState? _state;
  final _CustodyVersion? _version;

  Iterable<CustodyIndexRow> get rows {
    final state = _state;
    if (state == null) return UnmodifiableListView(_rows!);
    return state.rowsAt(_version!);
  }

  CustodyIndexRow? first(String name) {
    final state = _state;
    if (state == null) return _firstDuplicate![name] ?? _last![name];
    return state.firstAt(_version!, name);
  }

  CustodyIndexRow? last(String name) {
    final state = _state;
    if (state == null) return _last![name];
    return state.lastAt(_version!, name);
  }

  CustodyIndex(List<Wal> source) : this.fromRows(source.map(CustodyIndexRow.project));

  CustodyIndex.fromRows(Iterable<CustodyIndexRow> rows)
      : _rows = List<CustodyIndexRow>.of(rows, growable: false),
        _last = <String, CustodyIndexRow>{},
        _firstDuplicate = <String, CustodyIndexRow>{},
        _state = null,
        _version = null {
    final materialized = _rows!;
    final lastMap = _last!;
    final firstDup = _firstDuplicate!;
    for (var i = 0; i < materialized.length; i++) {
      final row = materialized[i];
      final name = _rowBasename(row);
      final previous = lastMap[name];
      if (previous != null) firstDup.putIfAbsent(name, () => previous);
      lastMap[name] = row;
    }
  }

  CustodyIndex._versioned(this._state, this._version)
      : _rows = null,
        _last = null,
        _firstDuplicate = null;
}

typedef WalRowProjection = ({CustodyIndexRow? custody, RetirementCandidate? receipt});

const _absent = Object();

typedef _TokenCustody = ({int token, CustodyIndexRow row});
typedef _TokenCandidate = ({int token, RetirementCandidate candidate});

final class _CustodyDelta {
  _CustodyDelta(this.next, this.prevByName, this.prevByToken);
  final _CustodyVersion next;
  final Map<String, (CustodyIndexRow, CustodyIndexRow)?> prevByName;
  final Map<int, Object?> prevByToken;
}

final class _CustodyVersion {
  _CustodyDelta? delta;
}

void insertSortedInt(List<int> sorted, int value) {
  if (sorted.isEmpty || value > sorted.last) {
    sorted.add(value);
    return;
  }
  var lo = 0, hi = sorted.length;
  while (lo < hi) {
    final mid = (lo + hi) >> 1;
    if (sorted[mid] < value) {
      lo = mid + 1;
    } else {
      hi = mid;
    }
  }
  sorted.insert(lo, value);
}

void removeSortedInt(List<int> sorted, int value) {
  if (sorted.isNotEmpty && sorted.last == value) {
    sorted.removeLast();
    return;
  }
  var lo = 0, hi = sorted.length - 1;
  while (lo <= hi) {
    final mid = (lo + hi) >> 1;
    final current = sorted[mid];
    if (current == value) {
      sorted.removeAt(mid);
      return;
    }
    if (current < value) {
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
}

final class _CustodyMirrorState {
  final _orderedTokens = <int>[];
  final _byToken = <int, CustodyIndexRow?>{};
  final _byName = <String, Object>{};
  var _unreadableCount = 0;
  var _head = _CustodyVersion();

  _CustodyMirrorState();

  _CustodyMirrorState.seed(List<int> tokens, List<WalRowProjection> rows) {
    _orderedTokens.addAll(tokens);
    for (var i = 0; i < tokens.length; i++) {
      final token = tokens[i];
      final custody = rows[i].custody;
      _byToken[token] = custody;
      if (custody == null) {
        _unreadableCount++;
      } else {
        _addNameEntry(_rowBasename(custody), token, custody);
      }
    }
  }

  CustodyIndex? snapshot() => _unreadableCount > 0 ? null : CustodyIndex._versioned(this, _head);

  (CustodyIndexRow, CustodyIndexRow)? _firstLastFor(String name) {
    final entry = _byName[name];
    if (entry == null) return null;
    if (entry is _TokenCustody) return (entry.row, entry.row);
    final list = entry as List<_TokenCustody>;
    return (list.first.row, list.last.row);
  }

  CustodyIndexRow? _firstFor(String name) {
    final entry = _byName[name];
    if (entry == null) return null;
    if (entry is _TokenCustody) return entry.row;
    return (entry as List<_TokenCustody>).first.row;
  }

  CustodyIndexRow? _lastFor(String name) {
    final entry = _byName[name];
    if (entry == null) return null;
    if (entry is _TokenCustody) return entry.row;
    return (entry as List<_TokenCustody>).last.row;
  }

  CustodyIndexRow? firstAt(_CustodyVersion version, String name) {
    var v = version;
    while (v.delta != null) {
      final prev = v.delta!.prevByName;
      if (prev.containsKey(name)) return prev[name]?.$1;
      v = v.delta!.next;
    }
    return _firstFor(name);
  }

  CustodyIndexRow? lastAt(_CustodyVersion version, String name) {
    var v = version;
    while (v.delta != null) {
      final prev = v.delta!.prevByName;
      if (prev.containsKey(name)) return prev[name]?.$2;
      v = v.delta!.next;
    }
    return _lastFor(name);
  }

  List<CustodyIndexRow> rowsAt(_CustodyVersion version) {
    if (version.delta == null) {
      return List<CustodyIndexRow>.generate(
        _orderedTokens.length,
        (i) => _byToken[_orderedTokens[i]]!,
        growable: false,
      );
    }
    final overrides = <int, Object?>{};
    var v = version;
    while (v.delta != null) {
      for (final e in v.delta!.prevByToken.entries) {
        overrides.putIfAbsent(e.key, () => e.value);
      }
      v = v.delta!.next;
    }
    final snapshotTokens = <int>[];
    for (final token in _orderedTokens) {
      if (overrides.containsKey(token)) {
        if (!identical(overrides[token], _absent)) snapshotTokens.add(token);
      } else {
        snapshotTokens.add(token);
      }
    }
    var needsSort = false;
    for (final e in overrides.entries) {
      if (!identical(e.value, _absent) && !_byToken.containsKey(e.key)) {
        snapshotTokens.add(e.key);
        needsSort = true;
      }
    }
    if (needsSort) snapshotTokens.sort();
    return List<CustodyIndexRow>.generate(
      snapshotTokens.length,
      (i) {
        final token = snapshotTokens[i];
        return (overrides.containsKey(token) ? overrides[token] : _byToken[token]) as CustodyIndexRow;
      },
      growable: false,
    );
  }

  void applyDelta(Map<int, WalRowProjection> upserted, List<int> removed) {
    if (upserted.isEmpty && removed.isEmpty) return;
    final prevByToken = <int, Object?>{};
    final affectedNames = <String>{};
    for (final token in removed) {
      if (_byToken.containsKey(token) && !prevByToken.containsKey(token)) {
        final old = _byToken[token];
        prevByToken[token] = old;
        if (old != null) affectedNames.add(_rowBasename(old));
      }
    }
    for (final entry in upserted.entries) {
      final token = entry.key;
      final next = entry.value.custody;
      final existed = _byToken.containsKey(token);
      if (!prevByToken.containsKey(token)) {
        prevByToken[token] = existed ? _byToken[token] : _absent;
      }
      if (existed) {
        final old = _byToken[token];
        if (old != null) affectedNames.add(_rowBasename(old));
      }
      if (next != null) affectedNames.add(_rowBasename(next));
    }
    if (prevByToken.isEmpty) return;

    final prevByName = <String, (CustodyIndexRow, CustodyIndexRow)?>{};
    for (final name in affectedNames) {
      prevByName[name] = _firstLastFor(name);
    }

    for (final token in removed) {
      if (!_byToken.containsKey(token)) continue;
      final old = _byToken.remove(token);
      removeSortedInt(_orderedTokens, token);
      if (old == null) {
        _unreadableCount--;
      } else {
        _removeNameEntry(_rowBasename(old), token);
      }
    }
    for (final entry in upserted.entries) {
      final token = entry.key;
      final next = entry.value.custody;
      if (_byToken.containsKey(token)) {
        final old = _byToken[token];
        if (old == null) {
          _unreadableCount--;
        } else {
          _removeNameEntry(_rowBasename(old), token);
        }
      } else {
        insertSortedInt(_orderedTokens, token);
      }
      _byToken[token] = next;
      if (next == null) {
        _unreadableCount++;
      } else {
        _addNameEntry(_rowBasename(next), token, next);
      }
    }

    final nextHead = _CustodyVersion();
    _head.delta = _CustodyDelta(nextHead, prevByName, prevByToken);
    _head = nextHead;
  }

  void _addNameEntry(String name, int token, CustodyIndexRow row) {
    final existing = _byName[name];
    final next = (token: token, row: row);
    if (existing == null) {
      _byName[name] = next;
    } else if (existing is _TokenCustody) {
      if (existing.token == token) {
        _byName[name] = next;
      } else if (token > existing.token) {
        _byName[name] = [existing, next];
      } else {
        _byName[name] = [next, existing];
      }
    } else {
      final list = existing as List<_TokenCustody>;
      var i = list.length;
      while (i > 0 && list[i - 1].token > token) {
        i--;
      }
      if (i > 0 && list[i - 1].token == token) {
        list[i - 1] = next;
      } else {
        list.insert(i, next);
      }
    }
  }

  void _removeNameEntry(String name, int token) {
    final existing = _byName[name];
    if (existing is _TokenCustody) {
      if (existing.token == token) _byName.remove(name);
    } else if (existing is List<_TokenCustody>) {
      existing.removeWhere((e) => e.token == token);
      if (existing.isEmpty) {
        _byName.remove(name);
      } else if (existing.length == 1) {
        _byName[name] = existing.first;
      }
    }
  }
}

final class _BindingsDelta {
  _BindingsDelta(this.next, this.prevBindings);
  final _BindingsVersion next;
  final Map<String, Object?> prevBindings;
}

final class _BindingsVersion {
  _BindingsDelta? delta;
}

final class _VersionedRetirementBindings extends MapBase<String, LiveWalBinding?> {
  _VersionedRetirementBindings(this._state, this._version, this._length);
  final _BindingsMirrorState _state;
  final _BindingsVersion _version;
  final int _length;

  @override
  int get length => _length;

  @override
  bool get isEmpty => _length == 0;

  @override
  bool get isNotEmpty => _length != 0;

  @override
  bool containsKey(Object? key) {
    if (key is! String) return false;
    var v = _version;
    while (v.delta != null) {
      final prev = v.delta!.prevBindings;
      if (prev.containsKey(key)) return !identical(prev[key], _absent);
      v = v.delta!.next;
    }
    return _state._bindings.containsKey(key);
  }

  @override
  LiveWalBinding? operator [](Object? key) {
    if (key is! String) return null;
    var v = _version;
    while (v.delta != null) {
      final prev = v.delta!.prevBindings;
      if (prev.containsKey(key)) {
        final value = prev[key];
        return identical(value, _absent) ? null : value as LiveWalBinding?;
      }
      v = v.delta!.next;
    }
    return _state._bindings[key];
  }

  @override
  Iterable<String> get keys {
    if (_version.delta == null) return List<String>.of(_state._bindings.keys, growable: false);
    final overrides = <String, Object?>{};
    var v = _version;
    while (v.delta != null) {
      for (final e in v.delta!.prevBindings.entries) {
        overrides.putIfAbsent(e.key, () => e.value);
      }
      v = v.delta!.next;
    }
    final result = <String>[];
    for (final key in _state._bindings.keys) {
      if (!overrides.containsKey(key) || !identical(overrides[key], _absent)) {
        result.add(key);
      }
    }
    for (final e in overrides.entries) {
      if (!identical(e.value, _absent) && !_state._bindings.containsKey(e.key)) {
        result.add(e.key);
      }
    }
    return result;
  }

  @override
  void operator []=(String key, LiveWalBinding? value) => throw UnsupportedError('Cannot modify unmodifiable map');

  @override
  void clear() => throw UnsupportedError('Cannot modify unmodifiable map');

  @override
  LiveWalBinding? remove(Object? key) => throw UnsupportedError('Cannot modify unmodifiable map');
}

final class _BindingsMirrorState {
  final _byToken = <int, RetirementCandidate>{};
  final _byName = <String, Object>{};
  final _bindings = <String, LiveWalBinding?>{};
  var _head = _BindingsVersion();

  _BindingsMirrorState();

  _BindingsMirrorState.seed(List<int> tokens, List<WalRowProjection> rows) {
    final touched = <String>{};
    for (var i = 0; i < tokens.length; i++) {
      final candidate = rows[i].receipt;
      if (candidate == null) continue;
      final token = tokens[i];
      _byToken[token] = candidate;
      _addCandidate(token, candidate);
      touched.add(candidate.name);
    }
    for (final name in touched) {
      _recomputeBinding(name);
    }
  }

  RetirementBindings snapshot() => _VersionedRetirementBindings(this, _head, _bindings.length);

  void applyDelta(Map<int, WalRowProjection> upserted, List<int> removed) {
    if (upserted.isEmpty && removed.isEmpty) return;
    final affectedNames = <String>{};
    for (final token in removed) {
      final old = _byToken[token];
      if (old != null) affectedNames.add(old.name);
    }
    for (final entry in upserted.entries) {
      final old = _byToken[entry.key];
      final next = entry.value.receipt;
      if (old != null) affectedNames.add(old.name);
      if (next != null) affectedNames.add(next.name);
    }
    if (affectedNames.isEmpty) return;

    final prevBindings = <String, Object?>{};
    for (final name in affectedNames) {
      prevBindings[name] = _bindings.containsKey(name) ? _bindings[name] : _absent;
    }

    for (final token in removed) {
      final old = _byToken.remove(token);
      if (old != null) _removeCandidate(old.name, token);
    }
    for (final entry in upserted.entries) {
      final token = entry.key;
      final next = entry.value.receipt;
      final old = _byToken.remove(token);
      if (old != null) _removeCandidate(old.name, token);
      if (next != null) {
        _byToken[token] = next;
        _addCandidate(token, next);
      }
    }

    final changed = <String, Object?>{};
    for (final name in affectedNames) {
      _recomputeBinding(name);
      final prev = prevBindings[name];
      final nowPresent = _bindings.containsKey(name);
      final now = nowPresent ? _bindings[name] : _absent;
      if (prev != now) changed[name] = prev;
    }
    if (changed.isEmpty) return;

    final nextHead = _BindingsVersion();
    _head.delta = _BindingsDelta(nextHead, changed);
    _head = nextHead;
  }

  void _addCandidate(int token, RetirementCandidate candidate) {
    final name = candidate.name;
    final entry = (token: token, candidate: candidate);
    final existing = _byName[name];
    if (existing == null) {
      _byName[name] = entry;
    } else if (existing is _TokenCandidate) {
      _byName[name] = existing.token == token ? entry : [existing, entry];
    } else {
      final list = existing as List<_TokenCandidate>;
      final idx = list.indexWhere((e) => e.token == token);
      if (idx >= 0) {
        list[idx] = entry;
      } else {
        list.add(entry);
      }
    }
  }

  void _removeCandidate(String name, int token) {
    final existing = _byName[name];
    if (existing is _TokenCandidate) {
      if (existing.token == token) _byName.remove(name);
    } else if (existing is List<_TokenCandidate>) {
      existing.removeWhere((e) => e.token == token);
      if (existing.isEmpty) {
        _byName.remove(name);
      } else if (existing.length == 1) {
        _byName[name] = existing.first;
      }
    }
  }

  void _recomputeBinding(String name) {
    final entry = _byName[name];
    if (entry is _TokenCandidate && entry.candidate.binding != null) {
      _bindings[name] = entry.candidate.readable ? entry.candidate.binding : null;
    } else {
      _bindings.remove(name);
    }
  }
}

/// Incremental, snapshot-isolated mirror of the index worker's custody and receipt projections.
///
/// Updates touch only changed tokens while prior snapshots remain immutable via forward-linked
/// reverse deltas (unreferenced snapshots are reclaimed immediately by GC).
final class WalProjectionMirror {
  var _custody = _CustodyMirrorState();
  var _bindings = _BindingsMirrorState();

  void reset(List<int> orderedTokens, List<WalRowProjection> rows) {
    _custody = _CustodyMirrorState.seed(orderedTokens, rows);
    _bindings = _BindingsMirrorState.seed(orderedTokens, rows);
  }

  void applyDelta(Map<int, WalRowProjection> upserted, List<int> removed) {
    _custody.applyDelta(upserted, removed);
    _bindings.applyDelta(upserted, removed);
  }

  CustodyIndex? custodySnapshot() => _custody.snapshot();
  RetirementBindings bindingsSnapshot() => _bindings.snapshot();
}
