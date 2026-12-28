import 'dart:collection';

import 'wal.dart';

/// Tracks all custody buckets together. Moving a row between buckets is not a
/// deletion. Only changed identities are visited when taking a disk delta.
class WalIndexInventory {
  final _uploaded = LinkedHashSet<Wal>.identity();
  Iterable<Wal> get uploaded => _uploaded;
  final _members = HashMap<Wal, int>.identity();
  final _tokens = Expando<int>('walIndexToken');
  final _dirty = LinkedHashSet<Wal>.identity();
  final _original = <int, Map<String, dynamic>?>{};
  final _removed = <int>{};
  final _indexedTokens = <int>{};
  // Rows of a delta taken but not yet committed or handed back by [retry]. They
  // look clean (dirty was cleared at admission) but their durable row is not
  // known yet, so none may be evicted: a failed save would then find no member
  // and turn the eviction into an index delete.
  final _inFlight = HashSet<Wal>.identity();
  var _nextToken = 0;
  ({String version, bool rebased})? legacySnapshot;

  /// This ledger's last wal_index.sqlite commit (see WalFileManager.commitSqliteDelta).
  ({int generation, bool rebased})? sqliteWriter;
  bool seedsExistingIndex = false;
  String? seedPath;

  /// A row of the load this owner took its tokens from.
  Wal? seedRow;
  final _seeded = HashSet<Wal>.identity();

  void primeLoaded(Iterable<Wal> loaded) {
    // Only a fresh owner can adopt the disk token namespace. Reloads into an
    // existing owner use ordinary deltas, preserving retired/foreign identities.
    if (_nextToken != 0 || _members.isNotEmpty) return;
    for (final wal in loaded) {
      final token = wal.loadedIndexToken;
      if (token == null) continue;
      seedsExistingIndex = true;
      seedPath = wal.loadedIndexSource;
      seedRow ??= wal;
      _tokens[wal] = token;
      _indexedTokens.add(token);
      _seeded.add(wal);
      if (token >= _nextToken) _nextToken = token + 1;
    }
  }

  /// Rows read from the durable index after this owner's load (cold history,
  /// SCA-6336). Each gets a fresh token already counted as indexed, so tracking
  /// it writes nothing until it changes, and removing it deletes its stored row.
  void adoptStored(Iterable<Wal> rows) {
    for (final wal in rows) {
      if (_tokens[wal] != null) continue;
      final token = _nextToken++;
      _tokens[wal] = token;
      _indexedTokens.add(token);
      _seeded.add(wal);
    }
  }

  /// True when [wal] is tracked once and its durable row matches it: no
  /// pending change, removal or first write. Only such a row may be evicted.
  bool isClean(Wal wal) {
    final token = _tokens[wal];
    return token != null &&
        _members[wal] == 1 &&
        _indexedTokens.contains(token) &&
        !_dirty.contains(wal) &&
        !_inFlight.contains(wal) &&
        !_original.containsKey(token) &&
        !_removed.contains(token);
  }

  /// Stops tracking [wal] without deleting its durable row (see [WalTrackedList.evictWhere]).
  void _forget(Wal wal) {
    final count = _members[wal]!;
    if (count > 1) {
      _members[wal] = count - 1;
      return;
    }
    _members.remove(wal);
    _uploaded.remove(wal);
    wal.removeChangeListener(_changed);
    _dirty.remove(wal);
    _indexedTokens.remove(_tokens[wal]);
  }

  /// Bumped on every field change of a tracked WAL. With a tracked list's identity and
  /// [WalTrackedList.revision], it keys caches of pure filters over that list.
  int changes = 0;

  /// Told each row that joins or leaves a tracked list or changes a persisted field, so a derived view
  /// can reclassify those rows instead of reading the ledger again (see WalActiveSlices).
  void Function(Wal)? onRowTouched;

  void _changed(Wal wal) {
    changes++;
    onRowTouched?.call(wal);
    _dirty.add(wal);
    if (wal.status == WalStatus.uploaded) {
      _uploaded.add(wal);
    } else {
      _uploaded.remove(wal);
    }
  }

  void add(Wal wal) {
    final count = _members[wal] ?? 0;
    _members[wal] = count + 1;
    if (count != 0) return;
    _tokens[wal] ??= _nextToken++;
    _removed.remove(_tokens[wal]);
    if (!_seeded.remove(wal) || wal.storage == WalStorage.mem) _dirty.add(wal);
    if (wal.status == WalStatus.uploaded) _uploaded.add(wal);
    wal.addChangeListener(_changed);
  }

  void remove(Wal wal) {
    final count = _members[wal]!;
    if (count > 1) {
      _members[wal] = count - 1;
      return;
    }
    _members.remove(wal);
    _uploaded.remove(wal);
    wal.removeChangeListener(_changed);
    _dirty.remove(wal);
    final token = _tokens[wal]!;
    final before = wal.takeIndexBeforeChange();
    if (_indexedTokens.contains(token)) {
      _original.putIfAbsent(token, () => before ?? wal.toJson());
      _removed.add(token);
    }
  }

  WalTrackedList track(Iterable<Wal> source) => WalTrackedList._(this, source);

  /// The token this owner sends the index worker for [wal]; null for a row it never tracked.
  int? tokenOf(Wal wal) => _tokens[wal];

