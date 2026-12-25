import 'dart:async';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:collection/collection.dart';
import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/action_items.dart' as api;
import 'package:omi/backend/http/api/task_suggestions.dart';
import 'package:omi/backend/http/api/task_projects.dart';
import 'package:omi/backend/http/api/review.dart' as review;
import 'package:omi/backend/schema/review.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/api_presentation.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/pages/action_items/services/action_item_export_service.dart';
import 'package:omi/pages/action_items/task_categorization.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/services/integrations/apple_reminders_service.dart';
import 'package:omi/services/integrations/automatic_apple_reminders_export.dart';
import 'package:omi/services/siri_integration.dart';
import 'package:omi/services/notifications/action_item_notification_handler.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_service.dart';
import 'package:omi/utils/analytics/product_telemetry.dart';
import 'package:omi/ui/feedback/omi_feedback.dart';
import 'package:omi/providers/task_suggestions_controller.dart';

typedef ActionItemsFetcher = Future<ActionItemsResponse?> Function({
  int limit,
  int offset,
  bool? completed,
  String? conversationId,
  DateTime? startDate,
  DateTime? endDate,
  DateTime? dueStartDate,
  DateTime? dueEndDate,
});

typedef DeleteActionItemRequest = Future<bool> Function(String id);
typedef BulkDeleteActionItemsRequest = Future<List<String>?> Function(List<String> ids);
typedef CreateActionItemRequest = Future<ActionItemWithMetadata?> Function({
  required String description,
  DateTime? dueAt,
  String? conversationId,
  bool completed,
  String? idempotencyKey,
  String? workstreamId,
});
typedef UpdateDueDateRequest = Future<ActionItemWithMetadata?> Function(String id, {DateTime? dueAt, bool clearDueAt});

typedef UpdateActionItemRequest = Future<ActionItemWithMetadata?> Function(String id,
    {String? description, bool? completed, DateTime? dueAt});

class ActionItemsProvider extends ChangeNotifier {
  ActionItemsProvider({
    ActionItemsFetcher? getActionItems,
    DeleteActionItemRequest? deleteActionItemRequest,
    UpdateActionItemRequest? updateActionItemRequest,
    BulkDeleteActionItemsRequest? bulkDeleteActionItemsRequest,
    CreateActionItemRequest? createActionItemRequest,
    UpdateDueDateRequest? updateDueDateRequest,
    api.ActionItemsApi? actionItemsApi,
    TaskSuggestionsApi? taskSuggestionsApi,
    TaskProjectsApi? projectsApi,
    AutomaticAppleRemindersExport? automaticAppleRemindersExport,
    Future<ExportResult> Function(ActionItemWithMetadata, TaskIntegrationApp)? exportActionItem,
    void Function(ActionItemWithMetadata item)? deleteLinkedReminder,
    TaskReminders? taskReminders,
    Future<bool> Function(List<Map<String, dynamic>> items)? batchUpdateRequest,
  })  : _batchUpdateRequest = batchUpdateRequest ?? api.batchUpdateActionItems,
        _deleteLinkedReminder = deleteLinkedReminder,
        _reminders = taskReminders ?? TaskReminders(),
        _getActionItems = getActionItems ?? api.tryGetActionItems,
        _deleteActionItemRequest = deleteActionItemRequest ?? api.deleteActionItem,
        _updateActionItemRequest = updateActionItemRequest ?? api.updateActionItem,
        _bulkDeleteActionItemsRequest = bulkDeleteActionItemsRequest ?? api.bulkDeleteActionItems,
        _createActionItemRequest = createActionItemRequest ?? api.createActionItem,
        _updateDueDateRequest = updateDueDateRequest ?? api.updateActionItem,
        _actionItemsApi = actionItemsApi,
        _projectsApi = projectsApi,
        _automaticAppleRemindersExport = automaticAppleRemindersExport ?? AutomaticAppleRemindersExport(),
        _exportActionItem = exportActionItem ?? ActionItemExportService.export {
    suggestions = taskSuggestionsApi == null
        ? null
        : TaskSuggestionsController(api: taskSuggestionsApi, onTaskSaved: receiveSavedTask);
    suggestions?.addListener(notifyListeners);
    unawaited(_preload());
  }

  late final TaskSuggestionsController? suggestions;

  /// Tests observe the linked Apple Reminder delete; production deletes it on Apple platforms.
  final void Function(ActionItemWithMetadata item)? _deleteLinkedReminder;

  final TaskReminders _reminders;
  final Future<bool> Function(List<Map<String, dynamic>> items) _batchUpdateRequest;
  final ActionItemsFetcher _getActionItems;
  final DeleteActionItemRequest _deleteActionItemRequest;
  final UpdateActionItemRequest _updateActionItemRequest;
  final BulkDeleteActionItemsRequest _bulkDeleteActionItemsRequest;
  final CreateActionItemRequest _createActionItemRequest;
  final UpdateDueDateRequest _updateDueDateRequest;
  final api.ActionItemsApi? _actionItemsApi;
  final AutomaticAppleRemindersExport _automaticAppleRemindersExport;
  final Future<ExportResult> Function(ActionItemWithMetadata, TaskIntegrationApp) _exportActionItem;
  ApiViewState<List<ActionItemWithMetadata>> _listViewState = const ApiViewState(phase: ApiViewPhase.data);
  Future<void>? _initialLoad;
  bool _initialLoadCompleted = false;
  Future<void>? _homeTodayLoad;
  bool _homeDayLoaded = false;
  List<ActionItemWithMetadata> _homeDayItems = [];

  TaskCategorizationList _actionItems = TaskCategorizationList();
  int _sessionGeneration = 0;
  int _taskWriteRevision = 0;
  int _taskEditRevision = 0;
  bool _disposed = false;
  // Only server-page identities advance pagination. Optimistic/point-read rows
  // may be visible (including after Undo) without occupying a loaded page slot.
  final Set<String> _loadedTaskPageIds = {};

  bool _isLoading = false;
  bool _isFetching = false;
  bool _hasMore = false;
  bool _loadedPageSetComplete = false;

  bool _includeCompleted = true;

  // UI filter: show completed tasks view
  bool _showCompletedView = false;
  bool _completedViewWasAutoRevealed = false;

  // Date range filter
  DateTime? _startDate;
  DateTime? _endDate;

  // Debounce mechanism for refresh
  Timer? _refreshDebounceTimer;
  DateTime? _lastRefreshTime;
  static const Duration _refreshCooldown = Duration(seconds: 30);

  // Debounced persistence for sort order and indent level
  final Map<String, int> _pendingSortUpdates = {};
  final Map<String, int> _pendingIndentUpdates = {};
  Timer? _sortDebounce;
  Timer? _indentDebounce;

  // Multi-selection state
  bool _isSelectionMode = false;
  Set<String> _selectedItems = {};
  int? _exportingGeneration;

  // IDs of action items that have been optimistically deleted but whose server
  // delete may still be in flight. Guarded against re-insertion by fetch/load.
  final Set<String> _pendingDeletionIds = {};

  // An omitted row does not acknowledge an outstanding delete. A later complete
  // read may retire suppression only after all older projection reads settle.
  // See docs/task-list-reconciliation.md for the shared deletion lifecycle.
  final Map<String, int> _deletionAcknowledgedAtRead = {};
  int _listReadOrdinal = 0;
  int _latestTaskListRead = 0;
  final Set<int> _activeListReads = {};

  // Single-task deletes waiting for their Undo toast to close (docs/ux-contract.md §4): hidden
  // from every list, not yet deleted on the server.
  final Map<String, ({ActionItemWithMetadata item, int index, int homeIndex})> _stagedDeletes = {};

  // Search state — lexical client-side filter over already-loaded items.
  // Backend vector search will replace the filter implementation behind
  // the same getters in a follow-up PR.
  String _searchQuery = '';

  // Getters
  List<ActionItemWithMetadata> get actionItems => _actionItems;
  ApiViewState<List<ActionItemWithMetadata>> get apiViewState => _listViewState;

  @visibleForTesting
  bool get usesTypedActionItemsApi => _actionItemsApi != null;
  bool get isLoading => _isLoading;
  bool get isFetching => _isFetching;

  /// The task list has loaded at least once (an empty list then really means none are open).
  bool get hasLoaded => _initialLoadCompleted;
  bool get hasMore => _hasMore;
  bool get includeCompleted => _includeCompleted;
  bool get showCompletedView => _showCompletedView;
  DateTime? get startDate => _startDate;
  DateTime? get endDate => _endDate;
  bool get hasActiveFilter => _startDate != null || _endDate != null;

