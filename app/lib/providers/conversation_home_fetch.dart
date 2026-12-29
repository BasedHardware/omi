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
        _missingAskedAt.remove(row.id);
      }
    }
    return retained < 0 ? 0 : retained;
  }

  /// When the oldest of [rows] was created, the server's order for list pages.
  DateTime? _oldestCreated(Iterable<ServerConversation> rows) =>
      rows.map((c) => c.createdAt).fold<DateTime?>(null, (a, b) => a != null && a.isBefore(b) ? a : b);

  /// Whether [row] stays although the list leaves it out: only this phone has it, or it is still held,
  /// merging or being processed.
  bool _staysUnlisted(ServerConversation row) =>
      row.id.startsWith('ondevice-') ||
      _phoneOnlyConversations.containsKey(row.id) ||
      mergingConversationIds.contains(row.id) ||
      row.isTranscriptionAllowanceHeld ||
      row.isAdmittedForTranscription ||
      (_isActiveProcessingStatus(row.status) && !_hasFailedHomeProcessing(row));

  /// A newest-page refresh proves nothing about cached pages older than its boundary.
  Iterable<ServerConversation> _cachedRowsBeforePage(
      List<ServerConversation> page, Iterable<ServerConversation> cached) sync* {
    if (page.isEmpty) return;
    // GET /v1/conversations orders storage pages by created_at, not recorded start.
    final boundary = page.map((c) => c.createdAt).reduce((a, b) => a.isBefore(b) ? a : b);
    for (final row in _filterPendingDeletes(cached.toList())) {
      if (_isHomeListRow(row) && !row.createdAt.isAfter(boundary) && _matchesActiveConversationFilters(row)) {
        yield row;
      }
    }
  }

  /// The rows on Home that [page] leaves out although it covers their time: from [readDownTo], the oldest
  /// row read before it (null for the newest page), to its own oldest row or the end of the list.
  Iterable<ServerConversation> _missingFrom(_HomePage page, {DateTime? readDownTo}) {
    final listEnds = page.page.hasMore == false;
    final oldest = _oldestCreated(page.items);
    if (hasActiveHomeFilter || page.truncated || (!listEnds && (readDownTo == null || oldest == null))) return const [];
    final listed = {for (final row in page.items) row.id};
    return conversations.where((row) =>
        !listed.contains(row.id) &&
        !_staysUnlisted(row) &&
        (readDownTo == null || row.createdAt.isBefore(readDownTo)) &&
        (listEnds || row.createdAt.isAfter(oldest!)));
  }

  /// Asks for the [missing] rows by id, because the list does not say why it leaves one out: the server also
  /// skips a conversation it cannot read. Rows left from earlier reads are asked for too.
  void _askForMissing(Iterable<ServerConversation> missing) {
    for (final row in missing) {
      _missingAskedAt.putIfAbsent(row.id, () => null);
    }
    if (_missingAskedAt.isEmpty) return;
    final generation = _sessionGeneration;
    _missingCheck = _missingCheck.then((_) => _dropDeletedElsewhere(generation)).catchError((Object e) {
      Logger.debug('ConversationProvider: asking for missing conversations failed: $e');
    });
  }

  /// Takes the missing rows the server answers 404 for off Home, newest first and ten a time. A row with
  /// any other answer stays and is not asked for again within ten minutes.
  Future<void> _dropDeletedElsewhere(int generation) async {
    final api = _conversationApi;
    bool current() => generation == _sessionGeneration && _isSignedIn() && !hasActiveHomeFilter;
    if (api == null || !current()) return;
    final missing = conversations.where((row) => _missingAskedAt.containsKey(row.id) && !_staysUnlisted(row)).toList();
    final askAgainBefore = clock.now().subtract(ConversationProvider._missingReadInterval);
    final gone = <ServerConversation>[];
    // Rows not asked for yet come first, or ten that stay would keep the older ones waiting.
    for (final row in [
      ...missing.where((row) => _missingAskedAt[row.id] == null),
      ...missing.where((row) => _missingAskedAt[row.id]?.isAfter(askAgainBefore) == false),
    ].take(ConversationProvider._missingReadsPerRefresh)) {
      final deleted = await _isDeletedOnServer(api, row.id);
      if (!current()) return;
      if (deleted == null) break; // Offline or told to wait: the rest are asked for on the next refresh.
      if (deleted) {
        gone.add(row);
      } else {
        _missingAskedAt[row.id] = clock.now();
      }
    }
    // A row that changed while the server was asked is not the one it answered for.
    gone.removeWhere((row) => !conversations.any((listed) => identical(listed, row)) || _staysUnlisted(row));
    if (gone.isEmpty) return;
    for (final row in gone) {
      _missingAskedAt.remove(row.id);
      _removeConfirmedDeleteFromLists(row.id);
    }
    _cacheHomeList(generation, _conversationFetchRevision);
    _publishConversationChange();
  }

  /// Whether the server says that conversation [id] does not exist. False for every other answer it gives,
  /// null when none came. `status_poll` reads the row without starting work it still owes.
  Future<bool?> _isDeletedOnServer(ConversationApi api, String id) async {
    final result = await api.byId(id, statusPoll: true);
    if (result is! ApiFailure<ServerConversation>) return false;
    return switch (result.problem.kind) {
      ApiProblemKind.notFound => result.problem.detail == conversationNotFoundDetail,
      ApiProblemKind.transport ||
      ApiProblemKind.authTransient ||
      ApiProblemKind.authTerminal ||
      ApiProblemKind.rateLimited =>
        null,
      _ => false,
    };
  }

  /// Saves the list for the next start, unless a newer read, another account or a sign-out came first.
  void _cacheHomeList(int generation, int fetchRevision) {
    final cacheRows = List<ServerConversation>.of(conversations);
    final owner = SharedPreferencesUtil().uid;
    unawaited(_queueConversationPersistence(() async {
      if (generation != _sessionGeneration ||
          fetchRevision != _conversationFetchRevision ||
          !_isSignedIn() ||
          SharedPreferencesUtil().uid != owner) {
        return;
      }
      await SharedPreferencesUtil()
          .cacheConversations(cacheRows.where((row) => !_mergedAwayConversationIds.contains(row.id)).toList());
    }).catchError((Object e) {
      Logger.debug('ConversationProvider: caching conversations failed: $e');
    }));
  }

  /// [shown]: rows that were on Home before an empty answer; they stay too.
  Future<bool> _restoreCacheForFetch(int generation, int fetchRevision,
      {Iterable<ServerConversation> shown = const []}) async {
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
        !_isHiddenByDelete(conversation.id) &&
        _matchesActiveConversationFilters(conversation);
    // The fallback starts with an empty list. Rows delivered during decode
    // (including local phone rows) win over older cached objects with that ID.
    final restored = <String, ServerConversation>{
      for (final conversation in cached)
        if (visible(conversation)) conversation.id: conversation,
      for (final conversation in shown)
        if (_isHomeListRow(conversation) && visible(conversation)) conversation.id: conversation,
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

  /// [since] bounds the read to rows created at or after it (the recent-rows refresh); the
  /// default reads the newest page.
  Future<_HomePage> _getConversationsFromServer({DateTime? since}) async {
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
      return _packTypedConversationList(typed, storageCount: storageCount, page: page);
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
