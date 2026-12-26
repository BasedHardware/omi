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

  bool _awaitingMergeResult(String id) =>
      _pendingMerges.isNotEmpty && _pendingMerges.values.any((m) => m.missing && m.ids.contains(id));
  bool _hiddenByMerge(String id) => _mergedAwayConversationIds.contains(id) || _awaitingMergeResult(id);

  // Missing reads alone cannot confirm a merge. The next refresh can still resolve the
  // target or restore the originals. Keep the journal entry and the cached rows until then.
  Future<void> _holdMissingMergeSources(String key, List<String> ids, String? targetId) async {
    _pendingMerges[key] = (ids: List.of(ids), target: targetId, missing: true);
    _dropListRead();
    _searchRequestGeneration++;
    _isLoadingConversationSearch = false;
    conversations.removeWhere((row) => ids.contains(row.id));
    searchedConversations.removeWhere((row) => ids.contains(row.id));
    processingConversations.removeWhere((row) => ids.contains(row.id));
    if (hasActiveSearch) {
      _groupSearchConvosByDateWithoutNotify();
    } else {
      _groupConversationsByDateWithoutNotify();
    }
    await _persistMergeWatches();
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
        final restored = _filterPendingDeletes(watch.releasedSources.values.toList(), releasingSources: true);
        final cacheRows = {
          for (final row in cached)
            if (!_mergedAwayConversationIds.contains(row.id)) row.id: row,
        };
        for (final row in restored) {
          cacheRows[row.id] = row.keepingTranscriptOf(cacheRows[row.id]);
        }
        await SharedPreferencesUtil().cacheConversations(cacheRows.values.toList());
        if (!ownsWatch()) return;
        _pendingMerges.remove(key);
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
    if (_awaitingMergeResult(conversation.id)) return;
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
