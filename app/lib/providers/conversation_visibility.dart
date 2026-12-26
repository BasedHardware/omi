part of 'conversation_provider.dart';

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

  bool get _hasScopedMerges =>
      _pendingMerges.isNotEmpty &&
      _mergeJournalOwner == SharedPreferencesUtil().uid &&
      _mergeJournalOrigin == Env.apiBaseUrl;

  bool _pendingMergeSource(String id) =>
      _pendingMerges.isNotEmpty && _pendingMerges.values.any((m) => m.ids.contains(id));
  bool _hiddenByMerge(String id) => _mergedAwayConversationIds.contains(id);

  // A temporary merging row cannot replace the selected, readable original.
  List<ServerConversation> _homeRows(List<ServerConversation> rows) => _filterPendingDeletes(_pendingMerges.isEmpty
      ? rows
      : rows
          .where((row) =>
              !_pendingMergeSource(row.id) ||
              (row.status == ConversationStatus.completed && !row.isMergedDonor && !row.deleted))
          .toList());

  Future<void> _cacheHomePage(List<ServerConversation> rows, bool Function() current) async {
    if (_pendingMerges.isNotEmpty || memoriesToDelete.isNotEmpty) {
      final saved = {for (final row in rows) row.id: row};
      final cached = await _conversationCacheLoader();
      if (!current()) return;
      for (final row in cached) {
        if (_pendingMergeSource(row.id) || memoriesToDelete.containsKey(row.id)) {
          saved[row.id] = saved[row.id]?.keepingTranscriptOf(row) ?? row;
        }
      }
      rows = saved.values.toList();
    }
    rows.removeWhere((row) => _hiddenByMerge(row.id));
    await SharedPreferencesUtil().cacheConversations(rows);
  }

  // A cold fetch can beat the cached paint. Omission from a partial page
  // still leaves each unresolved original available on Home.
  Future<void> _restorePendingRows(List<ServerConversation> page, bool Function() current) async {
    final absent = {for (final merge in _pendingMerges.values) ...merge.ids}
      ..removeAll(_homeRows(page).map((row) => row.id))
      ..removeAll(conversations.map((row) => row.id))
      ..removeAll(processingConversations.map((row) => row.id));
    if (absent.isEmpty) return;
    final cached = await _conversationCacheLoader();
    if (!current()) return;
    for (final row in _filterPendingDeletes(cached)) {
      if (absent.contains(row.id) &&
          _pendingMergeSource(row.id) &&
          _isHomeListRow(row) &&
          _matchesActiveConversationFilters(row) &&
          !conversations.any((c) => c.id == row.id)) {
        conversations.add(row);
      }
    }
  }

  void _scopeMergeJournal() {
    final owner = SharedPreferencesUtil().uid;
    final origin = Env.apiBaseUrl;
    if (_mergeJournalOwner != owner || _mergeJournalOrigin != origin) {
      for (final watcher in _mergeWatchers.values) {
        watcher.cancel();
      }
      _mergeWatchers.clear();
      _pendingMerges.clear();
      _admittingMerges.clear();
      _mergedAwayConversationIds.clear();
      _mergeJournalOwner = owner;
      _mergeJournalOrigin = origin;
    }
  }

  // Cover the interval before admission answers, including rows paged in by
  // scrolling. Store the rows in the ordinary owner cache so older apps and
  // deletion handling use the same copy. The journal still holds only IDs.
  String _protectSelection(List<String> ids) {
    _scopeMergeJournal();
    final key = (ids.toList()..sort()).join(',');
    if (ids.length < 2 || _admittingMerges.containsKey(key)) return key;
    final selected = [
      for (final row in conversations)
        if (ids.contains(row.id)) row
    ];
    final generation = _sessionGeneration;
    final pending = (ids: List.of(ids), target: null);
    _pendingMerges[key] = pending;
    mergingConversationIds.addAll(ids);
    unawaited(_persistMergeWatches());
    _admittingMerges[key] = _queueConversationPersistence(() async {
      bool current() => generation == _sessionGeneration && _hasScopedMerges && _pendingMerges.containsKey(key);
      if (!current() || selected.isEmpty) return;
      final cached = await _conversationCacheLoader();
      if (!current()) return;
      final saved = {for (final row in cached) row.id: row};
      for (final row in selected) {
        saved[row.id] = row.keepingTranscriptOf(saved[row.id]);
      }
      await SharedPreferencesUtil().cacheConversations(saved.values.toList());
    }).catchError((Object _) {
      Logger.debug('Could not save selected conversations');
    });
    return key;
  }

  bool _canReplaceOriginals(ServerConversation target, List<String> ids) {
    final pending = _pendingMerges[(ids.toList()..sort()).join(',')];
    if (pending == null && ids.any(_pendingMergeSource)) return false;
    final expected = pending?.target;
    return ids.isNotEmpty &&
        !ids.contains(target.id) &&
        (expected == null || expected == target.id) &&
        target.status == ConversationStatus.completed &&
        !target.isLocked &&
        !_hiddenByMerge(target.id) &&
        !_isHiddenByDelete(target.id) &&
        _matchesActiveConversationFilters(target);
  }

  Future<void> _verifyMerge(ServerConversation target, List<String> ids, bool Function() current) async {
    if (!current() || !_canReplaceOriginals(target, ids)) return;
    final key = (ids.toList()..sort()).join(',');
    final pending = _pendingMerges[key];
    final check = _mergeWatchers[key]?.sources ?? MergeSourceCheck(ids, _mergeConversationFetcher, current);
    if (await check.allMissing()) {
      await _commitMerge(target, ids, () => current() && _pendingMerges[key] == pending);
    }
  }

  // Only a complete, current page may supply a target. The watch owns the
  // detail reads. A pull never waits for them or races a second round.
  void _offerMergeTargets(_HomePage page, Map<String, PendingConversationMerge> pending, bool Function() current) {
    final typed = page.typed;
    if (page.truncated ||
        page.page.nextCursor != null ||
        page.page.more(
            storageCount: page.storageCount,
            pageSize: ConversationProvider._conversationPageSize,
            truncated: page.truncated) ||
        (typed is ApiSuccess<List<ServerConversation>> && typed.rejectedRows != 0)) {
      return;
    }
    final rows = {for (final row in page.items) row.id: row};
    for (final entry in pending.entries) {
      final merge = entry.value;
      final target = rows[merge.target];
      if (target == null || merge.ids.any(rows.containsKey) || !_canReplaceOriginals(target, merge.ids)) continue;
      bool valid() => current() && _pendingMerges[entry.key] == merge;
      Timer.run(() {
        if (!valid()) return;
        unawaited(_verifyMerge(target, merge.ids, valid).catchError((Object _) {
          Logger.debug('Pending merge could not be verified');
        }));
      });
    }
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
        };
        for (final row in restored) {
          cacheRows[row.id] = row.keepingTranscriptOf(cacheRows[row.id]);
        }
        await SharedPreferencesUtil().cacheConversations(cacheRows.values.toList());
        if (!ownsWatch()) return;
        if (watch.sourceIds.every((id) =>
            watch.releasedSources.containsKey(id) || SharedPreferencesUtil().isConversationDeleteConfirmed(id))) {
          _pendingMerges.remove(key);
        }
        _showReleasedMergeSources(watch.releasedSources);
        await _persistMergeWatches();
      });
    } catch (_) {
      // The stopped watch must not prevent a later refresh from retrying the saved journal.
      if (ownsWatch()) _mergeWatchers.remove(key);
      rethrow;
    }
  }

  void _showReleasedMergeSources(Map<String, ServerConversation> sources) {
    _dropListRead();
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
    if (_hiddenByMerge(conversation.id)) return;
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

  /// Puts a row hidden by [deleteConversationLocally] back in the list and in Siri: on Undo, and when
  /// the server refuses or fails the DELETE, since the conversation then still exists.
  Future<void> _restoreDeletedConversation(ServerConversation conversation) async {
    conversation = _retainingHomeStep(conversation);
    memoriesToDelete.remove(conversation.id);
    if (!conversations.any((e) => e.id == conversation.id)) {
      conversations.add(conversation);
      conversations.sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
    }
    groupConversationsByDate();
    await _restoreSiriAfterOptimisticDelete(conversation);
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
