// A request can succeed just before the process exits. Hide its cached row until
// eviction succeeds, the request fails, or a later session sees the row on the server.
part of 'preferences.dart';

extension ConversationDeletePreferences on SharedPreferencesUtil {
  static final _active = <(String, String), ConversationDeleteReceipt>{};

  static void _resetActive() {
    for (final receipt in _active.values) {
      unawaited(receipt.release());
    }
    _active.clear();
  }

  void releaseConversationDeleteAttempt(String id) {
    final receipt = _active.remove((uid, id));
    if (receipt != null) unawaited(receipt.release());
  }

  // The plugin optimistically removes IDs even when the disk write fails.
  // Remember which owners still need their current pending set flushed.
  static final _cleanupNeeded = <String, List<ConversationDeleteReceipt>>{};

  static const _pendingKey = 'pendingConversationDeletes';
  String _pendingDeleteKey(String owner) => _userScopedKey(_pendingKey, owner);

  // A different account may be signed in when preferences are cleared.
  // Capture the attempts before removing their only durable reference.
  List<ConversationDeleteReceipt> _receiptsForClear(String key) {
    final owner = key.substring(_pendingKey.length + 1);
    final receipts = [...?_cleanupNeeded[key]];
    for (final entry in getStringList(key)) {
      final id = _attemptId(entry);
      if (id != null) receipts.add(ConversationDeleteReceipt(owner, id, entry));
    }
    return receipts;
  }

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

  bool get hasStagedConversationRestores =>
      uid.isNotEmpty && uid == cachedConversationsOwner && _restores(uid).isNotEmpty;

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

