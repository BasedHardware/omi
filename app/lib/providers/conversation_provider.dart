import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'dart:async';
import 'dart:math' show max, min;

import 'package:omi/env/env.dart';
import 'package:omi/services/conversation_merge_watch.dart';
import 'package:omi/services/conversation_merge_journal.dart';

import 'package:omi/backend/schema/gen/speaker_tag_prompts_wire.g.dart';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:clock/clock.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart' show AppLifecycleState, WidgetsBinding, WidgetsBindingObserver;

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/api_presentation.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/capture/optimistic_processing.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/telemetry/client_telemetry.dart';
import 'package:omi/services/siri_integration.dart';
import 'package:omi/services/notifications/merge_notification_handler.dart';
import 'package:omi/utils/conversations/capture_groups.dart';
import 'package:omi/utils/conversations/early_title.dart';
import 'package:omi/utils/conversations/home_member_fallback.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';

part 'conversation_visibility.dart';
part 'conversation_home_fetch.dart';
part 'conversation_processing.dart';

typedef ConversationListFetcher = Future<({List<ServerConversation> items, bool ok})> Function();
typedef ConversationPageFetcher = Future<({List<ServerConversation> items, bool ok, bool truncated})> Function();
typedef ConversationLifecycleFetcher = Future<({ServerConversation? item, bool ok})> Function(String id);

/// Returns null when the check could not be made, so the caller keeps the
/// last known answer instead of reading a failure as "no recaps".
typedef DailySummariesChecker = Future<bool?> Function();
typedef ConversationSearchFetcher = Future<(List<ServerConversation>, int, int)> Function(
  String query, {
  int? page,
  int? limit,
  required bool includeDiscarded,
  DateTime? startDate,
  DateTime? endDate,
  String? speakerId,
});
typedef ConversationSearchResultFetcher = Future<ConversationSearchResult> Function(
  String query, {
  int? page,
  int? limit,
  required bool includeDiscarded,
  DateTime? startDate,
  DateTime? endDate,
  String? speakerId,
});
typedef ConversationDetailsFetcher = Future<ServerConversation?> Function(String conversationId);
typedef ConversationCacheLoader = Future<List<ServerConversation>> Function();

/// Day-bucket key for a conversation timestamp, in the viewer's **local** timezone.
///
/// `started_at`/`created_at` arrive as UTC (ISO-8601 `Z`), so bucketing by their raw
/// UTC `year/month/day` filed an early-morning-local conversation under the previous
/// day for any UTC+ viewer — it vanished from the "Today" group even though the
/// local-day date filter still found it (#10198). Truncating the *local* calendar day
/// keeps grouping consistent with the local-day filter and the Today/Yesterday labels.
DateTime conversationLocalDayKey(DateTime timestamp) {
  final local = timestamp.toLocal();
  return DateTime(local.year, local.month, local.day);
}

/// Search results keep server rank: day buckets appear in first-hit order,
/// and items inside a day stay in ranked order (no recency re-sort).
Map<DateTime, List<ServerConversation>> groupSearchResultsPreservingRank(Iterable<ServerConversation> source) {
  final grouped = <DateTime, List<ServerConversation>>{};
  for (final conversation in source) {
    final date = conversationLocalDayKey(conversation.startedAt ?? conversation.createdAt);
    grouped.putIfAbsent(date, () => []).add(conversation);
  }
  return grouped;
}

class ConversationProvider extends ChangeNotifier with WidgetsBindingObserver {
  List<ServerConversation> conversations = [];
  List<ServerConversation> searchedConversations = [];
  Map<DateTime, List<ServerConversation>> groupedConversations = {};

  bool isLoadingConversations = false;

  /// The last older-page read failed; Home ends its list with one line to retry it (X6). Cleared
  /// when the next page or a fresh first page lands.
  bool loadMoreFailed = false;
  bool _isLoadingConversationList = false;
  bool _isLoadingConversationSearch = false;
  bool showDiscardedConversations = false;

  HomeEmptyExplanation homeEmptyExplanation = HomeEmptyExplanation.none;
  bool showStarredOnly = false; // filter to show only starred conversations
  /// Daily Recaps is its own pushed page (`DailyRecapsPage`); the list never enters a recap mode.
  /// Kept (always false) only for home/page.dart's tab-tap reset until that call site is removed.
  bool get showDailySummaries => false;
  bool hasDailySummaries = false; // whether user has any daily summaries
  bool get hasActiveHomeFilter => showStarredOnly || selectedFolderId != null || selectedStartDate != null;

  bool get showsDefaultHome => showsPendingFinishOnHome && !showDiscardedConversations;

  /// Saved list preferences filter conversations, while a pending Finish is an activity row.
  bool get showsPendingFinishOnHome => !hasActiveSearch && !hasActiveHomeFilter && !isSelectionModeActive;

  DateTime? selectedStartDate;
  DateTime? selectedEndDate;
  String? selectedFolderId;
  String? selectedSpeakerId;

  DateTime? searchStartDate;
  DateTime? searchEndDate;

  String previousQuery = '';
  int totalSearchPages = 1;
  int currentSearchPage = 1;

  // Add debounce mechanism for refresh
  Timer? _refreshDebounceTimer;
  DateTime? _lastRefreshTime;
  DateTime? _lastConversationsSyncedAt;
  bool _lastRefreshFailed = false;
  static const Duration _refreshCooldown = Duration(seconds: 60); // Minimum time between refreshes

  /// When Home's conversation list was last confirmed against the server (or seeded from cache).
  DateTime? get lastConversationsSyncedAt => _lastConversationsSyncedAt;

  /// Whether the latest full Home list load or refresh failed (cold start or warm resume).
  bool get hasRefreshFailure => conversationsLoadFailed || _lastRefreshFailed;
  bool Function()? _foregroundProbe;
  bool _pollLifecycleObserved = false;
  bool _resumeProcessingPoll = false;
  bool _resumeInitialFetchRetry = false;
  bool _resumeDebouncedRefresh = false;
  Future<dynamic>? _listRefreshFlight;
  String? _listRefreshKey;

  List<ServerConversation> processingConversations = [];
  final Set<String> _failedHomeProcessingIds = {};
  Timer? _processingPlaceholderTimeout;
  Timer? _processingReconcileTimer;

  /// Replacement processing telemetry. Production uses the process-wide client.
  ClientTelemetry? clientTelemetry;
  ClientTelemetry get _clientTelemetry => clientTelemetry ?? ClientTelemetry.instance;

  // Per-conversation websocket transition versions. Reconciliation snapshots
  // these before lifecycle probes so a completion/removal for row B cannot
  // suppress an unrelated newly discovered row A.
  final Map<String, int> _processingStateRevisionById = {};

  // Merge functionality state
  Set<String> mergingConversationIds = {};

  // A merge settles on the server and its push says so ([onMergeCompleted]). A push can arrive late
  // or not at all (notifications off, a build without push), which left rows on "Merging…" until a
  // manual refresh, so the involved rows are also probed until the merge settles ([watchMerge]).
  final Map<String, ConversationMergeWatch> _mergeWatchers = {};
  final Map<String, PendingConversationMerge> _pendingMerges = {};
  final Set<String> _mergedAwayConversationIds = {};
  // Cache read/modify/write and journal retirement are one ordered operation.
  // Keep the tail across account clears; queued work rechecks its own scope.
  Future<void> _conversationPersistence = Future<void>.value();
  String? _mergeJournalOwner;
  String? _mergeJournalOrigin;
  final MergeConversationFetcher _mergeConversationFetcher;

  @visibleForTesting
  Duration mergeProbeInterval = const Duration(seconds: 4);

  @visibleForTesting
  Duration mergeProbeLimit = const Duration(minutes: 3);

  @visibleForTesting
  Duration mergeRecoveryInterval = const Duration(seconds: 30);
  bool isSelectionModeActive = false;
  Set<String> selectedConversationIds = {};
  StreamSubscription<MergeCompletedEvent>? _mergeCompletedSubscription;

  bool isFetchingConversations = false;

  // True when the last full conversations fetch failed (no response /
  // non-200) rather than legitimately returning zero results. The UI uses
  // this to keep showing a loading state and auto-retry instead of latching
  // "No conversations yet" — e.g. on a cold start where the Firebase auth
  // token wasn't ready yet for the very first request.
  bool conversationsLoadFailed = false;
  Timer? _initialFetchRetryTimer;
  int _initialFetchRetryCount = 0;
  int _sessionGeneration = 0;
  int? _disposedSessionGeneration;
  int _conversationFetchRevision = 0;
  int _conversationLoadingRevision = 0;

  /// Bumped whenever transcript speaker identities are edited in place
  /// (applySpeakerPromptIdentities). The in-place segment mutations change no
  /// conversation container identity, so downstream cheap change
  /// fingerprints (conversation detail's projection comparator) fold this in
  /// to notice them without re-encoding the transcript.
  int _speakerIdentityRevision = 0;

  /// Revision of the last in-place speaker-identity edit; see
  /// [_speakerIdentityRevision].
  int get speakerIdentityRevision => _speakerIdentityRevision;
  static const int _maxInitialFetchRetries = 4;
  // After the fast backoff budget is spent we keep retrying on a slow fixed
  // interval rather than giving up — otherwise a prolonged outage latches the
  // misleading get-started/"No conversations yet" hero for a user who really
  // does have conversations (just an empty local cache + a slow auth/network).
  static const int _slowFetchRetryIntervalSeconds = 15;

  // Lifecycle probes are best-effort checks for processing cards. Bound both
  // backend fan-out and the time they can hold the primary conversation fetch.
  static const int _processingLifecycleMaxConcurrency = 4;
  static const Duration _processingLifecycleDeadline = Duration(seconds: 2);
  static const int _conversationPageSize = 50;
  int _conversationServerOffset = 0;
  bool _conversationServerHasMore = false;

  /// The server's resume point after the last loaded page, when its cursor is enabled; the next page
  /// sends it alongside the offset, and an older server ignores it.
  String? _conversationServerCursor;
  String? _conversationServerMode;
  final Set<String> _conversationServerLoadedIds = {};

  /// The server-side filters the paging position above belongs to, and whether it has moved past the
  /// first page. A re-read of the newest page under the same filters keeps a deeper position: the
  /// older rows stay on screen, so restarting from page two would only re-read them.
  String? _conversationPagingKey;
  bool _conversationPagedDeeper = false;

  /// Goes up when paging starts over, so that Home may ask for an offset it has already asked for.
  int _conversationPagingRestarts = 0;
  int get conversationPagingRestarts => _conversationPagingRestarts;

  /// The older-page request in flight, if any. A newest-page read under the same filters waits for
  /// it to settle instead of superseding it, so a refresh never throws a loaded page away. The wait
  /// outlasts the server's 30 s request cutoff, so it only ends early on a request that never returns.
  Future<void>? _loadMoreFlight;
  static const Duration _loadMoreSettleWait = Duration(seconds: 35);

  String _homePagingKey() =>
      '$showDiscardedConversations|$selectedFolderId|$showStarredOnly|$selectedStartDate|$selectedEndDate';

  /// Null when there is nothing to wait for, so a read with no older page in flight starts at once.
  Future<void>? _loadMoreToSettle() {
    final flight = _loadMoreFlight;
    if (flight == null || _conversationPagingKey != _homePagingKey()) return null;
    return flight.timeout(_loadMoreSettleWait, onTimeout: () {});
  }

  // The empty-state widget should defer to a pending auto-retry so the user
  // doesn't see "No conversations yet" in the gap between backoff attempts.
  bool get isAwaitingInitialFetchRetry => _initialFetchRetryTimer?.isActive ?? false;
  bool get hasActiveSearch => previousQuery.isNotEmpty || selectedSpeakerId != null;
  bool get hasMoreConversations => _conversationServerHasMore;
  int get conversationServerOffset => _conversationServerOffset;

  /// The exact ordered set currently rendered by the conversation groups.
  ///
  /// Consumers that mirror the list (for example the map) must use this
  /// boundary instead of [conversations], because grouping already applies
  /// text/speaker search and every client-side visibility filter.
  List<ServerConversation> get displayedConversations =>
      List<ServerConversation>.unmodifiable(groupedConversations.values.expand((group) => group));

  Map<String, List<ServerConversation>> Function()? heldHomeEpisodes;
  final ConversationListFetcher? _conversationListFetcher;
  final ConversationLifecycleFetcher _conversationLifecycleFetcher;
  final DailySummariesChecker? _dailySummariesChecker;
  final ConversationSearchResultFetcher _conversationSearchResultFetcher;
  final bool Function() _isSignedIn;
  final ConversationCacheLoader _conversationCacheLoader;
  final ConversationApi? _conversationApi;
  ApiViewState<List<ServerConversation>> _listViewState = const ApiViewState(phase: ApiViewPhase.data);
  final Map<String, ApiViewState<ServerConversation>> _typedDetailStates = {};
  int _searchRequestGeneration = 0;

  /// The latest search attempt, including an empty successful result or a
  /// transport/parse failure. Consumers must inspect [outcome] before using
  /// [items] so an error cannot be rendered as "no results".
  ConversationSearchResult? lastSearchResult;

  @visibleForTesting
  ConversationDetailsFetcher? conversationDetailsFetcherOverride;

  @visibleForTesting
  ConversationPageFetcher? conversationPageFetcherOverride;

  @visibleForTesting
  Future<bool> Function(String conversationId)? conversationDeleteFetcherOverride;

  @visibleForTesting
  Future<MergeAdmission> Function(List<String> conversationIds)? mergeAdmissionOverride;