  /// Home preview: due-window rows plus any first-page matches, so an empty
  /// due-window response cannot hide a task already on the global first page.
  List<ActionItemWithMetadata> todayPreviewTasks({DateTime? now, int limit = 3}) {
    final clock = now ?? DateTime.now();
    final byId = <String, ActionItemWithMetadata>{};
    for (final item in filterTodayTasks(_actionItems, now: clock)) {
      byId[item.id] = item;
    }
    if (_homeDayLoaded) {
      for (final item in filterTodayTasks(_homeDayItems, now: clock)) {
        byId[item.id] = item;
      }
    }
    return byId.values.take(limit).toList();
  }

  static List<ActionItemWithMetadata> filterTodayTasks(List<ActionItemWithMetadata> items, {required DateTime now}) {
    final startOfTomorrow = DateTime(now.year, now.month, now.day + 1);
    final sevenDaysAgo = now.subtract(const Duration(days: 7));
    return items.where((item) {
      if (item.completed) return false;
      if (item.dueAt == null) return false;
      if (item.dueAt!.isBefore(sevenDaysAgo)) return false;
      return item.dueAt!.isBefore(startOfTomorrow);
    }).toList();
  }

  // Selection getters
  bool get isSelectionMode => _isSelectionMode;
  Set<String> get selectedItems => _selectedItems;
  int get selectedCount => _selectedItems.length;
  bool get hasSelection => _selectedItems.isNotEmpty;

  // Search getters
  String get searchQuery => _searchQuery;
  bool get isSearching => _searchQuery.isNotEmpty;

  /// Items matching the active search query, or all items when no query is set.
  /// Lexical case-insensitive substring match on description.
  List<ActionItemWithMetadata> get filteredActionItems {
    if (_searchQuery.isEmpty) return _actionItems;
    final q = _searchQuery.toLowerCase();
    return _actionItems.where((i) => i.description.toLowerCase().contains(q)).toList();
  }

  // Group action items by completion status
  List<ActionItemWithMetadata> get incompleteItems => _actionItems.where((item) => item.completed == false).toList();

  int? get unresolvedTaskCount {
    if (!_loadedPageSetComplete || _hasMore || hasActiveFilter || _isLoading || _isFetching) return null;
    return _actionItems.where((item) => !item.completed).length;
  }

  List<ActionItemWithMetadata> get completedItems => _actionItems.where((item) => item.completed == true).toList();

  // New categorization with 3-day cutoff for tabs
  List<ActionItemWithMetadata> get todoItems {
    final now = DateTime.now();
    final threeDaysAgo = now.subtract(const Duration(days: 3));

    return _actionItems.where((item) {
      if (item.completed) return false;

      // Check if within 3 days based on due_at or created_at
      if (item.dueAt != null) {
        return item.dueAt!.isAfter(threeDaysAgo) || item.dueAt!.isAtSameMomentAs(threeDaysAgo);
      } else if (item.createdAt != null) {
        return item.createdAt!.isAfter(threeDaysAgo) || item.createdAt!.isAtSameMomentAs(threeDaysAgo);
      }

      // If no dates, include in To Do by default
      return true;
    }).toList();
  }

  List<ActionItemWithMetadata> get doneItems {
    return _actionItems.where((item) => item.completed == true).toList();
  }

  List<ActionItemWithMetadata> get snoozedItems {
    final now = DateTime.now();
    final threeDaysAgo = now.subtract(const Duration(days: 3));

    return _actionItems.where((item) {
      if (item.completed) return false;

      // Check if past 3 days based on due_at or created_at
      if (item.dueAt != null) {
        return item.dueAt!.isBefore(threeDaysAgo);
      } else if (item.createdAt != null) {
        return item.createdAt!.isBefore(threeDaysAgo);
      }

      // If no dates, don't include in snoozed
      return false;
    }).toList();
  }

  Future<void> _preload() async {
    final generation = _sessionGeneration;
    await ensureLoaded(showShimmer: true);
    if (generation != _sessionGeneration || _disposed) return;
    await _migrateCategoryOrderFromPrefs();
  }

  /// Shares the eager Home preload with the Tasks page's first visible load.
  Future<void> ensureLoaded({bool showShimmer = false}) {
    if (_initialLoadCompleted) return Future.value();

    final existingLoad = _initialLoad;
    if (existingLoad != null) return existingLoad;
    final generation = _sessionGeneration;
    final load = fetchActionItems(showShimmer: showShimmer).then((loaded) {
      if (generation == _sessionGeneration && loaded) _initialLoadCompleted = true;
    });
    _initialLoad = load.whenComplete(() {
      if (generation == _sessionGeneration) _initialLoad = null;
    });
    return _initialLoad!;
  }

  /// Home asks only for incomplete tasks due in the visible window, instead of
  /// paging the whole task history. Does not replace `_actionItems`.
  Future<void> ensureHomeTodayTasksLoaded({DateTime? now}) {
    final existing = _homeTodayLoad;
    if (existing != null) return existing;
    if (_homeDayLoaded) return Future.value();
    final generation = _sessionGeneration;
    final load = _fetchHomeTodayTasks(now: now ?? DateTime.now()).whenComplete(() {
      if (generation == _sessionGeneration) _homeTodayLoad = null;
    });
    _homeTodayLoad = load;
    return load;
  }

  Future<void> _fetchHomeTodayTasks({required DateTime now}) async {
    final generation = _sessionGeneration;
    final writeRevision = _taskWriteRevision;
    final readOrdinal = ++_listReadOrdinal;
    _activeListReads.add(readOrdinal);
    final startOfTomorrow = DateTime(now.year, now.month, now.day + 1);
    final sevenDaysAgo = now.subtract(const Duration(days: 7));
    try {
      final response = await _fetchActionItemsPage(
        limit: 100,
        offset: 0,
        completed: false,
        dueStartDate: sevenDaysAgo,
        dueEndDate: startOfTomorrow.subtract(const Duration(microseconds: 1)),
      );
      if (response != null && generation == _sessionGeneration && writeRevision == _taskWriteRevision) {
        _homeDayItems = _pendingDeletionIds.isEmpty
            ? List.of(response.actionItems)
            : response.actionItems.where((item) => !_pendingDeletionIds.contains(item.id)).toList();
        SiriIntegration.current.queueUpsertTasks(_homeDayItems);
        _homeDayLoaded = true;
      }
    } catch (e) {
      Logger.debug('Error fetching home today tasks: $e');
    } finally {
      _activeListReads.remove(readOrdinal);
    }
    notifyListeners();
  }

  /// One-time migration: convert SharedPreferences taskCategoryOrder to sort_order on items
  Future<void> _migrateCategoryOrderFromPrefs() async {
    final savedOrder = SharedPreferencesUtil().taskCategoryOrder;
    if (savedOrder.isEmpty) return;

    final Map<String, int> sortUpdates = {};
    for (final entry in savedOrder.entries) {
      final ids = entry.value;
      for (int i = 0; i < ids.length; i++) {
        sortUpdates[ids[i]] = (i + 1) * 1000;
      }
    }

    // [_flushSortUpdates] drops the saved order once the server has it.
    if (sortUpdates.isNotEmpty) batchUpdateSortOrders(sortUpdates);
  }

  void setLoading(bool value) {
    _isLoading = value;
    notifyListeners();
  }

  void setFetching(bool value) {
    _isFetching = value;
    notifyListeners();
  }

  static bool shouldAutoRevealCompleted(List<ActionItemWithMetadata> items) =>
      items.isNotEmpty && items.every((item) => item.completed);

  /// Shared list fetch. A typed outage returns null so Home today and
  /// load-more keep existing rows instead of looking like an empty account.
  Future<ActionItemsResponse?> _fetchActionItemsPage({
    required int limit,
    required int offset,
    bool? completed,
    String? conversationId,
    DateTime? startDate,
    DateTime? endDate,
    DateTime? dueStartDate,
    DateTime? dueEndDate,
    void Function(ApiResult<ActionItemsResponse> typed)? onTyped,
  }) async {
    final typedApi = _actionItemsApi;
    if (typedApi != null) {
      final typed = await typedApi.list(
        limit: limit,
        offset: offset,
        completed: completed,
        conversationId: conversationId,
        startDate: startDate,
        endDate: endDate,
        dueStartDate: dueStartDate,
        dueEndDate: dueEndDate,
      );
      onTyped?.call(typed);
      return switch (typed) {
        ApiSuccess(:final data) => data,
        ApiFailure() => null,
      };
    }
    return _getActionItems(
      limit: limit,
      offset: offset,
      completed: completed,
      conversationId: conversationId,
      startDate: startDate,
      endDate: endDate,
      dueStartDate: dueStartDate,
      dueEndDate: dueEndDate,
    );
  }