  Future<void> stageRestoredConversations(Iterable<ServerConversation> missing) async {
    final owner = uid;
    final key = _pendingDeleteKey(owner);
    final pending = getStringList(key);
    final restored = missing.where((row) => !isConversationDeleteConfirmed(row.id)).toList();
    if (restored.isEmpty) return;
    final ids = restored.map((row) => row.id).toSet();
    await _saveRemainingDeletes(key, [
      ...pending.where((id) => !ids.contains(id)),
      for (final encoded in encodeConversationCacheSnapshot(restored)) '$_restorePrefix$encoded',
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

  // The same account can delete the same ID again. A receipt only applies
  // to the exact attempt recorded alongside the pending ID.
  static const _attemptPrefix = 'attempt:';
  String? _attemptId(String entry) {
    if (!entry.startsWith(_attemptPrefix)) return null;
    final split = entry.indexOf(':', _attemptPrefix.length);
    return split == -1 ? null : entry.substring(split + 1);
  }

  Future<void> _recoverRefusedDeletes() async {
    final owner = uid;
    if (owner.isEmpty) return;
    final key = _pendingDeleteKey(owner);
    final session = accountSession;
    for (final entry in getStringList(key)) {
      final id = _attemptId(entry);
      if (id == null) continue;
      final receipt = ConversationDeleteReceipt(owner, id, entry);
      await receipt.release(interrupted: true);
      if (!await receipt.exists()) continue;
      if (uid != owner || accountSession != session) return;
      final pending = getStringList(key);
      if (!pending.contains(entry)) continue;
      (_cleanupNeeded[key] ??= []).add(receipt);
      await _saveRemainingDeletes(key, pending.where((value) => value != id).toList());
    }
  }

  Future<bool> beginConversationDelete(String id) async {
    final owner = uid;
    final session = accountSession;
    if (owner.isEmpty || _active.containsKey((owner, id))) return false;
    final key = _pendingDeleteKey(owner);
    final attempt = '$_attemptPrefix${const Uuid().v4()}:$id';
    final receipt = ConversationDeleteReceipt(owner, id, attempt);
    _active[(owner, id)] = receipt;
    try {
      if (owner == cachedConversationsOwner) {
        final reserved = await receipt.reserve();
        if (!reserved || session != accountSession || uid != owner || _active[(owner, id)] != receipt) {
          if (_active[(owner, id)] == receipt) _active.remove((owner, id));
          await receipt.release();
          return false;
        }
      }
      final pending = getStringList(key).where((entry) => _attemptId(entry) != id);
      if (await _writePendingDeletes(key, {...pending, id, attempt}.toList())) return true;
    } catch (error) {
      Logger.debug('Pending conversation delete write failed: ${error.runtimeType}');
    }
    // The plugin changes its in-memory map even when storage rejects the write.
    await finishConversationDelete(owner, id);
    return false;
  }

  Future<void> finishConversationDelete(String owner, String id, {bool refused = false}) async {
    final key = _pendingDeleteKey(owner);
    final pending = getStringList(key);
    final attempt = pending.firstWhereOrNull((entry) => _attemptId(entry) == id);
    final receipt = _active.remove((owner, id)) ??
        (refused && attempt != null ? ConversationDeleteReceipt(owner, id, attempt) : null);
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
    if (session == accountSession && uid == owner && _cleanupNeeded.containsKey(key)) {
      await _saveRemainingDeletes(key, getStringList(key));
      // Staging may already have removed the attempt from the plugin's
      // optimistic map. The active request still owns its original receipt.
      if (refused && receipt != null && _cleanupNeeded.containsKey(key)) {
        await receipt.record();
        final cleanup = _cleanupNeeded[key];
        if (cleanup == null) {
          await receipt.clear();
        } else {
          cleanup.add(receipt);
        }
      }
    }
    await receipt?.release();
  }

  Map<String, String> get unresolvedConversationDeletes {
    final owner = uid;
    final result = <String, String>{};
    if (owner.isEmpty) return result;
    for (final entry in getStringList(_pendingDeleteKey(owner))) {
      final id = _attemptId(entry);
      if (id != null && !_active.containsKey((owner, id)) && !isConversationDeleteConfirmed(id)) {
        result[id] = entry;
      }
    }
    return result;
  }

  /// Only a positive server result resolves an interrupted request. An empty or
  /// partial page says nothing about older rows. Never replay the request.
  void reconcileConversationDeletes(List<ServerConversation> page) {
    final owner = uid;
    final key = _pendingDeleteKey(owner);
    final pending = getStringList(key);
    if (pending.isEmpty && !_cleanupNeeded.containsKey(key)) return;
    final present = {
      for (final row in page)
        if (!row.deleted &&
            !row.isMergedDonor &&
            !_active.containsKey((owner, row.id)) &&
            !isConversationDeleteConfirmed(row.id))
          row.id,
    };
    if (_cleanupNeeded.containsKey(key) || pending.any(present.contains)) {
      unawaited(_saveRemainingDeletes(key, pending.where((id) => !present.contains(id)).toList()));
    }
  }

  Future<bool> _writePendingDeletes(String key, List<String> entries) async {
    final write = saveStringList(key, entries);
    final attempted = SharedPreferencesUtil._preferences?.get(key);
    if (!await write) return false;
    if (identical(attempted, SharedPreferencesUtil._preferences?.get(key))) {
      final receipts = _cleanupNeeded.remove(key);
      if (receipts != null) {
        for (final receipt in receipts) {
          await receipt.clear();
        }
      }
    }
    return true;
  }

  Future<void> _saveRemainingDeletes(String key, List<String> ids) async {
    try {
      _cleanupNeeded[key] ??= [];
      // Retire attempt metadata atomically with its pending ID.
      final remaining = ids.where((entry) {
        final id = _attemptId(entry);
        return id == null || ids.contains(id);
      }).toList();
      if (await _writePendingDeletes(key, remaining)) return;
    } catch (error) {
      Logger.debug('Pending conversation delete cleanup failed: ${error.runtimeType}');
      return;
    }
    Logger.debug('Pending conversation delete cleanup was rejected');
  }
}