  ConversationProvider({
    ConversationListFetcher? conversationListFetcher,
    ConversationLifecycleFetcher? conversationLifecycleFetcher,
    DailySummariesChecker? dailySummariesChecker,
    ConversationSearchFetcher? conversationSearchFetcher,
    ConversationSearchResultFetcher? conversationSearchResultFetcher,
    bool Function()? isSignedIn,
    ConversationApi? conversationApi,
    ConversationCacheLoader? conversationCacheLoader,
    MergeConversationFetcher? mergeConversationFetcher,
    bool Function()? foreground,
  })  : _mergeConversationFetcher = mergeConversationFetcher ??
            (conversationApi?.byId ?? (id) => ConversationApi(baseUrl: Env.apiBaseUrl!).byId(id)),
        _conversationListFetcher = conversationListFetcher,
        _conversationLifecycleFetcher = conversationLifecycleFetcher ??
            (conversationApi == null
                ? getConversationByIdResult
                : (id) => _legacyLifecycleFromTyped(conversationApi, id)),
        _dailySummariesChecker = dailySummariesChecker,
        _conversationSearchResultFetcher = conversationSearchResultFetcher ??
            (conversationSearchFetcher == null
                ? searchConversationsServerResult
                : (query, {page, limit, required includeDiscarded, startDate, endDate, speakerId}) async {
                    final (items, currentPage, totalPages) = await conversationSearchFetcher(
                      query,
                      page: page,
                      limit: limit,
                      includeDiscarded: includeDiscarded,
                      startDate: startDate,
                      endDate: endDate,
                      speakerId: speakerId,
                    );
                    return ConversationSearchResult(
                      items: items,
                      currentPage: currentPage,
                      totalPages: totalPages,
                      outcome: ConversationSearchResultOutcome.success,
                    );
                  }),
        _isSignedIn = isSignedIn ?? AuthService.instance.isSignedIn,
        _conversationCacheLoader = conversationCacheLoader ??
            (() {
              final prefs = SharedPreferencesUtil();
              return prefs.loadCachedConversations(expectedOwnerUid: prefs.uid);
            }),
        _conversationApi = conversationApi {
    _foregroundProbe = foreground;
    _setupMergeListener();
    _loadSettings();
    _confirmedDeleteSubscription = _confirmedDeletes.stream.listen((id) {
      if (!SharedPreferencesUtil().isConversationDeleteConfirmed(id)) return;
      if (_conversationServerLoadedIds.remove(id) && _conversationServerOffset > 0) _conversationServerOffset--;
      if (_removeConfirmedDeleteFromLists(id)) notifyListeners();
    });
  }

  static Future<({ServerConversation? item, bool ok})> _legacyLifecycleFromTyped(ConversationApi api, String id) async {
    final result = await api.byId(id);
    return switch (result) {
      ApiSuccess(:final data) => (item: data, ok: true),
      ApiFailure(:final problem)
          when problem.kind == ApiProblemKind.paymentRequired ||
              problem.kind == ApiProblemKind.unprocessable ||
              problem.kind == ApiProblemKind.notFound =>
        (item: null, ok: true),
      _ => (item: null, ok: false),
    };
  }

  ApiViewState<List<ServerConversation>> get apiViewState => _listViewState;

  @visibleForTesting
  bool get usesTypedConversationApi => _conversationApi != null;

  ApiViewState<ServerConversation> typedDetailState(String id) =>
      _typedDetailStates[id] ?? const ApiViewState(phase: ApiViewPhase.data);

  Future<void> refreshTypedDetail(String id) async {
    final api = _conversationApi;
    if (api == null) return;
    final result = await api.byId(id, userInitiated: true);
    _typedDetailStates[id] = presentApiResult(result, isEmpty: (_) => false);
    if (result
        case ApiFailure(
          :final problem,
        ) when problem.kind == ApiProblemKind.paymentRequired || problem.kind == ApiProblemKind.unprocessable) {
      processingConversations = processingConversations.where((conversation) => conversation.id != id).toList();
    }
    notifyListeners();
  }

  void _projectTypedList(ApiResult<List<ServerConversation>> result, {bool keepEmptyOffline = false}) {
    final next = presentApiResult(result,
        previous: conversations.isNotEmpty ? conversations : null,
        isEmpty: (rows) => rows.isEmpty,
        fallback: recordFallback);
    final hadEmpty = _listViewState.data != null && conversations.isEmpty;
    if (!(keepEmptyOffline && hadEmpty && next.phase == ApiViewPhase.error)) _listViewState = next;
  }

  void _loadSettings() {
    final prefs = SharedPreferencesUtil();
    showDiscardedConversations = prefs.showDiscardedMemories;
    homeEmptyExplanation = switch (prefs.homeEmptyExplanation) {
      'tooShort' => HomeEmptyExplanation.tooShort,
      'discardedOnly' => HomeEmptyExplanation.discardedOnly,
      _ => HomeEmptyExplanation.none,
    };
  }

  void _setupMergeListener() {
    _mergeCompletedSubscription = MergeNotificationHandler.onMergeCompleted.listen((event) {
      unawaited(onMergeCompleted(event.mergedConversationId, event.removedConversationIds).catchError((Object _) {
        Logger.debug('Merge completion reconciliation failed; retain pending journal for retry');
      }));
    });
  }

  void resetGroupedConvos() {
    groupConversationsByDate();
  }

  void clearUserData() {
    for (final watcher in _mergeWatchers.values) {
      watcher.cancel();
    }
    _mergeWatchers.clear();
    _pendingMerges.clear();
    // The journal would otherwise restore these watches on the next sign-in to this account.
    final journalOwner = _mergeJournalOwner ?? SharedPreferencesUtil().uid;
    if (journalOwner.isNotEmpty) unawaited(ConversationMergeJournal.clear(journalOwner));
    _mergedAwayConversationIds.clear();
    _mergeJournalOwner = null;
    _mergeJournalOrigin = null;
    _sessionGeneration++;
    _searchRequestGeneration++;
    _conversationFetchRevision++;
    _phoneOnlyConversations.clear();
    conversations = [];
    searchedConversations = [];
    groupedConversations = {};
    processingConversations = [];
    _failedHomeProcessingIds.clear();
    _cancelProcessingPlaceholderTimers();
    _syncProcessingReconcileTimer();
    _processingStateRevisionById.clear();
    _forgetServerPosition();
    mergingConversationIds = {};
    selectedConversationIds = {};
    isSelectionModeActive = false;
    hasDailySummaries = false;
    selectedStartDate = null;
    selectedEndDate = null;
    selectedFolderId = null;
    selectedSpeakerId = null;
    searchStartDate = null;
    searchEndDate = null;
    previousQuery = '';
    lastSearchResult = null;
    totalSearchPages = 1;
    currentSearchPage = 1;
    isLoadingConversations = false;
    _isLoadingConversationList = false;
    _isLoadingConversationSearch = false;
    isFetchingConversations = false;
    conversationsLoadFailed = false;
    _listViewState = const ApiViewState(phase: ApiViewPhase.data);
    _typedDetailStates.clear();
    _cancelInitialFetchRetry();
    memoriesToDelete = {};
    _cancelPendingDeleteTimers();
    _refreshDebounceTimer?.cancel();
    _refreshDebounceTimer = null;
    _lastRefreshTime = null;
    _lastConversationsSyncedAt = null;
    _lastRefreshFailed = false;
    notifyListeners();
  }

  Future<void> updateSearchedConvoDetails(String id) async {
    final convo = await (conversationDetailsFetcherOverride?.call(id) ?? getConversationById(id, userInitiated: true));
    if (convo != null) {
      updateConversationInSortedList(convo);
    } else {
      notifyListeners();
    }
  }

  Future<ConversationSearchResult> searchConversations(String query, {bool showShimmer = false}) async {
    final generation = _sessionGeneration;
    final requestGeneration = ++_searchRequestGeneration;
    if (!_isSignedIn()) {
      const result = ConversationSearchResult.failure();
      lastSearchResult = result;
      return result;
    }
    if (query.isEmpty && selectedSpeakerId == null) {
      _setLoadingConversationSearch(false);
      setIsFetchingConversations(false);
      previousQuery = "";
      if (conversationsLoadFailed && !isAwaitingInitialFetchRetry) _scheduleInitialFetchRetry();
      currentSearchPage = 0;
      totalSearchPages = 0;
      searchedConversations = [];
      groupConversationsByDate();
      const result = ConversationSearchResult(
        items: [],
        currentPage: 0,
        totalPages: 0,
        outcome: ConversationSearchResultOutcome.success,
      );
      lastSearchResult = result;
      return result;
    }

    if (showShimmer) {
      setIsFetchingConversations(false);
      _setLoadingConversationSearch(true);
    } else {
      _setLoadingConversationSearch(false);
      setIsFetchingConversations(true);
    }

    previousQuery = query;
    late final ConversationSearchResult result;
    try {
      result = await _conversationSearchResultFetcher(
        query,
        includeDiscarded: showDiscardedConversations,
        startDate: searchStartDate,
        endDate: searchEndDate,
        speakerId: selectedSpeakerId,
      );
    } catch (_) {
      if (generation != _sessionGeneration || requestGeneration != _searchRequestGeneration || !_isSignedIn()) {
        return const ConversationSearchResult.failure();
      }
      const failure = ConversationSearchResult.failure();
      lastSearchResult = failure;
      if (showShimmer) {
        _setLoadingConversationSearch(false);
      } else {
        setIsFetchingConversations(false);
      }
      notifyListeners();
      return failure;
    }
    if (generation != _sessionGeneration || requestGeneration != _searchRequestGeneration || !_isSignedIn()) {
      return const ConversationSearchResult.failure();
    }
    lastSearchResult = result;
    if (!result.isSuccess) {
      if (showShimmer) {
        _setLoadingConversationSearch(false);
      } else {
        setIsFetchingConversations(false);
      }
      notifyListeners();
      return result;
    }
    // Search results are ranked by the server, including transcript-match relevance.
    // Re-sorting by recency would bury older spoken-moment matches.
    searchedConversations = _filterPendingDeletes(result.items).map(_retainingHomeStep).toList();
    currentSearchPage = result.currentPage;
    totalSearchPages = result.totalPages;
    groupSearchConvosByDate();

    if (showShimmer) {
      _setLoadingConversationSearch(false);
    } else {
      setIsFetchingConversations(false);
    }

    notifyListeners();
    return result;
  }

  Future<void> setSpeakerFilter(String? speakerId) async {
    selectedSpeakerId = speakerId;
    await searchConversations(previousQuery, showShimmer: true);
  }

  Future<void> searchMoreConversations() async {
    if (!_isSignedIn()) return;
    if (totalSearchPages < currentSearchPage + 1) {
      return;
    }
    final generation = _sessionGeneration;
    final requestGeneration = _searchRequestGeneration;
    _setLoadingConversationSearch(true);
    late final ConversationSearchResult result;
    try {
      result = await _conversationSearchResultFetcher(
        previousQuery,
        page: currentSearchPage + 1,
        includeDiscarded: showDiscardedConversations,
        startDate: searchStartDate,
        endDate: searchEndDate,
        speakerId: selectedSpeakerId,
      );
    } catch (_) {
      if (generation == _sessionGeneration && requestGeneration == _searchRequestGeneration && _isSignedIn()) {
        _setLoadingConversationSearch(false);
      }
      return;
    }
    if (generation != _sessionGeneration || requestGeneration != _searchRequestGeneration || !_isSignedIn()) {
      return;
    }
    if (!result.isSuccess) {
      _setLoadingConversationSearch(false);
      return;
    }
    searchedConversations.addAll(_filterPendingDeletes(result.items).map(_retainingHomeStep));
    totalSearchPages = result.totalPages;
    currentSearchPage = result.currentPage;
    groupSearchConvosByDate();
    _setLoadingConversationSearch(false);
    notifyListeners();
  }

  int groupedSearchConvoIndex(ServerConversation convo) {
    var convoDate = convo.startedAt ?? convo.createdAt;
    var date = conversationLocalDayKey(convoDate);
    if (groupedConversations.containsKey(date)) {
      return groupedConversations[date]!.indexWhere((element) => element.id == convo.id);
    }
    return -1;
  }

  void addProcessingConversation(ServerConversation conversation, {bool freshProcessingAttempt = false}) =>
      _addProcessingConversation(conversation, freshProcessingAttempt: freshProcessingAttempt);

  /// Apply a list-row reprocess response: processing/merging rows leave the
  /// completed list and join the processing skeleton; a titled (or otherwise
  /// settled) result upserts in place.
  void applyConversationReprocessResult(ServerConversation updated) {
    TranscriptionPendingConversations.observe(updated);
    if (updated.homeStep != 'failed') _failedHomeProcessingIds.remove(updated.id);
    if (_isActiveProcessingRow(updated)) {
      conversations.removeWhere((conversation) => conversation.id == updated.id);
      searchedConversations.removeWhere((conversation) => conversation.id == updated.id);
      if (hasActiveSearch) {
        _groupSearchConvosByDateWithoutNotify();
      } else {
        _groupConversationsByDateWithoutNotify();
      }
      addProcessingConversation(updated);
      return;
    }
    upsertConversation(updated, preserveHomeStep: false);
  }

  void removeProcessingConversation(String conversationId) {
    if (conversationId == OptimisticProcessingPlaceholder.id) _cancelProcessingPlaceholderTimers();
    _bumpProcessingStateRevision(conversationId);
    processingConversations.removeWhere((m) => m.id == conversationId);
    _syncProcessingReconcileTimer();
    notifyListeners();
  }

  void _bumpProcessingStateRevision(String conversationId) {
    _processingStateRevisionById[conversationId] = (_processingStateRevisionById[conversationId] ?? 0) + 1;
  }

  Map<String, int> _processingStateRevisionSnapshot() => Map<String, int>.from(_processingStateRevisionById);

  void onConversationTap(String conversationId) {
    final idx = conversations.indexWhere((c) => c.id == conversationId);
    if (idx == -1) return;
    var changed = false;
    if (conversations[idx].isNew) {
      conversations[idx].isNew = false;
      changed = true;
    }
    for (final conversation in searchedConversations) {
      if (conversation.id == conversationId && conversation.isNew) {
        conversation.isNew = false;
        changed = true;
      }
    }
    for (final group in groupedConversations.values) {
      for (final conversation in group) {
        if (conversation.id == conversationId && conversation.isNew) {
          conversation.isNew = false;
          changed = true;
        }
      }
    }
    if (changed) {
      // A sync refresh can replace the grouped object while the canonical
      // list still holds the old instance. Update every view by ID without
      // rebuilding and sorting the entire list on a tap.
      notifyListeners();
    }
  }

