part of 'conversation_provider.dart';

/// Home and Day can hide the same row at different times. Keep a single
/// restore value only while a swipe or its request is outstanding.
class _HiddenConversation {
  static final _rows = <(int, String), _HiddenConversation>{};
  static int _revision = 0;
  static int beginPage() => ++_revision;

  final (int, String) key;
  ServerConversation row;
  int revision = ++_revision;
  int _references = 0;

  _HiddenConversation(this.key, this.row);

  static _HiddenConversation hold(int session, ServerConversation row) {
    final key = (session, row.id);
    final value = _rows[key] ??= _HiddenConversation(key, row);
    value._references++;
    return value;
  }

  static void update(ServerConversation row, {int? page}) {
    final hidden = _rows[(SharedPreferencesUtil().conversationCacheSession, row.id)];
    if (hidden == null || row.deleted || row.isMergedDonor) return;
    // An older response can arrive after a swipe, an edit or a newer page.
    if (page != null && page < hidden.revision) return;
    hidden.revision = page ?? ++_revision;
    hidden.row = row.keepingTranscriptOf(hidden.row);
  }

  void release() {
    if (--_references == 0) _rows.remove(key);
  }
}

/// Visibility is reconciled across canonical, search and grouped projections.
extension _ConversationVisibility on ConversationProvider {
  bool _matchesActiveConversationFilters(ServerConversation conversation) {
    if (conversation.deleted || conversation.isMergedDonor || (!showDiscardedConversations && conversation.discarded)) {
      return false;
    }
    if (showStarredOnly && !conversation.starred) return false;
    if (selectedStartDate != null && selectedEndDate != null) {
      final conversationDate = conversationLocalDayKey(conversation.startedAt ?? conversation.createdAt);
      final startDay = DateTime(selectedStartDate!.year, selectedStartDate!.month, selectedStartDate!.day);
      final endDay = DateTime(selectedEndDate!.year, selectedEndDate!.month, selectedEndDate!.day);
      if (conversationDate.isBefore(startDay) || conversationDate.isAfter(endDay)) return false;
    }
    if (selectedFolderId != null && conversation.folderId != selectedFolderId) return false;
    return true;
  }

  /// A list refresh can fail after the detail reads confirmed rollback. Restore
  /// the originals even if a previous page had moved them to processing only.
  Future<void> _restoreReleasedMergeSources(String key, ConversationMergeWatch watch, bool Function() current) async {
    bool ownsWatch() => current() && _mergeWatchers[key] == watch;
    try {
      await _queueConversationPersistence(() async {
        if (!ownsWatch()) return;
        final cached = await _conversationCacheLoader();
        if (!ownsWatch()) return;
        final restored = _filterPendingDeletes(watch.releasedSources.values.toList());
        final cacheRows = {
          for (final row in cached)
            if (!_mergedAwayConversationIds.contains(row.id)) row.id: row,
          for (final row in restored) row.id: row,
        };
        await SharedPreferencesUtil().cacheConversations(cacheRows.values.toList());
        if (!ownsWatch()) return;
        _showReleasedMergeSources(watch.releasedSources);
        _pendingMerges.remove(key);
        await _persistMergeWatches();
      });
    } catch (_) {
      // The stopped watch must not prevent a later refresh from retrying the saved journal.
      if (ownsWatch()) _mergeWatchers.remove(key);
      rethrow;
    }
  }

  void _showReleasedMergeSources(Map<String, ServerConversation> sources) {
    _conversationFetchRevision++;
    final home = {for (final row in conversations) row.id: row};
    for (final row in _filterPendingDeletes(sources.values.toList())) {
      if (_matchesActiveConversationFilters(row)) {
        home[row.id] = row.keepingTranscriptOf(home[row.id]);
      }
    }
    conversations = home.values.toList()
      ..sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
    searchedConversations = [
      for (final row in searchedConversations) sources[row.id]?.keepingTranscriptOf(row) ?? row,
    ];
    processingConversations.removeWhere((row) => sources.containsKey(row.id));
    _syncProcessingReconcileTimer();
    if (hasActiveSearch) {
      _groupSearchConvosByDateWithoutNotify();
    } else {
      _groupConversationsByDateWithoutNotify();
    }
  }

