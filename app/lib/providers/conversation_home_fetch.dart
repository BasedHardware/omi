part of 'conversation_provider.dart';

/// One Home list page as the provider consumes it: rows, the storage-row offset advance, and the
/// server's pagination headers ([ConversationPageHeaders]; empty from an older server).
typedef _HomePage = ({
  List<ServerConversation> items,
  bool ok,
  bool truncated,
  int storageCount,
  ConversationPageHeaders page,
  ApiResult<List<ServerConversation>>? typed
});

/// Home fetch projection keeps its held replacements and storage cursor in one boundary.
extension _ConversationHomeFetch on ConversationProvider {
  int _recordServerPageIds(List<ServerConversation> rows, int storageCount) {
    final prefs = SharedPreferencesUtil();
    var retained = storageCount;
    for (final row in rows) {
      if (prefs.isConversationDeleteConfirmed(row.id)) {
        // This response still counted a row that is gone from the next page's storage cursor.
        retained--;
      } else {
        _conversationServerLoadedIds.add(row.id);
      }
    }
    return retained < 0 ? 0 : retained;
  }

  /// A newest-page refresh proves nothing about cached pages older than its boundary.
  Iterable<ServerConversation> _cachedRowsBeforePage(
      List<ServerConversation> page, Iterable<ServerConversation> cached) sync* {
    if (page.isEmpty && _pendingMerges.isEmpty) return;
    // GET /v1/conversations orders storage pages by created_at, not recorded start.
    final boundary = page.isEmpty ? null : page.map((c) => c.createdAt).reduce((a, b) => a.isBefore(b) ? a : b);
    for (final row in _filterPendingDeletes(cached.toList())) {
      if (_isHomeListRow(row) &&
          (_pendingMergeSource(row.id) || (boundary != null && !row.createdAt.isAfter(boundary))) &&
          _matchesActiveConversationFilters(row)) {
        yield row;
      }
    }
  }

  Future<bool> _restoreCacheForFetch(int generation, int fetchRevision) async {
    final prefs = SharedPreferencesUtil();
    final ownerUid = prefs.uid;
    final hasOwnedCache = prefs.hasCachedConversationsFor(ownerUid);
    final cached = hasOwnedCache ? await _conversationCacheLoader() : <ServerConversation>[];
    if (generation != _sessionGeneration ||
        fetchRevision != _conversationFetchRevision ||
        !_isSignedIn() ||
        prefs.uid != ownerUid ||
        (hasOwnedCache && !prefs.hasCachedConversationsFor(ownerUid))) {
      return false;
    }
    final activeProcessingIds = processingConversations
        .where((conversation) => _isActiveProcessingStatus(conversation.status))
        .map((conversation) => conversation.id)
        .toSet();
    bool visible(ServerConversation conversation) =>
        !activeProcessingIds.contains(conversation.id) &&
        !_hiddenByMerge(conversation.id) &&
        !_isHiddenByDelete(conversation.id) &&
        _matchesActiveConversationFilters(conversation);
    // The fallback starts with an empty list. Rows delivered during decode
    // (including local phone rows) win over older cached objects with that ID.
    final restored = <String, ServerConversation>{
      for (final conversation in cached)
        if (visible(conversation)) conversation.id: conversation,
      for (final conversation in conversations)
        if (visible(conversation)) conversation.id: conversation,
      for (final conversation in _phoneOnlyConversations.values)
        if (visible(conversation)) conversation.id: conversation,
    };
    conversations = restored.values.map(_restoreHomeProcessingProjection).toList()
      ..sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
    return true;
  }

  Map<String, List<ServerConversation>> get _homeEpisodeAcknowledgements => !hasActiveSearch &&
          selectedFolderId == null &&
          !showStarredOnly &&
          !showDiscardedConversations &&
          selectedStartDate == null &&
          !isSelectionModeActive
      ? acknowledgeLoadedHomeMembers(heldHomeEpisodes?.call() ?? const {}, conversations)
      : const {};
  _HomePage _packTypedConversationList(ApiResult<List<ServerConversation>> typed,
      {int? storageCount, ConversationPageHeaders page = const ConversationPageHeaders()}) {
    return switch (typed) {
      ApiSuccess(:final data, :final truncated) => (
          items: data,
          ok: true,
          truncated: truncated,
          storageCount: storageCount ?? data.length,
          page: page,
          typed: typed
        ),
      ApiFailure() => (
          items: <ServerConversation>[],
          ok: false,
          truncated: false,
          storageCount: 0,
          page: const ConversationPageHeaders(),
          typed: typed
        ),
    };
  }

  void _forgetServerPosition() {
    _conversationServerOffset = 0;
    _conversationServerHasMore = false;
    _conversationServerCursor = null;
    _conversationServerMode = null;
    _conversationServerLoadedIds.clear();
    _conversationPagingKey = null;
    _conversationPagedDeeper = false;
    _conversationPagingRestarts++;
  }

  /// Whether a list read is in flight that Home has no place in the list without.
  bool get _readingFirstPage => _isLoadingConversationList && _conversationPagingKey == null;

