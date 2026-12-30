// The Tasks page: dated Today/Tomorrow/Later sections plus an expandable
// No Deadline section, completion toggles, and task-integration entry points.
//
// Dated sections render complete lists on load while No Deadline is the only
// section allowed to page, and completion state is driven through the shared
// action-items provider so list, widget and integration views stay consistent.
//
// Page chrome is two quiet lines: the search field with Add and More, then the
// due filter and the way to Projects. Search takes the header over while it is
// in use (pinned field, Cancel) and gives it back on Cancel.
import 'dart:async';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';
import 'package:pull_down_button/pull_down_button.dart';

import 'package:omi/backend/http/action_items_api_contract.dart';
import 'package:omi/backend/http/api_presentation.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/widgets/home_bottom_bar.dart';

import 'project_task_sections.dart';
import 'task_categorization.dart';
import 'task_delete_undo.dart';
import 'widgets/action_item_form_sheet.dart';
import 'widgets/action_item_shimmer_widget.dart';
import 'widgets/task_row_parts.dart';
import 'widgets/task_suggestions_section.dart';
import 'widgets/task_projects_sheet.dart';

// Re-export Goal from goals.dart for use in this file
export 'package:omi/backend/http/api/goals.dart' show Goal;

class ActionItemsPage extends StatefulWidget {
  const ActionItemsPage({super.key});

  @override
  State<ActionItemsPage> createState() => _ActionItemsPageState();
}

class _ActionItemsPageState extends State<ActionItemsPage> with AutomaticKeepAliveClientMixin {
  final ScrollController _scrollController = ScrollController();
  bool _initialLoadScheduled = true;

  // Task -> goal mapping
  final Map<String, String> _taskGoalLinks = {};

  // Track the item being hovered over during drag
  String? _hoveredItemId;
  TaskCategory? _hoveredCategory;
  bool _hoverAbove = false; // true = insert above, false = insert below
  int _hoverIndent = 0; // target indent_level for the drop slot

  // Whether the current long-press drag has actually moved (reorder) or stayed still (select)
  bool _dragHasMoved = false;

  // Horizontal anchor for the active long-press drag — the feedback widget's
  // top-left X at first onMove. Indent target = origin indent + round(deltaX / step).
  static const double _indentStep = 28.0;
  double? _dragStartX;

  // Overdue section expanded by default — missed deadlines are the most
  // important thing to surface, hiding them behind a tap caused regret.
  bool _overdueExpanded = true;

  bool _noDeadlineExpanded = true;

  /// Group the list by project instead of by due date (offered once projects exist).
  bool _groupByProject = false;

  // Search header lifecycle objects.
  final TextEditingController _searchController = TextEditingController();
  final FocusNode _searchFocusNode = FocusNode();
  // Keeps the field (text, caret, keyboard) alive while the header moves between its scrolling
  // and its pinned sliver.
  final GlobalKey _searchHeaderKey = GlobalKey(debugLabel: 'tasks_search_header');
  bool _searchFocused = false;
  TaskCategory? _dueFilter;

  /// The due filter's choices, in menu order; null is All.
  static const List<TaskCategory?> _dueFilterChoices = [
    null,
    TaskCategory.overdue,
    TaskCategory.today,
    TaskCategory.tomorrow,
    TaskCategory.later,
    TaskCategory.noDeadline,
  ];

  @override
  bool get wantKeepAlive => true;

  void scrollToTop() {
    if (_scrollController.hasClients) {
      _scrollController.animateTo(0, duration: const Duration(milliseconds: 300), curve: Curves.easeOut);
    }
  }