  Future<bool> fetchActionItems({bool showShimmer = false}) async {
    final generation = _sessionGeneration;
    final writeRevision = _taskWriteRevision;
    final editRevision = _taskEditRevision;
    final readOrdinal = ++_listReadOrdinal;
    _latestTaskListRead = readOrdinal;
    _activeListReads.add(readOrdinal);
    final query = (includeCompleted: _includeCompleted, startDate: _startDate, endDate: _endDate);
    bool ownsQuery() =>
        !_disposed &&
        generation == _sessionGeneration &&
        readOrdinal == _latestTaskListRead &&
        writeRevision == _taskWriteRevision &&
        query == (includeCompleted: _includeCompleted, startDate: _startDate, endDate: _endDate);
    var decodedPageIsComplete = true;
    var loaded = false;
    _isLoading = showShimmer || (!_initialLoadCompleted && _actionItems.isEmpty);
    _isFetching = !_isLoading;
    notifyListeners();

    try {
      final response = await _fetchActionItemsPage(
        limit: 100,
        offset: 0,
        completed: query.includeCompleted ? null : false,
        startDate: query.startDate,
        endDate: query.endDate,
        onTyped: (result) {
          if (!ownsQuery()) return;
          _projectTypedList(result);
          if (result case ApiSuccess(:final rejectedRows, :final truncated)) {
            decodedPageIsComplete = rejectedRows == 0 && !truncated;
          }
        },
      );
      if (response != null && ownsQuery()) {
        _loadedPageSetComplete = decodedPageIsComplete && !response.truncated && _pendingDeletionIds.isEmpty;
        await _applyFetchedActionItems(
          response,
          decodedPageIsComplete: decodedPageIsComplete,
          readOrdinal: readOrdinal,
        );
        loaded = true;
      }
    } catch (e) {
      Logger.debug('Error fetching action items: $e');
    } finally {
      _activeListReads.remove(readOrdinal);
      if (!_disposed && generation == _sessionGeneration && readOrdinal == _latestTaskListRead) {
        _isLoading = false;
        _isFetching = false;
        notifyListeners();
      }
    }

    // A point-read receipt can invalidate the first snapshot before the Tasks
    // page opens. Retry that initial read so existing tasks are not stranded
    // behind the single acknowledged row. Outages do not cause retry loops.
    // An edit discards any snapshot, and the refresh it dropped is still owed.
    if (!_disposed &&
        generation == _sessionGeneration &&
        readOrdinal == _latestTaskListRead &&
        writeRevision != _taskWriteRevision &&
        (!_initialLoadCompleted || editRevision != _taskEditRevision)) {
      return fetchActionItems(showShimmer: showShimmer);
    }
    return loaded;
  }

  void _projectTypedList(ApiResult<ActionItemsResponse> result) {
    _listViewState = presentApiResult(
      switch (result) {
        ApiSuccess(:final data, :final rejectedRows) => ApiSuccess(data.actionItems, rejectedRows: rejectedRows),
        ApiFailure(:final problem) => ApiFailure<List<ActionItemWithMetadata>>(problem),
      },
      previous: _actionItems.isNotEmpty ? _actionItems : null,
      isEmpty: (rows) => rows.isEmpty,
      fallback: recordFallback,
    );
  }

  Future<void> _applyFetchedActionItems(
    ActionItemsResponse response, {
    required bool decodedPageIsComplete,
    required int readOrdinal,
  }) async {
    _loadMoreFailed = false; // a fresh first page restarts pagination (T1)
    // Snapshot server IDs before filtering so tombstone retirement is
    // based on the full server response, not the filtered subset.
    final serverIds = response.actionItems.map((e) => e.id).toSet();
    // Filter into a new list rather than mutating response.actionItems
    // in-place: the response list may be unmodifiable, and aliasing it
    // would cause removeWhere to throw in deleteActionItem/deleteSelectedItems
    // and retire tombstones prematurely.
    _actionItems = TaskCategorizationList(response.actionItems.where((item) => !_pendingDeletionIds.contains(item.id)));
    _reapplyUnsavedOrder();
    _loadedTaskPageIds
      ..clear()
      ..addAll(serverIds);
    _initialLoadCompleted = true;
    // Only a read started after acknowledgement can confirm absence. Keep the
    // tombstone while older Tasks, pagination or Home reads could still apply.
    if (_pendingDeletionIds.isNotEmpty &&
        !response.hasMore &&
        !hasActiveFilter &&
        _includeCompleted &&
        decodedPageIsComplete &&
        !response.truncated &&
        !_activeListReads.any((ordinal) => ordinal < readOrdinal)) {
      _pendingDeletionIds.removeWhere((id) {
        final acknowledgedAt = _deletionAcknowledgedAtRead[id];
        if (_stagedDeletes.containsKey(id) ||
            acknowledgedAt == null ||
            readOrdinal <= acknowledgedAt ||
            serverIds.contains(id)) {
          return false;
        }
        _deletionAcknowledgedAtRead.remove(id);
        return true;
      });
    }
    _hasMore = response.hasMore;
    // A rejected wire row or a staged delete is still present on the server.
    // Neither can be interpreted as an authoritative absence in Spotlight.
    if (!_hasMore && !hasActiveFilter && _loadedPageSetComplete && !response.truncated && _pendingDeletionIds.isEmpty) {
      SiriIntegration.current.queueReconcileTasks(_actionItems, includeCompleted: _includeCompleted);
    } else {
      SiriIntegration.current.queueUpsertTasks(_actionItems);
    }

    _reminders.sync(_actionItems);
    _revealNewIncompleteTasks();
    if (!_showCompletedView && shouldAutoRevealCompleted(_actionItems)) {
      _showCompletedView = true;
      _completedViewWasAutoRevealed = true;
    }
  }

  void _revealNewIncompleteTasks() {
    if (_completedViewWasAutoRevealed && _actionItems.any((item) => !item.completed)) {
      _showCompletedView = false;
      _completedViewWasAutoRevealed = false;
    }
  }

  /// The last load-more got no answer: the list shows a notice with Try Again at its end instead of
  /// just ending (T1), and scrolling does not retry it on its own.
  bool _loadMoreFailed = false;
  bool get loadMoreFailed => _loadMoreFailed;

  Future<void> loadMoreActionItems() async {
    if (_isLoading || _isFetching || !_hasMore) return;
    _loadMoreFailed = false;
    final generation = _sessionGeneration;
    final queryOwner = _latestTaskListRead;
    final writeRevision = _taskWriteRevision;
    final readOrdinal = ++_listReadOrdinal;
    _activeListReads.add(readOrdinal);

    setFetching(true);

    try {
      var decodedPageIsComplete = true;
      final response = await _fetchActionItemsPage(
        limit: 50,
        offset: _actionItems.where((item) => _loadedTaskPageIds.contains(item.id)).length,
        completed: _includeCompleted ? null : false,
        startDate: _startDate,
        endDate: _endDate,
        onTyped: (result) {
          if (result case ApiSuccess(:final rejectedRows, :final truncated)) {
            decodedPageIsComplete = rejectedRows == 0 && !truncated;
          }
        },
      );

      if (response == null && generation == _sessionGeneration && queryOwner == _latestTaskListRead) {
        _loadMoreFailed = true;
      }
      if (response != null &&
          generation == _sessionGeneration &&
          writeRevision == _taskWriteRevision &&
          queryOwner == _latestTaskListRead) {
        _loadedTaskPageIds.addAll(response.actionItems.map((item) => item.id));
        _loadedPageSetComplete =
            _loadedPageSetComplete && decodedPageIsComplete && !response.truncated && _pendingDeletionIds.isEmpty;
        // An optimistic delete shortens the visible list before the server removes the row.
        // Its length can therefore request an overlapping page; keep each server ID once.
        final seenIds = _actionItems.map((item) => item.id).toSet();
        final filtered = response.actionItems
            .where((item) => !_pendingDeletionIds.contains(item.id) && seenIds.add(item.id))
            .toList();
        _actionItems.addAll(filtered);
        _reminders.sync(filtered);
        _revealNewIncompleteTasks();
        _hasMore = response.hasMore;
        if (!_hasMore &&
            !hasActiveFilter &&
            _loadedPageSetComplete &&
            !response.truncated &&
            _pendingDeletionIds.isEmpty) {
          SiriIntegration.current.queueReconcileTasks(_actionItems, includeCompleted: _includeCompleted);
        } else {
          SiriIntegration.current.queueUpsertTasks(filtered);
        }
      }
    } catch (e) {
      Logger.debug('Error loading more action items: $e');
      if (generation == _sessionGeneration && queryOwner == _latestTaskListRead) _loadMoreFailed = true;
    } finally {
      _activeListReads.remove(readOrdinal);
      if (generation == _sessionGeneration && queryOwner == _latestTaskListRead) setFetching(false);
    }
  }