  void toggleDiscardConversations() {
    showDiscardedConversations = !showDiscardedConversations;
    SharedPreferencesUtil().showDiscardedMemories = showDiscardedConversations;

    // Clear grouped conversations to show shimmer effect while loading
    groupedConversations = {};
    notifyListeners();

    if (hasActiveSearch) {
      searchConversations(previousQuery, showShimmer: true);
    } else {
      fetchConversations();
    }

    PlatformManager.instance.analytics.showDiscardedMemoriesToggled(showDiscardedConversations);
  }

  /// Clear transient Home filters and reload the list for the pending Finish row.
  Future<void> resetToDefaultHome() async {
    if (showsPendingFinishOnHome) return;

    showStarredOnly = false;
    selectedFolderId = null;
    selectedStartDate = null;
    selectedEndDate = null;
    isSelectionModeActive = false;
    selectedConversationIds.clear();
    _searchRequestGeneration++;
    previousQuery = '';
    selectedSpeakerId = null;
    searchStartDate = null;
    searchEndDate = null;
    searchedConversations = [];
    currentSearchPage = 0;
    totalSearchPages = 0;
    lastSearchResult = null;
    _isLoadingConversationSearch = false;
    isFetchingConversations = false;
    isLoadingConversations = _isLoadingConversationList;

    assert(showsPendingFinishOnHome, 'Reset every transient filter that hides the pending Finish row.');
    groupedConversations = {};
    notifyListeners();
    await fetchConversations();
  }

  void toggleStarredFilter() {
    showStarredOnly = !showStarredOnly;

    // Clear and refetch conversations to get starred from server
    groupedConversations = {};
    notifyListeners();
    fetchConversations();
  }

  /// No-op: see [showDailySummaries].
  void toggleDailySummaries() {}

  /// Check if user has any daily summaries
  Future<bool> checkHasDailySummaries() async {
    if (!_isSignedIn()) return false;
    final generation = _sessionGeneration;
    final hasSummaries = await (_dailySummariesChecker?.call() ??
        getDailySummaries(limit: 1, offset: 0).then((result) => result.ok ? result.items.isNotEmpty : null));
    if (generation != _sessionGeneration || !_isSignedIn()) return false;
    if (hasSummaries == null) return true;
    hasDailySummaries = hasSummaries;
    notifyListeners();
    return true;
  }

  void setLoadingConversations(bool value) {
    _isLoadingConversationList = value;
    isLoadingConversations = _isLoadingConversationList || _isLoadingConversationSearch;
    notifyListeners();
  }

  // Search can start while a cache worker is running. Each operation releases
  // only its own loading state, whichever one completes first.
  void _setLoadingConversationSearch(bool value) {
    _isLoadingConversationSearch = value;
    isLoadingConversations = _isLoadingConversationList || _isLoadingConversationSearch;
    notifyListeners();
  }

  Future refreshConversations() async {
    // Debounce mechanism: only refresh if enough time has passed since last refresh
    final now = DateTime.now();
    if (_lastRefreshTime != null && now.difference(_lastRefreshTime!) < _refreshCooldown) {
      Logger.debug(
        'Skipping conversations refresh - too soon since last refresh (${now.difference(_lastRefreshTime!).inSeconds}s ago)',
      );
      return;
    }

    // Cancel any pending refresh
    _refreshDebounceTimer?.cancel();
    _ensurePollLifecycle();
    if (!_foregroundPollsAllowed) {
      _resumeDebouncedRefresh = true;
      return;
    }

    // Set debounce timer
    _refreshDebounceTimer = Timer(const Duration(milliseconds: 500), () {
      if (!_foregroundPollsAllowed) {
        _resumeDebouncedRefresh = true;
        return;
      }
      _lastRefreshTime = DateTime.now();
      _fetchNewConversations();
    });
  }

  // Force refresh bypassing debounce (for manual refresh, connection restored, etc.)
  Future<void> forceRefreshConversations({bool reconcileHeldRecordings = false}) async {
    _refreshDebounceTimer?.cancel();
    // Only a successful full refresh can retire an earlier failed load.
    _lastRefreshTime = DateTime.now();
    await _fetchNewConversations(reconcileHeldRecordings: reconcileHeldRecordings);
  }

  /// Re-reads only the rows created at or after [since] and folds them into the list, leaving the
  /// paging position alone. For the periodic v3 re-read while a recent row is still in the pipeline:
  /// it costs the rows of that window, not the whole newest page. Any server-side filter or search
  /// falls back to the full read.
  Future<void> refreshRecentConversations(DateTime since) async {
    if (hasActiveSearch || hasActiveHomeFilter || showDiscardedConversations || selectedEndDate != null) {
      await fetchConversations();
      return;
    }
    await _fetchNewConversations(restoreMergeWatches: false, since: since);
  }

  /// When the last complete list read was sent, and the time its rows reach back to (null: all of them).
  (DateTime, DateTime?)? _listRead;

  /// Whether the list has [row] as a closed one, or a list read sent after [since] covered its time without it.
  bool listAnsweredFor(ServerConversation row, {required DateTime since}) {
    if (conversations.any((c) => c.id == row.id && c.status != ConversationStatus.in_progress)) return true;
    final read = _listRead;
    if (read == null || read.$1.isBefore(since)) return false;
    return read.$2 == null || row.createdAt.isAfter(read.$2!);
  }

  /// Identical in-flight list reads share one GET. A second caller used to bump
  /// [_conversationFetchRevision] and discard the first response after both had already
  /// woken the radio.
  Future _fetchNewConversations(
      {bool restoreMergeWatches = true, bool reconcileHeldRecordings = false, DateTime? since}) {
    final key = '$_sessionGeneration|$restoreMergeWatches|$reconcileHeldRecordings|${since?.millisecondsSinceEpoch}';
    final inflight = _listRefreshFlight;
    if (inflight != null && _listRefreshKey == key) return inflight;
    final flight = _fetchNewConversationsBody(
      restoreMergeWatches: restoreMergeWatches,
      reconcileHeldRecordings: reconcileHeldRecordings,
      since: since,
    );
    late final Future<dynamic> tracked;
    tracked = flight.whenComplete(() {
      if (identical(_listRefreshFlight, tracked)) {
        _listRefreshFlight = null;
        _listRefreshKey = null;
      }
    });
    _listRefreshKey = key;
    _listRefreshFlight = tracked;
    return tracked;
  }

  Future _fetchNewConversationsBody(
      {bool restoreMergeWatches = true, bool reconcileHeldRecordings = false, DateTime? since}) async {
    if (!_isSignedIn()) return;
    final olderPage = _loadMoreToSettle();
    if (olderPage != null) {
      await olderPage;
      if (!_isSignedIn()) return;
    }
    // A recent-only read cannot replace a first page in progress.
    if (since != null && _isLoadingConversationList) return;
    final interruptedFirstPage = _readingFirstPage;
    if (restoreMergeWatches) _restoreMergeWatches();
    loadMoreFailed = false;
    final generation = _sessionGeneration;
    final fetchRevision = ++_conversationFetchRevision;
    _conversationLoadingRevision = fetchRevision;
    final processingRowsAtStart = _realProcessingConversationsById();
    final processingIdsAtStart = processingRowsAtStart.keys.toSet();
    // Activity can contain older loaded holds outside the current Home page or search filters.
    // Reuse the lifecycle deadline for an explicit refresh, without polling the held backlog.
    final heldRowsAtStart = <ServerConversation>{
      if (reconcileHeldRecordings)
        for (final row in [...conversations, ...searchedConversations])
          if ((row.isTranscriptionAllowanceHeld || row.isAdmittedForTranscription) && !_isHiddenByDelete(row.id)) row,
    };
    final heldIdsAtStart = heldRowsAtStart.map((row) => row.id).toSet();
    final processingRevisionsAtStart = _processingStateRevisionSnapshot();
    final conversationsAtStart = <String, ServerConversation>{
      for (final conversation in conversations) conversation.id: conversation,
    };
    final pagingKey = _homePagingKey();
    setLoadingConversations(true);
    try {
      final sentAt = clock.now();
      final result = await _getConversationsFromServer(since: since);
      if (generation != _sessionGeneration || fetchRevision != _conversationFetchRevision) {
        if (_conversationLoadingRevision == fetchRevision) setLoadingConversations(false);
        return;
      }
      if (result.typed != null) _projectTypedList(result.typed!, keepEmptyOffline: since != null);
      if (!_isSignedIn()) {
        setLoadingConversations(false);
        return;
      }

      // A background/debounced refresh failed (transient network error, token
      // expiry, etc.). Don't treat the empty result as "no new conversations" —
      // keep the list and resume any initial retry interrupted by this refresh.
      if (!result.ok) {
        if (interruptedFirstPage) conversationsLoadFailed = true;
        final refreshFailureChanged = since == null && !_lastRefreshFailed;
        if (since == null) _lastRefreshFailed = true;
        if (conversationsLoadFailed && !isAwaitingInitialFetchRetry) _scheduleInitialFetchRetry();
        setLoadingConversations(false);
        if (result.typed != null || refreshFailureChanged) notifyListeners();
        return;
      }
      if (since == null) {
        _cancelInitialFetchRetry();
        conversationsLoadFailed = false;
        _lastRefreshFailed = false;
      }
      if (!hasActiveHomeFilter) {
        _lastConversationsSyncedAt = sentAt;
      }

      final rawNewConversations = result.items;
      final newConversations = _filterPendingDeletes(rawNewConversations);
      final pageConversationIds = newConversations.map((conversation) => conversation.id).toSet();
      final lifecycleResults =
          await _loadProcessingLifecycleResults(newConversations, {...processingIdsAtStart, ...heldIdsAtStart});
      if (generation != _sessionGeneration || fetchRevision != _conversationFetchRevision || !_isSignedIn()) {
        if (_conversationLoadingRevision == fetchRevision) setLoadingConversations(false);
        return;
      }
      _reconcileProcessingConversations(
        lifecycleResults,
        processingIdsAtStart,
        pageConversationIds,
        processingRevisionsAtStart,
        processingRowsAtStart,
        {for (final conversation in newConversations) conversation.id: conversation},
        heldIdsAtStart: heldIdsAtStart,
      );
      // The storage count, not the body length, is the offset advance: a page
      // that crossed hidden rows is shorter than the rows it consumed.
      final receivedStorageCount = _recordServerPageIds(rawNewConversations, result.storageCount);
      // A bounded read is a different query: its count and cursor say nothing about Home's pages.
      if (_conversationServerOffset == 0 && since == null) {
        _conversationServerOffset = receivedStorageCount;
        _conversationServerHasMore = result.page
            .more(storageCount: result.storageCount, pageSize: _conversationPageSize, truncated: result.truncated);
        _conversationServerCursor = result.page.nextCursor;
        _conversationServerMode = result.page.homeMode;
        _conversationPagingKey = pagingKey;
        _conversationPagedDeeper = false;
      }
      final currentlyProcessingIds = processingConversations
          .where((conversation) => _isActiveProcessingStatus(conversation.status) && !titledBeforeSummary(conversation))
          .map((conversation) => conversation.id)
          .toSet();

      // A lifecycle probe can be newer than the stale refresh page (for example,
      // the page still says processing while the detail endpoint says completed).
      // Publish those authoritative completed details through the same upsert
      // path as page completions.
      final completedById = <String, ServerConversation>{
        for (final conversation in newConversations)
          if (_isHomeListRow(conversation) && !currentlyProcessingIds.contains(conversation.id))
            conversation.id: _withHomeProcessingProjection(conversation),
      };
      for (final lifecycleResult in lifecycleResults.values) {
        final conversation = lifecycleResult.item;
        if (!lifecycleResult.ok ||
            conversation == null ||
            !_isHomeListRow(conversation) ||
            currentlyProcessingIds.contains(conversation.id) ||
            _isHiddenByDelete(conversation.id) ||
            !_matchesActiveConversationFilters(conversation)) {
          continue;
        }
        completedById[conversation.id] = _withHomeProcessingProjection(conversation);
      }
      // Refresh pages exclude discarded/bridged donors. Absence is authoritative
      // inside this page's time window, not for older paginated rows. Failed or
      // truncated reads never remove rows, nor do they override a live update.
      // A page with more after it (the server's answer, else a full page of storage
      // rows) covers only down to its oldest row; one with no visible row covers nothing.
      // GET /v1/conversations orders pages by created_at, so the boundary is too.
      final fullPage = result.page.hasMore ?? result.storageCount >= _conversationPageSize;
      if (!result.truncated && !(fullPage && rawNewConversations.isEmpty)) {
        // A bounded read reaching its end covers exactly its window, never the rows before it.
        final coveredAfter =
            fullPage ? rawNewConversations.map((c) => c.createdAt).reduce((a, b) => a.isBefore(b) ? a : b) : since;
        _listRead = (sentAt, coveredAfter);
        conversations.removeWhere((row) =>
            !row.id.startsWith('ondevice-') &&
            identical(conversationsAtStart[row.id], row) &&
            !heldRowsAtStart.contains(row) &&
            !pageConversationIds.contains(row.id) &&
            (coveredAfter == null || row.createdAt.isAfter(coveredAfter)));
      }
      final admittedIds =
          processingConversations.where((row) => row.isAdmittedForTranscription).map((row) => row.id).toSet();
      // The same page can admit a recording still present in the completed list as held.
      conversations.removeWhere((row) =>
          _isHiddenByDelete(row.id) ||
          ((row.isTranscriptionAllowanceHeld || row.isAdmittedForTranscription) && admittedIds.contains(row.id)));
      for (final conversation in completedById.values) {
        if (_isHiddenByDelete(conversation.id)) continue;
        final index = conversations.indexWhere((existing) => existing.id == conversation.id);
        if (index == -1) {
          conversations.insert(0, conversation);
        } else if (identical(conversationsAtStart[conversation.id], conversations[index])) {
          conversations[index] = conversation.keepingTranscriptOf(conversations[index]);
        }
      }
      if (heldIdsAtStart.isNotEmpty) {
        // Keep Activity's already displayed copies current even when a Home filter excludes them.
        ServerConversation? reconcileHeldRow(ServerConversation row) {
          if (!heldRowsAtStart.contains(row) ||
              _processingStateRevisionById[row.id] != processingRevisionsAtStart[row.id]) {
            return row;
          }
          final result = lifecycleResults[row.id];
          if (result == null || !result.ok) return row;
          final updated = result.item;
          if (updated == null ||
              updated.id != row.id ||
              updated.deleted ||
              updated.isMergedDonor ||
              _isHiddenByDelete(row.id)) {
            return null;
          }
          TranscriptionPendingConversations.observe(updated);
          return _withHomeProcessingProjection(updated).keepingTranscriptOf(row);
        }

        conversations = conversations.map(reconcileHeldRow).whereType<ServerConversation>().toList();
        searchedConversations = searchedConversations.map(reconcileHeldRow).whereType<ServerConversation>().toList();
      }
      conversations.sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
      _releaseRecordingsNextToDeleted();

      if (since == null && !hasActiveHomeFilter && conversations.isNotEmpty) {
        final cacheRows = List<ServerConversation>.of(conversations);
        final owner = SharedPreferencesUtil().uid;
        unawaited(_queueConversationPersistence(() async {
          if (generation != _sessionGeneration ||
              fetchRevision != _conversationFetchRevision ||
              !_isSignedIn() ||
              SharedPreferencesUtil().uid != owner) {
            return;
          }
          await SharedPreferencesUtil().cacheConversations(
            cacheRows.where((row) => !_mergedAwayConversationIds.contains(row.id)).toList(),
            updatedAt: sentAt,
          );
        }).catchError((Object e) {
          Logger.debug('ConversationProvider: caching refreshed conversations failed: $e');
        }));
      }

      if (hasActiveSearch) {
        _groupSearchConvosByDateWithoutNotify();
      } else {
        _groupConversationsByDateWithoutNotify();
      }
      // Keep pagination blocked until lifecycle reconciliation and the final
      // list assignment are complete. [getMoreConversationsFromServer] uses
      // this loading state as its serialization guard.
      setLoadingConversations(false);
      notifyListeners();
    } finally {
      // A throw anywhere above must not leave Home on the shimmer or block
      // [getMoreConversationsFromServer]; release only the latch this fetch owns.
      if (_conversationLoadingRevision == fetchRevision && _isLoadingConversationList) setLoadingConversations(false);
    }
  }

