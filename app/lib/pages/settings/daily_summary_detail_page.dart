import 'dart:async';

import 'package:omi/pages/paywall/value_moment_paywall.dart';
import 'package:omi/services/app_review_service.dart';
import 'package:omi/widgets/app_review_prompt.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:share_plus/share_plus.dart';

import 'package:omi/backend/http/api/conversations.dart' as conversations_api;
import 'package:omi/backend/http/api/users.dart'
    show deleteDailySummary, getDailySummary, regenerateDailySummary, setDailySummaryVisibility;
import 'package:omi/backend/http/api/conversations.dart' show ConversationApi;
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/http/api/review.dart' as review_api;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/activity/activity_log_page.dart';
import 'package:omi/pages/activity/change_batches.dart';
import 'package:omi/pages/conversations/background_conversations.dart';
import 'package:omi/pages/action_items/day_tasks_page.dart';
import 'package:omi/pages/conversation_detail/maps_util.dart';
import 'package:omi/pages/conversations/day_conversations_page.dart';
import 'package:omi/pages/conversations/widgets/daily_summaries_list.dart' show parseRecapDate;
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/settings/day_page_sections.dart';
import 'package:omi/pages/settings/recap_metric_pages.dart';
import 'package:omi/services/recap_events.dart';
import 'package:omi/utils/daily_summary_journey.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/share_links.dart';
import 'package:omi/utils/share_sheet.dart';
import 'package:omi/widgets/components/memory_review_card.dart';
import 'package:omi/widgets/omi_map_preview.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/other/temp.dart';

class DailySummaryDetailPage extends StatefulWidget {
  final String summaryId;
  final DailySummary? summary; // Can pass directly if already loaded

  final DayConversationsFetcher? dayConversationsFetcher;
  final DayTasksFetcher? dayTasksFetcher;

  /// The changes Dream made, for the day's one-line note; defaults to `GET /v1/review/changes`.
  final Future<ApiResult<ReviewChangesPage>> Function({String? cursor})? loadChanges;

  const DailySummaryDetailPage({
    super.key,
    required this.summaryId,
    this.summary,
    this.dayConversationsFetcher,
    this.dayTasksFetcher,
    this.loadChanges,
  });

  @override
  State<DailySummaryDetailPage> createState() => _DailySummaryDetailPageState();
}

class _DailySummaryDetailPageState extends State<DailySummaryDetailPage> with SingleTickerProviderStateMixin {
  DailySummary? _summary;
  bool _isLoading = true;
  bool _loadFailed = false;
  bool _isSharing = false;
  bool _isDeleting = false;
  bool _isRegenerating = false;

  /// The day's background conversations: Home leaves them out, so the recap lists them.
  List<ServerConversation> _background = const [];

  /// The day's other conversations, newest first: the Day page's Conversations section.
  List<ServerConversation> _dayConversations = const [];

  /// What Dream changed that day (changes not undone), for the one-line note.
  ({int people, int other}) _dreamCounts = (people: 0, other: 0);
  late AnimationController _animationController;
  late Animation<double> _fadeAnimation;

  @override
  void initState() {
    super.initState();
    _animationController = AnimationController(duration: const Duration(milliseconds: 800), vsync: this);
    _fadeAnimation = CurvedAnimation(parent: _animationController, curve: Curves.easeOut);
    _loadSummary();
  }

  @override
  void dispose() {
    _animationController.dispose();
    super.dispose();
  }