  /// Called when an edit starts and when the server has it: a list read from before must not undo it.
  void _noteTaskEdit() {
    _taskWriteRevision++;
    _taskEditRevision++;
  }

  /// Returns whether the change reached the server; the caller decides what to tell the user.
  Future<bool> updateActionItemState(ActionItemWithMetadata item, bool newState) async {
    final generation = _sessionGeneration;
    final attempt = ProductTelemetry.instance.start(
      ProductJourney.taskMutation,
      surface: ProductSurface.tasks,
      objectId: RecordReference.fromId(item.id),
    );
    _noteTaskEdit();
    try {
      final itemInList = _findAndUpdateItemState(item.id, newState);
      if (itemInList != null) {
        notifyListeners();
      }

      final success = await _updateActionItemRequest(item.id, completed: newState);
      if (generation != _sessionGeneration) {
        attempt.complete(ProductOutcome.cancelled);
        return false;
      }

      if (success == null) {
        _findAndUpdateItemState(item.id, !newState);
        notifyListeners();
        Logger.debug('Failed to update action item state on server');
        attempt.complete(ProductOutcome.failure, failure: ProductFailure.server);
        return false;
      }
      _noteTaskEdit();
      // A read that began during the request can have shown the old state again.
      if (_findAndUpdateItemState(item.id, newState) != null) notifyListeners();
      SiriIntegration.current.queueUpsertTasks([success]);
      _reminders.sync([success]);
      _pushUpdateToAppleReminder(item, completed: newState);
      attempt.complete(ProductOutcome.success);
      if (newState) {
        unawaited(SiriIntegration.current.donateUiAction('task', item.id));
        ProductTelemetry.instance.value(
          ProductValue.taskCompleted,
          surface: ProductSurface.tasks,
          objectId: RecordReference.fromId(item.id),
        );
      }
      return true;
    } catch (e) {
      if (generation != _sessionGeneration) {
        attempt.complete(ProductOutcome.cancelled);
        return false;
      }
      _findAndUpdateItemState(item.id, !newState);
      notifyListeners();
      Logger.debug('Error updating action item state: $e');
      attempt.complete(ProductOutcome.failure, failure: ProductFailure.network);
      return false;
    }
  }

  /// Update a task linked from a conversation, even when it is outside the current task page.
  Future<bool> updateActionItemStateById(String id, bool newState) async {
    ActionItemWithMetadata? item;
    for (final candidate in _actionItems) {
      if (candidate.id == id) {
        item = candidate;
        break;
      }
    }
    if (item == null && _actionItemsApi != null) {
      final result = await _actionItemsApi!.getById(id);
      if (result is ApiSuccess<ActionItemWithMetadata>) item = result.data;
    }
    return item == null ? false : await updateActionItemState(item, newState);
  }

  Future<ActionItemWithMetadata?> getActionItemById(String id) async {
    for (final item in _actionItems) {
      if (item.id == id) return item;
    }
    final apiClient = _actionItemsApi;
    if (apiClient == null) return null;
    final result = await apiClient.getById(id);
    return result is ApiSuccess<ActionItemWithMetadata> ? result.data : null;
  }

  /// Returns whether the change reached the server; the caller decides what to tell the user.
  Future<bool> updateActionItemDescription(ActionItemWithMetadata item, String newDescription) async {
    final generation = _sessionGeneration;
    _noteTaskEdit();
    try {
      final itemInList = _findAndUpdateItemDescription(item.id, newDescription);
      if (itemInList != null) {
        notifyListeners();
      }

      final updatedItem = await _updateActionItemRequest(item.id, description: newDescription);
      if (generation != _sessionGeneration) return false;

      if (updatedItem == null) {
        // Revert on failure
        _findAndUpdateItemDescription(item.id, item.description);
        notifyListeners();
        Logger.debug('Failed to update action item description on server');
        return false;
      }
      _noteTaskEdit();
      // Update the local item with server response
      final index = _actionItems.indexWhere((i) => i.id == item.id);
      if (index != -1) {
        _actionItems[index] = updatedItem;
        notifyListeners();
      }
      SiriIntegration.current.queueUpsertTasks([updatedItem]);
      _reminders.sync([updatedItem]);
      _pushUpdateToAppleReminder(item, title: newDescription);
      return true;
    } catch (e) {
      if (generation != _sessionGeneration) return false;
      _findAndUpdateItemDescription(item.id, item.description);
      notifyListeners();
      Logger.debug('Error updating action item description: $e');
      return false;
    }
  }

  /// Returns whether the change reached the server; the caller decides what to tell the user.
  Future<bool> updateActionItemDueDate(ActionItemWithMetadata item, DateTime? dueDate) async {
    final generation = _sessionGeneration;
    _noteTaskEdit();
    // Optimistic update: update locally first for instant UI feedback
    final index = _actionItems.indexWhere((i) => i.id == item.id);
    ActionItemWithMetadata? originalItem;
    if (index != -1) {
      originalItem = _actionItems[index];
      _actionItems[index] = ActionItemWithMetadata(
        id: originalItem.id,
        description: originalItem.description,
        completed: originalItem.completed,
        createdAt: originalItem.createdAt,
        updatedAt: originalItem.updatedAt,
        dueAt: dueDate,
        completedAt: originalItem.completedAt,
        conversationId: originalItem.conversationId,
        isLocked: originalItem.isLocked,
        exported: originalItem.exported,
        exportDate: originalItem.exportDate,
        exportPlatform: originalItem.exportPlatform,
        sortOrder: originalItem.sortOrder,
        indentLevel: originalItem.indentLevel,
      );
      notifyListeners();
    }

    try {
      final updatedItem = await _updateDueDateRequest(item.id, dueAt: dueDate, clearDueAt: dueDate == null);
      if (generation != _sessionGeneration) return false;

      if (updatedItem != null) {
        _noteTaskEdit();
        final idx = _actionItems.indexWhere((i) => i.id == item.id);
        if (idx != -1) {
          _actionItems[idx] = updatedItem;
          notifyListeners();
        }
        SiriIntegration.current.queueUpsertTasks([updatedItem]);
        _reminders.sync([updatedItem]);
        _pushUpdateToAppleReminder(item, dueDate: dueDate, clearDueDate: dueDate == null);
        return true;
      } else {
        // Revert on failure — re-find index in case list changed during await
        if (originalItem != null) {
          final revertIdx = _actionItems.indexWhere((i) => i.id == item.id);
          if (revertIdx != -1) {
            _actionItems[revertIdx] = originalItem;
            notifyListeners();
          }
        }
        Logger.debug('Failed to update action item due date on server');
        return false;
      }
    } catch (e) {
      if (generation != _sessionGeneration) return false;
      // Revert on error — re-find index in case list changed during await
      if (originalItem != null) {
        final revertIdx = _actionItems.indexWhere((i) => i.id == item.id);
        if (revertIdx != -1) {
          _actionItems[revertIdx] = originalItem;
          notifyListeners();
        }
      }
      Logger.debug('Error updating action item due date: $e');
      return false;
    }
  }

  Future<int> clearTodayDeadlinesForIncompleteTasks() async {
    final generation = _sessionGeneration;
    final now = DateTime.now();
    final startOfTomorrow = DateTime(now.year, now.month, now.day + 1);

    final itemsToClear = _actionItems.where((item) {
      final dueAt = item.dueAt;
      if (item.completed || dueAt == null) return false;
      // Keep clean behavior aligned with the tasks listed under "Today" in UI.
      return dueAt.isBefore(startOfTomorrow);
    }).toList();

    if (itemsToClear.isEmpty) return 0;

    final originalItemsById = <String, ActionItemWithMetadata>{};
    for (final item in itemsToClear) {
      final index = _actionItems.indexWhere((i) => i.id == item.id);
      if (index != -1) {
        originalItemsById[item.id] = _actionItems[index];
        _actionItems[index] = _actionItems[index].copyWith(dueAt: null);
      }
    }
    notifyListeners();

    int successCount = 0;
    for (final item in itemsToClear) {
      try {
        final updatedItem = await _updateDueDateRequest(item.id, clearDueAt: true);
        if (generation != _sessionGeneration) return successCount;

        final index = _actionItems.indexWhere((i) => i.id == item.id);
        if (updatedItem != null) {
          if (index != -1) {
            _actionItems[index] = updatedItem;
          }
          SiriIntegration.current.queueUpsertTasks([updatedItem]);
          _reminders.sync([updatedItem]);
          successCount++;
        } else if (index != -1) {
          final originalItem = originalItemsById[item.id];
          if (originalItem != null) {
            _actionItems[index] = originalItem;
          }
        }
      } catch (e) {
        if (generation != _sessionGeneration) return successCount;
        final index = _actionItems.indexWhere((i) => i.id == item.id);
        if (index != -1) {
          final originalItem = originalItemsById[item.id];
          if (originalItem != null) {
            _actionItems[index] = originalItem;
          }
        }
        Logger.debug('Error clearing today deadline for item ${item.id}: $e');
      }
    }

    notifyListeners();
    return successCount;
  }