  Future<bool> fetchConversations({bool restoreMergeWatches = true}) async {
    if (!_isSignedIn()) {
      _cancelInitialFetchRetry();
      conversationsLoadFailed = false;
      return false;
    }
    final olderPage = _loadMoreToSettle();
    if (olderPage != null) {
      await olderPage;
      if (!_isSignedIn()) {
        _cancelInitialFetchRetry();
        conversationsLoadFailed = false;
        return false;
      }
    }
    return _fetchConversations(restoreMergeWatches: restoreMergeWatches);
  }

  Future<bool> _fetchConversations({required bool restoreMergeWatches}) async {
    if (restoreMergeWatches) _restoreMergeWatches();
    loadMoreFailed = false;
    final generation = _sessionGeneration;
    final fetchRevision = ++_conversationFetchRevision;
    _conversationLoadingRevision = fetchRevision;
    final pagingKey = _homePagingKey();
    // The place reached under other filters would skip the first rows of these.
    if (_conversationPagingKey != pagingKey) _forgetServerPosition();
    final conversationsAtStart = <String, ServerConversation>{
      for (final conversation in conversations) conversation.id: conversation,
    };
    final processingRowsAtStart = _realProcessingConversationsById();
    final processingIdsAtStart = processingRowsAtStart.keys.toSet();
    final processingRevisionsAtStart = _processingStateRevisionSnapshot();
    // This full fetch clears search. Invalidate any older search completion
    // and its shimmer before a new query can claim the search loading state.
    _searchRequestGeneration++;
    _isLoadingConversationSearch = false;
    isFetchingConversations = false;
    selectedSpeakerId = null;
    previousQuery = "";
    currentSearchPage = 0;
    totalSearchPages = 0;
    searchedConversations = [];

    setLoadingConversations(true);
    try {
      final sentAt = clock.now();
      final result = await _getConversationsFromServer();
      if (generation != _sessionGeneration || fetchRevision != _conversationFetchRevision) {
        // A newer fetch or session owns the retry timer.
        if (_conversationLoadingRevision == fetchRevision) setLoadingConversations(false);
        return false;
      }
      if (result.typed != null) _projectTypedList(result.typed!);
      if (!_isSignedIn()) {
        setLoadingConversations(false);
        _cancelInitialFetchRetry();
        return false;
      }

      if (!result.ok) {
        // The request failed (no response / non-200) — most commonly the auth
        // token not being ready for the very first request after a cold start.
        // Do NOT overwrite what we have with an empty list or latch the
        // "No conversations yet" state: keep the cache (if any) and auto-retry
        // so the list self-heals without the user having to pull-to-refresh.
        conversationsLoadFailed = true;
        _lastRefreshFailed = true;
        if (conversations.isEmpty && selectedFolderId == null) {
          if (!await _restoreCacheForFetch(generation, fetchRevision)) {
            if (_conversationLoadingRevision == fetchRevision) setLoadingConversations(false);
            return false;
          }
        }
        if (!hasActiveSearch && searchedConversations.isEmpty) {
          searchedConversations = conversations;
        }
        if (hasActiveSearch) {
          _groupSearchConvosByDateWithoutNotify();
        } else {
          _groupConversationsByDateWithoutNotify();
        }
        _scheduleInitialFetchRetry();
        setLoadingConversations(false);
        notifyListeners();
        return false;
      }

      conversationsLoadFailed = false;
      _lastRefreshFailed = false;
      if (!hasActiveHomeFilter) {
        _lastConversationsSyncedAt = sentAt;
      }
      _cancelInitialFetchRetry();
      final fetchedConversations = _filterPendingDeletes(result.items);
      final pageConversationIds = fetchedConversations.map((conversation) => conversation.id).toSet();
      final lifecycleResults = await _loadProcessingLifecycleResults(fetchedConversations, processingIdsAtStart);
      if (generation != _sessionGeneration || fetchRevision != _conversationFetchRevision || !_isSignedIn()) {
        if (_conversationLoadingRevision == fetchRevision) setLoadingConversations(false);
        return false;
      }
      _reconcileProcessingConversations(
        lifecycleResults,
        processingIdsAtStart,
        pageConversationIds,
        processingRevisionsAtStart,
        processingRowsAtStart,
        {for (final conversation in fetchedConversations) conversation.id: conversation},
      );
      final pageHasMore = result.page
          .more(storageCount: result.storageCount, pageSize: _conversationPageSize, truncated: result.truncated);
      if (!result.truncated && !hasActiveHomeFilter && selectedEndDate == null) {
        final oldest =
            result.items.map((c) => c.createdAt).fold<DateTime?>(null, (a, b) => a?.isBefore(b) == true ? a : b);
        if (!pageHasMore || oldest != null) _listRead = (sentAt, pageHasMore ? oldest : null);
      }
      if (_conversationPagedDeeper &&
          _conversationPagingKey == pagingKey &&
          _conversationServerMode == result.page.homeMode) {
        // Same filters, older pages already loaded and still on screen: keep the deeper position.
        // Restarting at page two would re-read every page the reader already has before any new row.
        _recordServerPageIds(result.items, result.storageCount);
      } else {
        _conversationServerLoadedIds.clear();
        _conversationServerOffset = _recordServerPageIds(result.items, result.storageCount);
        _conversationServerHasMore = pageHasMore;
        _conversationServerCursor = result.page.nextCursor;
        _conversationServerMode = result.page.homeMode;
        _conversationPagingKey = pagingKey;
        _conversationPagedDeeper = false;
        _conversationPagingRestarts++;
      }

      // The page replaces overlaps and covered rows; older cached pages remain
      // reachable. A live completion while the list/lifecycle awaits can outdate
      // this page, so changed completed rows win. Delete and processing fences
      // apply to cached rows too.
      final currentlyProcessingIds = processingConversations
          .where((conversation) => _isActiveProcessingStatus(conversation.status) && !titledBeforeSummary(conversation))
          .map((conversation) => conversation.id)
          .toSet();
      final completedById = <String, ServerConversation>{
        for (final conversation in _cachedRowsBeforePage(fetchedConversations, conversations))
          if (!currentlyProcessingIds.contains(conversation.id)) conversation.id: conversation,
        for (final conversation in fetchedConversations)
          if (_isHomeListRow(conversation) && !currentlyProcessingIds.contains(conversation.id))
            conversation.id:
                _withHomeProcessingProjection(conversation).keepingTranscriptOf(conversationsAtStart[conversation.id]),
      };
      for (final lifecycleResult in lifecycleResults.values) {
        final conversation = lifecycleResult.item;
        if (!lifecycleResult.ok ||
            conversation == null ||
            !_isHomeListRow(conversation) ||
            currentlyProcessingIds.contains(conversation.id) ||
            _isHiddenByDelete(conversation.id) ||
            !_matchesActiveConversationFilters(conversation)) {
          continue;
        }
        // A successful lifecycle probe is authoritative when the page still
        // reports this row as processing, so publish its completed detail.
        completedById[conversation.id] =
            _withHomeProcessingProjection(conversation).keepingTranscriptOf(conversationsAtStart[conversation.id]);
      }
      for (final conversation in conversations) {
        if (!_isHomeListRow(conversation)) continue;
        if (_isHiddenByDelete(conversation.id) || !_matchesActiveConversationFilters(conversation)) {
          continue;
        }
        // A changed live object wins over a stale page object even when the
        // page contains the same ID with older status/content. Unchanged
        // pre-fetch rows within its covered range remain governed by the page.
        if (!identical(conversationsAtStart[conversation.id], conversation)) {
          completedById[conversation.id] = conversation;
        }
      }
      completedById.removeWhere((id, _) => _isHiddenByDelete(id));
      conversations = completedById.values.toList()
        ..sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
      for (final row in conversations) {
        TranscriptionPendingConversations.observe(row);
      }
      // Only use cache when no folder filter is applied
      if (conversations.isEmpty && selectedFolderId == null) {
        if (!await _restoreCacheForFetch(generation, fetchRevision)) {
          if (_conversationLoadingRevision == fetchRevision) setLoadingConversations(false);
          return false;
        }
      } else if (!hasActiveHomeFilter) {
        // The cache stands for the whole list: never save a folder, starred or one-day view as it.
        final cacheRows = List<ServerConversation>.of(conversations);
        final owner = SharedPreferencesUtil().uid;
        unawaited(_queueConversationPersistence(() async {
          if (generation != _sessionGeneration ||
              fetchRevision != _conversationFetchRevision ||
              !_isSignedIn() ||
              SharedPreferencesUtil().uid != owner) {
            return;
          }
          await SharedPreferencesUtil().cacheConversations(
            cacheRows.where((row) => !_mergedAwayConversationIds.contains(row.id)).toList(),
            updatedAt: sentAt,
          );
        }).catchError((Object e) {
          Logger.debug('ConversationProvider: caching conversations failed: $e');
        }));
      }
      conversations = conversations.map(OnDeviceTranscriptionController.instance.displayConversation).toList();
      for (final row in _phoneOnlyConversations.values) {
        if (!conversations.any((c) => c.id == row.id) && _matchesActiveConversationFilters(row)) conversations.add(row);
      }
      if (conversations.isNotEmpty) clearEmptyRecordingExplanation();
      _releaseRecordingsNextToDeleted();
      if (!hasActiveSearch && searchedConversations.isEmpty) {
        searchedConversations = conversations;
      }
      if (hasActiveSearch) {
        _groupSearchConvosByDateWithoutNotify();
      } else {
        _groupConversationsByDateWithoutNotify();
      }
      // Only the unfiltered successful server page can prove absence. The UI may
      // show cached rows after an empty server response; never use those as the
      // authoritative keep-set for Spotlight.
      final siriFetchIsUnfiltered = selectedFolderId == null &&
          selectedStartDate == null &&
          selectedEndDate == null &&
          selectedSpeakerId == null &&
          !showStarredOnly &&
          !showDiscardedConversations;
      if (siriFetchIsUnfiltered && !result.truncated) {
        final coveredAfter = pageHasMore && result.items.isNotEmpty
            ? result.items.map((row) => row.startedAt ?? row.createdAt).reduce((a, b) => a.isBefore(b) ? a : b)
            : null;
        SiriIntegration.current.queueReconcileConversations(completedById.values.toList(), coveredAfter: coveredAfter);
      } else {
        SiriIntegration.current.queueUpsertConversations(conversations);
      }
      // Keep pagination blocked until lifecycle reconciliation and the final
      // list assignment are complete. [getMoreConversationsFromServer] uses
      // this loading state as its serialization guard.
      setLoadingConversations(false);
      notifyListeners();
      return true;
    } finally {
      // A throw anywhere above must not leave Home on the shimmer or block
      // [getMoreConversationsFromServer]; release only the latch this fetch owns.
      if (_conversationLoadingRevision == fetchRevision && _isLoadingConversationList) setLoadingConversations(false);
    }
  }

  void _scheduleInitialFetchRetry() {
    if (!_isSignedIn()) {
      _cancelInitialFetchRetry();
      return;
    }
    _ensurePollLifecycle();
    _initialFetchRetryTimer?.cancel();
    _initialFetchRetryTimer = null;
    _resumeInitialFetchRetry = !_foregroundPollsAllowed;
    if (_resumeInitialFetchRetry) return;
    // Only a retry that runs consumes a fast step (2s, 4s, 6s, 8s).
    final fast = _initialFetchRetryCount < _maxInitialFetchRetries;
    final delaySeconds = fast ? 2 * (_initialFetchRetryCount + 1) : _slowFetchRetryIntervalSeconds;
    _initialFetchRetryTimer = Timer(Duration(seconds: delaySeconds), () {
      // A full fetch clears search. Closing search will resume the pending retry.
      if (!conversationsLoadFailed || !_isSignedIn() || hasActiveSearch) return;
      if (!_foregroundPollsAllowed || _isLoadingConversationList) {
        _scheduleInitialFetchRetry();
        return;
      }
      if (fast) _initialFetchRetryCount++;
      unawaited(fetchConversations());
    });
  }

  void _cancelInitialFetchRetry() {
    _resumeInitialFetchRetry = false;
    _initialFetchRetryTimer?.cancel();
    _initialFetchRetryTimer = null;
    _initialFetchRetryCount = 0;
  }

