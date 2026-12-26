// A request can succeed just before the process exits. Hide its cached row until
// eviction succeeds, the request fails, or a later session sees the row on the server.
part of 'preferences.dart';

extension ConversationDeletePreferences on SharedPreferencesUtil {
  static final _active = <(String, String)>{};

  String _pendingDeleteKey(String owner) => _userScopedKey('pendingConversationDeletes', owner);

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
    if (pending.contains(id)) await _saveRemainingDeletes(key, pending.where((candidate) => candidate != id).toList());
  }

  /// Only a positive server result resolves an interrupted request. An empty or
  /// partial page says nothing about older rows. Never replay the request.
  void reconcileConversationDeletes(List<ServerConversation> page) {
    final owner = uid;
    final key = _pendingDeleteKey(owner);
    final pending = getStringList(key);
    if (pending.isEmpty) return;
    final present = {
      for (final row in page)
        if (!row.deleted &&
            !row.isMergedDonor &&
            !_active.contains((owner, row.id)) &&
            !isConversationDeleteConfirmed(row.id))
          row.id,
    };
    if (pending.any(present.contains)) {
      unawaited(_saveRemainingDeletes(key, pending.where((id) => !present.contains(id)).toList()));
    }
  }

  Future<void> _saveRemainingDeletes(String key, List<String> ids) async {
    try {
      if (await saveStringList(key, ids)) return;
    } catch (error) {
      Logger.debug('Pending conversation delete cleanup failed: ${error.runtimeType}');
      return;
    }
    Logger.debug('Pending conversation delete cleanup was rejected');
  }
}