  Future<bool> deleteActionItem(ActionItemWithMetadata item) async {
    final generation = _sessionGeneration;

    // Track as pending-deletion so any background refresh doesn't re-insert it
    // while the server delete is in flight.
    _pendingDeletionIds.add(item.id);

    // Remove immediately to prevent dismissed Dismissible from being rebuilt
    final index = _actionItems.indexWhere((actionItem) => actionItem.id == item.id);
    _actionItems.removeWhere((actionItem) => actionItem.id == item.id);
    notifyListeners();

    try {
      final success = await _deleteActionItemRequest(item.id);
      if (generation != _sessionGeneration) return false;

      if (!success) {
        Logger.debug('Failed to delete action item on server');
        // On failure, remove from pending set so a future reload can re-fetch it
        _pendingDeletionIds.remove(item.id);
        _restoreDeletedItem(item, index);
      } else {
        // The linked Apple Reminder goes only once the server confirmed (T4): a failed delete
        // brings the task back, and its Reminder must still be there.
        _deleteAppleReminderIfLinked(item);
        _reminders.cancel(item.id);
        _deletionAcknowledgedAtRead[item.id] = _listReadOrdinal;
        SiriIntegration.current.queueDelete('task', item.id);
      }
      // On success, the tombstone is intentionally retained: a refresh that
      // started before the server processed the deletion may still return the
      // deleted item. It is cleaned up lazily in fetchActionItems() once the
      // server confirms the item is gone.
      return success;
    } catch (e) {
      if (generation != _sessionGeneration) return false;
      Logger.debug('Error deleting action item: $e');
      // On error, remove from pending set so a future reload can re-fetch it
      _pendingDeletionIds.remove(item.id);
      _restoreDeletedItem(item, index);
      return false;
    }
  }

  /// Hides [item] from the Tasks list and Home at once and holds its server delete until
  /// [commitStagedDelete]; [undoStagedDelete] puts it back where it was. Every single-task delete
  /// goes through this so it can offer Undo (D5) — see `deleteTaskWithUndo`.
  void stageDeleteActionItem(ActionItemWithMetadata item) {
    if (_stagedDeletes.containsKey(item.id)) return;
    _pendingDeletionIds.add(item.id);
    final index = _actionItems.indexWhere((i) => i.id == item.id);
    final homeIndex = _homeDayItems.indexWhere((i) => i.id == item.id);
    _actionItems.removeWhere((i) => i.id == item.id);
    _homeDayItems.removeWhere((i) => i.id == item.id);
    _selectedItems.remove(item.id);
    _stagedDeletes[item.id] = (item: item, index: index, homeIndex: homeIndex);
    notifyListeners();
  }

  /// Restores a task hidden by [stageDeleteActionItem]. False when it was not staged (already
  /// committed or restored).
  Future<bool> undoStagedDelete(String id) async {
    final staged = _stagedDeletes.remove(id);
    if (staged == null) return false;
    _pendingDeletionIds.remove(id);
    if (!_actionItems.any((i) => i.id == id)) {
      _actionItems.insert((staged.index == -1 ? 0 : staged.index).clamp(0, _actionItems.length), staged.item);
    }
    if (staged.homeIndex != -1 && !_homeDayItems.any((i) => i.id == id)) {
      _homeDayItems.insert(staged.homeIndex.clamp(0, _homeDayItems.length), staged.item);
    }
    _revealNewIncompleteTasks();
    notifyListeners();
    SiriIntegration.current.queueUpsertTasks([staged.item], restoreDeleted: true);
    return true;
  }

  /// Deletes a task hidden by [stageDeleteActionItem] on the server. On failure the task comes
  /// back where it was. False when it was not staged.
  Future<bool> commitStagedDelete(String id) async {
    final generation = _sessionGeneration;
    final staged = _stagedDeletes.remove(id);
    if (staged == null) return false;
    var success = false;
    try {
      success = await _deleteActionItemRequest(id);
    } catch (e) {
      Logger.debug('Error deleting action item: $e');
    }
    if (generation != _sessionGeneration) return false;
    if (!success) {
      _pendingDeletionIds.remove(id);
      _restoreDeletedItem(staged.item, staged.index);
      if (staged.homeIndex != -1 && !_homeDayItems.any((i) => i.id == id)) {
        _homeDayItems.insert(staged.homeIndex.clamp(0, _homeDayItems.length), staged.item);
        notifyListeners();
      }
    } else {
      _deleteAppleReminderIfLinked(staged.item);
      _reminders.cancel(id);
      _deletionAcknowledgedAtRead[id] = _listReadOrdinal;
      SiriIntegration.current.queueDelete('task', id);
    }
    return success;
  }

  @visibleForTesting
  bool isDeleteStaged(String id) => _stagedDeletes.containsKey(id);

  void _restoreDeletedItem(ActionItemWithMetadata item, int index) {
    if (index == -1 || _actionItems.any((actionItem) => actionItem.id == item.id)) return;
    _actionItems.insert(index.clamp(0, _actionItems.length), item);
    _revealNewIncompleteTasks();
    notifyListeners();
  }

  final TaskProjectsApi? _projectsApi;
  TaskProjectsApi get projectsApi => _projectsApi ?? TaskProjectsApi();
  Map<String, EntityRef> _projects = const {};
  Map<String, EntityRef> get projects => _projects;
  List<EntityRef> orderedProjects = const [];
  set projects(Map<String, EntityRef> next) {
    _projects = next;
    orderedProjects = next.values.toList()..sort((a, b) => a.name.toLowerCase().compareTo(b.name.toLowerCase()));
  }

  // The project index contains names only. Preserve statuses learned from a
  // detail read across reopenings without issuing a request per list row.
  final Set<String> archivedProjects = {};
  bool get projectsLoading => _projectLoad != null;
  bool projectsFailed = false;
  int _projectRead = 0;
  Future<void>? _projectLoad;
  bool Function() projectSession() {
    final generation = _sessionGeneration;
    return () => !_disposed && generation == _sessionGeneration;
  }

  /// A task-origin intent can return a preexisting project. Verify its title
  /// before reporting that the requested project was created.
  Future<String?> createProjectForTask(String taskId, String title, bool Function() current) async {
    if (!current()) return null;
    try {
      final response = await projectsApi.create(taskId, title, current);
      if (response is! ApiSuccess<String> || !current()) return null;
      final id = response.data;
      await receiveSavedTask(taskId);
      if (!current()) return null;
      await loadProjects();
      return current() && !projectsFailed && projects[id]?.name == title ? id : null;
    } catch (_) {
      // The task is saved independently and must never be resubmitted.
      return null;
    }
  }

  Future<void> loadProjects() => _projectLoad ??= _loadProjects();
  Future<void> _loadProjects() async {
    final read = ++_projectRead;
    try {
      final result = await review.getProjectEntities(send: projectsApi.send);
      if (_disposed || read != _projectRead) return;
      projectsFailed = result is! ApiSuccess<List<EntityRef>>;
      if (result case ApiSuccess(:final data)) {
        projects = {for (final project in data) project.entityId: project};
      }
      notifyListeners();
    } catch (e) {
      // An unclassified throw must surface as a retryable failure, never a forever spinner.
      Logger.debug('Failed to load projects: $e');
      if (_disposed || read != _projectRead) return;
      projectsFailed = true;
      notifyListeners();
    } finally {
      // Only the current read owns the single-flight slot; a failed one must release it.
      if (read == _projectRead) _projectLoad = null;
    }
  }

  void recordProject(ProjectDetail detail) {
    if (detail.status == 'archived') {
      archivedProjects.add(detail.ref.entityId);
    } else {
      archivedProjects.remove(detail.ref.entityId);
    }
    _projectRead++;
    _projectLoad = null;
    projects = {...projects, detail.ref.entityId: detail.ref};
    notifyListeners();
  }

