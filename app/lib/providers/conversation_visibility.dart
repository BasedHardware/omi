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
      ..removeAll(page.map((row) => row.id))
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

  Future<bool> _missingMergeSource(String id, Duration remaining) async {
    try {
      final result = await _mergeConversationFetcher(id).timeout(remaining);
      return result is ApiFailure<ServerConversation> && result.problem.kind == ApiProblemKind.notFound;
    } catch (_) {
      // Keep this original and its journal entry for the next refresh.
      return false;
    }
  }

  // Only a complete, current, unfiltered page can corroborate a missing detail.
  // A known completed target is direct evidence even on a shorter page.
  Future<void> _reconcileMergePage(
      _HomePage page, Map<String, PendingConversationMerge> pending, bool unfiltered, bool Function() current) async {
    final rows = {for (final row in page.items) row.id: row};
    final typed = page.typed;
    final complete = unfiltered &&
        !page.truncated &&
        page.page.nextCursor == null &&
        !page.page.more(
            storageCount: page.storageCount,
            pageSize: ConversationProvider._conversationPageSize,
            truncated: page.truncated) &&
        (typed is! ApiSuccess<List<ServerConversation>> || typed.rejectedRows == 0);
    final removed = <String>{};
    final merged = <String>{};
    final settled = <String>{};
    final clock = Stopwatch()..start();
    const budget = Duration(seconds: 4);
    for (final entry in pending.entries) {
      final merge = entry.value;
      if (_pendingMerges[entry.key] != merge) continue;
      final target = rows[merge.target];
      if (target != null &&
          target.status == ConversationStatus.completed &&
          !target.isLocked &&
          !target.deleted &&
          !target.isMergedDonor &&
          !merge.ids.contains(target.id)) {
        merged.addAll(merge.ids);
        removed.addAll(merge.ids);
        settled.add(entry.key);
        continue;
      }
      if (!complete) continue;
      for (final id in merge.ids) {
        if (rows.containsKey(id) || clock.elapsed >= budget) continue;
        if (!current()) return;
        if (await _missingMergeSource(id, budget - clock.elapsed)) removed.add(id);
      }
      if (merge.ids.any(removed.contains) &&
          merge.ids.every((id) => removed.contains(id) || rows[id]?.status == ConversationStatus.completed)) {
        settled.add(entry.key);
      }
    }
    if (!current() || removed.isEmpty) return;
    await _queueConversationPersistence(() async {
      bool ownsRead() => current() && pending.entries.every((e) => _pendingMerges[e.key] == e.value);
      if (!ownsRead()) return;
      final cached = await _conversationCacheLoader();
      if (!ownsRead()) return;
      final saved = {
        for (final row in cached)
          if (!removed.contains(row.id) && !_hiddenByMerge(row.id)) row.id: row
      };
      // Starting the next page can supersede the first page's queued cache
      // write. Carry its already displayed server rows into the same commit.
      for (final row in _filterPendingDeletes([
        for (final row in conversations)
          if (_conversationServerLoadedIds.contains(row.id)) row,
        ...page.items,
      ])) {
        if (!removed.contains(row.id) && _isHomeListRow(row)) {
          saved[row.id] = row.keepingTranscriptOf(saved[row.id]);
        }
      }
      await SharedPreferencesUtil().cacheConversations(saved.values.toList());
      if (!ownsRead()) return;
      _searchRequestGeneration++;
      _isLoadingConversationSearch = false;
      _mergedAwayConversationIds.addAll(merged);
      conversations.removeWhere((row) => removed.contains(row.id));
      searchedConversations.removeWhere((row) => removed.contains(row.id));
      processingConversations.removeWhere((row) => removed.contains(row.id));
      for (final key in settled) {
        _mergeWatchers.remove(key)?.cancel();
        mergingConversationIds.removeAll(_pendingMerges.remove(key)!.ids);
      }
      await _persistMergeWatches();
    });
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