  Future<void> _loadSummary() async {
    if (widget.summary != null) {
      setState(() {
        _summary = widget.summary;
        _isLoading = false;
      });
      _animationController.forward();
      // Track page view
      PlatformManager.instance.analytics.dailySummaryDetailViewed(
        summaryId: widget.summaryId,
        date: widget.summary!.date,
        source: 'direct',
      );
      _loadBackground(widget.summary!);
      _loadDreamChanges(widget.summary!);
      return;
    }

    final DailySummary? summary;
    try {
      summary = await getDailySummary(widget.summaryId);
    } catch (e) {
      Logger.debug('Daily summary did not load: $e');
      if (!mounted) return;
      setState(() {
        _isLoading = false;
        _loadFailed = true;
      });
      return;
    }
    if (mounted) {
      setState(() {
        _summary = summary;
        _isLoading = false;
      });
      _animationController.forward();
      // Track page view
      if (summary != null) {
        PlatformManager.instance.analytics.dailySummaryDetailViewed(
          summaryId: widget.summaryId,
          date: summary.date,
          source: 'api_fetch',
        );
        _loadBackground(summary);
        _loadDreamChanges(summary);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return PopScope<Object?>(
      onPopInvokedWithResult: _offerProAfterRecap,
      child: Scaffold(
        backgroundColor: OmiColors.surface0,
        // Elsewhere the recap's own header, which scrolls away, holds them.
        appBar: OmiSideRail.shownIn(context)
            ? OmiPageBar(
                leading: const OmiBackButton(),
                actions: _summary == null ? null : _actions(context),
              )
            : null,
        body: _isLoading
            ? const OmiLoadingState()
            : _summary == null
                ? (_loadFailed ? _buildLoadFailed() : _buildNotFound())
                : _buildContent(),
      ),
    );
  }

  /// The reader left a recap they read (deleting it, or finding it empty, is not reading it). The page
  /// is going away, so the offer opens from its navigator.
  void _offerProAfterRecap(bool didPop, Object? result) {
    if (!didPop || result != null || _isDeleting || (_summary?.overview.trim() ?? '').isEmpty) return;
    unawaited(ValueMomentPaywall.proMoment(Navigator.of(context).context, ProMoment.dailyRecap));
  }

  Future<void> _shareSummary() async {
    final summary = _summary;
    if (summary == null || _isSharing) return;
    setState(() => _isSharing = true);
    try {
      final shared = await setDailySummaryVisibility(widget.summaryId);
      if (!shared) {
        if (mounted) OmiFeedback.error(context, context.l10n.failedToShareRecap);
        return;
      }
      final sid = newShareId();
      final url = recapShareUrl(widget.summaryId, sid: sid);
      final outcome = await SharePlus.instance.share(
        ShareParams(uri: Uri.parse(url), subject: summary.headline, sharePositionOrigin: shareSheetOrigin()),
      );
      final targetApp = outcome.status == ShareResultStatus.success ? shareTargetApp(outcome.raw) : null;
      PlatformManager.instance.analytics.track('Daily Summary Shared', properties: {
        'summary_id': widget.summaryId,
        'date': summary.date,
        'share_id': sid,
        if (targetApp != null) 'target_app': targetApp,
      });
    } finally {
      if (mounted) setState(() => _isSharing = false);
    }
  }

  Future<void> _openConversation(String? conversationId) async {
    if (conversationId == null || conversationId.isEmpty) return;

    // Track conversation click
    if (_summary != null) {
      PlatformManager.instance.analytics.dailySummaryConversationClicked(
        summaryId: widget.summaryId,
        conversationId: conversationId,
        source: 'daily_summary_detail',
      );
    }

    // Show loading indicator
    showDialog(
      context: context,
      barrierDismissible: false,
      builder: (context) => const Center(child: OmiSpinner(size: OmiSpinnerSize.large)),
    );

    try {
      final conversation = await conversations_api.getConversationById(conversationId);
      if (!mounted) return;
      Navigator.pop(context); // Dismiss loading

      if (conversation != null) {
        routeToPage(context, ConversationDetailPage(conversation: conversation));
      } else {
        OmiFeedback.error(context, context.l10n.couldNotLoadPage);
      }
    } catch (e) {
      if (!mounted) return;
      Navigator.pop(context); // Dismiss loading
      OmiFeedback.error(context, context.l10n.couldNotLoadPage);
    }
  }

  /// Pops the page with ``{deleted: true, summaryId}`` so the caller list
  /// can optimistically remove the card without re-fetching.
  Future<void> _deleteRecap() async {
    if (_isDeleting) return;
    setState(() => _isDeleting = true);

    final success = await deleteDailySummary(widget.summaryId);
    // Announce before the mounted check: every recap surface must drop it, even if this page is gone.
    if (success) announceRecapDeleted(widget.summaryId);
    if (!mounted) return;

    final summary = _summary;
    const analyticsSource = 'daily_summary_detail';
    if (success) {
      PlatformManager.instance.analytics.dailySummaryDeleted(
        summaryId: widget.summaryId,
        date: summary?.date ?? '',
        source: analyticsSource,
      );
      OmiFeedback.confirm(context, context.l10n.recapDeletedSnackbar);
      omiPop(context, {'deleted': true, 'summaryId': widget.summaryId});
    } else {
      PlatformManager.instance.analytics.dailySummaryDeleteFailed(
        summaryId: widget.summaryId,
        date: summary?.date ?? '',
        source: analyticsSource,
      );
      setState(() => _isDeleting = false);
      OmiFeedback.error(context, context.l10n.recapDeleteFailed);
    }
  }

  /// Bottom sheet menu opened by the SliverAppBar's 3-dot icon.
  Future<void> _showActionsSheet() async {
    if (_summary == null) return;
    await showOmiSheet<void>(
      context: context,
      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, 0, OmiSpacing.md, OmiSpacing.md),
      builder: (sheetCtx) => OmiSettingsGroup(
        children: [
          OmiSettingsRow(
            leading: const Icon(Icons.refresh),
            title: context.l10n.regenerateRecap,
            showChevron: false,
            onTap: () {
              Navigator.pop(sheetCtx);
              _regenerateRecap();
            },
          ),
          OmiSettingsRow(
            leading: const Icon(Icons.delete_outline),
            title: context.l10n.deleteRecap,
            isDestructive: true,
            showChevron: false,
            onTap: () {
              Navigator.pop(sheetCtx);
              _confirmDelete();
            },
          ),
        ],
      ),
    );
  }

  /// Re-runs LLM generation server-side and overwrites the same doc in place.
  /// Shows a blocking spinner because the call can take several seconds and
  /// the user is staring at stale content until it returns.
  Future<void> _regenerateRecap() async {
    if (_isRegenerating || _summary == null) return;
    setState(() => _isRegenerating = true);

    // Capture the navigator BEFORE the await so we can dismiss the spinner
    // unconditionally — even if the widget unmounts mid-flight (route
    // popped from outside, OS kills the activity), the navigator is still
    // alive and pop() works without needing a valid widget context.
    final rootNavigator = Navigator.of(context, rootNavigator: true);

    // Fullscreen blocking spinner — barrierDismissible=false so the user
    // can't half-cancel and get into a torn state.
    showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (_) => const Center(child: OmiSpinner(size: OmiSpinnerSize.large)),
    );

    final result = await regenerateDailySummary(widget.summaryId);

    // Dismiss spinner first, then bail if widget is gone. Order matters:
    // mounted check before pop would orphan the dialog on dispose.
    if (rootNavigator.canPop()) {
      rootNavigator.pop();
    }
    if (!mounted) return;

    if (result.success && result.summary != null) {
      setState(() {
        _summary = result.summary;
        _isRegenerating = false;
      });
      OmiFeedback.confirm(context, context.l10n.recapRegeneratedSnackbar);
    } else {
      setState(() => _isRegenerating = false);
      final message = result.statusCode == 429
          ? (result.errorDetail ?? context.l10n.recapRegenerateCooldown)
          : result.statusCode == 400
              ? (result.errorDetail ?? context.l10n.recapRegenerateNoConversations)
              : context.l10n.recapRegenerateFailed;
      OmiFeedback.error(context, message);
    }
  }