  Future<bool> undoAutomaticProject(ActionItemWithMetadata task, {required bool Function() current}) async {
    bool unchanged() => current() && _actionItems.any((t) => t.id == task.id && t.workstreamId == task.workstreamId);
    if (!unchanged() || task.workstreamId == null) return false;
    final remote = await _actionItemsApi?.getById(task.id);
    if (!unchanged() ||
        remote is! ApiSuccess<ActionItemWithMetadata> ||
        remote.data.id != task.id ||
        remote.data.workstreamId != task.workstreamId) {
      return false;
    }
    return moveToProject(task.id, null, current: unchanged);
  }

  Future<bool> moveToProject(String id, String? projectId, {required bool Function() current}) async {
    if (!current()) return false;
    final result = await _actionItemsApi?.moveProject(id, projectId, current);
    if (!current() || result is! ApiSuccess<ActionItemWithMetadata>) return false;
    final saved = result.data;
    if (saved.id != id || saved.workstreamId != projectId) return false;
    _taskWriteRevision++;
    for (final list in [_actionItems, _homeDayItems]) {
      final index = list.indexWhere((item) => item.id == id);
      if (index >= 0) list[index] = list[index].copyWith(workstreamId: projectId);
    }
    notifyListeners();
    return true;
  }

  Future<ActionItemWithMetadata?> createActionItem({
    required String description,
    DateTime? dueAt,
    String? conversationId,
    bool completed = false,
    String? idempotencyKey,
    String? workstreamId,
  }) async {
    final generation = _sessionGeneration;
    final optimisticItem = ActionItemWithMetadata(
      id: 'temp_${DateTime.now().millisecondsSinceEpoch}',
      description: description,
      completed: completed,
      dueAt: dueAt,
      createdAt: DateTime.now(),
      updatedAt: DateTime.now(),
      conversationId: conversationId,
    );

    _actionItems.insert(0, optimisticItem);
    notifyListeners();

    try {
      final newItem = await _createActionItemRequest(
        description: description,
        dueAt: dueAt,
        conversationId: conversationId,
        completed: completed,
        idempotencyKey: idempotencyKey,
        workstreamId: workstreamId,
      );
      if (generation != _sessionGeneration) return null;

      if (newItem != null) {
        _actionItems.removeWhere((item) => item.id == optimisticItem.id);
        _receiveCanonicalTask(newItem);
        unawaited(() async {
          final exported = await _automaticAppleRemindersExport.export(newItem,
              canContinue: () => !_disposed && generation == _sessionGeneration);
          if (exported && !_disposed && generation == _sessionGeneration) {
            PlatformManager.instance.analytics.appleReminderDirectSync(actionItemId: newItem.id);
          }
        }());
        return newItem;
      } else {
        _actionItems.removeWhere((item) => item.id == optimisticItem.id);
        notifyListeners();
        Logger.debug('Failed to create action item on server');
        return null;
      }
    } catch (e) {
      if (generation != _sessionGeneration) return null;
      _actionItems.removeWhere((item) => item.id == optimisticItem.id);
      notifyListeners();
      Logger.debug('Error creating action item: $e');
      return null;
    }
  }

  /// Read the acknowledged identity, independently of the filtered/cached list.
  /// An old list response cannot overwrite this newer canonical write.
  Future<bool> receiveSavedTask(String id) async {
    final generation = _sessionGeneration;
    final typedApi = _actionItemsApi;
    if (typedApi == null || _disposed) return false;
    final result = await typedApi.getById(id);
    if (_disposed || generation != _sessionGeneration) return false;
    if (result case ApiSuccess(:final data)) {
      if (data.id != id) return false;
      _receiveCanonicalTask(data);
      return true;
    }
    return false;
  }

  void _receiveCanonicalTask(ActionItemWithMetadata item) {
    _taskWriteRevision++;
    if (_pendingDeletionIds.contains(item.id)) return;
    // An explicit Add Task gesture should reveal its new incomplete task,
    // including when the reader was previously browsing Completed.
    if (!item.completed) {
      _showCompletedView = false;
      _completedViewWasAutoRevealed = false;
    }
    final index = _actionItems.indexWhere((existing) => existing.id == item.id);
    if (index < 0) {
      _actionItems.insert(0, item);
    } else {
      _actionItems[index] = item;
    }
    _homeDayItems.removeWhere((existing) => existing.id == item.id);
    if (filterTodayTasks([item], now: DateTime.now()).isNotEmpty) _homeDayItems.insert(0, item);
    _listViewState = ApiViewState(phase: ApiViewPhase.data, data: _actionItems);
    SiriIntegration.current.queueUpsertTasks([item]);
    _reminders.sync([item]);
    notifyListeners();
  }

  /// Push a field update to the linked Apple Reminder immediately.
  void _pushUpdateToAppleReminder(ActionItemWithMetadata item,
      {bool? completed, String? title, DateTime? dueDate, bool clearDueDate = false}) {
    if (!PlatformService.isApple) return;
    if (item.appleReminderId == null || item.appleReminderId!.isEmpty) return;

    AppleRemindersService().updateReminderById(
      item.appleReminderId!,
      completed: completed,
      title: title,
      dueDate: dueDate,
      clearDueDate: clearDueDate,
    );
  }

  /// Delete the linked Apple Reminder when action item is deleted.
  void _deleteAppleReminderIfLinked(ActionItemWithMetadata item) {
    if (_deleteLinkedReminder case final delete?) return delete(item);
    if (!PlatformService.isApple) return;
    if (item.appleReminderId == null || item.appleReminderId!.isEmpty) return;

    AppleRemindersService().deleteReminderById(item.appleReminderId!);
    PlatformManager.instance.analytics.appleReminderDeleted(actionItemId: item.id);
  }

  // Sort order and indent level persistence

  void _updateItemInPlace(String id, {int? sortOrder, int? indentLevel}) {
    final index = _actionItems.indexWhere((item) => item.id == id);
    if (index != -1) {
      _actionItems[index] = _actionItems[index].copyWith(sortOrder: sortOrder, indentLevel: indentLevel);
    }
  }

  void updateItemSortOrder(String id, int sortOrder) {
    _updateItemInPlace(id, sortOrder: sortOrder);
    _pendingSortUpdates[id] = sortOrder;
    notifyListeners();
    _sortDebounce?.cancel();
    _sortDebounce = Timer(const Duration(milliseconds: 500), _flushSortUpdates);
  }

  void updateItemIndentLevel(String id, int indentLevel) {
    _updateItemInPlace(id, indentLevel: indentLevel);
    _pendingIndentUpdates[id] = indentLevel;
    notifyListeners();
    _indentDebounce?.cancel();
    _indentDebounce = Timer(const Duration(milliseconds: 500), _flushIndentUpdates);
  }

  void batchUpdateSortOrders(Map<String, int> updates) {
    for (final entry in updates.entries) {
      _updateItemInPlace(entry.key, sortOrder: entry.value);
      _pendingSortUpdates[entry.key] = entry.value;
    }
    notifyListeners();
    _sortDebounce?.cancel();
    _sortDebounce = Timer(const Duration(milliseconds: 500), _flushSortUpdates);
  }

  Future<void> _flushSortUpdates() async {
    final generation = _sessionGeneration;
    await _flushOrder(_pendingSortUpdates, 'sort_order');
    if (generation == _sessionGeneration &&
        _pendingSortUpdates.isEmpty &&
        SharedPreferencesUtil().taskCategoryOrder.isNotEmpty) {
      SharedPreferencesUtil().taskCategoryOrder = {};
    }
  }

  Future<void> _flushIndentUpdates() => _flushOrder(_pendingIndentUpdates, 'indent_level');

  /// The server refuses a larger batch.
  static const _orderBatchSize = 500;

  /// Sends [pending]. Rows the server did not take go back, unless the person moved them again, and
  /// [_reapplyUnsavedOrder] sends them after the next list read.
  Future<void> _flushOrder(Map<String, int> pending, String field) async {
    final generation = _sessionGeneration;
    final updates = pending.entries.toList();
    pending.clear();
    for (final rows in updates.slices(_orderBatchSize)) {
      final saved = await _batchUpdateRequest([
        for (final row in rows) {'id': row.key, field: row.value}
      ]);
      if (generation != _sessionGeneration) return;
      if (saved) continue;
      for (final row in rows) {
        pending.putIfAbsent(row.key, () => row.value);
      }
    }
  }