  Future<void> getInitialConversations({bool checkDailySummaries = true}) async {
    // A manual/initial entry gets a fresh retry budget so pull-to-refresh
    // can recover even after the auto-retries were exhausted.
    _cancelInitialFetchRetry();
    final fetched = await fetchConversations();
    if (!fetched || !_isSignedIn()) return;
    if (checkDailySummaries) await checkHasDailySummaries();
  }

  /// Whether [showCachedConversations] has rows to put up: the empty, unfiltered list of a signed-in
  /// account that cached some. Known without reading them, so Home can hold its skeleton from its
  /// first frame on.
  bool get hasCachedRowsToShow =>
      _isSignedIn() &&
      showsDefaultHome &&
      conversations.isEmpty &&
      SharedPreferencesUtil().hasCachedConversationsFor(SharedPreferencesUtil().uid);

  /// Puts last session's rows on Home before the first page is read, and reports whether it did.
  ///
  /// Only the empty, unfiltered list of a signed-in account takes them, and only rows the current
  /// account cached. The fences of a failed page's fallback apply (a sign-out, an owner change, a
  /// newer read), and one more: no fetch may start while the rows are being read. A fetch tells a
  /// live update from a stale page object by identity against the list it started with, so a row
  /// that arrived meanwhile would pass for one and shadow the page's own copy. Await this before
  /// [getInitialConversations]; that page then replaces these rows in place.
  Future<bool> showCachedConversations() async {
    if (!hasCachedRowsToShow) return false;
    final ownerUid = SharedPreferencesUtil().uid;
    final generation = _sessionGeneration;
    final fetchRevision = _conversationFetchRevision;
    final cached = await _conversationCacheLoader();
    if (generation != _sessionGeneration ||
        fetchRevision != _conversationFetchRevision ||
        !_isSignedIn() ||
        SharedPreferencesUtil().uid != ownerUid ||
        !SharedPreferencesUtil().hasCachedConversationsFor(ownerUid)) {
      return false;
    }
    // Only rows Home lists: none a confirmed delete or a merge took, none that processing owns.
    // Rows delivered during the read (a local phone row) win over an older cached object with that ID.
    final processingIds = processingConversations
        .where((conversation) => _isActiveProcessingStatus(conversation.status))
        .map((conversation) => conversation.id)
        .toSet();
    bool shown(ServerConversation conversation) =>
        _isHomeListRow(conversation) &&
        !processingIds.contains(conversation.id) &&
        _matchesActiveConversationFilters(conversation);
    final restored = <String, ServerConversation>{
      for (final conversation in _filterPendingDeletes(cached))
        if (shown(conversation)) conversation.id: conversation,
      for (final conversation in conversations)
        if (shown(conversation)) conversation.id: conversation,
      for (final conversation in _phoneOnlyConversations.values)
        if (shown(conversation)) conversation.id: conversation,
    };
    if (restored.isEmpty) return false;
    _lastConversationsSyncedAt ??= SharedPreferencesUtil().cachedConversationsUpdatedAt;
    conversations = restored.values.map(_restoreHomeProcessingProjection).toList()
      ..sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
    if (searchedConversations.isEmpty) searchedConversations = conversations;
    _groupConversationsByDateWithoutNotify();
    notifyListeners();
    return true;
  }

  List<ServerConversation> _filterOutConvos(List<ServerConversation> convos) {
    return convos.where((convo) {
      if (_isHiddenByDelete(convo.id)) return false;
      // Filter by discarded status
      // When showDiscardedConversations is true, show all conversations (including discarded)
      // When showDiscardedConversations is false, hide discarded conversations
      if (convo.deleted || convo.isMergedDonor || (!showDiscardedConversations && convo.discarded)) {
        return false;
      }

      // Filter by starred status if enabled
      if (showStarredOnly) {
        if (!convo.starred) {
          return false;
        }
      }

      // Apply date range filter if selected
      if (selectedStartDate != null && selectedEndDate != null) {
        var effectiveDate = convo.startedAt ?? convo.createdAt;
        var convoDate = conversationLocalDayKey(effectiveDate);
        var startDay = DateTime(selectedStartDate!.year, selectedStartDate!.month, selectedStartDate!.day);
        var endDay = DateTime(selectedEndDate!.year, selectedEndDate!.month, selectedEndDate!.day);
        if (convoDate.isBefore(startDay) || convoDate.isAfter(endDay)) {
          return false;
        }
      }

      // Filter by folder if selected
      if (selectedFolderId != null) {
        if (convo.folderId != selectedFolderId) {
          return false;
        }
      }

      return true;
    }).toList();
  }

  /// Set search date range (start and end). Null = no limit on that side.
  ///
  /// Dates are normalized to day boundaries so the selected final calendar day
  /// is included: [start] is set to the start of its day (00:00:00) and [end]
  /// is set to the end of its day (23:59:59.999), matching how the server
  /// interprets the ISO-8601 bounds.
  void setSearchDateRange(DateTime? start, DateTime? end) {
    searchStartDate = start != null ? DateTime(start.year, start.month, start.day) : null;
    searchEndDate = end != null ? DateTime(end.year, end.month, end.day, 23, 59, 59, 999) : null;
    notifyListeners();
  }

  /// Clear the search date range filter
  void clearSearchDateRange() {
    searchStartDate = null;
    searchEndDate = null;
    notifyListeners();
  }

  /// The one conversation date filter (docs/ux-contract.md; hub audit #23): it narrows the list and,
  /// while a search is active, the search too, so the calendar button never switches what it filters.
  /// Applying or clearing it keeps the current search. Inclusive of both the start and end day.
  Future<void> filterConversationsByDateRange(DateTime? start, DateTime? end) async {
    selectedStartDate = start;
    selectedEndDate = start == null ? null : (end ?? start);
    setSearchDateRange(selectedStartDate, selectedEndDate);
    if (hasActiveSearch) {
      await searchConversations(previousQuery, showShimmer: true);
      return;
    }
    groupedConversations = {};
    notifyListeners();
    await fetchConversations();
  }

  /// Clears the date filter (list and search).
  Future<void> clearDateFilter() => filterConversationsByDateRange(null, null);

  void _groupSearchConvosByDateWithoutNotify() {
    groupedConversations = groupSearchResultsPreservingRank(_visibleRows(searchedConversations));
  }

  void _groupConversationsByDateWithoutNotify() {
    groupedConversations = _buildGroupedByDate(_visibleRows(conversations));
  }

  /// The rows the list shows: client-side filters, then one row per recorded
  /// event ([CaptureGroupPresentation.collapse]). A row hidden behind its
  /// event's row leaves the merge selection, so a merge never acts on a
  /// conversation the user can no longer see.
  List<ServerConversation> _visibleRows(List<ServerConversation> source) {
    final filtered = _filterOutConvos(source);
    final shown = CaptureGroupPresentation.collapse(filtered);
    if (shown.length != filtered.length && selectedConversationIds.isNotEmpty) {
      final shownIds = shown.map((conversation) => conversation.id).toSet();
      selectedConversationIds.removeWhere((id) => !shownIds.contains(id));
      if (selectedConversationIds.isEmpty) isSelectionModeActive = false;
    }
    return shown;
  }

  /// A loaded conversation by id, including a recording hidden behind its
  /// event's row (the list keeps every server row; only the display collapses).
  ServerConversation? loadedConversationById(String id) {
    for (final source in [conversations, searchedConversations]) {
      for (final conversation in source) {
        if (conversation.id == id) return conversation;
      }
    }
    return null;
  }

  /// Buckets conversations into day-keyed groups, sorted newest-first both
  /// at the day-group level and within each day.
  ///
  /// Why the explicit re-ordering at the end matters: the backend returns
  /// conversations ordered by `created_at` DESC, but we bucket by
  /// `started_at` (falling back to `created_at`). For re-processed or
  /// merged conversations these two timestamps diverge — a conversation
  /// merged today with the original recording date of, say, May 9 lands
  /// at the top of the API response (newest `created_at`) and creates
  /// the `May 9` day-bucket first. Dart's default Map iterates in
  /// insertion order, so without this sort step the UI would render
  /// `May 9` above today/yesterday. Rebuilding the map in descending
  /// key order fixes the day-group display order.
  Map<DateTime, List<ServerConversation>> _buildGroupedByDate(Iterable<ServerConversation> source) {
    final grouped = <DateTime, List<ServerConversation>>{};
    for (final conversation in source) {
      final effectiveDate = conversation.startedAt ?? conversation.createdAt;
      final date = conversationLocalDayKey(effectiveDate);
      grouped.putIfAbsent(date, () => []).add(conversation);
    }

    for (final list in grouped.values) {
      list.sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
    }

    final sortedKeys = grouped.keys.toList()..sort((a, b) => b.compareTo(a));
    return {for (final k in sortedKeys) k: grouped[k]!};
  }

  void groupConversationsByDate() {
    if (hasActiveSearch) {
      _groupSearchConvosByDateWithoutNotify();
    } else {
      _groupConversationsByDateWithoutNotify();
    }
    notifyListeners();
  }

  void groupSearchConvosByDate() {
    _groupSearchConvosByDateWithoutNotify();
    notifyListeners();
  }

  (DateTime?, DateTime?) _getDateFilterRange() {
    if (selectedStartDate == null || selectedEndDate == null) return (null, null);
    final start = selectedStartDate!;
    final end = selectedEndDate!;
    return (
      DateTime(start.year, start.month, start.day, 0, 0, 0),
      DateTime(end.year, end.month, end.day, 23, 59, 59, 999),
    );
  }

  void updateActionItemState(String convoId, bool state, int i, DateTime date) {
    conversations.firstWhere((element) => element.id == convoId).structured.actionItems[i].completed = state;
    groupedConversations[date]!.firstWhere((element) => element.id == convoId).structured.actionItems[i].completed =
        state;
    notifyListeners();
  }

  Future<bool> getMoreConversationsFromServer() {
    final flight = _loadMorePage();
    final settled = flight.then<void>((_) {}, onError: (Object _) {});
    _loadMoreFlight = settled;
    unawaited(settled.whenComplete(() {
      if (identical(_loadMoreFlight, settled)) _loadMoreFlight = null;
    }));
    return flight;
  }

  Future<bool> _loadMorePage() async {
    // Use the server cursor rather than the displayed list length. Live
    // websocket overlays (and pending-delete filtering) can make the local
    // list cardinality differ from the server page cardinality.
    if (!_conversationServerHasMore) return false;
    if (isLoadingConversations) return false;
    final processingRevisionsAtStart = _processingStateRevisionSnapshot();
    final operationRevision = ++_conversationFetchRevision;
    _conversationLoadingRevision = operationRevision;
    setLoadingConversations(true);
    try {
      // Date filter if selected
      final (startDate, endDate) = _getDateFilterRange();

      final pageOffset = _conversationServerOffset;
      final pageCursor = _conversationServerCursor;
      final homeMode = _conversationServerMode;
      final typedApi = _conversationApi;
      late final _HomePage pageResult;
      if (conversationPageFetcherOverride != null) {
        final fetched = await conversationPageFetcherOverride!.call();
        pageResult = (
          items: fetched.items,
          ok: fetched.ok,
          truncated: fetched.truncated,
          storageCount: fetched.items.length,
          page: const ConversationPageHeaders(),
          typed: null
        );
      } else if (typedApi != null) {
        pageResult = await _getTypedHomePage(typedApi, pageOffset, pageCursor, homeMode, startDate, endDate);
      } else {
        var storageCount = 0;
        var page = const ConversationPageHeaders();
        final fetched = await getConversationsResult(
          acceptHomeListTranscriptEvidence: true,
          heldHomeEpisodes: _homeEpisodeAcknowledgements,
          onStorageCount: (count) => storageCount = count,
          onPageHeaders: (headers) => page = headers,
          offset: pageOffset,
          cursor: pageCursor,
          homeMode: homeMode,
          includeDiscarded: showDiscardedConversations,
          startDate: startDate,
          endDate: endDate,
          folderId: selectedFolderId,
          starred: showStarredOnly ? true : null,
        );
        pageResult = (
          items: fetched.items,
          ok: fetched.ok,
          truncated: fetched.truncated,
          storageCount: storageCount,
          page: page,
          typed: null
        );
      }
      if (operationRevision != _conversationFetchRevision) {
        if (_conversationLoadingRevision == operationRevision) setLoadingConversations(false);
        return false;
      }
      if (pageOffset != _conversationServerOffset) {
        // A confirmed delete in the already-loaded range shifted this request's offset.
        setLoadingConversations(false);
        return _loadMorePage();
      }
      if (!pageResult.ok) {
        loadMoreFailed = true;
        setLoadingConversations(false);
        notifyListeners();
        return false;
      }
      if (homeMode == 'indexed' && pageResult.page.homeMode != homeMode) {
        // A gate rollback or an older backend invalidated the indexed continuation.
        return _fetchConversations(restoreMergeWatches: false);
      }
      final newConversations = pageResult.items;
      if (pageResult.truncated && pageResult.storageCount == 0 && newConversations.isEmpty) {
        // The server could not prepare the first row, so retry at the same offset.
        // Treat this as a failed page: the UI offers an explicit retry instead of
        // auto-loading the unchanged offset over and over.
        loadMoreFailed = true;
        setLoadingConversations(false);
        notifyListeners();
        return false;
      }
      loadMoreFailed = false;
      _conversationServerOffset += _recordServerPageIds(newConversations, pageResult.storageCount);
      _conversationServerHasMore = pageResult.page.more(
          storageCount: pageResult.storageCount, pageSize: _conversationPageSize, truncated: pageResult.truncated);
      _conversationServerCursor = pageResult.page.nextCursor;
      _conversationPagingKey ??= _homePagingKey();
      _conversationPagedDeeper = true;
      final existingIds = conversations.map((conversation) => conversation.id).toSet();
      final visiblePage = _filterPendingDeletes(newConversations);
      _recordHomeProcessingPage(visiblePage, processingRevisionsAtStart);
      conversations = conversations.map(_withHomeProcessingProjection).toList();
      processingConversations.removeWhere(_hasFailedHomeProcessing);
      _syncProcessingReconcileTimer();
      conversations.addAll(visiblePage
          .where((conversation) => !existingIds.contains(conversation.id))
          .map(_withHomeProcessingProjection));
      conversations.sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
      _releaseRecordingsNextToDeleted();
      _groupConversationsByDateWithoutNotify();
      final siriFetchIsUnfiltered = selectedFolderId == null &&
          selectedStartDate == null &&
          selectedEndDate == null &&
          selectedSpeakerId == null &&
          !showStarredOnly &&
          !showDiscardedConversations;
      // A page adds its own rows. Sending every loaded row again made each page cost the whole list;
      // only the end of the list, like the daily refresh, can prove a row is gone.
      if (siriFetchIsUnfiltered && !pageResult.truncated && !_conversationServerHasMore) {
        final serverRows = conversations.where((row) => _conversationServerLoadedIds.contains(row.id)).toList();
        SiriIntegration.current.queueReconcileConversations(serverRows);
      } else {
        SiriIntegration.current.queueUpsertConversations(visiblePage);
      }
      setLoadingConversations(false);
      notifyListeners();
      return true;
    } finally {
      // A throw anywhere above must not leave Home on the shimmer or block
      // [getMoreConversationsFromServer]; release only the latch this fetch owns.
      if (_conversationLoadingRevision == operationRevision && _isLoadingConversationList) {
        setLoadingConversations(false);
      }
    }
  }