  /// Last-resort recovery after both durable copies have disappeared. Include every custody bucket.
  Map<int, Map<String, dynamic>> recoverySnapshot() => {
        for (final wal in _members.keys)
          if (wal.storage != WalStorage.mem) _tokens[wal]!: wal.toJson(),
      };

  /// Serialization happens synchronously at admission, before any await. The
  /// worker never receives a mutable Wal (or its listener graph/full inventory).
  WalIndexDelta takeDelta() {
    final changed = <int, Map<String, dynamic>>{};
    final original = Map<int, Map<String, dynamic>?>.of(_original);
    _original.clear();
    final disk = <Wal>[];
    final removed = {..._removed};
    final dirty = _dirty.toList();
    for (final wal in dirty) {
      final token = _tokens[wal]!;
      final before = wal.takeIndexBeforeChange();
      original.putIfAbsent(token, () => _indexedTokens.contains(token) ? before ?? wal.toJson() : null);
      if (wal.storage == WalStorage.mem) {
        if (_indexedTokens.remove(token)) removed.add(token);
      } else {
        changed[token] = wal.toJson();
        _indexedTokens.add(token);
        if (wal.storage == WalStorage.disk) disk.add(wal);
      }
    }
    _indexedTokens.removeAll(removed);
    _dirty.clear();
    _removed.clear();
    _inFlight.addAll(dirty);
    return WalIndexDelta(changed, removed.toList(), disk, dirty, original);
  }

  /// [delta] is durable: its rows may be evicted again once clean.
  void settle(WalIndexDelta delta) {
    _inFlight.removeAll(delta.dirty);
    for (final wal in delta.disk) {
      if (wal.awaitingSplitSave) wal.confirmSplitSave(delta.changed[_tokens[wal]]);
    }
  }

  void retry(WalIndexDelta delta) {
    _inFlight.removeAll(delta.dirty);
    for (final item in delta.original.entries) {
      _original[item.key] = item.value;
    }
    _removed.addAll(delta.removed);
    for (final wal in delta.dirty) {
      if (_members.containsKey(wal)) {
        _dirty.add(wal);
      } else {
        _removed.add(_tokens[wal]!);
      }
    }
  }
}

class WalIndexDelta {
  WalIndexDelta(this.changed, this.removed, this.disk, this.dirty, this.original);
  final Map<int, Map<String, dynamic>?> original;
  final Map<int, Map<String, dynamic>> changed;
  final List<int> removed;
  final List<Wal> disk;
  final List<Wal> dirty;
  bool get isEmpty => changed.isEmpty && removed.isEmpty;
}

class WalTrackedList extends ListBase<Wal> {
  WalTrackedList._(this.inventory, Iterable<Wal> source) : _items = List.of(source) {
    for (final wal in _items) {
      _register(wal);
    }
  }
  final WalIndexInventory inventory;
  final List<Wal> _items;
  int revision = 0;
  final _identities = HashMap<Wal, int>.identity();
  bool containsIdentity(Wal wal) => _identities.containsKey(wal);
  void _register(Wal wal) {
    _identities.update(wal, (n) => n + 1, ifAbsent: () => 1);
    inventory.add(wal);
    inventory.onRowTouched?.call(wal);
  }

  void _unregister(Wal wal) {
    final count = _identities[wal]!;
    if (count == 1) {
      _identities.remove(wal);
    } else {
      _identities[wal] = count - 1;
    }
    inventory.remove(wal);
    inventory.onRowTouched?.call(wal);
  }

  @override
  int get length => _items.length;
  @override
  set length(int value) {
    if (value > length) throw UnsupportedError('WAL lists cannot contain null');
    if (value != length) revision++;
    while (_items.length > value) {
      _unregister(_items.removeLast());
    }
  }

  @override
  Wal operator [](int index) => _items[index];
  @override
  void operator []=(int index, Wal value) {
    final old = _items[index];
    if (identical(old, value)) return;
    revision++;
    _register(value);
    _items[index] = value;
    _unregister(old);
  }

  @override
  void add(Wal element) {
    revision++;
    _items.add(element);
    _register(element);
  }

  @override
  void addAll(Iterable<Wal> iterable) {
    for (final wal in iterable) {
      add(wal);
    }
  }

  @override
  void insert(int index, Wal element) {
    revision++;
    _items.insert(index, element);
    _register(element);
  }

  @override
  Wal removeAt(int index) {
    final wal = _items.removeAt(index);
    revision++;
    _unregister(wal);
    return wal;
  }

  @override
  bool remove(Object? element) {
    if (element is! Wal) return false;
    final index = _items.indexOf(element);
    if (index < 0) return false;
    removeAt(index);
    return true;
  }

  /// Drops clean rows from RAM, never from disk: the durable index keeps them
  /// (cold history, SCA-6336). Only [WalIndexInventory.isClean] rows qualify.
  int evictWhere(bool Function(Wal) test) {
    var evicted = 0;
    _items.removeWhere((wal) {
      if (!inventory.isClean(wal) || !test(wal)) return false;
      revision++;
      final count = _identities[wal]!;
      if (count == 1) {
        _identities.remove(wal);
      } else {
        _identities[wal] = count - 1;
      }
      inventory._forget(wal);
      inventory.onRowTouched?.call(wal);
      evicted++;
      return true;
    });
    return evicted;
  }

  @override
  void removeWhere(bool Function(Wal) test) {
    _items.removeWhere((wal) {
      if (!test(wal)) return false;
      revision++;
      _unregister(wal);
      return true;
    });
  }
}