  /// The order the person last left, over a list read that does not have it yet.
  void _reapplyUnsavedOrder() {
    _pendingSortUpdates.forEach((id, order) => _updateItemInPlace(id, sortOrder: order));
    _pendingIndentUpdates.forEach((id, level) => _updateItemInPlace(id, indentLevel: level));
    if (_pendingSortUpdates.isNotEmpty && _sortDebounce?.isActive != true) unawaited(_flushSortUpdates());
    if (_pendingIndentUpdates.isNotEmpty && _indentDebounce?.isActive != true) unawaited(_flushIndentUpdates());
  }

  ActionItemWithMetadata? _findAndUpdateItemState(String itemId, bool newState) {
    ActionItemWithMetadata? updated;
    final mainIndex = _actionItems.indexWhere((item) => item.id == itemId);
    if (mainIndex != -1) {
      _actionItems[mainIndex] = _actionItems[mainIndex].copyWith(completed: newState);
      updated = _actionItems[mainIndex];
    }
    final homeIndex = _homeDayItems.indexWhere((item) => item.id == itemId);
    if (homeIndex != -1) {
      _homeDayItems[homeIndex] = _homeDayItems[homeIndex].copyWith(completed: newState);
      updated ??= _homeDayItems[homeIndex];
    }
    return updated;
  }

  ActionItemWithMetadata? _findAndUpdateItemDescription(String itemId, String newDescription) {
    final mainIndex = _actionItems.indexWhere((item) => item.id == itemId);
    if (mainIndex != -1) {
      _actionItems[mainIndex] = _actionItems[mainIndex].copyWith(description: newDescription);
      return _actionItems[mainIndex];
    }

    return null;
  }

  void toggleCompletedActionItems() {
    _includeCompleted = !_includeCompleted;
    _resetTaskQueryPages();
    fetchActionItems(showShimmer: true);
    // TODO: Add analytics for completed action items toggle
  }

  void toggleShowCompletedView() {
    _showCompletedView = !_showCompletedView;
    _completedViewWasAutoRevealed = false;
    notifyListeners();
  }

  void setDateRangeFilter(DateTime? startDate, DateTime? endDate) {
    if ((_startDate, _endDate) != (startDate, endDate)) _resetTaskQueryPages();
    _startDate = startDate;
    _endDate = endDate;
    fetchActionItems(showShimmer: true);
  }

  void clearDateRangeFilter() {
    setDateRangeFilter(null, null);
  }

  void _resetTaskQueryPages() {
    _actionItems = TaskCategorizationList();
    _loadedTaskPageIds.clear();
    _loadedPageSetComplete = false;
    _hasMore = true;
    _loadMoreFailed = false;
    _listViewState = const ApiViewState(phase: ApiViewPhase.data);
  }

  Future<void> refreshActionItems() async {
    final now = DateTime.now();
    if (_lastRefreshTime != null && now.difference(_lastRefreshTime!) < _refreshCooldown) {
      Logger.debug('Skipping action items refresh - too soon since last refresh');
      return;
    }

    _refreshDebounceTimer?.cancel();
    _refreshDebounceTimer = Timer(const Duration(milliseconds: 500), () {
      _lastRefreshTime = DateTime.now();
      _fetchNewActionItems();
    });
  }

  /// Force refresh bypassing debounce
  Future<void> forceRefreshActionItems() async {
    _refreshDebounceTimer?.cancel();
    _lastRefreshTime = DateTime.now();
    await Future.wait([_fetchNewActionItems(), if (suggestions != null) suggestions!.load()]);
  }

  Future<void> _fetchNewActionItems() async {
    await fetchActionItems();
  }

  // Selection methods
  void startSelection() {
    _isSelectionMode = true;
    _selectedItems = {};
    notifyListeners();
  }

  void endSelection() {
    _isSelectionMode = false;
    _selectedItems.clear();
    notifyListeners();
  }

  /// Cascades the toggle to [cascadeIds] — typically the parent's visible
  /// descendants computed at the call site (the page has the category-grouped
  /// display order; the provider does not). Pass an empty list for a leaf row.
  void toggleItemSelection(String itemId, {Iterable<String> cascadeIds = const []}) {
    final wasSelected = _selectedItems.contains(itemId);
    if (wasSelected) {
      _selectedItems.remove(itemId);
      _selectedItems.removeAll(cascadeIds);
    } else {
      _selectedItems.add(itemId);
      _selectedItems.addAll(cascadeIds);
    }
    notifyListeners();
  }

  void selectItem(String itemId) {
    if (!_selectedItems.contains(itemId)) {
      _selectedItems.add(itemId);
      notifyListeners();
    }
  }

  void deselectItem(String itemId) {
    if (_selectedItems.contains(itemId)) {
      _selectedItems.remove(itemId);
      notifyListeners();
    }
  }

  void selectAllItems(Iterable<ActionItemWithMetadata> items) {
    _selectedItems
      ..clear()
      ..addAll(items.map((i) => i.id));
    notifyListeners();
  }

  void selectAllItemsFromTab(int tabIndex) {
    _selectedItems.clear();
    List<ActionItemWithMetadata> itemsToSelect = [];

    switch (tabIndex) {
      case 0:
        itemsToSelect = todoItems;
        break;
      case 1:
        itemsToSelect = doneItems;
        break;
      case 2:
        itemsToSelect = snoozedItems;
        break;
    }

    _selectedItems.addAll(itemsToSelect.map((i) => i.id));
    notifyListeners();
  }

  void clearSelection() {
    _selectedItems.clear();
    notifyListeners();
  }

  void clearUserData() {
    _taskWriteRevision++;
    _sessionGeneration++;
    _reminders.cancelAll(); // the next account must not get this account's reminders
    projects = const {};
    archivedProjects.clear();
    _projectRead++;
    _projectLoad = null;
    projectsFailed = false;

    _initialLoad = null;
    _initialLoadCompleted = false;
    _isLoading = false;
    _isFetching = false;
    _latestTaskListRead = 0;
    _listViewState = const ApiViewState(phase: ApiViewPhase.data);
    _startDate = null;
    _endDate = null;
    _includeCompleted = true;
    _hasMore = true;
    _searchQuery = '';
    _isSelectionMode = false;
    _actionItems = TaskCategorizationList();
    _loadedTaskPageIds.clear();
    _showCompletedView = false;
    _completedViewWasAutoRevealed = false;
    _loadedPageSetComplete = false;
    _homeDayItems = [];
    _homeDayLoaded = false;
    _homeTodayLoad = null;
    _selectedItems = {};
    _stagedDeletes.clear();
    _pendingDeletionIds.clear();
    _deletionAcknowledgedAtRead.clear();
    _activeListReads.clear();
    _pendingSortUpdates.clear();
    _pendingIndentUpdates.clear();
    suggestions?.reset();
    notifyListeners();
  }

  bool isItemSelected(String itemId) {
    return _selectedItems.contains(itemId);
  }

  // Bulk operations

  /// The server commits a batch delete in 499-document Firestore batches, so a larger request
  /// can fail after deleting part of it. At or under this size each request is all-or-nothing.
  static const _bulkDeleteChunkSize = 450;