  @override
  void initState() {
    super.initState();
    _scrollController.addListener(_onScroll);
    _searchFocusNode.addListener(_onSearchFocusChanged);
    _loadTaskGoalLinks();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      setState(() => _initialLoadScheduled = false);
      PlatformManager.instance.analytics.actionItemsPageOpened();
      final provider = Provider.of<ActionItemsProvider>(context, listen: false);
      final suggestions = provider.suggestions;
      if (suggestions != null && !suggestions.loaded && suggestions.loadProblem == null) {
        suggestions.load();
      }
      final phase = provider.apiViewState.phase;
      final typedResultAlreadyProjected = phase == ApiViewPhase.error ||
          phase == ApiViewPhase.locked ||
          phase == ApiViewPhase.terminal ||
          phase == ApiViewPhase.authenticationRequired ||
          phase == ApiViewPhase.empty;
      if (!typedResultAlreadyProjected) {
        provider.ensureLoaded(showShimmer: true);
      }
      final taskIntegrationProvider = Provider.of<TaskIntegrationProvider>(context, listen: false);
      if (!taskIntegrationProvider.hasLoaded && !taskIntegrationProvider.isLoading) {
        taskIntegrationProvider.loadFromBackend();
      }
    });
  }

  void _loadTaskGoalLinks() {
    final savedLinks = SharedPreferencesUtil().taskGoalLinks;
    setState(() {
      _taskGoalLinks
        ..clear()
        ..addAll(savedLinks);
    });
    // Prune orphaned links after loading
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _pruneTaskGoalLinks();
    });
  }

  /// Remove task-goal links where the goal no longer exists
  void _pruneTaskGoalLinks() {
    final goals = Provider.of<GoalsProvider>(context, listen: false).goals;
    if (goals.isEmpty) return;
    final goalIds = goals.map((goal) => goal.id).toSet();
    final removed = _taskGoalLinks.keys.where((taskId) => !goalIds.contains(_taskGoalLinks[taskId])).toList();
    if (removed.isEmpty) return;
    for (final taskId in removed) {
      _taskGoalLinks.remove(taskId);
    }
    SharedPreferencesUtil().taskGoalLinks = Map<String, String>.from(_taskGoalLinks);
  }

  String? _getGoalTitleForTask(ActionItemWithMetadata item) {
    final goalId = _taskGoalLinks[item.id];
    if (goalId == null) return null;
    final goals = Provider.of<GoalsProvider>(context, listen: false).goals;
    for (final goal in goals) {
      if (goal.id == goalId) return goal.title;
    }
    return null;
  }

  @override
  void dispose() {
    _scrollController.removeListener(_onScroll);
    _scrollController.dispose();
    _searchController.dispose();
    _searchFocusNode.removeListener(_onSearchFocusChanged);
    _searchFocusNode.dispose();
    super.dispose();
  }

  void _onSearchFocusChanged() {
    final focused = _searchFocusNode.hasFocus;
    if (!mounted || focused == _searchFocused) return;
    setState(() => _searchFocused = focused);
  }

  /// Search has the header from the first tap in the field until Cancel (or until an empty field
  /// loses focus): the field stays pinned above the results and Add gives its place to Cancel.
  bool _searchActive(ActionItemsProvider provider) => _searchFocused || provider.isSearching;

  /// The one way out of search: empties the query, drops the keyboard, and the full list returns.
  void _exitSearch(ActionItemsProvider provider) {
    _searchController.clear();
    provider.clearSearchQuery();
    _searchFocusNode.unfocus();
  }

  void _onScroll() {
    final provider = Provider.of<ActionItemsProvider>(context, listen: false);
    if (_scrollController.position.pixels >= _scrollController.position.maxScrollExtent - 200) {
      if (!provider.isFetching && provider.hasMore && !provider.loadMoreFailed) {
        provider.loadMoreActionItems();
      }
    }
  }

  Future<void> _onActionItemCompleted() async {
    PlatformManager.instance.analytics.actionItemCompleted(fromTab: 'Tasks');
  }

  void _showCreateActionItemSheet({DateTime? defaultDueDate}) {
    showActionItemFormSheet(context, defaultDueDate: defaultDueDate);
  }

  void _openProjects() {
    OmiHaptics.selection();
    unawaited(showTaskProjects(context));
  }

  Widget _buildAddButton() {
    return OmiIconButton.filled(
      key: const ValueKey('tasks_add_button'),
      icon: const Icon(Icons.add),
      label: context.l10n.newTask,
      onPressed: () => _showCreateActionItemSheet(defaultDueDate: _getDefaultDueDateForCategory(TaskCategory.today)),
    );
  }

  /// Projects is a place to go, not a filter: a plain labelled link, apart from the due filter.
  Widget _buildProjectsEntry() {
    return OmiButton.tertiary(
      key: const ValueKey('tasks_projects_entry'),
      label: context.l10n.taskProjects,
      icon: Icons.folder_outlined,
      size: OmiButtonSize.compact,
      onPressed: _openProjects,
    );
  }

  /// Line one of the page chrome: the search field, then Add and More. While search is in use
  /// Add becomes Cancel, the one obvious way back to the full list.
  Widget _buildPageHeader(ActionItemsProvider provider) {
    final l10n = context.l10n;
    final searchActive = _searchActive(provider);
    return KeyedSubtree(
      key: _searchHeaderKey,
      // Opaque only in search, where results scroll beneath it; at rest the page background shows.
      child: ColoredBox(
        color: searchActive ? Theme.of(context).scaffoldBackgroundColor : Colors.transparent,
        child: Padding(
          // 12 on the trailing side puts the 36pt circles on the 16pt margin the app bar's circles use.
          padding: const EdgeInsetsDirectional.fromSTEB(OmiSpacing.md, OmiSpacing.xxs, OmiSpacing.sm, OmiSpacing.xxs),
          child: Row(
            children: [
              Expanded(
                child: OmiSearchField(
                  key: const ValueKey('tasks_search_field'),
                  placeholder: l10n.searchActionItems,
                  controller: _searchController,
                  focusNode: _searchFocusNode,
                  onChanged: provider.setSearchQuery,
                  onCleared: provider.clearSearchQuery,
                ),
              ),
              const SizedBox(width: OmiSpacing.xxs),
              if (searchActive)
                OmiButton.tertiary(
                  key: const ValueKey('tasks_search_cancel'),
                  label: l10n.cancel,
                  size: OmiButtonSize.compact,
                  onPressed: () => _exitSearch(provider),
                )
              else if (!provider.isSelectionMode)
                _buildAddButton(),
              // Search results need no list options; a selection made from them still gets Select All.
              if (!searchActive || provider.isSelectionMode) _buildOverflowMenu(provider),
            ],
          ),
        ),
      ),
    );
  }

  /// Line two: what narrows the list on the leading side, the way to Projects on the trailing
  /// side. A Wrap, so large text moves Projects onto its own line instead of clipping either.
  Widget _buildScopeRow(ActionItemsProvider provider, {int? resultCount}) {
    final searchActive = _searchActive(provider);
    return Padding(
      padding: const EdgeInsetsDirectional.only(start: OmiSpacing.md),
      child: SizedBox(
        width: double.infinity,
        child: Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Wrap(
              spacing: OmiSpacing.xs,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                _buildDueFilterMenu(),
                // Search matches open and completed tasks alike, so the view chip would mislead there.
                if (provider.showCompletedView && !provider.isSearching) _buildCompletedChip(provider),
              ],
            ),
            if (!searchActive)
              _buildProjectsEntry()
            else if (resultCount != null && resultCount > 0)
              Padding(
                padding: const EdgeInsetsDirectional.only(end: OmiSpacing.md),
                child: Text(
                  context.l10n.tasksCountLabel(resultCount),
                  key: const ValueKey('tasks_result_count'),
                  style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
                ),
              ),
          ],
        ),
      ),
    );
  }

  /// The due filter as one pill that names the current choice and opens the rest as a menu, so no
  /// choice is ever clipped off the edge. Neutral on All, accent-filled while it narrows the list.
  Widget _buildDueFilterMenu() {
    final l10n = context.l10n;
    final active = _dueFilter;
    final label = active == null ? l10n.all : _getCategoryTitle(context, active);
    return PullDownButton(
      itemBuilder: (context) => [
        for (final category in _dueFilterChoices)
          PullDownMenuItem(
            title: category == null ? l10n.all : _getCategoryTitle(context, category),
            iconWidget: _dueFilter == category ? const Icon(Icons.check_rounded, size: 18) : null,
            onTap: () {
              OmiHaptics.selection();
              setState(() => _dueFilter = category);
            },
          ),
      ],
      buttonBuilder: (context, showMenu) {
        void open() {
          OmiHaptics.selection();
          showMenu();
        }

        return Semantics(
          button: true,
          label: '${l10n.filters}, $label',
          excludeSemantics: true,
          onTap: open,
          child: OmiButton(
            key: const ValueKey('tasks_due_filter'),
            label: label,
            icon: Icons.filter_list_rounded,
            variant: active == null ? OmiButtonVariant.toolbar : OmiButtonVariant.primary,
            size: OmiButtonSize.compact,
            pill: true,
            onPressed: open,
          ),
        );
      },
    );
  }

  /// Shown while the list is the completed view: says so, and one tap returns to open tasks.
  Widget _buildCompletedChip(ActionItemsProvider provider) {
    final l10n = context.l10n;
    void clear() {
      OmiHaptics.light();
      provider.toggleShowCompletedView();
    }

    return Semantics(
      button: true,
      label: '${l10n.removeFilter}, ${l10n.completed}',
      excludeSemantics: true,
      onTap: clear,
      child: OmiButton.toolbar(
        key: const ValueKey('tasks_completed_chip'),
        label: '${l10n.completed} ×',
        size: OmiButtonSize.compact,
        pill: true,
        onPressed: clear,
      ),
    );
  }

  Iterable<ActionItemWithMetadata> _visibleTasks(ActionItemsProvider provider) =>
      provider.filteredActionItems.where((item) =>
          (provider.isSearching || item.completed == provider.showCompletedView) &&
          (_dueFilter == null || matchesDueFilter(item, _dueFilter!)));

  Widget _buildOverflowMenu(ActionItemsProvider provider) {
    final showingCompleted = provider.showCompletedView;
    final allSelected =
        provider.hasSelection && _visibleTasks(provider).every((task) => provider.isItemSelected(task.id));

    // Each list option lives here once, with its name: select, how the list is grouped, which
    // tasks it shows, then where tasks are sent.
    return PullDownButton(
      itemBuilder: (context) => [
        if (!provider.isSelectionMode)
          PullDownMenuItem(
            title: context.l10n.selectActionItems,
            iconWidget: const Icon(Icons.check_box_outlined, size: 18),
            onTap: () {
              OmiHaptics.light();
              _searchFocusNode.unfocus();
              provider.startSelection();
            },
          ),
        PullDownMenuItem(
          title: allSelected ? context.l10n.deselectAllTasksMenu : context.l10n.selectAllTasksMenu,
          iconWidget: Icon(allSelected ? Icons.deselect_rounded : Icons.select_all_rounded, size: 18),
          onTap: () {
            OmiHaptics.light();
            _searchFocusNode.unfocus();
            if (allSelected) {
              provider.clearSelection();
            } else {
              if (!provider.isSelectionMode) provider.startSelection();
              provider.selectAllItems(_visibleTasks(provider));
            }
          },
        ),
        PullDownMenuItem(
          title: _groupByProject ? context.l10n.tasksGroupByDate : context.l10n.tasksGroupByProject,
          iconWidget: Icon(_groupByProject ? Icons.event_outlined : Icons.folder_outlined, size: 18),
          onTap: () {
            OmiHaptics.light();
            if (!_groupByProject) provider.loadProjects();
            setState(() => _groupByProject = !_groupByProject);
          },
        ),
        PullDownMenuItem(
          title: showingCompleted ? context.l10n.hideCompletedTasks : context.l10n.showCompletedTasks,
          iconWidget: Icon(showingCompleted ? Icons.visibility_off_outlined : Icons.visibility_outlined, size: 18),
          onTap: () {
            OmiHaptics.light();
            provider.toggleShowCompletedView();
          },
        ),
        PullDownMenuItem(
          title: context.l10n.taskIntegrations,
          iconWidget: const Icon(Icons.ios_share_rounded, size: 18),
          onTap: () {
            PlatformManager.instance.analytics.exportTasksBannerClicked();
            routeToPage(context, const TaskIntegrationsPage());
          },
        ),
      ],
      // The same 36pt circle as Add beside it and the app bar's buttons above.
      buttonBuilder: (context, showMenu) => OmiIconButton.filled(
        key: const ValueKey('tasks_more_button'),
        icon: const Icon(Icons.more_horiz_rounded),
        label: context.l10n.moreOptions,
        color: OmiColors.textSecondary,
        onPressed: () {
          OmiHaptics.selection();
          showMenu();
        },
      ),
    );
  }

  /// Nothing matches the search or the due filter: say which, and offer the one step that widens
  /// the list again (drop the filter first; then leave search).
  Widget _buildNoMatchesContent(ActionItemsProvider provider) {
    final l10n = context.l10n;
    final narrowedByDue = _dueFilter != null;
    return OmiEmptyState(
      key: const ValueKey('tasks_no_matches'),
      icon: provider.isSearching ? Icons.search_off_rounded : Icons.filter_list_off_rounded,
      title: l10n.noResultsFound,
      message: provider.isSearching ? l10n.tryDifferentSearchTerm : l10n.tryDifferentFilter,
      action: narrowedByDue
          ? OmiButton.secondary(
              key: const ValueKey('tasks_no_matches_show_all'),
              label: l10n.showAll,
              size: OmiButtonSize.compact,
              onPressed: () => setState(() => _dueFilter = null),
            )
          : OmiButton.secondary(
              key: const ValueKey('tasks_no_matches_clear_search'),
              label: l10n.clearSearch,
              size: OmiButtonSize.compact,
              onPressed: () => _exitSearch(provider),
            ),
    );
  }

  // Categorize items by deadline
  Map<TaskCategory, List<ActionItemWithMetadata>> _categorizeItems(
    List<ActionItemWithMetadata> items,
    bool showCompleted,
  ) {
    // Extracted to task_categorization.dart so the bucketing rule is testable
    // against the shared contracts/parity fixtures.
    return categorizeTasks(items, showCompleted);
  }

  String _getCategoryTitle(BuildContext context, TaskCategory category) {
    switch (category) {
      case TaskCategory.today:
        return context.l10n.today;
      case TaskCategory.tomorrow:
        return context.l10n.tomorrow;
      case TaskCategory.noDeadline:
        return context.l10n.tasksNoDeadline;
      case TaskCategory.later:
        return context.l10n.tasksLater;
      case TaskCategory.overdue:
        return context.l10n.tasksOverdue;
    }
  }

  DateTime? _getDefaultDueDateForCategory(TaskCategory category) {
    final now = DateTime.now();
    switch (category) {
      case TaskCategory.today:
        return DateTime(now.year, now.month, now.day, 23, 59);
      case TaskCategory.tomorrow:
        return DateTime(now.year, now.month, now.day + 1, 23, 59);
      case TaskCategory.noDeadline:
        return null;
      case TaskCategory.later:
        // Day after tomorrow
        return DateTime(now.year, now.month, now.day + 2, 23, 59);
      case TaskCategory.overdue:
        // Yesterday, so the task stays in overdue after rebuild
        return DateTime(now.year, now.month, now.day - 1, 23, 59);
    }
  }

  /// A drop into another section moves the task at once; a save that fails moves it back and says
  /// so, with Try Again (T3).
  Future<void> _updateTaskCategory(ActionItemWithMetadata item, TaskCategory newCategory) async {
    final provider = Provider.of<ActionItemsProvider>(context, listen: false);
    final newDueDate = _getDefaultDueDateForCategory(newCategory);
    final saved = await provider.updateActionItemDueDate(item, newDueDate);
    if (saved || !mounted) return;
    OmiFeedback.error(
      context,
      context.l10n.couldNotMoveTask,
      actionLabel: context.l10n.tryAgain,
      onAction: () => _updateTaskCategory(item, newCategory),
    );
  }

  /// Deleting a whole section at once cannot be undone: confirm every time (contract §4).
  Future<void> _confirmClearCompleted(ActionItemsProvider provider, List<ActionItemWithMetadata> items) async {
    OmiHaptics.light();
    final l10n = context.l10n;
    final shouldClear = await showOmiConfirm(
      context,
      title: l10n.deleteTasksTitle(items.length),
      message: l10n.thisActionCannotBeUndone,
      confirmLabel: l10n.delete,
      destructive: true,
    );
    if (!shouldClear) return;
    // One batch request, not one delete per task: concurrent single deletes for one owner
    // contend on the same server route document and fail.
    final result = await provider.clearSection(items);
    if (!mounted) return;
    if (result.failed > 0) {
      // The provider has already put each rejected row back; say so, as a single delete does
      // (task_delete_undo.dart), instead of letting the rows reappear in silence.
      OmiFeedback.error(context, l10n.failedToDeleteActionItem);
    } else if (result.lockedKept > 0) {
      // Locked tasks stay by design; that is not a failure (T5).
      OmiFeedback.info(context, l10n.lockedTasksKept(result.lockedKept));
    }
  }

  int _getIndentLevel(ActionItemWithMetadata item) {
    return item.indentLevel;
  }

  void _incrementIndent(String itemId) {
    final provider = Provider.of<ActionItemsProvider>(context, listen: false);
    final item = provider.actionItems.where((i) => i.id == itemId).firstOrNull;
    if (item == null) return;
    final current = item.indentLevel;
    if (current < 3) {
      provider.updateItemIndentLevel(itemId, current + 1);
    }
    OmiHaptics.light();
  }

  void _decrementIndent(String itemId) {
    final provider = Provider.of<ActionItemsProvider>(context, listen: false);
    final item = provider.actionItems.where((i) => i.id == itemId).firstOrNull;
    if (item == null) return;
    final current = item.indentLevel;
    if (current > 0) {
      provider.updateItemIndentLevel(itemId, current - 1);
    }
    OmiHaptics.light();
  }

  // Get ordered items for a category, respecting sort_order from model
  List<ActionItemWithMetadata> _getOrderedItems(TaskCategory category, List<ActionItemWithMetadata> items) {
    final sorted = List<ActionItemWithMetadata>.from(items);
    sorted.sort((a, b) {
      // Items with sortOrder > 0 come first, sorted ascending
      if (a.sortOrder > 0 && b.sortOrder > 0) {
        return a.sortOrder.compareTo(b.sortOrder);
      }
      if (a.sortOrder > 0) return -1;
      if (b.sortOrder > 0) return 1;
      // Fallback: sort by dueAt then createdAt
      final aDue = a.dueAt ?? DateTime.fromMillisecondsSinceEpoch(0);
      final bDue = b.dueAt ?? DateTime.fromMillisecondsSinceEpoch(0);
      final dueCmp = aDue.compareTo(bDue);
      if (dueCmp != 0) return dueCmp;
      final aCreated = a.createdAt ?? DateTime.fromMillisecondsSinceEpoch(0);
      final bCreated = b.createdAt ?? DateTime.fromMillisecondsSinceEpoch(0);
      return aCreated.compareTo(bCreated);
    });
    return sorted;
  }

  // Reorder item within category
  void _reorderItemInCategory(
    ActionItemWithMetadata draggedItem,
    String targetItemId,
    bool insertAbove,
    TaskCategory category,
    List<ActionItemWithMetadata> categoryItems,
  ) {
    // Build the new order as a list of IDs
    final order = categoryItems.map((i) => i.id).toList();
    order.remove(draggedItem.id);

    final targetIndex = order.indexOf(targetItemId);
    if (targetIndex != -1) {
      final insertIndex = insertAbove ? targetIndex : targetIndex + 1;
      order.insert(insertIndex, draggedItem.id);
    } else {
      order.add(draggedItem.id);
    }

    // Assign sequential sort_order values
    final provider = Provider.of<ActionItemsProvider>(context, listen: false);
    final Map<String, int> updates = {};
    for (int i = 0; i < order.length; i++) {
      updates[order[i]] = (i + 1) * 1000;
    }
    provider.batchUpdateSortOrders(updates);

    setState(() {
      _hoveredItemId = null;
    });
    OmiHaptics.medium();
  }

  /// Every single-task delete: immediate, with Undo (D5).
  void _deleteTask(ActionItemWithMetadata item) {
    final provider = Provider.of<ActionItemsProvider>(context, listen: false);
    deleteTaskWithUndo(context, provider, item);
  }

  /// A refresh the user asked for: when it fails over a loaded list, the list stays and this says so.
  /// The app's own refreshes (opening the tab, coming back to the app, after Apple Reminders) fail
  /// silently over a loaded list: nobody asked, the tasks stay, and the next one tries again.
  Future<void> _refresh(ActionItemsProvider provider) async {
    await provider.forceRefreshActionItems();
    if (!mounted || provider.apiViewState.phase != ApiViewPhase.error || provider.actionItems.isEmpty) return;
    OmiFeedback.error(
      context,
      context.l10n.couldNotRefreshConversations,
      icon: Icons.cloud_off_rounded,
      actionLabel: context.l10n.tryAgain,
      onAction: () => _refresh(provider),
    );
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);

    return Consumer<ActionItemsProvider>(
      builder: (context, provider, child) {
        final showCompleted = provider.showCompletedView;
        final categorizedItems = _categorizeItems(provider.actionItems, showCompleted);
        final apiPhase = provider.apiViewState.phase;
        // Successful empty results use the existing icon and conversation guidance. A refresh that
        // failed keeps the tasks already loaded, as Home and Memories do.
        final showTypedStatus = (apiPhase == ApiViewPhase.error && provider.actionItems.isEmpty) ||
            apiPhase == ApiViewPhase.locked ||
            apiPhase == ApiViewPhase.terminal ||
            apiPhase == ApiViewPhase.authenticationRequired;

        return Scaffold(
          // Home's colour wash runs on behind this tab.
          backgroundColor: OmiColors.isFresh ? Colors.transparent : null,
          body: Stack(
            children: [
              GestureDetector(
                excludeFromSemantics: true,
                // A tap on empty list space puts the keyboard away; the query and its results stay.
                onTap: () => _searchFocusNode.unfocus(),
                child: RefreshIndicator(
                  onRefresh: () async {
                    OmiHaptics.medium();
                    if (_groupByProject) provider.loadProjects();
                    await _refresh(provider);
                  },
                  // First load cross-fades the skeleton into the list in the same place (§10 Motion).
                  child: AnimatedSwitcher(
                    duration: OmiMotion.of(context).standard,
                    child: (provider.isLoading ||
                                (_initialLoadScheduled && !provider.hasLoaded && apiPhase == ApiViewPhase.data)) &&
                            provider.actionItems.isEmpty
                        ? KeyedSubtree(key: const ValueKey('tasks_loading'), child: _buildLoadingState())
                        : KeyedSubtree(
                            key: const ValueKey('tasks_content'),
                            child: showTypedStatus
                                ? CustomScrollView(
                                    controller: _scrollController,
                                    physics: const AlwaysScrollableScrollPhysics(),
                                    slivers: [
                                      SliverToBoxAdapter(
                                          child: TaskSuggestionsSection(controller: provider.suggestions)),
                                      SliverFillRemaining(
                                        hasScrollBody: false,
                                        // The empty state's place on the page.
                                        child: Padding(
                                          padding: const EdgeInsets.only(bottom: 120),
                                          child: Center(child: ActionItemsApiStatus(provider: provider)),
                                        ),
                                      ),
                                    ],
                                  )
                                : provider.actionItems.isEmpty && !provider.isSearching && _dueFilter == null
                                    ? _buildEmptyTasksList(provider)
                                    : _buildTasksList(categorizedItems, provider),
                          ),
                  ),
                ),
              ),

              if (!showTypedStatus &&
                  provider.actionItems.isEmpty &&
                  !provider.isLoading &&
                  !provider.isSearching &&
                  _dueFilter == null &&
                  _emptyActionsFloat(provider))
                // Float to align with Home, and keep the tab animation from repainting these controls.
                PositionedDirectional(top: OmiSpacing.xxs, end: 0, child: RepaintBoundary(child: _buildEmptyActions())),
              // Selection-mode action bar is mounted at the home page's outer
              // Stack so it paints above the BottomNavBar (mirrors the
              // conversations merge bar). Don't mount it here.
            ],
          ),
        );
      },
    );
  }

  Widget _buildLoadingState() {
    // No scroll controller: it cross-fades with the list, which owns the controller.
    return CustomScrollView(
      physics: const NeverScrollableScrollPhysics(),
      slivers: [
        const SliverPadding(padding: EdgeInsets.only(top: 16)),
        const SliverToBoxAdapter(child: ActionItemsShimmerList()),
        SliverPadding(padding: EdgeInsets.only(bottom: homeBottomClearance(context))),
      ],
    );
  }

  /// With no tasks there is nothing to search or filter, so the page keeps only its two ways
  /// forward: Projects, by name, and Add.
  Widget _buildEmptyActions() {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        _buildProjectsEntry(),
        _buildAddButton(),
        const SizedBox(width: OmiSpacing.sm),
      ],
    );
  }

  /// Over the centred empty state the actions float; with suggestions to review they sit in the
  /// list above them, where they cannot cover one.
  bool _emptyActionsFloat(ActionItemsProvider p) => !isLargeText(context) && (p.suggestions?.items.isEmpty ?? true);

  Widget _buildEmptyTasksList(ActionItemsProvider provider) {
    return CustomScrollView(
      controller: _scrollController,
      physics: const AlwaysScrollableScrollPhysics(),
      slivers: [
        if (!_emptyActionsFloat(provider))
          SliverToBoxAdapter(
            child: Padding(
              padding: const EdgeInsets.only(top: OmiSpacing.xxs),
              child: Align(alignment: AlignmentDirectional.centerEnd, child: _buildEmptyActions()),
            ),
          ),
        SliverToBoxAdapter(child: TaskSuggestionsSection(controller: provider.suggestions)),
        if (provider.suggestions?.items.isEmpty ?? true)
          SliverFillRemaining(hasScrollBody: false, child: Center(child: _buildEmptyTasksContent())),
        SliverPadding(padding: EdgeInsets.only(bottom: homeBottomClearance(context))),
      ],
    );
  }

  Widget _buildEmptyTasksContent() {
    return Padding(
      padding: const EdgeInsets.only(bottom: 120),
      child: KeyedSubtree(
        key: const ValueKey('omi.action_items.empty'),
        child: OmiEmptyState(
          icon: Icons.task_alt_rounded,
          title: context.l10n.noTasksYet,
          titleLayoutReference: context.l10n.noConversationsYet,
          message: context.l10n.tasksEmptyStateMessage,
        ),
      ),
    );
  }

  Widget _buildTasksList(
    Map<TaskCategory, List<ActionItemWithMetadata>> categorizedItems,
    ActionItemsProvider provider,
  ) {
    final isSearching = provider.isSearching;
    final filtered = isSearching || _dueFilter != null;
    final results = filtered ? _visibleTasks(provider).toList() : const <ActionItemWithMetadata>[];
    final open = results.where((item) => !item.completed).toList();
    final done = results.where((item) => item.completed).toList();
    final header = _buildPageHeader(provider);

    return CustomScrollView(
      controller: _scrollController,
      physics: const AlwaysScrollableScrollPhysics(),
      // Dragging the results puts the keyboard away, so the matches get the whole page.
      keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
      slivers: [
        // At rest the header scrolls away with the list, leaving the page to the tasks. In search
        // it stays put: the query and Cancel are always in reach.
        if (_searchActive(provider)) PinnedHeaderSliver(child: header) else SliverToBoxAdapter(child: header),
        SliverToBoxAdapter(child: _buildScopeRow(provider, resultCount: isSearching ? results.length : null)),
        if (!filtered) SliverToBoxAdapter(child: TaskSuggestionsSection(controller: provider.suggestions)),

        if (filtered) ...[
          if (results.isEmpty && !provider.hasMore && !provider.loadMoreFailed)
            SliverFillRemaining(hasScrollBody: false, child: Center(child: _buildNoMatchesContent(provider))),
          for (final group in [open, done])
            if (group.isNotEmpty) ...[
              if (group.first.completed)
                // The same quiet label as the date sections; a page title's weight would outshout the matches.
                SliverToBoxAdapter(
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md + OmiSpacing.xxs),
                    child: Semantics(
                      header: true,
                      child: Padding(
                        padding: _sectionHeaderLinePadding,
                        child: Row(
                          children: [
                            Flexible(child: Text(context.l10n.completed, style: _sectionLabelStyle)),
                            const SizedBox(width: OmiSpacing.xs),
                            _SectionCount(group.length),
                          ],
                        ),
                      ),
                    ),
                  ),
                ),
              SliverList.builder(
                  itemCount: group.length,
                  itemBuilder: (context, index) {
                    final item = group[index];
                    return Padding(
                        key: ValueKey(item.id),
                        padding: const EdgeInsets.symmetric(horizontal: 16),
                        child:
                            _buildTaskItem(item, provider, category: _getCategoryForItem(item), categoryItems: group));
                  }),
            ],
        ] else if (_groupByProject) ...[
          const SliverPadding(padding: EdgeInsets.only(top: 6)),
          if (provider.projectsFailed)
            SliverToBoxAdapter(
                child: OmiPartialNotice(message: context.l10n.taskProjectLoadError, onRetry: provider.loadProjects)),
          if (provider.projectsLoading && provider.projects.isEmpty)
            const SliverToBoxAdapter(child: LinearProgressIndicator())
          else
            ...projectTaskSections(
              context: context,
              items: categorizedItems.values.expand((items) => items).toList(growable: false),
              projects: provider.projects,
              buildRow: (item, group) =>
                  _buildTaskItem(item, provider, category: _getCategoryForItem(item), categoryItems: group),
            ),
        ] else ...[
          const SliverPadding(padding: EdgeInsets.only(top: 6)),
          _buildDateSections(categorizedItems, provider),
        ],

        // A page that failed to load says so where the list ends, one quiet line to retry (T1).
        if (provider.loadMoreFailed)
          SliverToBoxAdapter(
            child: OmiLoadMoreFailed(key: const Key('tasks_load_more_failed'), onRetry: provider.loadMoreActionItems),
          )
        else if (filtered && provider.hasMore)
          SliverToBoxAdapter(
            child: provider.isFetching
                ? const Center(child: OmiSpinner())
                : OmiButton.secondary(
                    key: const Key('tasks_show_more'),
                    label: context.l10n.chatBlockShowMore,
                    onPressed: provider.loadMoreActionItems,
                  ),
          ),

        // Bottom padding so the last row scrolls clear of the nav bar
        SliverPadding(padding: EdgeInsets.only(bottom: homeBottomClearance(context))),
      ],
    );
  }

  _TaskSection _buildCategorySection({
    required TaskCategory category,
    required List<ActionItemWithMetadata> items,
    required ActionItemsProvider provider,
  }) {
    final title = _getCategoryTitle(context, category);
    final orderedItems = _getOrderedItems(category, items);

    final expanded = category != TaskCategory.noDeadline || _noDeadlineExpanded;
    return _TaskSection(
      items: expanded ? orderedItems : const [],
      header: DragTarget<ActionItemWithMetadata>(
        onWillAcceptWithDetails: (details) {
          _setHoveredCategory(category);
          return true;
        },
        onLeave: (_) => _setHoveredCategory(null),
        onAcceptWithDetails: (details) {
          _setHoveredCategory(null);
          // Only change category if dropped on empty area (not on a specific item)
          if (_hoveredItemId == null) {
            _updateTaskCategory(details.data, category);
          }
        },
        builder: (context, candidateData, rejectedData) {
          return AnimatedContainer(
            duration: const Duration(milliseconds: 200),
            decoration: const BoxDecoration(
              color: Colors.transparent,
              borderRadius: OmiRadius.mdAll,
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                // Section header — quieter than the page title; reads as a label,
                // not a heading.
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 4),
                  child: Row(
                    children: [
                      if (category == TaskCategory.noDeadline)
                        Expanded(
                            child: _SectionHeaderTapTarget(
                          reach: const EdgeInsetsDirectional.only(end: 24),
                          onTap: () => setState(() => _noDeadlineExpanded = !_noDeadlineExpanded),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Icon(
                                _noDeadlineExpanded ? Icons.expand_less : Icons.expand_more,
                                color: OmiColors.textTertiary,
                                size: 16,
                              ),
                              const SizedBox(width: 4),
                              Flexible(child: Text(title, style: _sectionLabelStyle)),
                              if (orderedItems.isNotEmpty) ...[
                                const SizedBox(width: 8),
                                _SectionCount(orderedItems.length),
                              ],
                            ],
                          ),
                        ))
                      else
                        Expanded(
                            child: Padding(
                          padding: _sectionHeaderLinePadding,
                          child: Text(title, style: _sectionLabelStyle),
                        )),
                      if (category != TaskCategory.noDeadline) ...[
                        if (provider.showCompletedView && orderedItems.isNotEmpty)
                          // The count and the ✕ are one control: "clear these N".
                          _SectionHeaderTapTarget(
                            semanticLabel: context.l10n.tasksClearCompleted,
                            reach: const EdgeInsetsDirectional.only(start: 16),
                            onTap: () => _confirmClearCompleted(provider, orderedItems),
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                _SectionCount(orderedItems.length),
                                const SizedBox(width: 8),
                                Icon(Icons.close, size: 14, color: OmiColors.textTertiary),
                              ],
                            ),
                          )
                        else if (orderedItems.isNotEmpty)
                          Padding(padding: _sectionHeaderLinePadding, child: _SectionCount(orderedItems.length)),
                      ] else if (provider.showCompletedView && orderedItems.isNotEmpty && _noDeadlineExpanded)
                        _SectionHeaderTapTarget(
                          semanticLabel: context.l10n.tasksClearCompleted,
                          reach: const EdgeInsetsDirectional.only(start: 30),
                          onTap: () => _confirmClearCompleted(provider, orderedItems),
                          child: Icon(Icons.close, size: 14, color: OmiColors.textTertiary),
                        ),
                    ],
                  ),
                ),

                // Drop zone for first position
                if (orderedItems.isNotEmpty && (category != TaskCategory.noDeadline || _noDeadlineExpanded))
                  _buildFirstPositionDropZone(
                    category,
                    orderedItems,
                    candidateData.isNotEmpty || _hoveredCategory == category,
                  ),
              ],
            ),
          );
        },
      ),
    );
  }

  _TaskSection _buildOverdueSection(
      {required List<ActionItemWithMetadata> items, required ActionItemsProvider provider}) {
    final orderedItems = _getOrderedItems(TaskCategory.overdue, items);
    return _TaskSection(
      items: _overdueExpanded ? orderedItems : const [],
      header: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 4),
            child: Row(
              children: [
                Expanded(
                    child: _SectionHeaderTapTarget(
                  reach: const EdgeInsetsDirectional.only(end: 24),
                  onTap: () {
                    setState(() {
                      _overdueExpanded = !_overdueExpanded;
                    });
                  },
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        _overdueExpanded ? Icons.expand_less : Icons.expand_more,
                        color: OmiColors.textTertiary,
                        size: 16,
                      ),
                      const SizedBox(width: 4),
                      Flexible(child: Text(context.l10n.tasksOverdue, style: _sectionLabelStyle)),
                      const SizedBox(width: 8),
                      _SectionCount(orderedItems.length),
                    ],
                  ),
                )),
              ],
            ),
          ),
          if (_overdueExpanded) ...[
            _buildFirstPositionDropZone(TaskCategory.overdue, orderedItems, false),
          ],
        ],
      ),
    );
  }

  // One delegate across date sections: even a lazy list per section asks every
  // offscreen section for its first row. Create/sort a section only when this
  // delegate actually requests its header or rows.
  Widget _buildDateSections(
    Map<TaskCategory, List<ActionItemWithMetadata>> categorized,
    ActionItemsProvider provider,
  ) {
    final categories = [
      for (final category in TaskCategory.values)
        if (category != TaskCategory.overdue && categorized[category]!.isNotEmpty) category,
      if (categorized[TaskCategory.overdue]!.isNotEmpty) TaskCategory.overdue,
    ];
    final entries = <({TaskCategory category, int row})>[
      for (final category in categories) ...[
        (category: category, row: -1),
        if ((category != TaskCategory.noDeadline || _noDeadlineExpanded) &&
            (category != TaskCategory.overdue || _overdueExpanded))
          for (var i = 0; i < categorized[category]!.length; i++) (category: category, row: i),
        (category: category, row: -2),
      ],
    ];
    final sections = <TaskCategory, _TaskSection>{};
    _TaskSection sectionFor(TaskCategory category) => sections.putIfAbsent(
          category,
          () => category == TaskCategory.overdue
              ? _buildOverdueSection(items: categorized[category]!, provider: provider)
              : _buildCategorySection(category: category, items: categorized[category]!, provider: provider),
        );
    int? findIndex(Key key) {
      if (key is ValueKey<(TaskCategory, int)>) {
        final index = entries.indexWhere((entry) => (entry.category, entry.row) == key.value);
        return index < 0 ? null : index;
      }
      if (key is! ValueKey<String>) return null;
      // Only mounted rows request remapping. Resolve that row's category first
      // and sort just that section, leaving non-visible categories untouched.
      for (final category in categories) {
        if (!categorized[category]!.any((item) => item.id == key.value)) continue;
        final section = sectionFor(category);
        final row = section.items.indexWhere((item) => item.id == key.value);
        if (row < 0) return null;
        final index = entries.indexWhere((entry) => entry.category == category && entry.row == row);
        return index < 0 ? null : index;
      }
      return null;
    }

    return SliverList(
      delegate: SliverChildBuilderDelegate(
        (context, index) {
          final entry = entries[index];
          final section = sectionFor(entry.category);
          final row = entry.row;
          final key = row < 0 ? ValueKey((entry.category, row)) : ValueKey(section.items[row].id);
          final hovered =
              entry.category != TaskCategory.overdue && _hoveredCategory == entry.category && _hoveredItemId == null;
          return Padding(
            key: key,
            padding: EdgeInsets.only(
              left: OmiSpacing.md,
              right: OmiSpacing.md,
              top: row == -1 ? OmiSpacing.xxs : 0,
              bottom: row == -2 ? OmiSpacing.xxs : 0,
            ),
            child: AnimatedContainer(
              duration: const Duration(milliseconds: 200),
              decoration: BoxDecoration(
                color: hovered ? OmiColors.surface1 : Colors.transparent,
                borderRadius: BorderRadius.vertical(
                  top: row == -1 ? const Radius.circular(OmiRadius.md) : Radius.zero,
                  bottom: row == -2 ? const Radius.circular(OmiRadius.md) : Radius.zero,
                ),
              ),
              child: row == -1
                  ? section.header
                  : row == -2
                      ? _buildSectionEnd(entry.category)
                      : _buildTaskItem(section.items[row], provider,
                          category: entry.category, categoryItems: section.items),
            ),
          );
        },
        childCount: entries.length,
        findChildIndexCallback: findIndex,
      ),
    );
  }

  Widget _buildSectionEnd(TaskCategory category) {
    if (category == TaskCategory.overdue) return const SizedBox(height: OmiSpacing.sm);
    return DragTarget<ActionItemWithMetadata>(
      onWillAcceptWithDetails: (_) {
        _setHoveredCategory(category);
        return true;
      },
      onLeave: (_) => _setHoveredCategory(null),
      onAcceptWithDetails: (details) {
        _setHoveredCategory(null);
        if (_hoveredItemId == null) _updateTaskCategory(details.data, category);
      },
      builder: (context, candidates, rejected) => const SizedBox(height: OmiSpacing.sm),
    );
  }

  void _setHoveredCategory(TaskCategory? category) {
    if (_hoveredCategory == category) return;
    setState(() => _hoveredCategory = category);
  }

  Widget _buildFirstPositionDropZone(
    TaskCategory category,
    List<ActionItemWithMetadata> categoryItems,
    bool isDragging,
  ) {
    final isHoveredFirst = _hoveredItemId == '_first_${category.name}';

    return DragTarget<ActionItemWithMetadata>(
      onWillAcceptWithDetails: (details) {
        // Don't accept if it's already the first item
        if (categoryItems.isNotEmpty && details.data.id == categoryItems.first.id) {
          return false;
        }
        return true;
      },
      onAcceptWithDetails: (details) {
        final draggedItem = details.data;

        // Insert at first position
        _reorderItemToFirst(draggedItem, category, categoryItems);

        // Also update category if different
        final draggedCategory = _getCategoryForItem(draggedItem);
        if (draggedCategory != category) {
          _updateTaskCategory(draggedItem, category);
        }
      },
      onMove: (details) {
        if (_hoveredItemId != '_first_${category.name}') {
          setState(() {
            _hoveredItemId = '_first_${category.name}';
          });
        }
      },
      onLeave: (data) {
        if (_hoveredItemId == '_first_${category.name}') {
          setState(() {
            _hoveredItemId = null;
          });
        }
      },
      builder: (context, candidateData, rejectedData) {
        final showIndicator = isHoveredFirst && candidateData.isNotEmpty;
        return AnimatedContainer(
          duration: const Duration(milliseconds: 150),
          height: showIndicator ? 6 : (isDragging ? 20 : 4),
          margin: const EdgeInsets.symmetric(horizontal: 4),
          decoration: BoxDecoration(
            color: showIndicator ? OmiColors.accent : Colors.transparent,
            borderRadius: OmiRadius.pillAll,
          ),
        );
      },
    );
  }

  void _reorderItemToFirst(
    ActionItemWithMetadata draggedItem,
    TaskCategory category,
    List<ActionItemWithMetadata> categoryItems,
  ) {
    final order = categoryItems.map((i) => i.id).toList();
    order.remove(draggedItem.id);
    order.insert(0, draggedItem.id);

    final provider = Provider.of<ActionItemsProvider>(context, listen: false);
    final Map<String, int> updates = {};
    for (int i = 0; i < order.length; i++) {
      updates[order[i]] = (i + 1) * 1000;
    }
    provider.batchUpdateSortOrders(updates);

    setState(() {
      _hoveredItemId = null;
    });
    OmiHaptics.medium();
  }

  Widget _buildTaskItem(
    ActionItemWithMetadata item,
    ActionItemsProvider provider, {
    required TaskCategory category,
    required List<ActionItemWithMetadata> categoryItems,
  }) {
    final indentLevel = _getIndentLevel(item);
    final indentWidth = indentLevel * 28.0;
    final isHovered = _hoveredItemId == item.id;

    // Capture the DragTarget's own BuildContext so onMove uses the item's
    // RenderBox rather than the page-level RenderBox.
    BuildContext? itemContext;

    return DragTarget<ActionItemWithMetadata>(
      onWillAcceptWithDetails: (details) {
        _setHoveredCategory(category);
        // Accept if it's a different item
        return details.data.id != item.id;
      },
      onAcceptWithDetails: (details) {
        _setHoveredCategory(null);
        final draggedItem = details.data;
        final targetIndent = _hoverIndent;

        // Reorder within category
        _reorderItemInCategory(draggedItem, item.id, _hoverAbove, category, categoryItems);

        // Apply indent change from the drag's horizontal travel.
        if (draggedItem.indentLevel != targetIndent) {
          Provider.of<ActionItemsProvider>(context, listen: false).updateItemIndentLevel(draggedItem.id, targetIndent);
        }

        // Also update category if different
        final draggedCategory = _getCategoryForItem(draggedItem);
        if (draggedCategory != category) {
          _updateTaskCategory(draggedItem, category);
        }
      },
      onMove: (details) {
        // Use the item's own RenderBox (captured from builder) so the
        // above/below threshold is relative to the item, not the page.
        final box = (itemContext ?? context).findRenderObject() as RenderBox?;
        if (box == null) return;
        final localPosition = box.globalToLocal(details.offset);
        final isAbove = localPosition.dy < box.size.height / 2;

        // Anchor the horizontal drag origin on the first onMove; subsequent
        // moves measure delta from there so the user has to consciously
        // travel right/left to indent/outdent.
        _dragStartX ??= details.offset.dx;
        final deltaX = details.offset.dx - _dragStartX!;
        final draggedItem = details.data;
        final targetIdx = categoryItems.indexWhere((i) => i.id == item.id);
        final maxIndent = _maxIndentForDrop(
          draggedItem: draggedItem,
          targetIdx: targetIdx,
          isAbove: isAbove,
          categoryItems: categoryItems,
        );
        final newIndent = (draggedItem.indentLevel + (deltaX / _indentStep).round()).clamp(0, maxIndent);

        if (_hoveredItemId != item.id || _hoverAbove != isAbove || _hoverIndent != newIndent) {
          setState(() {
            _hoveredItemId = item.id;
            _hoverAbove = isAbove;
            _hoverIndent = newIndent;
          });
        }
      },
      onLeave: (data) {
        _setHoveredCategory(null);
        if (_hoveredItemId == item.id) {
          setState(() {
            _hoveredItemId = null;
          });
        }
      },
      builder: (ctx, candidateData, rejectedData) {
        itemContext = ctx;
        // Drop bar mirrors the target indent so the user sees where the row
        // will land before they release.
        final barLeft = 4 + _hoverIndent * _indentStep;
        return Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            // Drop indicator above
            if (isHovered && _hoverAbove && candidateData.isNotEmpty)
              Container(
                height: 2,
                margin: EdgeInsetsDirectional.only(start: barLeft, end: 4),
                decoration: BoxDecoration(color: OmiColors.accent, borderRadius: OmiRadius.pillAll),
              ),
            _buildDraggableTaskItem(item, provider, indentLevel, indentWidth, categoryItems),
            // Drop indicator below
            if (isHovered && !_hoverAbove && candidateData.isNotEmpty)
              Container(
                height: 2,
                margin: EdgeInsetsDirectional.only(start: barLeft, end: 4),
                decoration: BoxDecoration(color: OmiColors.accent, borderRadius: OmiRadius.pillAll),
              ),
          ],
        );
      },
    );
  }

  /// Walks the displayed [categoryItems] forward from [parent] and returns
  /// every contiguous descendant — rows with strictly greater indent_level,
  /// stopping at the first sibling/ancestor. The data model is flat (no
  /// parent_id), so the page is the right layer to compute this: it owns the
  /// category-grouped display order; the provider does not.
  List<String> _visibleDescendantIds(ActionItemWithMetadata parent, List<ActionItemWithMetadata> categoryItems) {
    final idx = categoryItems.indexWhere((i) => i.id == parent.id);
    if (idx < 0) return const [];
    final ids = <String>[];
    for (int i = idx + 1; i < categoryItems.length; i++) {
      if (categoryItems[i].indentLevel <= parent.indentLevel) break;
      ids.add(categoryItems[i].id);
    }
    return ids;
  }

  /// Caps the drop indent at one level deeper than the row immediately
  /// preceding the drop slot (skipping the dragged row itself). Without this,
  /// a user could indent past a parent that doesn't exist yet.
  int _maxIndentForDrop({
    required ActionItemWithMetadata draggedItem,
    required int targetIdx,
    required bool isAbove,
    required List<ActionItemWithMetadata> categoryItems,
  }) {
    if (targetIdx < 0) return 3;
    int idx = isAbove ? targetIdx - 1 : targetIdx;
    while (idx >= 0 && categoryItems[idx].id == draggedItem.id) {
      idx--;
    }
    if (idx < 0) return 0;
    return (categoryItems[idx].indentLevel + 1).clamp(0, 3);
  }

  Widget _buildDraggableTaskItem(
    ActionItemWithMetadata item,
    ActionItemsProvider provider,
    int indentLevel,
    double indentWidth,
    List<ActionItemWithMetadata> categoryItems,
  ) {
    final taskContent = _buildTaskItemContent(item, provider, indentWidth, categoryItems);

    // In selection mode: no drag, no swipe — just tappable content.
    if (provider.isSelectionMode) {
      return taskContent;
    }

    // Long-press and hold still opens the row menu; long-press and move drags (reorder, and
    // indent by horizontal travel).
    final draggable = LongPressDraggable<ActionItemWithMetadata>(
      data: item,
      delay: const Duration(milliseconds: 400),
      hapticFeedbackOnStart: true,
      onDragStarted: () {
        _dragHasMoved = false;
        _dragStartX = null;
        _hoverIndent = item.indentLevel;
        OmiHaptics.medium();
      },
      onDragUpdate: (_) {
        _dragHasMoved = true;
      },
      onDragEnd: (details) {
        if (!_dragHasMoved) _showTaskMenu(item, categoryItems);
        setState(() {
          _hoveredItemId = null;
          _hoveredCategory = null;
          _dragHasMoved = false;
          _hoverIndent = 0;
          _dragStartX = null;
        });
      },
      feedback: Material(
        color: Colors.transparent,
        child: Container(
          width: MediaQuery.of(context).size.width - 64,
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
          decoration: BoxDecoration(
            color: OmiColors.surface2,
            borderRadius: OmiRadius.mdAll,
            boxShadow: [
              BoxShadow(color: Colors.black.withValues(alpha: 0.3), blurRadius: 10, offset: const Offset(0, 4)),
            ],
          ),
          child: Row(
            children: [
              TaskCompletionMark(completed: item.completed),
              const SizedBox(width: 12),
              Expanded(
                child: Text(item.description, style: OmiType.subhead, maxLines: 1, overflow: TextOverflow.ellipsis),
              ),
            ],
          ),
        ),
      ),
      childWhenDragging: Opacity(opacity: 0.3, child: taskContent),
      child: taskContent,
    );

    // One meaning on every row, at every indent level: swipe right completes (or reopens), swipe
    // left deletes with Undo. Indenting lives in the long-press menu and in drag.
    return Dismissible(
      key: Key('dismiss_${item.id}'),
      direction: DismissDirection.horizontal,
      dismissThresholds: const {DismissDirection.startToEnd: 0.3, DismissDirection.endToStart: 0.3},
      confirmDismiss: (direction) async {
        if (direction == DismissDirection.startToEnd) {
          await _toggleCompleted(provider, item);
          return false;
        }
        return true;
      },
      background: Container(
        alignment: AlignmentDirectional.centerStart,
        padding: const EdgeInsetsDirectional.only(start: 20.0),
        decoration: BoxDecoration(
          color: item.completed ? OmiColors.surface3 : OmiColors.success,
          borderRadius: OmiRadius.smAll,
        ),
        child: Icon(item.completed ? Icons.undo : Icons.check, color: OmiColors.textPrimary),
      ),
      secondaryBackground: Container(
        alignment: AlignmentDirectional.centerEnd,
        padding: const EdgeInsetsDirectional.only(end: 20.0),
        decoration: BoxDecoration(color: OmiColors.danger, borderRadius: OmiRadius.smAll),
        child: Icon(Icons.delete_outline, color: OmiColors.textPrimary),
      ),
      onDismissed: (direction) {
        if (direction == DismissDirection.endToStart) {
          _deleteTask(item);
        }
      },
      child: draggable,
    );
  }

  /// Tasks whose tick is showing before the row moves to Completed.
  final Set<String> _ticking = {};

  Future<void> _toggleCompleted(ActionItemsProvider provider, ActionItemWithMetadata item) async {
    OmiHaptics.light();
    if (!item.completed) {
      // The control answers first (ux-contract §10 Motion): the tick lands within quick, then the
      // row leaves for Completed.
      setState(() => _ticking.add(item.id));
      await Future<void>.delayed(OmiMotion.of(context).quick);
      if (!mounted) return;
    }
    final saved = await provider.updateActionItemState(item, !item.completed);
    if (mounted && _ticking.remove(item.id)) setState(() {});
    if (!saved && mounted) OmiFeedback.error(context, context.l10n.failedToUpdateActionItem);
    if (saved && !item.completed) _onActionItemCompleted();
  }

  /// Long-press menu: the same shape as memories and conversations, with Select for multi-select
  /// and the indent controls that used to hide behind a swipe.
  void _showTaskMenu(ActionItemWithMetadata item, List<ActionItemWithMetadata> categoryItems) {
    final l10n = context.l10n;
    final provider = Provider.of<ActionItemsProvider>(context, listen: false);
    final index = categoryItems.indexWhere((i) => i.id == item.id);
    final maxIndent = index <= 0 ? 0 : (categoryItems[index - 1].indentLevel + 1).clamp(0, 3);
    showOmiRowMenu(
      context,
      title: item.description,
      actions: [
        OmiMenuAction(icon: Icons.open_in_full_rounded, label: l10n.open, onSelected: () => _showEditSheet(item)),
        OmiMenuAction(
          icon: item.completed ? Icons.undo_rounded : Icons.check_circle_outline,
          label: item.completed ? l10n.markIncomplete : l10n.markComplete,
          onSelected: () => _toggleCompleted(provider, item),
        ),
        if (item.indentLevel < maxIndent)
          OmiMenuAction(
            icon: Icons.format_indent_increase_rounded,
            label: l10n.indentTask,
            onSelected: () => _incrementIndent(item.id),
          ),
        if (item.indentLevel > 0)
          OmiMenuAction(
            icon: Icons.format_indent_decrease_rounded,
            label: l10n.outdentTask,
            onSelected: () => _decrementIndent(item.id),
          ),
        OmiMenuAction(
          icon: Icons.check_box_outlined,
          label: l10n.selectOption,
          onSelected: () {
            _searchFocusNode.unfocus();
            provider.startSelectionWithItem(item.id);
          },
        ),
        OmiMenuAction(
          icon: Icons.delete_outline,
          label: l10n.delete,
          isDestructive: true,
          onSelected: () => _deleteTask(item),
        ),
      ],
    );
  }

  TaskCategory _getCategoryForItem(ActionItemWithMetadata item) =>
      categoryForItem(item, Provider.of<ActionItemsProvider>(context, listen: false).showCompletedView);

  Widget _buildTaskItemContent(
    ActionItemWithMetadata item,
    ActionItemsProvider provider,
    double indentWidth,
    List<ActionItemWithMetadata> categoryItems,
  ) {
    final indentLevel = _getIndentLevel(item);
    final goalTitle = _getGoalTitleForTask(item);
    final isSelected = provider.isSelectionMode && provider.isItemSelected(item.id);
    // Under a date or in search results a task says which project it belongs to; under its
    // project's own header that would repeat the header. Names come from the projects already
    // loaded: this never fetches, so a task simply has no label until its project is known.
    final underProjectHeader = _groupByProject && !provider.isSearching && _dueFilter == null;
    final projectName = underProjectHeader ? null : provider.projects[item.workstreamId]?.name;

    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: () {
        if (provider.isSelectionMode) {
          OmiHaptics.selection();
          provider.toggleItemSelection(item.id, cascadeIds: _visibleDescendantIds(item, categoryItems));
        } else {
          _showEditSheet(item);
        }
      },
      child: AnimatedContainer(
        duration: OmiMotion.of(context).quick,
        margin: EdgeInsets.zero,
        decoration: BoxDecoration(
          color: isSelected ? OmiColors.surface2 : Colors.transparent,
          borderRadius: OmiRadius.smAll,
        ),
        child: Padding(
          padding: EdgeInsetsDirectional.only(start: 4 + indentWidth, end: 4, top: 0, bottom: 0),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              // Indent line
              if (indentLevel > 0)
                Padding(
                  padding: const EdgeInsetsDirectional.only(end: 10),
                  child: Container(
                    width: 1.5,
                    height: 20,
                    decoration: BoxDecoration(color: OmiColors.surface3, borderRadius: OmiRadius.pillAll),
                  ),
                ),
              // Keep the text aligned and show one control for the row's current action.
              if (provider.isSelectionMode)
                Semantics(
                    selected: isSelected,
                    child:
                        SizedBox.square(dimension: 44, child: Center(child: TaskSelectionSquare(selected: isSelected))))
              else
                Semantics(
                  button: true,
                  checked: item.completed,
                  label: item.completed ? context.l10n.markIncomplete : context.l10n.markComplete,
                  child: GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onTap: () => _toggleCompleted(provider, item),
                    child: SizedBox(
                      width: 44,
                      height: 44,
                      child: Center(child: TaskCompletionMark(completed: item.completed || _ticking.contains(item.id))),
                    ),
                  ),
                ),
              // Task text
              Expanded(
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 10),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        item.description,
                        style: OmiType.callout.copyWith(
                          color: item.completed ? OmiColors.textTertiary : OmiColors.textPrimary,
                          fontWeight: FontWeight.w500,
                          letterSpacing: -0.2,
                          decoration: item.completed ? TextDecoration.lineThrough : null,
                          decorationColor: OmiColors.textTertiary,
                        ),
                      ),
                      if (projectName != null) ...[
                        const SizedBox(height: 4),
                        Row(
                          key: ValueKey('task_project_label_${item.id}'),
                          children: [
                            ExcludeSemantics(
                              child: Icon(Icons.folder_outlined, size: 14, color: OmiColors.textTertiary),
                            ),
                            const SizedBox(width: OmiSpacing.xxs),
                            Flexible(
                              child: Text(
                                projectName,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
                              ),
                            ),
                          ],
                        ),
                      ],
                      if (goalTitle != null) ...[
                        const SizedBox(height: 4),
                        Text(goalTitle, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
                      ],
                      if (item.exported && item.exportPlatform != null) ...[
                        const SizedBox(height: 4),
                        Row(
                          children: [
                            Icon(Icons.check_circle_outline, size: 12, color: OmiColors.textTertiary),
                            const SizedBox(width: 4),
                            Text(
                              context.l10n.exportedToPlatform(_exportPlatformLabel(item.exportPlatform!)),
                              style: OmiType.caption.copyWith(color: OmiColors.textTertiary),
                            ),
                          ],
                        ),
                      ],
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  String _exportPlatformLabel(String platform) {
    switch (platform) {
      case 'todoist':
        return 'Todoist';
      case 'asana':
        return 'Asana';
      case 'google_tasks':
        return 'Google Tasks';
      case 'clickup':
        return 'ClickUp';
      case 'apple_reminders':
        return 'Reminders';
      default:
        return platform;
    }
  }

  void _showEditSheet(ActionItemWithMetadata item) {
    showActionItemFormSheet(context, actionItem: item);
  }
}

/// Vertical padding of a task section header: the space above the label line
/// and the sliver of space between it and the first task row.
const EdgeInsets _sectionHeaderLinePadding = EdgeInsets.only(top: 16, bottom: 4);

/// A section header's label ("TODAY", "OVERDUE").
// Title Case like OmiSectionHeader (the contract's section header is not all caps), at a label's
// size so the groups stay quieter than the page title.
final TextStyle _sectionLabelStyle = OmiType.footnote.copyWith(
  color: OmiColors.textTertiary,
  fontWeight: FontWeight.w600,
);

/// The count beside a section header, read out as "3 tasks" rather than a bare number.
class _SectionCount extends StatelessWidget {
  const _SectionCount(this.count);

  final int count;

  @override
  Widget build(BuildContext context) {
    return Text(
      '$count',
      semanticsLabel: context.l10n.tasksCountLabel(count),
      style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
    );
  }
}

/// A tappable part of a task section header.
///
/// Section headers are one 12pt line of text, which made the collapse chevrons
/// ~19pt targets and the "clear completed" ✕ a 14pt one. A task row starts 4pt
/// below the line, so there is no room to grow a target downwards. Instead the
/// header's vertical padding moves inside each child ([_sectionHeaderLinePadding])
/// and the tappable ones own it, plus [reach] of width on the side that faces
/// the header's Spacer. The child stays where it was on the text line and
/// nothing in the list moves; the target becomes the header's full 36pt height.
class _SectionHeaderTapTarget extends StatelessWidget {
  const _SectionHeaderTapTarget({required this.onTap, required this.child, required this.reach, this.semanticLabel});

  final VoidCallback onTap;
  final Widget child;
  final EdgeInsetsDirectional reach;
  final String? semanticLabel;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: semanticLabel,
      child: GestureDetector(
        onTap: onTap,
        behavior: HitTestBehavior.opaque,
        child: Padding(padding: reach.add(_sectionHeaderLinePadding), child: child),
      ),
    );
  }
}

class _TaskSection {
  const _TaskSection({required this.header, required this.items});
  final Widget header;
  final List<ActionItemWithMetadata> items;
}
