import 'dart:async';

import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';
import 'package:omi/widgets/shimmer_with_timeout.dart';

import 'package:omi/backend/http/api/knowledge_graph_api.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/ui_guidelines.dart';
import 'package:omi/widgets/extensions/functions.dart';
import 'widgets/memory_dialog.dart';
import 'widgets/memory_edit_sheet.dart';
import 'widgets/memory_graph_page.dart';
import 'widgets/memory_history_status_banner.dart';
import 'widgets/memory_item.dart';
import 'widgets/memory_management_sheet.dart';
import 'widgets/memories_load_error.dart';

class MemoriesPage extends StatefulWidget {
  const MemoriesPage({super.key, this.showMindMap = true, this.loadGraph = KnowledgeGraphApi.getKnowledgeGraph});

  /// The live graph preview at the top. The graph needs a real canvas and network, so harnesses
  /// that pump the page without them turn it off.
  final bool showMindMap;

  /// Where the graph preview loads from; harnesses pass a fixture.
  @visibleForTesting
  final Future<Map<String, dynamic>> Function() loadGraph;

  @override
  State<MemoriesPage> createState() => MemoriesPageState();
}

class MemoriesPageState extends State<MemoriesPage> with AutomaticKeepAliveClientMixin {
  @override
  bool get wantKeepAlive => true;

  final TextEditingController _searchController = TextEditingController();
  final ScrollController _scrollController = ScrollController();

  bool _isInitialLoad = true;
  String? _highlightedMemoryId;
  Timer? _highlightTimer;

  Future<void> _createMemory(MemoriesProvider provider) async {
    final existingIds = provider.memories.map((m) => m.id).toSet();
    final saved = await showMemoryDialog(context, provider);
    if (!mounted || saved != true) return;
    final added = provider.memories.where((m) => !existingIds.contains(m.id));
    if (added.isEmpty) return;
    _highlightTimer?.cancel();
    setState(() => _highlightedMemoryId = added.last.id);
    _highlightTimer = Timer(const Duration(seconds: 3), () {
      if (mounted) setState(() => _highlightedMemoryId = null);
    });
  }

  @override
  void dispose() {
    _highlightTimer?.cancel();
    _searchController.dispose();
    _scrollController.dispose();
    super.dispose();
  }

  @override
  void initState() {
    super.initState();
    // The search lives on the app-wide provider, so it outlives this page: it is still applied when
    // you come back, and Global Search sets it before opening the page. Show it in the field, or the
    // list stays filtered under an empty search box with no clear button.
    _searchController.text = context.read<MemoriesProvider>().searchQuery;
    (() async {
      final provider = context.read<MemoriesProvider>();
      try {
        await provider.init();
      } finally {
        // Always leave the initial-load state, even if init() threw. Otherwise
        // `provider.loading && _isInitialLoad` stays true and the page is stuck
        // on the loading skeleton forever.
        if (mounted) {
          setState(() {
            _isInitialLoad = false;
          });
        }
      }
    }).withPostFrameCallback();
  }