  /// Deletes [itemsToDelete] with sequential batch-delete requests of at most
  /// [_bulkDeleteChunkSize] ids. Many concurrent single deletes for one owner all write the
  /// same server-side vector route document and fail with commit contention; a batch request
  /// settles its ids as one mutation.
  ///
  /// Rows disappear at once. Rows the server did not confirm go back where they were, and
  /// Apple Reminders are removed only for confirmed rows. `deleted` is null when nothing was
  /// deleted because a request failed. `stale` means the session changed while a request was
  /// in flight, so nothing was restored.
  Future<({List<String>? deleted, bool stale})> _deleteItemsInBulk(List<ActionItemWithMetadata> itemsToDelete) async {
    final generation = _sessionGeneration;
    final ids = itemsToDelete.map((item) => item.id).toList(growable: false);
    final idSet = ids.toSet();
    // Snapshot positions so a failed bulk delete can re-insert the rows
    // back where the user expected them, instead of dumping them at the end.
    final snapshot = <int, ActionItemWithMetadata>{for (final item in itemsToDelete) _actionItems.indexOf(item): item};

    // Dismiss UI immediately — don't wait for API
    _actionItems.removeWhere((item) => idSet.contains(item.id));
    // Register all bulk-deleted IDs as pending so a concurrent background
    // fetch cannot reinsert them while the server delete is in flight.
    _pendingDeletionIds.addAll(ids);
    notifyListeners();

    final confirmed = <String>[];
    var failed = false;
    for (var start = 0; start < ids.length && !failed; start += _bulkDeleteChunkSize) {
      final chunk = ids.sublist(start, (start + _bulkDeleteChunkSize).clamp(0, ids.length));
      List<String>? chunkDeleted;
      try {
        chunkDeleted = await _bulkDeleteActionItemsRequest(chunk);
      } catch (e) {
        Logger.debug('Error bulk deleting action items: $e');
      }
      if (chunkDeleted == null) {
        failed = true;
      } else {
        confirmed.addAll(chunkDeleted);
      }
      if (generation != _sessionGeneration) break;
    }
    // Apple Reminders mirror lives client-side, so it still fans out per item, but only for
    // tasks the server confirmed: a rejected request must not strip reminders from rows
    // that come back.
    final confirmedSet = confirmed.toSet();
    for (final item in itemsToDelete) {
      if (!confirmedSet.contains(item.id)) continue;
      _deleteAppleReminderIfLinked(item);
      _reminders.cancel(item.id);
    }
    if (generation != _sessionGeneration) return (deleted: null, stale: true);
    final List<String>? deleted = failed && confirmed.isEmpty ? null : confirmed;
    if (deleted == null) {
      Logger.debug('bulkDeleteActionItems returned null — rolling back local list');
      // Clear tombstones on rollback so future refreshes don't filter the
      // re-inserted items.
      _pendingDeletionIds.removeAll(ids);
      // Re-insert rows at their original positions, oldest index first.
      final entries = snapshot.entries.toList()..sort((a, b) => a.key.compareTo(b.key));
      for (final entry in entries) {
        _restoreDeletedItem(entry.value, entry.key);
      }
      notifyListeners();
      return (deleted: null, stale: false);
    }
    final deletedIDs = deleted.toSet();
    for (final id in deletedIDs) {
      _deletionAcknowledgedAtRead[id] = _listReadOrdinal;
      SiriIntegration.current.queueDelete('task', id);
    }
    if (deletedIDs.length != ids.length) {
      _pendingDeletionIds.removeAll(ids.where((id) => !deletedIDs.contains(id)));
      final entries = snapshot.entries.where((entry) => !deletedIDs.contains(entry.value.id)).toList()
        ..sort((a, b) => a.key.compareTo(b.key));
      for (final entry in entries) {
        _restoreDeletedItem(entry.value, entry.key);
      }
      notifyListeners();
    }
    return (deleted: deleted, stale: false);
  }

  Future<bool> deleteSelectedItems({BuildContext? context}) async {
    if (_selectedItems.isEmpty) return false;
    final itemsToDelete = _actionItems.where((item) => _selectedItems.contains(item.id)).toList();
    final ids = itemsToDelete.map((item) => item.id).toSet();
    final wasInSelection = _isSelectionMode;
    _selectedItems.clear();
    _isSelectionMode = false;

    final result = await _deleteItemsInBulk(itemsToDelete);
    if (result.stale) return false;
    final deleted = result.deleted;
    if (deleted == null) {
      _isSelectionMode = wasInSelection;
      _selectedItems = ids;
      notifyListeners();
      if (context != null && context.mounted) {
        OmiFeedback.error(context, context.l10n.bulkDeleteFailed);
      }
      return false;
    }
    return deleted.length == ids.length;
  }

  /// Deletes a whole section (for example every completed task) in one batch request.
  /// Returns true only when the server deleted every row; rejected rows are already back.
  Future<bool> deleteActionItems(List<ActionItemWithMetadata> items) async {
    final result = await clearSection(items);
    return result.failed == 0 && result.lockedKept == 0;
  }

  /// Deletes a section and says what happened to each row: deleted, kept because it is locked (by
  /// design, not a failure: T5), or failed (already back in the list).
  Future<({int deleted, int lockedKept, int failed})> clearSection(List<ActionItemWithMetadata> items) async {
    if (items.isEmpty) return (deleted: 0, lockedKept: 0, failed: 0);
    // The batch endpoint refuses the whole request (402) if any task is locked, where a
    // single delete refused only that task. Leave locked tasks in place so the rest still go.
    final deletable = items.where((item) => !item.isLocked).toList();
    final lockedKept = items.length - deletable.length;
    if (deletable.isEmpty) return (deleted: 0, lockedKept: lockedKept, failed: 0);
    final result = await _deleteItemsInBulk(deletable);
    final deleted = result.stale ? 0 : (result.deleted?.length ?? 0);
    return (deleted: deleted, lockedKept: lockedKept, failed: deletable.length - deleted);
  }

  Future<bool> clearCompletedItems() async {
    final completed = _actionItems.where((item) => item.completed).toList();
    return deleteActionItems(completed);
  }

  void startSelectionWithItem(String itemId) {
    _isSelectionMode = true;
    _selectedItems = {itemId};
    notifyListeners();
  }

  // Search methods
  void setSearchQuery(String query) {
    final next = query.trim();
    if (next == _searchQuery) return;
    _searchQuery = next;
    notifyListeners();
  }

  void clearSearchQuery() {
    if (_searchQuery.isEmpty) return;
    _searchQuery = '';
    notifyListeners();
  }

  /// Leave only unfinished cloud exports selected so the ordinary Export
  /// action rechecks the saved destination before retrying.
  Future<void> bulkExportSelected(BuildContext context, TaskIntegrationApp platform, {VoidCallback? onRetry}) async {
    if (_selectedItems.isEmpty || _exportingGeneration == _sessionGeneration) return;

    final generation = _sessionGeneration;
    final selection = _selectedItems;
    final ids = selection.toSet();
    final selected = _actionItems.where((i) => ids.contains(i.id)).toList(growable: false);
    final items = selected.where((i) => !i.exported).toList(growable: false);
    final total = items.length;

    if (selected.length != ids.length) {
      OmiFeedback.error(context, context.l10n.exportFailedTryAgain);
      return;
    }
    if (total == 0) {
      OmiFeedback.info(context, context.l10n.bulkExportAlreadyExported);
      endSelection();
      return;
    }

    OmiFeedback.progress(context, context.l10n.bulkExportInProgress);
    _exportingGeneration = generation;
    final List<ExportResult> results;
    try {
      results = await Future.wait(items.map((i) => _exportActionItem(i, platform)));
    } finally {
      if (_exportingGeneration == generation) _exportingGeneration = null;
    }
    if (_disposed || generation != _sessionGeneration) return;

    final successful = <String>{
      for (var i = 0; i < total; i++)
        if (results[i] == ExportResult.success) items[i].id,
    };
    final pending = results.where((r) => r == ExportResult.createdPendingSync).length;
    final apple = platform == TaskIntegrationApp.appleReminders;
    if (apple) {
      // Keep EventKit's linked-reminder refresh and selection behavior.
      await fetchActionItems();
      if (_disposed || generation != _sessionGeneration) return;
    } else if (successful.isNotEmpty) {
      // A first-page reload can drop selected rows from later pages. Apply
      // just the acknowledged fields and invalidate older list reads.
      _taskWriteRevision++;
      for (var i = 0; i < _actionItems.length; i++) {
        final row = _actionItems[i];
        if (successful.contains(row.id)) {
          _actionItems[i] = row.copyWith(exported: true, exportPlatform: platform.key);
        }
      }
    }

    final unfinished = {
      for (final item in items)
        if (!apple && !successful.contains(item.id)) item.id
    };
    if (identical(selection, _selectedItems) && _isSelectionMode) {
      _selectedItems.removeAll(ids.difference(unfinished));
      if (_selectedItems.isEmpty) _isSelectionMode = false;
    }
    notifyListeners();

    if (!context.mounted) return;
    final l10n = context.l10n;
    if (successful.length == total) {
      OmiFeedback.confirm(context, l10n.bulkExportSuccess(total, platform.displayName));
      return;
    }

    // The remote count includes confirmed creations, even when their Omi
    // status is pending. Never turn that count into a success confirmation.
    final created = l10n.bulkExportPartial(successful.length + pending, total, platform.displayName);
    bool canRetry() =>
        !_disposed &&
        generation == _sessionGeneration &&
        _isSelectionMode &&
        identical(selection, _selectedItems) &&
        _selectedItems.length == unfinished.length &&
        _selectedItems.containsAll(unfinished);
    OmiFeedback.error(
      context,
      pending == 0 ? created : '$created\nOmi · ${l10n.syncFailed}',
      actionLabel: l10n.tryAgain,
      onAction: apple || onRetry == null || !canRetry()
          ? null
          : () {
              if (context.mounted && canRetry()) onRetry();
            },
    );
  }

  @override
  void dispose() {
    _disposed = true;
    suggestions?.removeListener(notifyListeners);
    suggestions?.dispose();
    _refreshDebounceTimer?.cancel();
    _sortDebounce?.cancel();
    _indentDebounce?.cancel();
    _flushSortUpdates();
    _flushIndentUpdates();
    super.dispose();
  }
}