  void _updateConversationProjections(ServerConversation conversation) {
    conversation = _retainingHomeStep(conversation);
    if (conversation.isMergedDonor) _mergedAwayConversationIds.add(conversation.id);
    if (conversation.deleted || conversation.isMergedDonor) {
      conversations.removeWhere((row) => row.id == conversation.id);
      searchedConversations.removeWhere((row) => row.id == conversation.id);
      processingConversations.removeWhere((row) => row.id == conversation.id);
    }
    final canonicalIndex = conversations.indexWhere((element) => element.id == conversation.id);
    if (canonicalIndex != -1) {
      conversations[canonicalIndex] = conversation;
    }
    final searchedIndex = searchedConversations.indexWhere((element) => element.id == conversation.id);
    if (searchedIndex != -1) {
      searchedConversations[searchedIndex] = conversation;
    }
    if (conversation.deleted || conversation.isMergedDonor || (conversation.discarded && !showDiscardedConversations)) {
      if (hasActiveSearch) {
        _groupSearchConvosByDateWithoutNotify();
      } else {
        _groupConversationsByDateWithoutNotify();
      }
    } else {
      for (final group in groupedConversations.values) {
        final groupedIndex = group.indexWhere((element) => element.id == conversation.id);
        if (groupedIndex != -1) group[groupedIndex] = conversation;
      }
    }
    SiriIntegration.current.queueUpsertConversations([conversation]);
    _publishConversationChange();
  }

  // If both stores disappeared after preflight, an unrelated page can be
  // the first sign of connectivity. Check at most one missed ID per page.
  Future<void> _checkInterruptedDelete() async {
    final prefs = SharedPreferencesUtil();
    final owner = prefs.uid;
    final session = prefs.conversationCacheSession;
    final generation = _sessionGeneration;
    for (final entry in prefs.unresolvedConversationDeletes.entries) {
      if (!_checkedDeleteAttempts.add(entry.value)) continue;
      bool current() =>
          generation == _sessionGeneration &&
          owner == prefs.uid &&
          session == prefs.conversationCacheSession &&
          _isSignedIn() &&
          !_isHiddenByDelete(entry.key) &&
          prefs.unresolvedConversationDeletes[entry.key] == entry.value;
      final row = await _readAfterDelete(entry.key, current);
      if (row != null && current()) {
        prefs.reconcileConversationDeletes([row]);
        await _restoreDeletedConversation(row, updateLists: _matchesActiveConversationFilters(row));
      }
      break;
    }
  }

  // Never reuse a detail GET started before the DELETE. A read for another
  // sign-in, an inaccessible row or a network error cannot confirm a rollback.
  Future<ServerConversation?> _readAfterDelete(String id, bool Function() current) async {
    if (!current()) return null;
    try {
      final read = conversationDetailsFetcherOverride;
      if (read == null && (conversationDeleteFetcherOverride != null || _conversationListFetcher != null)) return null;
      final row = read == null ? (await getConversationDetailReadResult(id, canSend: current)).item : await read(id);
      if (!current() || row == null || row.id != id || row.deleted || row.isMergedDonor) return null;
      return row;
    } catch (error) {
      Logger.debug('Conversation delete check unavailable: ${error.runtimeType}');
      return null;
    }
  }