  Future<void> addConversation(ServerConversation conversation, {bool preserveHomeStep = true}) async {
    conversation = _homeReplacement(conversation, preserveHomeStep);
    if (conversation.deleted || conversation.isMergedDonor || _mergedAwayConversationIds.contains(conversation.id)) {
      return;
    }
    conversations.insert(0, conversation);
    SiriIntegration.current.queueUpsertConversations([conversation]);
    _groupConversationsByDateWithoutNotify();

    notifyListeners();
  }

  /// Apply only the server-returned segment IDs; repeated speaker numbers carry no authority.
  void applySpeakerPromptIdentities(GeneratedSpeakerTagPromptAnswerResponse result) {
    final identities = {
      for (final identity in result.segmentIdentities ?? <GeneratedSpeakerTagPromptSegmentIdentity>[])
        identity.id: identity
    };
    final rows = [...conversations, ...searchedConversations, ...groupedConversations.values.expand((group) => group)];
    var applied = false;
    for (final row in rows) {
      if (row.id != result.conversationId) continue;
      for (final segment in row.transcriptSegments) {
        final identity = identities[segment.id];
        if (identity == null) continue;
        segment.isUser = identity.isUser;
        segment.personId = identity.personId;
        segment.speakerLabelSource = 'manual';
        applied = true;
      }
    }
    // In-place segment edits change no container identity: bump the revision
    // so cheap downstream fingerprints (conversation detail) still notify.
    if (applied) _speakerIdentityRevision++;
    notifyListeners();
  }

  void showEmptyRecordingExplanation() {
    if (conversations.any((conversation) => !conversation.discarded)) return;
    _setHomeEmptyExplanation(HomeEmptyExplanation.tooShort);
  }

  /// Sets the discarded-only empty state whenever that is still true.
  /// [DiscardedOnlyClaim.alreadyShown] still lets the caller emit once per capture.
  DiscardedOnlyClaim claimDiscardedOnlyExplanation() {
    if (showDiscardedConversations) return DiscardedOnlyClaim.notDiscardedOnly;
    if (!onlyDiscardedConversations(conversations.map((conversation) => conversation.discarded))) {
      return DiscardedOnlyClaim.notDiscardedOnly;
    }
    _setHomeEmptyExplanation(HomeEmptyExplanation.discardedOnly);
    if (SharedPreferencesUtil().discardedOnlyExplained) return DiscardedOnlyClaim.alreadyShown;
    SharedPreferencesUtil().discardedOnlyExplained = true;
    return DiscardedOnlyClaim.shown;
  }

  void clearEmptyRecordingExplanation() {
    if (homeEmptyExplanation == HomeEmptyExplanation.none) return;
    homeEmptyExplanation = HomeEmptyExplanation.none;
    SharedPreferencesUtil().homeEmptyExplanation = '';
    notifyListeners();
  }

  void _setHomeEmptyExplanation(HomeEmptyExplanation next) {
    final stored = switch (next) {
      HomeEmptyExplanation.tooShort => 'tooShort',
      HomeEmptyExplanation.discardedOnly => 'discardedOnly',
      HomeEmptyExplanation.none => '',
    };
    final changed = homeEmptyExplanation != next;
    homeEmptyExplanation = next;
    SharedPreferencesUtil().homeEmptyExplanation = stored;
    if (changed) notifyListeners();
  }

  final _phoneOnlyConversations = <String, ServerConversation>{};
  void upsertConversation(ServerConversation conversation, {bool preserveHomeStep = true}) {
    conversation = _homeReplacement(conversation, preserveHomeStep);
    if (_isHiddenByDelete(conversation.id)) return;
    if (conversation.deleted || conversation.isMergedDonor) {
      updateConversationInSortedList(conversation);
      return;
    }
    if (_mergedAwayConversationIds.contains(conversation.id)) return;
    conversation = OnDeviceTranscriptionController.instance.displayConversation(conversation);
    if (conversation.id.startsWith('ondevice-')) _phoneOnlyConversations[conversation.id] = conversation;
    int idx = conversations.indexWhere((m) => m.id == conversation.id);
    if (idx < 0) {
      addConversation(conversation, preserveHomeStep: preserveHomeStep);
    } else {
      updateConversation(conversation, index: idx, preserveHomeStep: preserveHomeStep);
    }
    if (!conversation.discarded) clearEmptyRecordingExplanation();
  }

  void _publishConversationChange() => notifyListeners();

  void updateConversationInSortedList(ServerConversation conversation) {
    _updateConversationProjections(conversation);
  }

  /// Returns index -1 (with the row's day) when [conversation] is deleted or pending deletion: a chat
  /// citation must not put it back on Home or in Siri.
  (int, DateTime) addConversationWithDateGrouped(ServerConversation conversation) {
    if (_isHiddenByDelete(conversation.id)) {
      return (-1, conversationLocalDayKey(conversation.startedAt ?? conversation.createdAt));
    }
    conversation = _retainingHomeStep(conversation);
    conversations.insert(0, conversation);
    SiriIntegration.current.queueUpsertConversations([conversation]);
    conversations.sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
    int idx;
    var effectiveDate = conversation.startedAt ?? conversation.createdAt;
    var memDate = conversationLocalDayKey(effectiveDate);
    if (groupedConversations.containsKey(memDate)) {
      var convoEffectiveDate = conversation.startedAt ?? conversation.createdAt;
      idx = groupedConversations[memDate]!.indexWhere(
        (element) => (element.startedAt ?? element.createdAt).isBefore(convoEffectiveDate),
      );
      if (idx == -1) {
        groupedConversations[memDate]!.insert(0, conversation);
        idx = 0;
      } else {
        groupedConversations[memDate]!.insert(idx, conversation);
      }
    } else {
      groupedConversations[memDate] = [conversation];
      groupedConversations = Map.fromEntries(
        groupedConversations.entries.toList()..sort((a, b) => b.key.compareTo(a.key)),
      );
      idx = 0;
    }
    return (idx, memDate);
  }

  void updateConversation(ServerConversation conversation, {int? index, bool preserveHomeStep = true}) {
    conversation = _homeReplacement(conversation, preserveHomeStep);
    // Observe the row actually applied: it keeps a retained 'failed' Home step.
    TranscriptionPendingConversations.observe(conversation);
    if (conversation.deleted || conversation.isMergedDonor) {
      updateConversationInSortedList(conversation);
      return;
    }
    if (_mergedAwayConversationIds.contains(conversation.id)) return;
    if (index != null) {
      conversations[index] = conversation;
    } else {
      int i = conversations.indexWhere((element) => element.id == conversation.id);
      if (i != -1) {
        conversations[i] = conversation;
      }
    }
    conversations.sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
    if (hasActiveSearch) {
      int si = searchedConversations.indexWhere((element) => element.id == conversation.id);
      if (si != -1) {
        searchedConversations[si] = conversation;
      }
      _groupSearchConvosByDateWithoutNotify();
    } else {
      _groupConversationsByDateWithoutNotify();
    }
    SiriIntegration.current.queueUpsertConversations([conversation]);
    notifyListeners();
  }

  /// Retire the donor in every list projection after a bridge redirect.
  void replaceBridgedConversation(String donorId, ServerConversation survivor) =>
      _replaceBridgedProjections(donorId, survivor);

  ////////// Delete with Undo (docs/ux-contract.md §4, D5) ///////////////

  /// Conversations removed in the UI whose server DELETE has not settled: first held for
  /// [pendingDeleteWindow] so Undo can restore them, then kept as tombstones through the in-flight
  /// request so a concurrent refresh cannot reinsert them.
  Map<String, ServerConversation> memoriesToDelete = {};
  final Map<String, ({Timer timer, VoidCallback? onFailure})> _pendingDeletes = {};
  static final _confirmedDeletes = StreamController<String>.broadcast();
  late final StreamSubscription<String> _confirmedDeleteSubscription;

  Future<void> _restoreSiriAfterOptimisticDelete(ServerConversation conversation) async {
    final generation = _sessionGeneration;
    if (generation == _sessionGeneration) {
      SiriIntegration.current.queueUpsertConversations([conversation], restoreDeleted: true);
    }
  }

  /// How long a deleted conversation stays restorable. Well past the 5 s Undo toast
  /// (`OmiFeedbackTiming.undo`) so a toast that starts late behind other snack bars still gets its
  /// full time; the toast commits early via [commitPendingDelete] when it closes, so the usual
  /// delete still reaches the server about 5 s after the swipe.
  static const pendingDeleteWindow = Duration(seconds: 10);

  bool _isHiddenByDelete(String id) =>
      memoriesToDelete.containsKey(id) || SharedPreferencesUtil().isConversationDeleteConfirmed(id);

  List<ServerConversation> _filterPendingDeletes(List<ServerConversation> items) {
    _mergedAwayConversationIds.addAll(items.where((c) => c.isMergedDonor).map((c) => c.id));
    return items
        .where((c) =>
            !c.deleted && !c.isMergedDonor && !_isHiddenByDelete(c.id) && !_mergedAwayConversationIds.contains(c.id))
        .toList();
  }

  /// Hides [conversation] now and deletes it on the server after [pendingDeleteWindow], unless
  /// [undoDeletedConversation] restores it first. The one delete path for list, bulk and detail.
  Future<void> deleteConversationLocally(ServerConversation conversation, {VoidCallback? onFailure}) async {
    memoriesToDelete[conversation.id] = conversation;
    SiriIntegration.current.queueDelete('conversation', conversation.id);
    _pendingDeletes.remove(conversation.id)?.timer.cancel();
    _pendingDeletes[conversation.id] = (
      timer: Timer(pendingDeleteWindow, () => commitPendingDelete(conversation.id)),
      onFailure: onFailure,
    );
    conversations.removeWhere((element) => element.id == conversation.id);
    for (final group in groupedConversations.values) {
      group.removeWhere((e) => e.id == conversation.id);
    }
    groupedConversations.removeWhere((_, group) => group.isEmpty);
    notifyListeners();
  }

  /// A deleted conversation can still be restored, or its delete is on its way to the server.
  bool get hasPendingDeletes => _pendingDeletes.isNotEmpty || _serverDeleteTail != null;

  /// Whether [conversationId] was deleted in the UI and can still be restored.
  bool isDeletePending(String conversationId) => _pendingDeletes.containsKey(conversationId);

  /// Sends a pending delete now (its Undo toast closed without Undo). No-op once sent or restored.
  void commitPendingDelete(String conversationId) {
    if (!isDeletePending(conversationId)) return;
    unawaited(deleteConversationOnServer(conversationId));
  }

  void _cancelPendingDeleteTimers() {
    for (final pending in _pendingDeletes.values) {
      pending.timer.cancel();
    }
    _pendingDeletes.clear();
  }

  Future<void> deleteConversationOnServer(String conversationId) async {
    final pending = _pendingDeletes.remove(conversationId);
    pending?.timer.cancel();
    final generation = _sessionGeneration;
    final prefs = SharedPreferencesUtil();
    final owner = prefs.uid;
    final cacheSession = prefs.conversationCacheSession;
    bool ownsCache() =>
        (generation == _sessionGeneration || generation == _disposedSessionGeneration) &&
        _isSignedIn() &&
        prefs.uid == owner &&
        prefs.conversationCacheSession == cacheSession;
    bool current() => generation == _sessionGeneration && ownsCache();

    final wasLoadedFromServer = _conversationServerLoadedIds.contains(conversationId);
    bool succeeded;
    try {
      succeeded = await (conversationId.startsWith('ondevice-')
          ? (OnDeviceTranscriptionController.instance.deleteLocalConversation?.call(conversationId) ??
              Future.value(false))
          : _inServerDeleteTurn(() async {
              // A queued delete must not go out under a different account.
              if (!_isSignedIn() || prefs.uid != owner) return false;
              return conversationDeleteFetcherOverride?.call(conversationId) ??
                  deleteConversationServer(conversationId);
            }));
    } catch (_) {
      succeeded = false;
    }
    // A confirmed delete outlives its route, but never its account session.
    if (!ownsCache()) return;

    if (!succeeded) {
      final deleted = memoriesToDelete[conversationId];
      if (deleted != null) {
        if (current()) {
          await _restoreDeletedConversation(deleted);
        } else {
          await _restoreSiriAfterOptimisticDelete(deleted);
        }
      }
      if (!ownsCache()) return;
      _clearDeleteTombstone(conversationId);
      if (current()) notifyListeners();
      pending?.onFailure?.call();
      return;
    }

    final persistDeletion = prefs.recordConfirmedConversationDelete(conversationId,
        time: _deletedRecordingTime(memoriesToDelete[conversationId]));
    if (current()) {
      // Only a confirmed deletion changes the server cursor.
      if (wasLoadedFromServer && _conversationServerLoadedIds.remove(conversationId)) {
        if (_conversationServerOffset > 0) _conversationServerOffset--;
      }
      final invalidatedRevision = _dropListRead();
      if (_conversationLoadingRevision == invalidatedRevision) {
        setLoadingConversations(false);
      }
      _removeConfirmedDeleteFromLists(conversationId);
    }
    _confirmedDeletes.add(conversationId);

    try {
      // Keep the row hidden through the cache write. The shared queue prevents
      // concurrent deletes, list writes and merge completion from losing each other's edits.
      await _queueConversationPersistence(() async {
        await persistDeletion;
        if (ownsCache() && await prefs.evictCachedConversation(conversationId) && ownsCache()) {
          _clearDeleteTombstone(conversationId);
        }
      });
    } catch (error) {
      Logger.debug('ConversationProvider: deleted row cache eviction failed: ${error.runtimeType}');
    }
    if (!current()) return;
    notifyListeners();
  }