  /// A confirmed delete or a merge makes the list answer in flight outdated, so it is dropped. A first
  /// page dropped that way is read again like a failed one, or Home would have no older rows. A read
  /// that starts later goes on: only one that carries the returned revision was dropped.
  int _dropListRead() {
    if (_readingFirstPage) {
      conversationsLoadFailed = true;
      _scheduleInitialFetchRetry();
    }
    return _conversationFetchRevision++;
  }

  /// The newest page, or a failed read when the server's time ran out before it got past any row.
  /// Such an answer says nothing about the list, so it is handled as a 503: the rows on screen stay,
  /// and so does the paging position under the same filters.
  _HomePage _newestPage(_HomePage page) => page.truncated && page.storageCount == 0 && page.items.isEmpty
      ? _packTypedConversationList(const ApiFailure(ApiProblem(ApiProblemKind.server)))
      : page;

  /// [since] bounds the read to rows created at or after it (the recent-rows refresh); the
  /// default reads the newest page.
  Future<_HomePage> _getConversationsFromServer({DateTime? since}) async {
    // A page already in flight when the merge began cannot establish absence.
    if (!_hasScopedMerges) return _readHomePage(since);
    final pending = Map.of(_pendingMerges);
    final generation = _sessionGeneration;
    final revision = _conversationFetchRevision;
    final owner = SharedPreferencesUtil().uid;
    final origin = Env.apiBaseUrl;
    bool current() =>
        generation == _sessionGeneration &&
        revision == _conversationFetchRevision &&
        _isSignedIn() &&
        owner == SharedPreferencesUtil().uid &&
        origin == Env.apiBaseUrl;
    final unfiltered = since == null &&
        !hasActiveHomeFilter &&
        !showDiscardedConversations &&
        selectedEndDate == null &&
        selectedSpeakerId == null;
    final page = await _readHomePage(since);
    if (page.ok && current()) {
      await _reconcileMergePage(page, pending, unfiltered, current);
      if (current() && _pendingMerges.isNotEmpty) await _restorePendingRows(page.items, current);
    }
    if (owner != SharedPreferencesUtil().uid || origin != Env.apiBaseUrl) {
      return _packTypedConversationList(const ApiFailure(ApiProblem(ApiProblemKind.transport)));
    }
    return page;
  }

  Future<_HomePage> _readHomePage(DateTime? since) async {
    final typedApi = _conversationApi;
    var page = const ConversationPageHeaders();
    if (typedApi != null) {
      var (startDate, endDate) = _getDateFilterRange();
      startDate = since ?? startDate;
      var storageCount = 0;
      final typed = await typedApi.list(
        acceptHomeListTranscriptEvidence: true,
        heldHomeEpisodes: _homeEpisodeAcknowledgements,
        onStorageCount: (count) => storageCount = count,
        onPageHeaders: (headers) => page = headers,
        homeMode: 'auto',
        includeDiscarded: showDiscardedConversations,
        startDate: startDate,
        endDate: endDate,
        folderId: selectedFolderId,
        starred: showStarredOnly ? true : null,
      );
      final read = _packTypedConversationList(typed, storageCount: storageCount, page: page);
      return since == null ? _newestPage(read) : read;
    }
    final fetcher = _conversationListFetcher;
    if (fetcher != null) {
      final result = await fetcher();
      return (
        items: result.items,
        ok: result.ok,
        truncated: false,
        storageCount: result.items.length,
        page: page,
        typed: null
      );
    }

    var (startDate, endDate) = _getDateFilterRange();
    startDate = since ?? startDate;

    var storageCount = 0;
    final result = await getConversationsResult(
      acceptHomeListTranscriptEvidence: true,
      heldHomeEpisodes: _homeEpisodeAcknowledgements,
      onStorageCount: (count) => storageCount = count,
      onPageHeaders: (headers) => page = headers,
      homeMode: 'auto',
      includeDiscarded: showDiscardedConversations,
      startDate: startDate,
      endDate: endDate,
      folderId: selectedFolderId,
      starred: showStarredOnly ? true : null,
    );
    return (
      items: result.items,
      ok: result.ok,
      truncated: result.truncated,
      storageCount: storageCount,
      page: page,
      typed: null
    );
  }

  Future<_HomePage> _getTypedHomePage(
    ConversationApi api,
    int offset,
    String? cursor,
    String? homeMode,
    DateTime? startDate,
    DateTime? endDate,
  ) async {
    var storageCount = 0;
    var page = const ConversationPageHeaders();
    final result = await api.list(
      acceptHomeListTranscriptEvidence: true,
      heldHomeEpisodes: _homeEpisodeAcknowledgements,
      onStorageCount: (count) => storageCount = count,
      onPageHeaders: (headers) => page = headers,
      limit: ConversationProvider._conversationPageSize,
      offset: offset,
      cursor: cursor,
      homeMode: homeMode,
      includeDiscarded: showDiscardedConversations,
      startDate: startDate,
      endDate: endDate,
      folderId: selectedFolderId,
      starred: showStarredOnly ? true : null,
    );
    return _packTypedConversationList(result, storageCount: storageCount, page: page);
  }
}