  /// Undo and refused deletes also repair a refresh that saved the list while this row was hidden.
  Future<void> _restoreDeletedConversation(ServerConversation conversation,
      {required bool updateLists, bool refused = false}) async {
    final prefs = SharedPreferencesUtil();
    final owner = prefs.uid;
    final session = prefs.conversationCacheSession;
    memoriesToDelete.remove(conversation.id);
    if (updateLists) {
      conversation = _retainingHomeStep(conversation);
      if (!conversations.any((e) => e.id == conversation.id)) {
        conversations.add(conversation);
        conversations.sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
      }
      groupConversationsByDate();
    }
    await _restoreSiriAfterOptimisticDelete(conversation);
    if (!_isHomeListRow(conversation) || conversation.id.startsWith('ondevice-')) return;

    bool current() =>
        session == prefs.conversationCacheSession &&
        prefs.uid == owner &&
        _isSignedIn() &&
        owner.isNotEmpty &&
        prefs.cachedConversationsOwner == owner;
    // A bulk Undo starts all restores together. Merge them into the newest saved list once.
    (_cacheRestores[session] ??= []).add((row: conversation, refused: refused));
    try {
      await _queueConversationPersistence(() async {
        final batch = _cacheRestores.remove(session);
        if (batch == null || !current()) return;
        final cached = await prefs.loadCachedConversations(expectedOwnerUid: owner, forRepair: true);
        // A confirmed deletion can leave a valid, stamped empty list. A failed
        // decode of a nonempty snapshot must never replace the remaining rows.
        if (!current() || (cached.isEmpty && prefs.getStringList('cachedConversations').isNotEmpty)) return;
        final ids = cached.map((row) => row.id).toSet();
        final refusedRows = <ServerConversation>[];
        final count = cached.length;
        for (final entry in batch) {
          final row = entry.row;
          if (_isHiddenByDelete(row.id) || _mergedAwayConversationIds.contains(row.id) || !ids.add(row.id)) continue;
          if (entry.refused) refusedRows.add(row);
          final date = row.startedAt ?? row.createdAt;
          final index = cached.indexWhere((other) => (other.startedAt ?? other.createdAt).isBefore(date));
          cached.insert(index < 0 ? cached.length : index, row);
        }
        if (cached.length == count && !prefs.hasStagedConversationRestores) return;
        if (refusedRows.isNotEmpty) await prefs.stageRefusedConversationDeletes(refusedRows);
        if (!current()) return;
        await prefs.cacheConversations(cached);
      });
    } catch (_) {} // omi-ux-allow: silent-catch -- Home restored the row and the caller reports the refused delete
  }

  void _replaceBridgedProjections(String donorId, ServerConversation survivor) {
    survivor = _retainingHomeStep(survivor);
    _mergedAwayConversationIds.add(donorId);
    final completed = survivor.status == ConversationStatus.completed && !survivor.deleted && !survivor.isMergedDonor;
    conversations
        .removeWhere((conversation) => conversation.id == donorId || (!completed && conversation.id == survivor.id));
    final survivorIndex = conversations.indexWhere((conversation) => conversation.id == survivor.id);
    if (completed) {
      if (survivorIndex == -1) {
        conversations.add(survivor);
      } else {
        conversations[survivorIndex] = survivor;
      }
    }
    conversations.sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));

    final searchedDonorIndex = searchedConversations.indexWhere((conversation) => conversation.id == donorId);
    searchedConversations
        .removeWhere((conversation) => conversation.id == donorId || (!completed && conversation.id == survivor.id));
    final searchedSurvivorIndex = searchedConversations.indexWhere((conversation) => conversation.id == survivor.id);
    if (completed && searchedSurvivorIndex != -1) {
      searchedConversations[searchedSurvivorIndex] = survivor;
    } else if (completed && searchedDonorIndex != -1) {
      searchedConversations.insert(searchedDonorIndex.clamp(0, searchedConversations.length), survivor);
    }
    if (hasActiveSearch) {
      _groupSearchConvosByDateWithoutNotify();
    } else {
      _groupConversationsByDateWithoutNotify();
    }
    _publishConversationChange();
  }
}