  static const _omiSources = {
    ConversationSource.omi,
    ConversationSource.friend,
    ConversationSource.openglass,
    ConversationSource.sdcard,
  };

  static ({double start, double end})? _recordedTime(ServerConversation? row) {
    final start = row?.startedAt, end = row?.finishedAt;
    if (start == null || end == null || !_omiSources.contains(row?.source)) return null;
    return (start: start.millisecondsSinceEpoch / 1000, end: end.millisecondsSinceEpoch / 1000);
  }

  /// A conversation can load after the one next to it was deleted. The recordings that reach it are then let go.
  void _releaseRecordingsNextToDeleted() => unawaited(SharedPreferencesUtil().keepConversationsNextToDeleted({
        for (final row in conversations)
          if (_recordedTime(row) case final time?) row.id: time,
      }));

  /// When the pendant recorded [deleted], for the recordings that name no conversation. Null when that is unknown
  /// or another pendant conversation lies inside it, as after a merge: those recordings are then sent as before.
  DeletedConversationTime? _deletedRecordingTime(ServerConversation? deleted) {
    final time = _recordedTime(deleted);
    if (time == null) return null;
    final (:start, :end) = time;
    var after = 0.0, before = double.infinity;
    for (final kept in [...conversations, ...processingConversations]) {
      final other = _recordedTime(kept);
      if (other == null || kept.id == deleted?.id) continue;
      final (start: from, end: to) = other;
      if (from <= start) {
        after = max(after, to);
      } else if (to >= end) {
        before = min(before, from);
      } else {
        return null;
      }
    }
    return (start: start, end: end, after: after, before: before);
  }

  /// The server answers a delete that overlaps another on the same account with 409, so server
  /// deletes (a bulk delete commits many at once) go out one at a time, in commit order.
  Future<void>? _serverDeleteTail;

  Future<bool> _inServerDeleteTurn(Future<bool> Function() send) {
    final previous = _serverDeleteTail;
    final result = previous == null ? send() : previous.then((_) => send());
    final tail = _serverDeleteTail = result.then<void>((_) {}, onError: (_) {});
    unawaited(tail.whenComplete(() {
      if (identical(_serverDeleteTail, tail)) _serverDeleteTail = null;
    }));
    return result;
  }

  void _clearDeleteTombstone(String conversationId) => memoriesToDelete.remove(conversationId);

  bool _removeConfirmedDeleteFromLists(String id) {
    var removed = _phoneOnlyConversations.remove(id) != null;
    List<ServerConversation> withoutDeleted(List<ServerConversation> rows) {
      if (!rows.any((row) => row.id == id)) return rows;
      removed = true;
      return rows.where((row) => row.id != id).toList();
    }

    conversations = withoutDeleted(conversations);
    searchedConversations = withoutDeleted(searchedConversations);
    for (final entry in groupedConversations.entries.toList()) {
      final rows = withoutDeleted(entry.value);
      if (identical(rows, entry.value)) continue;
      if (rows.isEmpty) {
        groupedConversations.remove(entry.key);
      } else {
        groupedConversations[entry.key] = rows;
      }
    }
    final matchingProcessing = processingConversations.where((row) => _processingTargetId(row) == id);
    if (matchingProcessing.isNotEmpty) {
      if (matchingProcessing.any((row) => row.id == OptimisticProcessingPlaceholder.id)) {
        _cancelProcessingPlaceholderTimers();
        _bumpProcessingStateRevision(OptimisticProcessingPlaceholder.id);
      }
      _bumpProcessingStateRevision(id);
      processingConversations = processingConversations.where((row) => _processingTargetId(row) != id).toList();
      _syncProcessingReconcileTimer();
      removed = true;
    }
    return removed;
  }

  /// Restores a conversation whose delete is still pending. Does nothing once the DELETE was sent.
  Future<void> undoDeletedConversation(ServerConversation conversation) async {
    final pending = _pendingDeletes.remove(conversation.id);
    if (pending == null) return;
    pending.timer.cancel();
    await _restoreDeletedConversation(conversation);
  }

  /// Foreground-only list maintenance. Null and `resumed` fetch; `inactive` is already
  /// the locked phone, so a 15s reconcile must not keep the radio up.
  bool get _foregroundPollsAllowed {
    final probe = _foregroundProbe;
    if (probe != null) return probe();
    final state = WidgetsBinding.instance.lifecycleState;
    return state == null || state == AppLifecycleState.resumed;
  }

  void _ensurePollLifecycle() {
    if (_foregroundProbe != null || _pollLifecycleObserved || _disposedSessionGeneration != null) return;
    _pollLifecycleObserved = true;
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _applyPollForeground(state == AppLifecycleState.resumed);
  }

  @visibleForTesting
  void debugApplyPollForeground() => _applyPollForeground(_foregroundPollsAllowed);

  void _applyPollForeground(bool foreground) {
    if (_disposedSessionGeneration != null) return;
    if (!foreground) {
      if (_processingReconcileTimer != null || processingConversations.isNotEmpty) {
        _processingReconcileTimer?.cancel();
        _processingReconcileTimer = null;
        if (processingConversations.isNotEmpty) _resumeProcessingPoll = true;
      }
      if (_initialFetchRetryTimer != null) {
        _initialFetchRetryTimer?.cancel();
        _initialFetchRetryTimer = null;
        if (conversationsLoadFailed) _resumeInitialFetchRetry = true;
      }
      if (_refreshDebounceTimer != null) {
        _refreshDebounceTimer?.cancel();
        _refreshDebounceTimer = null;
        _resumeDebouncedRefresh = true;
      }
      return;
    }
    if (_resumeProcessingPoll || processingConversations.isNotEmpty) {
      _resumeProcessingPoll = false;
      unawaited(() async {
        await _refreshProcessingLifecycle();
        if (_disposedSessionGeneration != null || !_foregroundPollsAllowed) return;
        _syncProcessingReconcileTimer();
      }());
    }
    if (_resumeInitialFetchRetry) {
      _resumeInitialFetchRetry = false;
      _scheduleInitialFetchRetry();
    }
    if (_resumeDebouncedRefresh) {
      _resumeDebouncedRefresh = false;
      unawaited(refreshConversations());
    }
  }

  @override
  void dispose() {
    if (_pollLifecycleObserved) {
      WidgetsBinding.instance.removeObserver(this);
      _pollLifecycleObserved = false;
    }
    _confirmedDeleteSubscription.cancel();
    _cancelProcessingPlaceholderTimers();
    _processingReconcileTimer?.cancel();
    _disposedSessionGeneration = _sessionGeneration;
    _sessionGeneration++;
    _conversationFetchRevision++;
    _conversationLoadingRevision++;
    _cancelPendingDeleteTimers();
    _refreshDebounceTimer?.cancel();
    _initialFetchRetryTimer?.cancel();
    _mergeCompletedSubscription?.cancel();
    for (final watcher in _mergeWatchers.values) {
      watcher.cancel();
    }
    _mergeWatchers.clear();
    super.dispose();
  }

  void setIsFetchingConversations(bool value) {
    isFetchingConversations = value;
    notifyListeners();
  }

  // New Getter for Action Items Page
  Map<ServerConversation, List<ActionItem>> get conversationsWithActiveActionItems {
    final Map<ServerConversation, List<ActionItem>> result = {};
    final List<ServerConversation> sourceList = conversations;
    for (final convo in sourceList) {
      if (convo.discarded && !showDiscardedConversations) continue;

      final activeItems = convo.structured.actionItems.where((item) => !item.deleted).toList();
      if (activeItems.isNotEmpty) {
        result[convo] = activeItems;
      }
    }
    return result;
  }

  Future<void> updateGlobalActionItemState(
    ServerConversation conversation,
    String actionItemDescription,
    bool newState,
  ) async {
    final convoId = conversation.id;
    bool conversationFoundAndUpdated = false;

    final originalConvoIndex = conversations.indexWhere((c) => c.id == convoId);
    if (originalConvoIndex != -1) {
      final itemIndex = conversations[originalConvoIndex].structured.actionItems.indexWhere(
            (item) => item.description == actionItemDescription,
          );
      if (itemIndex != -1) {
        conversations[originalConvoIndex].structured.actionItems[itemIndex].completed = newState;
        conversationFoundAndUpdated = true;
      }
    }

    var effectiveDate = conversation.startedAt ?? conversation.createdAt;
    var dateKey = conversationLocalDayKey(effectiveDate);
    if (groupedConversations.containsKey(dateKey)) {
      final groupIndex = groupedConversations[dateKey]!.indexWhere((c) => c.id == convoId);
      if (groupIndex != -1) {
        final itemIndex = groupedConversations[dateKey]![groupIndex].structured.actionItems.indexWhere(
              (item) => item.description == actionItemDescription,
            );
        if (itemIndex != -1) {
          groupedConversations[dateKey]![groupIndex].structured.actionItems[itemIndex].completed = newState;
        }
      }
    }

    if (conversationFoundAndUpdated) {
      // Find the item index for the server call
      final itemIndex = conversation.structured.actionItems.indexWhere(
        (item) => item.description == actionItemDescription,
      );
      if (itemIndex != -1) {
        await setConversationActionItemState(convoId, [itemIndex], [newState]);
      }
      notifyListeners();
    } else {
      Logger.debug("Error: Conversation or action item not found for updateGlobalActionItemState.");
    }
  }

  void updateActionItemDescriptionInConversation(String conversationId, int itemIndex, String newDescription) {
    final convoIndex = conversations.indexWhere((c) => c.id == conversationId);
    if (convoIndex != -1) {
      if (conversations[convoIndex].structured.actionItems.length > itemIndex) {
        conversations[convoIndex].structured.actionItems[itemIndex].description = newDescription;
      }
    }

    groupedConversations.forEach((date, convoList) {
      final groupIndex = convoList.indexWhere((c) => c.id == conversationId);
      if (groupIndex != -1) {
        if (convoList[groupIndex].structured.actionItems.length > itemIndex) {
          convoList[groupIndex].structured.actionItems[itemIndex].description = newDescription;
        }
      }
    });

    notifyListeners();
  }

  Future<void> deleteActionItemAndUpdateLocally(String conversationId, int itemIndex, ActionItem actionItem) async {
    deleteConversationActionItem(conversationId, actionItem);

    final convoIndex = conversations.indexWhere((c) => c.id == conversationId);
    if (convoIndex != -1) {
      if (conversations[convoIndex].structured.actionItems.length > itemIndex) {
        conversations[convoIndex].structured.actionItems.removeAt(itemIndex);
      }
    }

    groupedConversations.forEach((date, convoList) {
      final groupConvoIndex = convoList.indexWhere((c) => c.id == conversationId);
      if (groupConvoIndex != -1) {
        if (convoList[groupConvoIndex].structured.actionItems.length > itemIndex) {
          convoList[groupConvoIndex].structured.actionItems.removeAt(itemIndex);
        }
      }
    });

    notifyListeners();
  }

  (DateTime, int)? getConversationDateAndIndex(ServerConversation conversation) {
    final effectiveDate = conversation.startedAt ?? conversation.createdAt;
    final date = conversationLocalDayKey(effectiveDate);

    final list = groupedConversations[date];
    if (list == null) return null;

    final idx = list.indexWhere((e) => e.id == conversation.id);
    if (idx == -1) return null;

    return (date, idx);
  }

  /// Same lookup as [getConversationDateAndIndex] for callers that only hold an
  /// id (a chat message's conversation reference, a memory's `conversationId`).
  /// Resolving through the loaded conversation keeps the day key derived from
  /// `startedAt ?? createdAt` in local time — the contract the groups use.
  (DateTime, int)? getConversationDateAndIndexById(String conversationId) {
    final idx = conversations.indexWhere((c) => c.id == conversationId);
    if (idx == -1) return null;
    return getConversationDateAndIndex(conversations[idx]);
  }

  /// Places [conversation] in its local-day group if it isn't there yet and
  /// returns that group's key, so a caller navigating straight to a detail page
  /// selects the same day the list groups it under.
  DateTime ensureConversationInGroup(ServerConversation conversation) {
    final date = conversationLocalDayKey(conversation.startedAt ?? conversation.createdAt);
    final group = groupedConversations.putIfAbsent(date, () => []);
    if (!group.any((c) => c.id == conversation.id)) {
      group.insert(0, conversation);
    }
    return date;
  }

  int getConversationIndexById(String id, DateTime date) {
    final normalizedDate = DateTime(date.year, date.month, date.day);
    final list = groupedConversations[normalizedDate] ?? [];
    return list.indexWhere((c) => c.id == id);
  }