  Widget _buildHeader(MemoriesProvider provider, {required bool loading, required int resultCount}) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, 10),
      child: Row(
        children: [
          Expanded(
            child: Consumer<HomeProvider>(
              builder: (context, home, child) => OmiSearchField(
                placeholder: context.l10n.searchMemories,
                controller: _searchController,
                focusNode: loading ? null : home.memoriesSearchFieldFocusNode,
                onChanged: provider.setSearchQuery,
                onCleared: () => PlatformManager.instance.analytics.memorySearchCleared(provider.memories.length),
                onSubmitted: (value) {
                  if (value.isNotEmpty) {
                    PlatformManager.instance.analytics.memorySearched(value, resultCount);
                  }
                },
              ),
            ),
          ),
          const SizedBox(width: OmiSpacing.xxs),
          OmiIconButton.filled(
            icon: const FaIcon(FontAwesomeIcons.sliders, size: 16),
            label: context.l10n.memoryManagement,
            diameter: 40,
            onPressed: loading ? null : () => _showMemoryManagementSheet(context, provider),
          ),
        ],
      ),
    );
  }

  /// The account has no memories at all (not a search or filter with no matches).
  bool _showsFirstMemoryAction(MemoriesProvider provider, bool hasMemories) =>
      !(provider.loading && _isInitialLoad) &&
      !provider.showLoadError &&
      !hasMemories &&
      provider.searchQuery.isEmpty &&
      !provider.filterThisDeviceOnly;

  Widget _buildEmptyState(MemoriesProvider provider, bool hasMemories) {
    final l10n = context.l10n;
    final searching = provider.searchQuery.isNotEmpty;
    final filtered = hasMemories || provider.filterThisDeviceOnly;
    return KeyedSubtree(
      key: const Key('memories_empty_state'),
      child: OmiEmptyState(
        icon: searching ? Icons.search_off_rounded : Icons.psychology_outlined,
        title: searching
            ? l10n.noMemoriesFound
            : filtered
                ? l10n.noMemoriesInCategories
                : l10n.noMemoriesYet,
        action: OmiButton(
          key: const Key('memories_empty_action'),
          variant: searching || filtered ? OmiButtonVariant.secondary : OmiButtonVariant.primary,
          size: OmiButtonSize.compact,
          label: searching
              ? l10n.clearSearch
              : filtered
                  ? l10n.resetFilters
                  : l10n.addFirstMemory,
          onPressed: () {
            if (searching) {
              _searchController.clear();
              provider.setSearchQuery('');
            } else if (filtered) {
              provider.clearCategoryFilter();
              provider.setFilterThisDeviceOnly(false);
              provider.setCollectionView(MemoryCollectionView.all);
            } else {
              _createMemory(provider);
            }
          },
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    return Consumer<MemoriesProvider>(
      builder: (context, provider, _) {
        // Keep the original rows for Undo and failed deletes. A confirmed delete must still
        // hide its rows after the conversation provider retires the pending entry.
        final pending = context.select<ConversationProvider?, Set<String>>(
          (conversations) => conversations?.memoriesToDelete.keys.toSet() ?? const {},
        );
        final deleted = SharedPreferencesUtil().confirmedConversationDeletionIds..addAll(pending);
        bool hidden(Memory memory) => memory.comesOnlyFromConversations(deleted);
        // filteredMemories filters (and, while searching, lowercases) every
        // memory. Take it once per build: reading it per row made each row
        // built during a scroll cost O(all memories).
        final visibleMemories = provider.filteredMemories;
        if (deleted.isNotEmpty) visibleMemories.removeWhere(hidden);
        final hasMemories = visibleMemories.isNotEmpty || provider.memories.any((memory) => !hidden(memory));
        return Scaffold(
          backgroundColor: OmiColors.surface0,
          appBar: AppBar(leading: const OmiBackButton(), title: Text(context.l10n.memories)),
          body: Stack(
            children: [
              RefreshIndicator(
                onRefresh: () async {
                  OmiHaptics.medium();
                  await provider.init();
                },
                child: provider.loading && _isInitialLoad
                    ? CustomScrollView(
                        physics: const AlwaysScrollableScrollPhysics(),
                        slivers: [
                          SliverToBoxAdapter(child: _buildHeader(provider, loading: true, resultCount: 0)),
                          SliverFillRemaining(child: _buildShimmerMemoryList()),
                        ],
                      )
                    : CustomScrollView(
                        controller: _scrollController,
                        physics: const AlwaysScrollableScrollPhysics(),
                        slivers: [
                          // The mind map leads the page (it moved here from Home); tap to expand.
                          if (widget.showMindMap && provider.searchQuery.isEmpty && hasMemories)
                            SliverToBoxAdapter(child: MemoryMindMapPreview(loadGraph: widget.loadGraph)),
                          SliverToBoxAdapter(
                            child: _buildHeader(provider, loading: false, resultCount: visibleMemories.length),
                          ),
                          if (provider.showPartialLoadError)
                            SliverToBoxAdapter(
                              child: MemoriesPartialLoadBanner(onRetry: () => provider.loadMemories()),
                            ),
                          if (provider.showHistory &&
                              (provider.ledgerHistoryTruncated || provider.ledgerHistoryHasMore))
                            SliverToBoxAdapter(
                              child: Padding(
                                padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
                                child: MemoryHistoryStatusBanner(
                                  onLoadMore: provider.ledgerHistoryHasMore ? provider.loadMoreHistory : null,
                                ),
                              ),
                            ),
                          if (provider.showLoadError || visibleMemories.isEmpty)
                            SliverFillRemaining(
                              hasScrollBody: false,
                              child: MemoriesEmptyOrError(
                                showLoadError: provider.showLoadError,
                                onRetry: () => provider.loadMemories(),
                                emptyState: _buildEmptyState(provider, hasMemories),
                              ),
                            )
                          else
                            SliverPadding(
                              padding: const EdgeInsets.only(top: 8, left: 16, right: 16, bottom: 120),
                              sliver: SliverList(
                                delegate: SliverChildBuilderDelegate((context, index) {
                                  final memory = visibleMemories[index];
                                  return MemoryItem(
                                    memory: memory,
                                    highlighted: memory.id == _highlightedMemoryId,
                                    provider: provider,
                                    onTap:
                                        (BuildContext context, Memory tappedMemory, MemoriesProvider tappedProvider) {
                                      PlatformManager.instance.analytics.memoryListItemClicked(tappedMemory);
                                      _showQuickEditSheet(context, tappedMemory, tappedProvider);
                                    },
                                  );
                                }, childCount: visibleMemories.length),
                              ),
                            ),
                        ],
                      ),
              ),
              // The empty state's "Add your first memory" is how the page gets its first row (ux-contract
              // §13: one action), so the add button joins once there is a memory.
              if (!_showsFirstMemoryAction(provider, hasMemories))
                Positioned(
                  right: 20,
                  bottom: 100,
                  // One named node: FloatingActionButton's tooltip names a wrapper, not the button.
                  child: Semantics(
                    button: true,
                    label: context.l10n.createMemoryTooltip,
                    excludeSemantics: true,
                    onTap: () => _createMemory(provider),
                    child: FloatingActionButton(
                      heroTag: 'memories_fab',
                      onPressed: () {
                        _createMemory(provider);
                        PlatformManager.instance.analytics.memoriesPageCreateMemoryBtn();
                      },
                      backgroundColor: OmiColors.accent,
                      foregroundColor: OmiColors.onAccent,
                      child: const Icon(Icons.add),
                    ),
                  ),
                ),
            ],
          ),
        );
      },
    );
  }

  Widget _buildShimmerMemoryList() {
    return Padding(
      padding: const EdgeInsets.only(top: 8, left: 16, right: 16, bottom: 120),
      child: ListView.builder(
        itemCount: 8, // Show 8 shimmer items
        itemBuilder: (context, index) {
          return ShimmerWithTimeout(
            baseColor: OmiColors.surface1,
            highlightColor: OmiColors.surface3,
            child: Container(
              margin: const EdgeInsets.only(bottom: AppStyles.spacingM),
              height: 88, // Approximate height of a memory item
              decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.mdAll),
            ),
          );
        },
      ),
    );
  }

  void _showQuickEditSheet(BuildContext context, Memory memory, MemoriesProvider provider) {
    showMemoryQuickEditSheet(context, memory, provider);
  }

  void scrollToTop() {
    if (_scrollController.hasClients) {
      _scrollController.animateTo(0.0, duration: OmiMotion.emphasizedDuration, curve: OmiMotion.emphasizedCurve);
    }
  }

  void _showMemoryManagementSheet(BuildContext context, MemoriesProvider provider) {
    PlatformManager.instance.analytics.memoriesManagementSheetOpened();
    showOmiSheet<void>(
      context: context,
      title: context.l10n.memoryManagement,
      padding: EdgeInsets.zero,
      builder: (context) => MemoryManagementSheet(provider: provider),
    );
  }
}

/// The mind map preview at the top of Memories: a compact skeleton while the graph loads, a
/// zoomed-out, non-interactive graph that opens the full graph on tap, or one Try Again row when
/// it fails. It loads on its own; the list below never waits on it.
class MemoryMindMapPreview extends StatelessWidget {
  const MemoryMindMapPreview({super.key, this.loadGraph = KnowledgeGraphApi.getKnowledgeGraph});

  final Future<Map<String, dynamic>> Function() loadGraph;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 4),
      child: MemoryGraphPage(
        embedded: true,
        preview: true,
        showAppBar: false,
        showShareButton: false,
        trackOpenEvent: false,
        initialZoom: 0.6,
        loadGraph: loadGraph,
        onOpen: () => routeToPage(context, const MemoryGraphPage(trackOpenEvent: false)),
      ),
    );
  }
}