  Future<void> _confirmDelete() async {
    final confirmed = await showDeleteRecapConfirmDialog(context);
    if (confirmed == true) {
      await _deleteRecap();
    }
  }

  Widget _buildLoadFailed() {
    return SafeArea(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const OmiBackButton(),
          Expanded(
            child: OmiErrorState(
              message: context.l10n.checkConnectionTryAgain,
              onRetry: () {
                setState(() {
                  _isLoading = true;
                  _loadFailed = false;
                });
                _loadSummary();
              },
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildNotFound() {
    return SafeArea(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const OmiBackButton(),
          Expanded(
            child: OmiEmptyState(
              icon: Icons.inbox_outlined,
              title: context.l10n.summaryNotFound,
              action: OmiButton.secondary(
                label: context.l10n.goBack,
                size: OmiButtonSize.compact,
                onPressed: () => omiPop(context),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildContent() {
    final summary = _summary!;
    return AppReviewPrompt(
      contentId: summary.id,
      moment: AppReviewMoment.dailySummaryRead,
      enabled: !_isLoading && !_isSharing && !_isDeleting && !_isRegenerating && summary.overview.trim().isNotEmpty,
      child: FadeTransition(
        opacity: _fadeAnimation,
        child: CustomScrollView(
          slivers: [
            _buildHeader(summary),
            SliverPadding(
              padding: EdgeInsets.fromLTRB(20, 0, 20, OmiPanes.scrollEnd(context, 100)),
              sliver: SliverList(
                delegate: SliverChildListDelegate([
                  _buildOverviewCard(summary),
                  const SizedBox(height: 24),
                  _buildStatsRow(summary),
                  if (summary.highlights.isNotEmpty) ...[const SizedBox(height: 32), _buildHighlightsSection(summary)],
                  if (summary.actionItems.isNotEmpty) ...[
                    const SizedBox(height: 32),
                    _buildActionItemsSection(summary)
                  ],
                  if (summary.unresolvedQuestions.isNotEmpty) ...[
                    const SizedBox(height: 32),
                    _buildUnresolvedQuestionsSection(summary),
                  ],
                  if (summary.decisionsMade.isNotEmpty) ...[
                    const SizedBox(height: 32),
                    _buildDecisionsMadeSection(summary),
                  ],
                  if (summary.memoriesLearned.isNotEmpty) ...[
                    const SizedBox(height: 32),
                    _buildMemoriesLearnedSection(summary),
                  ],
                  if (summary.knowledgeNuggets.isNotEmpty) ...[
                    const SizedBox(height: 32),
                    _buildKnowledgeNuggetsSection(summary),
                  ],
                  if (summary.locations.isNotEmpty) ...[const SizedBox(height: 32), _buildLocationsMap(summary)],
                  if (_dreamCounts.people > 0 || _dreamCounts.other > 0) ...[
                    const SizedBox(height: 32),
                    DreamDayRow(
                      people: _dreamCounts.people,
                      other: _dreamCounts.other,
                      onReview: () => openActivityLog(context, source: 'day_page'),
                    ),
                  ],
                  if (_dayConversations.isNotEmpty) ...[
                    const SizedBox(height: 32),
                    DayConversationsSection(
                      title: _buildSectionTitle(context.l10n.conversations),
                      conversations: _dayConversations,
                      onRetried: () => _loadBackground(summary),
                    ),
                  ],
                  if (_background.isNotEmpty) ...[const SizedBox(height: 32), _buildBackgroundSection()],
                ]),
              ),
            ),
          ],
        ),
      ),
    );
  }

  /// Share and More: in the header, or in iPhone Duo's side rail.
  List<Widget> _actions(BuildContext context, {Color? fill}) => [
        OmiIconButton.filled(
          icon: _isSharing ? const OmiSpinner(size: OmiSpinnerSize.small) : const Icon(Icons.share_outlined),
          label: context.l10n.share,
          fillColor: fill,
          onPressed: _isSharing ? null : _shareSummary,
        ),
        OmiIconButton.filled(
          icon: _isDeleting ? const OmiSpinner(size: OmiSpinnerSize.small) : const Icon(Icons.more_horiz),
          label: context.l10n.moreOptions,
          fillColor: fill,
          onPressed: _isDeleting ? null : _showActionsSheet,
        ),
      ];

  Widget _buildHeader(DailySummary summary) {
    final rail = OmiSideRail.shownIn(context);
    return SliverAppBar(
      expandedHeight: rail ? 104 : 150,
      toolbarHeight: rail ? 0 : kToolbarHeight,
      automaticallyImplyLeading: false,
      pinned: !rail,
      backgroundColor: OmiColors.surface0,
      leading: rail ? null : Center(child: OmiBackButton.circled(fillColor: OmiColors.surface3)),
      actions: rail ? null : [..._actions(context, fill: OmiColors.surface3), const SizedBox(width: 8)],
      flexibleSpace: FlexibleSpaceBar(
        background: Container(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              // Neutral header wash (INV-UI-1: no purple).
              // Beside the side rail the header starts below the screen's edge, where a wash would show as a box.
              colors: [rail ? OmiColors.surface0 : OmiColors.surface2, OmiColors.surface0],
            ),
          ),
          child: SafeArea(
            bottom: false,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(20, 0, 20, 16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  const Spacer(),
                  // What the recap covers above emoji and title: its window, or the day on older recaps.
                  Text(
                    summary.hasWindow
                        ? OmiDateFormat.of(context).windowRange(summary.windowStart!, summary.windowEnd!)
                        : summary.formattedDate,
                    style: TextStyle(
                      color: OmiColors.textPrimary.withValues(alpha: 0.6),
                      fontSize: 13,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                  const SizedBox(height: 8),
                  // Emoji and title row
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(summary.dayEmoji, style: const TextStyle(fontSize: 32)),
                      const SizedBox(width: 12),
                      Expanded(
                        child: Text(
                          summary.headline,
                          style: TextStyle(
                            color: OmiColors.textPrimary,
                            fontSize: 22,
                            fontWeight: FontWeight.bold,
                            height: 1.2,
                          ),
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildOverviewCard(DailySummary summary) {
    return Text(summary.overview, style: TextStyle(color: OmiColors.textPrimary, fontSize: 15, height: 1.5));
  }

  Widget _buildStatsRow(DailySummary summary) {
    final l10n = context.l10n;
    final recapDay = parseRecapDate(summary.date);
    final stats = summary.stats;
    // Older calendar-day recaps carry no conversation list; they keep the day pages.
    final listed = summary.conversationRefs.isNotEmpty;
    final memories = stats.memoriesCreated ?? summary.memoriesLearned.length;
    final items = <Widget>[
      _buildStatItem(
        FontAwesomeIcons.message,
        '${summary.conversationCount}',
        key: const ValueKey('recap_conversations_stat'),
        semanticsLabel: l10n.conversationCount(summary.conversationCount),
        onTap: listed
            ? () => routeToPage(context, RecapConversationsPage(summary: summary))
            : recapDay == null
                ? null
                : () => routeToPage(
                    context, DayConversationsPage(date: recapDay, fetchConversations: widget.dayConversationsFetcher)),
      ),
      _buildStatItem(
        FontAwesomeIcons.clock,
        stats.formattedDuration,
        key: const ValueKey('recap_recorded_stat'),
        semanticsLabel: '${l10n.recapRecordedTitle}, ${stats.formattedDuration}',
        onTap: listed ? () => routeToPage(context, RecapRecordedPage(summary: summary)) : null,
      ),
      _buildStatItem(
        FontAwesomeIcons.circleCheck,
        '${stats.actionItemsCount}',
        key: const ValueKey('recap_tasks_stat'),
        semanticsLabel: l10n.tasksCountLabel(stats.actionItemsCount),
        onTap: summary.hasWindow
            ? () => routeToPage(context, RecapTasksPage(summary: summary))
            : recapDay == null
                ? null
                : () => routeToPage(context, DayTasksPage(date: recapDay, fetchTasks: widget.dayTasksFetcher)),
      ),
      if (memories > 0)
        _buildStatItem(
          FontAwesomeIcons.brain,
          '$memories',
          key: const ValueKey('recap_memories_stat'),
          semanticsLabel: '${l10n.memories}, $memories',
          onTap: () => routeToPage(context, RecapMemoriesPage(summary: summary)),
        ),
      // Screen time exists only for people who run Omi for Mac.
      if ((stats.watchingMinutes ?? 0) > 0)
        _buildStatItem(
          FontAwesomeIcons.eye,
          stats.formattedWatchingDuration!,
          key: const ValueKey('recap_screen_time_stat'),
          semanticsLabel: '${l10n.recapScreenTimeTitle}, ${stats.formattedWatchingDuration}',
          onTap: () => routeToPage(context, RecapScreenTimePage(summary: summary)),
        ),
    ];
    return LayoutBuilder(
      builder: (context, constraints) {
        final columns = items.length > 3 ? 3 : items.length;
        final itemWidth = (constraints.maxWidth - (columns - 1) * 8) / columns;
        return Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [for (final item in items) SizedBox(width: itemWidth, child: item)],
        );
      },
    );
  }

  Widget _buildStatItem(FaIconData icon, String value, {Key? key, VoidCallback? onTap, String? semanticsLabel}) {
    final tile = Container(
      constraints: const BoxConstraints(minHeight: kOmiMinTapTarget),
      padding: const EdgeInsets.symmetric(vertical: 14, horizontal: 12),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          FaIcon(icon, color: OmiColors.textSecondary, size: 14),
          const SizedBox(width: 8),
          Text(
            value,
            style: TextStyle(color: OmiColors.textPrimary, fontSize: 15, fontWeight: FontWeight.w600),
          ),
          if (onTap != null) ...[
            const SizedBox(width: OmiSpacing.xxs),
            Icon(Icons.chevron_right, color: OmiColors.textTertiary, size: 14),
          ],
        ],
      ),
    );
    if (onTap == null) {
      return KeyedSubtree(key: key, child: tile);
    }
    return Semantics(
      key: key,
      button: true,
      label: semanticsLabel,
      child: Material(
        color: Colors.transparent,
        borderRadius: OmiRadius.lgAll,
        child: InkWell(borderRadius: OmiRadius.lgAll, onTap: onTap, child: tile),
      ),
    );
  }

  // Format time from "17:00" to "5PM" format
  String _formatTimeTo12Hour(String? timeStr) {
    if (timeStr == null || timeStr.isEmpty) return '';
    final parts = timeStr.split(':');
    if (parts.length != 2) return timeStr;
    final hours = int.tryParse(parts[0]) ?? 0;
    final minutes = int.tryParse(parts[1]) ?? 0;
    final period = hours >= 12 ? 'PM' : 'AM';
    final hour12 = hours == 0 ? 12 : (hours > 12 ? hours - 12 : hours);
    if (minutes == 0) {
      return '$hour12$period';
    } else {
      return '$hour12:${minutes.toString().padLeft(2, '0')}$period';
    }
  }

  Widget _buildLocationsMap(DailySummary summary) {
    final timelineLocations = buildTimelineLocations(summary.locations, unknownLabel: context.l10n.unknown);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildSectionTitle(context.l10n.yourDaysJourney),
        const SizedBox(height: 16),
        ClipRRect(
          borderRadius: BorderRadius.circular(24),
          child: GestureDetector(
            onTap: () {
              if (summary.locations.isNotEmpty) {
                // Apple Maps cannot take waypoints via map_launcher, so the
                // preview opens the day's first stop; each timeline row below
                // opens its own stop.
                MapsUtil.launchMap(summary.locations.first.latitude, summary.locations.first.longitude);
              }
            },
            child: SizedBox(
              width: double.infinity,
              height: 200,
              child: OmiMapPreview(
                key: const ValueKey('daily_summary_journey_preview'),
                pins: [
                  for (final location in summary.locations)
                    OmiMapPin(latitude: location.latitude, longitude: location.longitude),
                ],
              ),
            ),
          ),
        ),
        const SizedBox(height: 16),
        // Timeline list
        ...timelineLocations.asMap().entries.map((entry) {
          final index = entry.key;
          final location = entry.value;

          return _buildTimelineItem(location, index);
        }),
      ],
    );
  }

  Widget _buildHighlightsSection(DailySummary summary) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildSectionTitle(context.l10n.highlights),
        const SizedBox(height: 12),
        ...summary.highlights.map((highlight) {
          return GestureDetector(
            onTap: () {
              if (highlight.conversationIds.isNotEmpty) {
                _openConversation(highlight.conversationIds.first);
              }
            },
            child: Container(
              margin: const EdgeInsets.only(bottom: 8),
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(16)),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(highlight.emoji, style: const TextStyle(fontSize: 20)),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          highlight.topic,
                          style: TextStyle(color: OmiColors.textPrimary, fontSize: 15, fontWeight: FontWeight.w600),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          highlight.summary,
                          style: TextStyle(color: OmiColors.textSecondary, fontSize: 13, height: 1.3),
                        ),
                      ],
                    ),
                  ),
                  if (highlight.conversationIds.isNotEmpty)
                    Icon(Icons.chevron_right, color: OmiColors.textTertiary, size: 18),
                ],
              ),
            ),
          );
        }),
      ],
    );
  }

  Widget _buildActionItemsSection(DailySummary summary) {
    // Separate completed and incomplete items
    final incompleteItems = summary.actionItems.where((i) => !i.completed).toList();
    final completedItems = summary.actionItems.where((i) => i.completed).toList();

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            _buildSectionTitle(context.l10n.tasks),
            const Spacer(),
            if (completedItems.isNotEmpty)
              Text(
                '${completedItems.length}/${summary.actionItems.length}',
                style: TextStyle(color: OmiColors.textTertiary, fontSize: 13),
              ),
          ],
        ),
        const SizedBox(height: 12),
        // Show incomplete items first, then completed
        ...[...incompleteItems, ...completedItems].map((item) {
          return _buildActionItemRow(item);
        }),
      ],
    );
  }

  Widget _buildActionItemRow(ActionItemSummary item) {
    return GestureDetector(
      onTap: () => _openConversation(item.sourceConversationId),
      child: Container(
        margin: const EdgeInsets.only(bottom: 10),
        padding: const EdgeInsets.all(18),
        decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(16)),
        child: Row(
          children: [
            // Checkbox indicator
            Container(
              width: 22,
              height: 22,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: item.completed ? Colors.green.withValues(alpha: 0.2) : Colors.transparent,
                border: Border.all(color: item.completed ? Colors.green : OmiColors.textTertiary, width: 1.5),
              ),
              child: item.completed ? const Icon(Icons.check, color: Colors.green, size: 14) : null,
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Text(
                item.description,
                style: TextStyle(
                  color: item.completed ? OmiColors.textTertiary : OmiColors.textPrimary,
                  fontSize: 15,
                  height: 1.4,
                  decoration: item.completed ? TextDecoration.lineThrough : null,
                ),
              ),
            ),
            if (item.sourceConversationId != null) Icon(Icons.chevron_right, color: OmiColors.textTertiary, size: 20),
          ],
        ),
      ),
    );
  }

  Widget _buildUnresolvedQuestionsSection(DailySummary summary) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildSectionTitle(context.l10n.unresolvedQuestions),
        const SizedBox(height: 12),
        ...summary.unresolvedQuestions.map((q) {
          return GestureDetector(
            onTap: () => _openConversation(q.conversationId),
            child: Container(
              margin: const EdgeInsets.only(bottom: 10),
              padding: const EdgeInsets.all(18),
              decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(16)),
              child: Row(
                children: [
                  Expanded(
                    child: Text(q.question, style: TextStyle(color: OmiColors.textPrimary, fontSize: 15, height: 1.4)),
                  ),
                  if (q.conversationId != null) Icon(Icons.chevron_right, color: OmiColors.textTertiary, size: 20),
                ],
              ),
            ),
          );
        }),
      ],
    );
  }

  Widget _buildDecisionsMadeSection(DailySummary summary) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildSectionTitle(context.l10n.decisions),
        const SizedBox(height: 12),
        ...summary.decisionsMade.map((d) {
          return GestureDetector(
            onTap: () => _openConversation(d.conversationId),
            child: Container(
              margin: const EdgeInsets.only(bottom: 10),
              padding: const EdgeInsets.all(18),
              decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(16)),
              child: Row(
                children: [
                  Expanded(
                    child: Text(d.decision, style: TextStyle(color: OmiColors.textPrimary, fontSize: 15, height: 1.4)),
                  ),
                  if (d.conversationId != null) Icon(Icons.chevron_right, color: OmiColors.textTertiary, size: 20),
                ],
              ),
            ),
          );
        }),
      ],
    );
  }

  /// The same review rows the day-summary chat card shows, so a verdict cast
  /// in either place lands on the same memory. Placed before the LLM-prose
  /// learnings, which stay exactly as they were.
  Widget _buildMemoriesLearnedSection(DailySummary summary) {
    return MemoryReviewCard(
      items: summary.memoriesLearned,
      source: MemoryReviewSource.dailySummaryDetail,
      impressionKey: summary.id.isNotEmpty ? summary.id : widget.summaryId,
    );
  }

  Widget _buildKnowledgeNuggetsSection(DailySummary summary) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildSectionTitle(context.l10n.learnings),
        const SizedBox(height: 12),
        ...summary.knowledgeNuggets.map((k) {
          return GestureDetector(
            onTap: () => _openConversation(k.conversationId),
            child: Container(
              margin: const EdgeInsets.only(bottom: 10),
              padding: const EdgeInsets.all(18),
              decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(16)),
              child: Row(
                children: [
                  Expanded(
                    child: Text(k.insight, style: TextStyle(color: OmiColors.textPrimary, fontSize: 15, height: 1.4)),
                  ),
                  if (k.conversationId != null) Icon(Icons.chevron_right, color: OmiColors.textTertiary, size: 20),
                ],
              ),
            ),
          );
        }),
      ],
    );
  }

  Future<void> _loadBackground(DailySummary summary) async {
    final day = parseRecapDate(summary.date);
    if (day == null) return;
    final (start, end) = dayDateBounds(day);
    final fetch = widget.dayConversationsFetcher ??
        fetchRecapBackgroundConversations(ConversationApi(baseUrl: Env.apiBaseUrl ?? ''));
    try {
      final result = await fetch(startDate: start, endDate: end);
      if (!mounted || !result.ok) return;
      setState(() {
        _background = result.items.where(leftToDailyRecap).toList();
        _dayConversations = result.items.where((c) => !leftToDailyRecap(c) && !c.deleted && !c.discarded).toList()
          ..sort((a, b) => (b.startedAt ?? b.createdAt).compareTo(a.startedAt ?? a.createdAt));
      });
    } catch (_) {
      // The section is a convenience; the recap reads fine without it.
    }
  }

  /// The newest page of Dream's changes covers the last days; an older recap simply shows no note.
  /// Accounts outside the Review cohort get 404 and no note.
  Future<void> _loadDreamChanges(DailySummary summary) async {
    final day = parseRecapDate(summary.date);
    if (day == null) return;
    final result = await (widget.loadChanges ?? review_api.getReviewChanges)();
    if (!mounted || result is! ApiSuccess<ReviewChangesPage>) return;
    setState(() => _dreamCounts = dayChangeCounts(result.data.changes, day));
  }

  Widget _buildBackgroundSection() {
    final l10n = context.l10n;
    return Column(
      key: const ValueKey('recap_background_section'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildSectionTitle(l10n.recapInTheBackground),
        const SizedBox(height: 12),
        Container(
          decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
          child: Column(
            children: [
              for (var i = 0; i < _background.length; i++)
                _buildBackgroundRow(_background[i], last: i == _background.length - 1),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildBackgroundRow(ServerConversation conversation, {required bool last}) {
    final seconds = conversation.getDurationInSeconds();
    final length = OmiDuration.compact(seconds < 60 ? seconds : (seconds ~/ 60) * 60, context.l10n);
    final title = conversation.structured.title.trim();
    return InkWell(
      onTap: () => routeToPage(context, ConversationDetailPage(conversation: conversation)),
      child: Container(
        constraints: const BoxConstraints(minHeight: 48),
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        decoration: BoxDecoration(
          border: last ? null : Border(bottom: BorderSide(color: OmiColors.border, width: 0.5)),
        ),
        child: Row(
          children: [
            Expanded(
              child: Text(
                title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
              ),
            ),
            const SizedBox(width: 12),
            Text(length, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
          ],
        ),
      ),
    );
  }

  Widget _buildSectionTitle(String title) {
    return Text(
      title,
      style: TextStyle(color: OmiColors.textPrimary, fontSize: 18, fontWeight: FontWeight.w600),
    );
  }

  Widget _buildTimelineItem(TimelineLocation location, int index) {
    final startFormatted = _formatTimeTo12Hour(location.startTime);
    final endFormatted = _formatTimeTo12Hour(location.endTime);
    final timeText = startFormatted.isNotEmpty
        ? (endFormatted.isNotEmpty && startFormatted != endFormatted
            ? '$startFormatted - $endFormatted'
            : startFormatted)
        : '';

    final semanticsLabel = timeText.isEmpty ? location.shortName : '${location.shortName}, $timeText';

    return Semantics(
      container: true,
      button: true,
      excludeSemantics: true,
      label: semanticsLabel,
      onTap: () => MapsUtil.launchMap(location.latitude, location.longitude),
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: () => MapsUtil.launchMap(location.latitude, location.longitude),
        child: Container(
          key: ValueKey('daily_summary_location_row_$index'),
          margin: const EdgeInsets.only(bottom: 6),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 4),
          decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(16)),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      location.shortName,
                      style: TextStyle(
                        color: OmiColors.textPrimary,
                        fontSize: 15,
                        fontWeight: FontWeight.w600,
                        height: 1.3,
                      ),
                    ),
                    if (timeText.isNotEmpty) ...[
                      const SizedBox(height: 2),
                      Row(
                        children: [
                          FaIcon(FontAwesomeIcons.clock, color: OmiColors.textTertiary, size: 12),
                          const SizedBox(width: 4),
                          Text(timeText, style: TextStyle(color: OmiColors.textTertiary, fontSize: 13)),
                        ],
                      ),
                    ],
                  ],
                ),
              ),
              Icon(Icons.chevron_right, color: OmiColors.textTertiary, size: 20),
            ],
          ),
        ),
      ),
    );
  }
}

/// Platform-aware "Delete this recap?" confirm. Returns ``true`` when the
/// user taps the destructive action. Lifted to a free function so the list
/// page's swipe handler can fire the same dialog without instantiating the
/// detail page state.
/// Confirms deleting a daily recap. A recap cannot be restored, so this always asks.
Future<bool?> showDeleteRecapConfirmDialog(BuildContext context) {
  final l10n = context.l10n;
  return showOmiConfirm(
    context,
    title: l10n.deleteRecapConfirmTitle,
    message: l10n.deleteRecapConfirmBody,
    confirmLabel: l10n.deleteRecapAction,
    destructive: true,
  );
}