  /// Get adjacent conversation in display order (across date groups).
  /// [direction]: 1 for older (next in list), -1 for newer (previous in list).
  /// Returns null if at the boundary (no more conversations in that direction).
  ({ServerConversation conversation, DateTime date})? getAdjacentConversation(
    String currentConversationId,
    DateTime currentDate,
    int direction,
  ) {
    if (groupedConversations.isEmpty) return null;

    // Get sorted date keys (newest first, matching display order)
    final sortedDates = groupedConversations.keys.toList()..sort((a, b) => b.compareTo(a));
    if (sortedDates.isEmpty) return null;

    // Normalize current date
    final normalizedDate = DateTime(currentDate.year, currentDate.month, currentDate.day);
    final dateIndex = sortedDates.indexWhere(
      (d) => d.year == normalizedDate.year && d.month == normalizedDate.month && d.day == normalizedDate.day,
    );
    if (dateIndex == -1) return null;

    final currentDayList = groupedConversations[sortedDates[dateIndex]] ?? [];
    final convoIndexInDay = currentDayList.indexWhere((c) => c.id == currentConversationId);
    if (convoIndexInDay == -1) return null;

    if (direction == 1) {
      // Moving to older conversation (next in list)
      if (convoIndexInDay < currentDayList.length - 1) {
        // There's a next item in the same day
        return (conversation: currentDayList[convoIndexInDay + 1], date: sortedDates[dateIndex]);
      } else {
        // Need to move to the next older day (next date index since dates are sorted newest first)
        if (dateIndex < sortedDates.length - 1) {
          final nextDate = sortedDates[dateIndex + 1];
          final nextDayList = groupedConversations[nextDate] ?? [];
          if (nextDayList.isNotEmpty) {
            return (conversation: nextDayList.first, date: nextDate);
          }
        }
      }
    } else if (direction == -1) {
      // Moving to newer conversation (previous in list)
      if (convoIndexInDay > 0) {
        // There's a previous item in the same day
        return (conversation: currentDayList[convoIndexInDay - 1], date: sortedDates[dateIndex]);
      } else {
        // Need to move to the next newer day (previous date index since dates are sorted newest first)
        if (dateIndex > 0) {
          final prevDate = sortedDates[dateIndex - 1];
          final prevDayList = groupedConversations[prevDate] ?? [];
          if (prevDayList.isNotEmpty) {
            return (conversation: prevDayList.last, date: prevDate);
          }
        }
      }
    }

    return null; // At the boundary
  }

  void updateSyncedConversation(ServerConversation conversation) {
    updateConversationInSortedList(conversation);
    notifyListeners();
  }

  // ***************************************
  // ******** MERGE FUNCTIONALITY **********
  // ***************************************

  /// Check if a conversation is currently being merged
  /// Checks both local state and the conversation's actual status from server
  bool isConversationMerging(String conversationId) {
    // Check local tracking
    if (mergingConversationIds.contains(conversationId)) {
      return true;
    }
    // Check actual conversation status from server
    final idx = conversations.indexWhere((c) => c.id == conversationId);
    if (idx == -1) return false;

    return conversations[idx].status == ConversationStatus.merging;
  }

  /// Enter selection mode for merge
  void enterSelectionMode() {
    isSelectionModeActive = true;
    selectedConversationIds.clear();
    PlatformManager.instance.analytics.conversationMergeSelectionModeEntered();
    notifyListeners();
  }

  /// Exit selection mode and clear selections
  void exitSelectionMode() {
    isSelectionModeActive = false;
    selectedConversationIds.clear();
    PlatformManager.instance.analytics.conversationMergeSelectionModeExited();
    notifyListeners();
  }

  List<String> markSelectedAsMergingAndExit() {
    final idsToMerge = selectedConversationIds.toList();
    mergingConversationIds.addAll(idsToMerge);
    isSelectionModeActive = false;
    selectedConversationIds.clear();
    notifyListeners();
    return idsToMerge;
  }

  /// Toggle selection of a conversation
  void toggleConversationSelection(String conversationId) {
    if (isConversationMerging(conversationId)) {
      // Don't allow selection of conversations being merged
      return;
    }
    if (selectedConversationIds.contains(conversationId)) {
      selectedConversationIds.remove(conversationId);
      // Auto-exit selection mode if no items remain selected
      if (selectedConversationIds.isEmpty) {
        isSelectionModeActive = false;
      }
    } else {
      selectedConversationIds.add(conversationId);
      PlatformManager.instance.analytics.conversationSelectedForMerge(conversationId, selectedConversationIds.length);
    }
    notifyListeners();
  }

  /// Check if a conversation is selected
  bool isConversationSelected(String conversationId) {
    return selectedConversationIds.contains(conversationId);
  }

  /// Get selected conversations sorted by creation date (earliest first)
  List<ServerConversation> get selectedConversations {
    final selected =
        {for (final c in conversations) c.id: c}.values.where((c) => selectedConversationIds.contains(c.id)).toList();
    selected.sort((a, b) => a.createdAt.compareTo(b.createdAt));
    return selected;
  }

  /// Check if a conversation is eligible for merge selection
  ///
  /// A conversation is eligible if:
  /// - It's not locked
  /// - It's not currently being merged
  ///
  /// No time gap restrictions - user can merge any conversations they want.
  bool isConversationEligibleForMerge(String conversationId) {
    // Find the conversation
    final convo = conversations.where((c) => c.id == conversationId).firstOrNull;
    if (convo == null) return false;
    if (convo.isLocked) return false;
    if (mergingConversationIds.contains(conversationId)) return false;
    // A v3 conversation still in progress: capture is still writing it.
    if (convo.v3?.tileState == ConversationTileState.live) return false;

    return true;
  }

  /// Check if merge is allowed (at least 2 conversations selected)
  bool get canMerge => selectedConversationIds.length >= 2;

  /// Initiate merge of selected conversations
  Future<MergeConversationsResponse?> initiateConversationMerge({List<String>? conversationIds}) async {
    final idsToMerge = conversationIds ?? selectedConversationIds.toList();
    if (idsToMerge.length < 2) return null;

    final generation = _sessionGeneration;
    final owner = SharedPreferencesUtil().uid;
    final origin = Env.apiBaseUrl;
    // Call merge API. Its admission may succeed even if the response is lost;
    // an observational watch never resubmits a destructive merge.
    final (:response, :rejected) = await (mergeAdmissionOverride ?? mergeConversations)(idsToMerge);
    if (generation != _sessionGeneration ||
        !_isSignedIn() ||
        SharedPreferencesUtil().uid != owner ||
        Env.apiBaseUrl != origin) {
      return null;
    }
    PlatformManager.instance.analytics.conversationMergeInitiated(idsToMerge);

    if (response == null) {
      PlatformManager.instance.analytics.conversationMergeFailed(idsToMerge);
      // A 4xx admitted nothing: watching would show these rows as merging until the watch expires,
      // and its journal would bring that back on every refresh.
      if (!rejected) watchMerge(idsToMerge);
      if (conversationIds != null) {
        for (final id in conversationIds) {
          mergingConversationIds.remove(id);
        }
        notifyListeners();
      }
    } else {
      if (conversationIds == null) {
        mergingConversationIds.addAll(idsToMerge);
        exitSelectionMode();
        notifyListeners();
      }
      watchMerge(response.conversationIds.length >= 2 ? response.conversationIds : idsToMerge,
          targetId: response.mergedConversationId);
    }

    return response;
  }

  Future<void> _queueConversationPersistence(Future<void> Function() action) {
    final next = _conversationPersistence.then((_) => action());
    // Let the caller observe a failure, without poisoning later reconciliation.
    _conversationPersistence = next.catchError((Object _) {});
    return next;
  }

  Future<void> _persistMergeWatches() async {
    final owner = _mergeJournalOwner;
    final origin = _mergeJournalOrigin;
    if (owner == null || owner.isEmpty || origin == null || SharedPreferencesUtil().uid != owner) return;
    try {
      await ConversationMergeJournal(owner, origin).save(_pendingMerges.values);
    } catch (_) {
      Logger.debug('Pending merge journal could not be saved');
    }
  }

  void _restoreMergeWatches() {
    final owner = SharedPreferencesUtil().uid;
    if (!ConversationMergeJournal.hasEntries(owner)) return;
    try {
      final rows = ConversationMergeJournal(owner, Env.apiBaseUrl!).load();
      for (final row in rows) {
        final ids = row.ids;
        final key = (ids.toList()..sort()).join(',');
        if (!_mergeWatchers.containsKey(key)) watchMerge(ids, targetId: row.target);
      }
    } catch (_) {
      Logger.debug('Ignoring invalid pending merge journal');
    }
  }

  /// Observe the actual NEW target allocated by admission. Persist only IDs,
  /// scoped to the current account/backend, so resume/restart needs no push.
  @visibleForTesting
  void watchMerge(List<String> ids, {String? targetId}) {
    if (ids.length < 2 || ids.toSet().length != ids.length) return;
    final key = (ids.toList()..sort()).join(',');
    _mergeWatchers.remove(key)?.cancel();
    final generation = _sessionGeneration;
    final owner = SharedPreferencesUtil().uid;
    final origin = Env.apiBaseUrl;
    if (_mergeJournalOwner != owner || _mergeJournalOrigin != origin) {
      for (final watcher in _mergeWatchers.values) {
        watcher.cancel();
      }
      _mergeWatchers.clear();
      _pendingMerges.clear();
      _mergedAwayConversationIds.clear();
      _mergeJournalOwner = owner;
      _mergeJournalOrigin = origin;
    }
    bool current() =>
        generation == _sessionGeneration &&
        _isSignedIn() &&
        SharedPreferencesUtil().uid == owner &&
        Env.apiBaseUrl == origin;
    _pendingMerges[key] = (ids: List.of(ids), target: targetId);
    mergingConversationIds.addAll(ids);
    unawaited(_persistMergeWatches());
    late final ConversationMergeWatch watch;
    _mergeWatchers[key] = watch = ConversationMergeWatch(
      sourceIds: List.of(ids),
      targetId: targetId,
      fetch: _mergeConversationFetcher,
      isCurrent: current,
      interval: mergeProbeInterval,
      limit: mergeProbeLimit,
      recoveryInterval: mergeRecoveryInterval,
      onRecoveryRefresh: () async {
        if (current()) await _fetchNewConversations(restoreMergeWatches: false);
      },
      onCompleted: (merged) async {
        if (!current()) return;
        await onMergeCompleted(merged.id, ids, merged: merged);
      },
      onRefresh: (reason) async {
        if (!current()) return;
        if (reason == MergeRefreshReason.sourcesReleased) {
          await _restoreReleasedMergeSources(key, watch, current);
          if (!current() || _mergeWatchers[key] != watch) return;
        }
        _mergeWatchers.remove(key);
        mergingConversationIds.removeAll(ids);
        notifyListeners();
        // Do not immediately restore this expired watch through its own
        // refresh. A later resume/manual refresh can retry the saved journal.
        if (reason == MergeRefreshReason.sourcesGone) {
          // An older backend supplies no target ID. Even an empty or failed
          // list read must not resurrect sources whose point reads proved 404.
          await _queueConversationPersistence(() async {
            if (!current()) return;
            final cached = await _conversationCacheLoader();
            if (!current()) return;
            _conversationFetchRevision++;
            _searchRequestGeneration++;
            _mergedAwayConversationIds.addAll(ids);
            conversations.removeWhere((row) => ids.contains(row.id));
            searchedConversations.removeWhere((row) => ids.contains(row.id));
            processingConversations.removeWhere((row) => ids.contains(row.id));
            await SharedPreferencesUtil()
                .cacheConversations(cached.where((row) => !_mergedAwayConversationIds.contains(row.id)).toList());
          });
          if (!current()) return;
          final ok = await fetchConversations(restoreMergeWatches: false);
          if (ok && current()) {
            await _queueConversationPersistence(() async {
              if (!current()) return;
              _pendingMerges.remove(key);
              await _persistMergeWatches();
            });
          }
        } else {
          await _fetchNewConversations(restoreMergeWatches: false);
        }
      },
    );
  }

  /// A completion push and an authoritative probe share one list/cache commit.
  /// Resolve the target before changing anything; a late/failed read cannot
  /// remove rows or publish content for a replacement account.
  Future<void> onMergeCompleted(
    String mergedConversationId,
    List<String> removedConversationIds, {
    ServerConversation? merged,
  }) async {
    final generation = _sessionGeneration;
    final owner = SharedPreferencesUtil().uid;
    final origin = Env.apiBaseUrl;
    bool current() =>
        generation == _sessionGeneration &&
        _isSignedIn() &&
        SharedPreferencesUtil().uid == owner &&
        Env.apiBaseUrl == origin;
    final target = merged ?? (await _conversationLifecycleFetcher(mergedConversationId)).item;
    if (!current() ||
        target == null ||
        target.id != mergedConversationId ||
        target.status != ConversationStatus.completed ||
        target.isLocked) {
      return;
    }
    final removed = removedConversationIds.where((id) => id != mergedConversationId).toSet();
    await _queueConversationPersistence(() async {
      if (!current() || _mergedAwayConversationIds.contains(target.id)) return;
      final cached = await _conversationCacheLoader();
      if (!current()) return;
      final invalidatedRevision = _dropListRead();
      _searchRequestGeneration++;
      _mergedAwayConversationIds.addAll(removed);
      mergingConversationIds.removeAll({...removed, mergedConversationId});
      conversations.removeWhere((c) => removed.contains(c.id) || c.id == target.id);
      if (!_isHiddenByDelete(target.id) && _matchesActiveConversationFilters(target)) {
        conversations.insert(0, target);
      }
      searchedConversations.removeWhere((c) => removed.contains(c.id));
      processingConversations.removeWhere((c) => removed.contains(c.id) || c.id == target.id);
      final cacheRows = {
        for (final row in cached)
          if (!_mergedAwayConversationIds.contains(row.id)) row.id: row,
        target.id: target
      };
      await SharedPreferencesUtil().cacheConversations(cacheRows.values.toList());
      if (!current()) return;
      for (final key in _pendingMerges.keys.toList()) {
        if (_pendingMerges[key]!.ids.every(removed.contains)) {
          _mergeWatchers.remove(key)?.cancel();
          _pendingMerges.remove(key);
        }
      }
      await _persistMergeWatches();
      if (!current()) return;
      conversations.sort((a, b) => b.createdAt.compareTo(a.createdAt));
      isFetchingConversations = false;
      _isLoadingConversationSearch = false;
      setLoadingConversations(_isLoadingConversationList && _conversationLoadingRevision != invalidatedRevision);
      if (hasActiveSearch) {
        _groupSearchConvosByDateWithoutNotify();
      } else {
        _groupConversationsByDateWithoutNotify();
      }
      for (final id in removed) {
        SiriIntegration.current.queueDelete('conversation', id);
      }
      if (!_isHiddenByDelete(target.id)) SiriIntegration.current.queueUpsertConversations([target]);
      PlatformManager.instance.analytics.conversationMergeCompleted(mergedConversationId, removed.toList());
      notifyListeners();
    });
  }
}
