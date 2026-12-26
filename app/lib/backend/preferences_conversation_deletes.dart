// A request can succeed just before the process exits. Hide its cached row until
// eviction succeeds, the request fails, or a later session sees the row on the server.
part of 'preferences.dart';

extension ConversationDeletePreferences on SharedPreferencesUtil {
  static final _active = <(String, String)>{};
  // The plugin optimistically removes IDs even when the disk write fails.
  // Remember which owners still need their current pending set flushed.
  static final _cleanupNeeded = <String>{};

  String _pendingDeleteKey(String owner) => _userScopedKey('pendingConversationDeletes', owner);

  // A refresh can omit a row while DELETE is in flight. On refusal replace its
  // pending ID and publish the missing row in the same write, until the main list
  // has caught up. A newer copy in the list always wins.
  static const _restorePrefix = 'restore:';

  void _clearRestores(String owner) {
    if (owner.isEmpty || _restores(owner).isEmpty) return;
    final key = _pendingDeleteKey(owner);
    unawaited(_saveRemainingDeletes(key, getStringList(key).where((e) => !e.startsWith(_restorePrefix)).toList()));
  }

  Iterable<String> _restores(String owner) =>
      getStringList(_pendingDeleteKey(owner)).where((entry) => entry.startsWith(_restorePrefix));

  List<ServerConversation> _withRestores(String owner, List<ServerConversation> rows) {
    if (owner.isEmpty || owner != cachedConversationsOwner) return rows;
    final encoded = _restores(owner).map((entry) => entry.substring(_restorePrefix.length)).toList();
    if (encoded.isEmpty) return rows;
    final ids = rows.map((row) => row.id).toSet();
    return [
      ...rows,
      for (final row in decodeConversationCacheSnapshot(encoded).conversations)
        if (ids.add(row.id)) row,
    ];
  }

  Future<void> stageRefusedConversationDeletes(Iterable<ServerConversation> missing) async {
    final owner = uid;
    final key = _pendingDeleteKey(owner);
    final pending = getStringList(key);
    final refused = missing.where((row) => _active.contains((owner, row.id)) && pending.contains(row.id)).toList();
    if (refused.isEmpty) return;
    final ids = refused.map((row) => row.id).toSet();
    await _saveRemainingDeletes(key, [
      ...pending.where((id) => !ids.contains(id)),
      for (final encoded in encodeConversationCacheSnapshot(refused)) '$_restorePrefix$encoded',
    ]);
  }

  Future<void> _retireRestores(String owner, List<ServerConversation> saved) async {
    final ids = saved.map((row) => row.id).toSet();
    final key = _pendingDeleteKey(owner);
    final pending = getStringList(key);
    final remaining = pending.where((entry) {
      if (!entry.startsWith(_restorePrefix)) return true;
      final rows = decodeConversationCacheSnapshot([entry.substring(_restorePrefix.length)]).conversations;
      return rows.isNotEmpty && !ids.contains(rows.first.id);
    }).toList();
    if (remaining.length != pending.length) await _saveRemainingDeletes(key, remaining);
  }

  Future<bool> beginConversationDelete(String id) async {
    final owner = uid;
    if (owner.isEmpty || !_active.add((owner, id))) return false;
    final key = _pendingDeleteKey(owner);
    try {
      if (await saveStringList(key, {...getStringList(key), id}.toList())) return true;
    } catch (error) {
      Logger.debug('Pending conversation delete write failed: ${error.runtimeType}');
    }
    // The plugin changes its in-memory map even when storage rejects the write.
    await finishConversationDelete(owner, id);
    return false;
  }

  Future<void> finishConversationDelete(String owner, String id) async {
    _active.remove((owner, id));
    final key = _pendingDeleteKey(owner);
    final pending = getStringList(key);
    final session = accountSession;
    if (pending.contains(id)) {
      final confirmed = isConversationDeleteConfirmed(id);
      await _saveRemainingDeletes(
          key,
          pending.where((entry) {
            if (entry == id) return false;
            return !confirmed ||
                !entry.startsWith(_restorePrefix) ||
                !SharedPreferencesUtil._hasId(entry.substring(_restorePrefix.length), id);
          }).toList());
    }
    if (session == accountSession && uid == owner && _cleanupNeeded.contains(key)) {
      await _saveRemainingDeletes(key, getStringList(key));
    }
  }

  /// Only a positive server result resolves an interrupted request. An empty or
  /// partial page says nothing about older rows. Never replay the request.
  void reconcileConversationDeletes(List<ServerConversation> page) {
    final owner = uid;
    final key = _pendingDeleteKey(owner);
    final pending = getStringList(key);
    if (pending.isEmpty && !_cleanupNeeded.contains(key)) return;
    final present = {
      for (final row in page)
        if (!row.deleted &&
            !row.isMergedDonor &&
            !_active.contains((owner, row.id)) &&
            !isConversationDeleteConfirmed(row.id))
          row.id,
    };
    if (_cleanupNeeded.contains(key) || pending.any(present.contains)) {
      unawaited(_saveRemainingDeletes(key, pending.where((id) => !present.contains(id)).toList()));
    }
  }

  Future<void> _saveRemainingDeletes(String key, List<String> ids) async {
    try {
      _cleanupNeeded.add(key);
      final write = saveStringList(key, ids);
      final attempted = SharedPreferencesUtil._preferences?.get(key);
      if (await write) {
        if (identical(attempted, SharedPreferencesUtil._preferences?.get(key))) _cleanupNeeded.remove(key);
        return;
      }
    } catch (error) {
      Logger.debug('Pending conversation delete cleanup failed: ${error.runtimeType}');
      return;
    }
    Logger.debug('Pending conversation delete cleanup was rejected');
  }
}
