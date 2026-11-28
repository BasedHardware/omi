import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_scrolling_header.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/episodes/episode_moments_section.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/widgets.dart';
import 'package:omi/pages/on_device/on_device_provenance_section.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/services/app_review_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/analytics/product_telemetry.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/app_review_prompt.dart';
import 'package:omi/ui/ui.dart';
import 'package:visibility_detector/visibility_detector.dart';
import 'package:uuid/uuid.dart';

import 'conversation_action_items_section.dart';
import 'conversation_screenshots_section.dart';
import 'live_summary_section.dart';
import 'summary_selection_handles.dart';
import 'summary_task_recovery.dart';
import 'feedback_prompt_policy.dart';
import 'feedback_sheet.dart';

class SummaryTab extends StatefulWidget {
  final bool reviewEnabled;
  final int liveSummaryOpen;
  final int liveSummaryTick;
  final bool Function(int)? claimLiveSummaryOpen;
  final bool Function()? isLiveSummaryVisible;
  final String? Function()? liveSummaryInterval;
  final ValueChanged<String>? onOpenSource;
  final String searchQuery;
  final int currentResultIndex;

  /// How many of the Summary tab's search matches precede the action-item
  /// section; the page computes it alongside the tab's total.
  final int summarySearchResultOffset;
  final VoidCallback? onTapWhenSearchEmpty;
  final ValueChanged<List<String>>? onShowActionItemInTranscript;

  /// Switches the page to the Transcript tab.
  final VoidCallback? onOpenTranscript;

  const SummaryTab(
      {super.key,
      this.reviewEnabled = false,
      this.liveSummaryOpen = 0,
      this.liveSummaryTick = 0,
      this.claimLiveSummaryOpen,
      this.isLiveSummaryVisible,
      this.liveSummaryInterval,
      this.onOpenSource,
      this.searchQuery = '',
      this.currentResultIndex = -1,
      this.summarySearchResultOffset = 0,
      this.onTapWhenSearchEmpty,
      this.onShowActionItemInTranscript,
      this.onOpenTranscript});

  @override
  State<SummaryTab> createState() => _SummaryTabState();
}

class _SummaryTabState extends State<SummaryTab> with AutomaticKeepAliveClientMixin {
  /// Experimental design: the summary's words can be selected with the system's own text
  /// selection (hold a word, drag the handles, Copy). A drag on a handle moves the handle, never
  /// the list or the tabs ([solidGrabSelectionControls]).
  static Widget _selectable(BuildContext context, Widget list) => ExperimentalDesign.of(context)
      ? SelectionArea(selectionControls: solidGrabSelectionControls(), child: list)
      : list;

  bool _isEditing = false;

  /// v3: the summary written on open stands in for the stored one until it is stored. Null until the
  /// section first reports, so the stored summary does not flash in its first frame.
  bool? _liveSummaryActive;
  @override
  bool get wantKeepAlive => true;

  /// A moment recorded in another conversation of the same episode opens that conversation.
  Future<void> _openConversation(BuildContext context, String id) async {
    final known = context.read<ConversationProvider?>()?.conversations.where((c) => c.id == id).firstOrNull;
    final conversation = known ?? await getConversationById(id);
    if (!context.mounted) return;
    if (conversation == null) {
      // The tap answers even when the moment's conversation cannot be read (V12).
      OmiMissingTarget.conversation.show(context, onRetry: () => _openConversation(context, id));
      return;
    }
    routeToPage(context, ConversationDetailPage(conversation: conversation));
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    return GestureDetector(
      excludeFromSemantics: true,
      behavior: HitTestBehavior.translucent,
      onTap: () {
        FocusScope.of(context).unfocus();
        // If search is empty, call the callback to close search
        if (widget.searchQuery.isEmpty && widget.onTapWhenSearchEmpty != null) {
          widget.onTapWhenSearchEmpty!();
        }
      },
      child: Consumer<ConversationDetailProvider>(
        builder: (context, provider, child) {
          final conversation = provider.conversationOrNull;
          final discarded = conversation?.discarded ?? true;
          final liveWanted = conversation != null &&
              !discarded &&
              context.select<ConversationsV3Provider?, bool>((p) => p?.v3 ?? false) &&
              LiveSummarySection.wants(conversation);
          if (liveWanted && provider.detailAccessUnavailable) return const SizedBox.shrink();
          // Base the surrounding tab state on the summary the user is actually looking at
          // (the displayed source chip), not the canonical server selection.
          final summarySelection = provider.getDisplayedSummarySelection();
          // Room under the tab row (Omi v8 `.sum`). A leading section heading brings its own.
          final leadsWithHeading = summarySelection.content.trimLeft().startsWith('#');
          // App-result summaries require result coordinates for trustworthy
          // feedback provenance. Keep this prompt on the canonical overview /
          // sections population until that wire is available.
          final hasSummaryFeedback =
              !discarded && !summarySelection.isApp && summarySelection.content.trim().isNotEmpty;
          final hasRecordingFeedback = !discarded &&
              conversation != null &&
              conversation.status == ConversationStatus.completed &&
              conversation.audioFiles.isNotEmpty;
          final feedbackKind = conversation == null
              ? null
              : feedbackPromptKindForTarget(
                  targetId: conversation.id,
                  hasSummary: hasSummaryFeedback,
                  hasRecording: hasRecordingFeedback,
                );
          return AppReviewPrompt(
            contentId: conversation?.id ?? '',
            moment: AppReviewMoment.conversationRead,
            enabled: widget.reviewEnabled &&
                !_isEditing &&
                !provider.isLoading &&
                !provider.loadingReprocessConversation &&
                conversation?.status == ConversationStatus.completed &&
                !discarded &&
                summarySelection.content.trim().isNotEmpty,
            child: Stack(
              children: [
                _selectable(
                  context,
                  CustomScrollView(
                    keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.manual,
                    // The page leaves the side margin to each tab; everything here sits inside it
                    // except the screenshot strip, which scrolls edge to edge.
                    slivers: [
                      // Room for the page's header when it scrolls with this list (experimental design).
                      SliverToBoxAdapter(child: SizedBox(height: ConversationScrollingHeader.insetOf(context))),
                      SliverPadding(
                        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md),
                        sliver: SliverMainAxisGroup(slivers: [
                          // Title and facts live in the page header, shared by every tab.
                          SliverToBoxAdapter(child: SizedBox(height: leadsWithHeading ? 0 : 18)),
                          // Where the transcript and summary were made, when the phone made them.
                          // Redo with Omi Cloud waits on a re-transcription endpoint.
                          if (conversation != null && !discarded)
                            SliverToBoxAdapter(child: OnDeviceProvenanceSection(conversationId: conversation.id)),
                          if (liveWanted)
                            LiveSummarySection(
                              key: ValueKey('live-summary-${conversation.id}'),
                              conversation: conversation,
                              open: widget.liveSummaryOpen,
                              refreshTick: widget.liveSummaryTick,
                              liveInterval: widget.liveSummaryInterval,
                              claimOpen: widget.claimLiveSummaryOpen,
                              detailHydrated: provider.hasHydratedDetail(conversation.id),
                              detailReadFailed: provider.detailLoad == ConversationDetailLoad.failed,
                              isSummaryVisible: widget.isLiveSummaryVisible,
                              refresh: provider.refreshConversation,
                              onActiveChanged: (active) {
                                if (mounted && active != _liveSummaryActive) {
                                  setState(() => _liveSummaryActive = active);
                                }
                              },
                            ),
                          discarded
                              ? const SliverToBoxAdapter(child: ReprocessDiscardedWidget())
                              : liveWanted && (_liveSummaryActive ?? true)
                                  ? const SliverToBoxAdapter(child: SizedBox.shrink())
                                  : GetAppsWidgets(
                                      onOpenSource: widget.onOpenSource,
                                      searchQuery: widget.searchQuery,
                                      currentResultIndex: widget.currentResultIndex,
                                      onOpenTranscript: widget.onOpenTranscript,
                                      canStartEditing: () {
                                        final connectivityProvider =
                                            Provider.of<ConnectivityProvider>(context, listen: false);
                                        if (!connectivityProvider.isConnected) {
                                          ConnectivityProvider.showNoInternetDialog(context);
                                          return false;
                                        }
                                        return true;
                                      },
                                      onEditStarted: (_) {
                                        setState(() => _isEditing = true);
                                        PlatformManager.instance.analytics.editSummaryStarted();
                                      },
                                      onEditCancelled: (_) {
                                        setState(() => _isEditing = false);
                                        PlatformManager.instance.analytics.editSummaryCancelled();
                                      },
                                      onSaveSummarySelection: (selection, newContent) {
                                        PlatformManager.instance.analytics.editSummarySaved();
                                        context.read<ConversationDetailProvider>().saveEditingSummarySelection(
                                              selection,
                                              newContent,
                                            );
                                      },
                                    ),
                          // After the note's sections, before the screenshots: the Mac's order.
                          if (conversation != null &&
                              !_isEditing &&
                              !summarySelection.isApp &&
                              !provider.isLoading &&
                              !provider.loadingReprocessConversation)
                            SliverToBoxAdapter(child: SummaryTaskRecovery(conversation: conversation)),
                          if (!discarded && conversation != null)
                            ConversationActionItemsSection(
                              items: conversation.structured.actionItems,
                              conversationId: conversation.id,
                              onShowInTranscript: widget.onShowActionItemInTranscript ?? (_) {},
                              searchQuery: widget.searchQuery,
                              currentResultIndex: widget.currentResultIndex,
                              searchResultOffset: widget.summarySearchResultOffset,
                            ),
                        ]),
                      ),
                      // Where the Mac puts its strip: after the note's own sections. Only a completed
                      // conversation can have adjudicated screenshots.
                      if (!discarded && conversation != null && conversation.status == ConversationStatus.completed)
                        ConversationScreenshotsSection(
                          key: ValueKey('conversation-screenshots-${conversation.id}'),
                          conversationId: conversation.id,
                        ),
                      SliverPadding(
                        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md),
                        sliver: SliverMainAxisGroup(slivers: [
                          // The episode this conversation belonged to, when it had several moments.
                          if (!discarded && conversation != null && conversation.status == ConversationStatus.completed)
                            SliverToBoxAdapter(
                              child: EpisodeMomentsSection(
                                key: ValueKey('episode-moments-${conversation.id}'),
                                conversationId: conversation.id,
                                onOpenConversation: (id) => _openConversation(context, id),
                              ),
                            ),
                          if (feedbackKind == FeedbackPromptKind.summary)
                            SummaryFeedbackPrompt(
                              key: ValueKey('summary-feedback-${conversation?.id ?? ''}'),
                              conversationId: conversation?.id,
                            ),
                          if (feedbackKind == FeedbackPromptKind.recording && conversation != null)
                            RecordingQualityFeedbackPrompt(
                              key: ValueKey('recording-feedback-${conversation.id}'),
                              recordingId: conversation.id,
                            ),
                          const SliverToBoxAdapter(child: GetGeolocationWidgets()),
                          const SliverToBoxAdapter(child: SizedBox(height: 150)),
                        ]),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          );
        },
      ),
    );
  }
}

/// A sparse, object-level usefulness prompt for generated summaries. The
/// attempt starts when the prompt is actually eligible/visible and only
/// completes successfully after the server accepts the rating.
class SummaryFeedbackPrompt extends StatefulWidget {
  final String? conversationId;

  /// Test seam for the [submitMobileFeedback] request path; production leaves
  /// this null and submits through the real ledger API.
  final MobileFeedbackSubmit? submitFeedback;

  const SummaryFeedbackPrompt({super.key, required this.conversationId, this.submitFeedback});

  @override
  State<SummaryFeedbackPrompt> createState() => _SummaryFeedbackPromptState();
}

/// A separate recording-quality prompt keeps audio/transcription problems
/// distinct from usefulness of the generated summary. The recording target is
/// the conversation's server-owned recording-session key.
class RecordingQualityFeedbackPrompt extends StatefulWidget {
  final String? recordingId;

  /// Test seam for the [submitMobileFeedback] request path; production leaves
  /// this null and submits through the real ledger API.
  final MobileFeedbackSubmit? submitFeedback;

  const RecordingQualityFeedbackPrompt({super.key, required this.recordingId, this.submitFeedback});

  @override
  State<RecordingQualityFeedbackPrompt> createState() => _RecordingQualityFeedbackPromptState();
}

class _RecordingQualityFeedbackPromptState extends State<RecordingQualityFeedbackPrompt> {
  ProductAttempt? _attempt;
  bool _dismissed = false;
  bool _responded = false;
  bool _saving = false;
  bool _visible = false;
  bool? _eligible;
  bool _policyClaimed = false;
  Future<void>? _claimFuture;
  String? _feedbackId;
  int? _pendingValue;
  MobileFeedbackReason? _pendingReason;

  @override
  void initState() {
    super.initState();
    _loadEligibility();
  }

  Future<void> _loadEligibility() async {
    final id = widget.recordingId;
    if (id == null || id.isEmpty) return;
    final identityEpoch = AnalyticsManager.identityEpoch;
    final eligible = await FeedbackPromptPolicy.instance.canShow(id);
    if (!mounted || id != widget.recordingId || identityEpoch != AnalyticsManager.identityEpoch) return;
    setState(() => _eligible = eligible);
  }

  Future<void> _claimIfVisible() {
    if (!_visible || _policyClaimed || _eligible != true) return Future<void>.value();
    final pending = _claimFuture;
    if (pending != null) return pending;
    final id = widget.recordingId;
    if (id == null || id.isEmpty) return Future<void>.value();
    final identityEpoch = AnalyticsManager.identityEpoch;
    late final Future<void> tracked;
    tracked = _performClaim(id, identityEpoch).whenComplete(() {
      if (identical(_claimFuture, tracked)) _claimFuture = null;
    });
    _claimFuture = tracked;
    return tracked;
  }

  Future<void> _performClaim(String id, int identityEpoch) async {
    bool claimed;
    try {
      claimed = await FeedbackPromptPolicy.instance.claim(id);
    } catch (_) {
      claimed = false;
    }
    if (!mounted || id != widget.recordingId || identityEpoch != AnalyticsManager.identityEpoch) return;
    if (!claimed) {
      setState(() => _eligible = false);
      return;
    }
    setState(() => _policyClaimed = true);
    _ensureExposed();
  }

  void _ensureExposed() {
    if (_attempt != null || _dismissed || _responded || !_visible || !_policyClaimed) return;
    final id = widget.recordingId;
    if (id == null || id.isEmpty) return;
    _attempt = ProductTelemetry.instance.start(
      ProductJourney.recordingFeedback,
      surface: ProductSurface.conversationDetail,
      objectId: RecordReference.fromId(id),
    );
  }

  Future<void> _submit(int value, {MobileFeedbackReason? reason}) async {
    if (_saving || _responded) return;
    final id = widget.recordingId;
    if (id == null || id.isEmpty) return;
    final identityEpoch = AnalyticsManager.identityEpoch;
    await _claimIfVisible();
    if (!mounted || id != widget.recordingId || identityEpoch != AnalyticsManager.identityEpoch) return;
    _ensureExposed();
    if (_attempt == null) return;
    if (_pendingValue != value || _pendingReason != reason) {
      _feedbackId = const Uuid().v4();
      _pendingValue = value;
      _pendingReason = reason;
    }
    final feedbackId = _feedbackId;
    final attempt = _attempt;
    setState(() => _saving = true);
    MobileFeedbackReceipt? receipt;
    try {
      receipt = await (widget.submitFeedback ?? submitMobileFeedback)(
        kind: MobileFeedbackKind.recordingQuality,
        targetKind: MobileFeedbackTargetKind.conversation,
        targetId: id,
        value: value,
        reason: reason,
        feedbackId: feedbackId,
        correlationId: _attempt?.correlationId,
      );
    } catch (_) {
      receipt = null;
    }
    if (!mounted) return;
    if (identityEpoch != AnalyticsManager.identityEpoch || !identical(attempt, _attempt)) {
      attempt?.complete(ProductOutcome.superseded);
      if (identical(attempt, _attempt)) {
        setState(() => _saving = false);
        _attempt = null;
      }
      return;
    }
    if (receipt == null) {
      _attempt?.complete(ProductOutcome.failure, failure: ProductFailure.unknown);
      _attempt = null;
      setState(() => _saving = false);
      return;
    }
    _attempt?.complete(ProductOutcome.success);
    unawaited(FeedbackPromptPolicy.instance.recordDecision(id));
    setState(() {
      _responded = true;
      _saving = false;
    });
  }

  Future<void> _dismiss() async {
    if (_responded || _dismissed || _saving) return;
    final id = widget.recordingId;
    if (id == null || id.isEmpty) return;
    final identityEpoch = AnalyticsManager.identityEpoch;
    await _claimIfVisible();
    if (!mounted || id != widget.recordingId || identityEpoch != AnalyticsManager.identityEpoch) return;
    _ensureExposed();
    _attempt?.complete(ProductOutcome.cancelled);
    unawaited(FeedbackPromptPolicy.instance.recordDecision(id));
    setState(() => _dismissed = true);
  }

  /// Opens the quick feedback sheet. Picking an option there submits through
  /// [_submit]; closing the sheet without a choice leaves the prompt as-is.
  Future<void> _openFeedbackSheet() async {
    if (_saving || !_policyClaimed) return;
    await showFeedbackReasonSheet(
      context,
      title: context.l10n.feedbackTitleAudioQuality,
      population: FeedbackReasonPopulation.recording,
      onSubmit: (value, reason) => _submit(value, reason: reason),
    );
  }

  @override
  void dispose() {
    if (!_responded && !_dismissed && _attempt != null) {
      _attempt!.complete(ProductOutcome.unobserved);
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (widget.recordingId == null || widget.recordingId!.isEmpty || _dismissed || _responded || _eligible != true) {
      return const SliverToBoxAdapter(child: SizedBox.shrink());
    }
    return SliverToBoxAdapter(
      child: VisibilityDetector(
        key: ValueKey('recording-feedback-visibility-${widget.recordingId}'),
        onVisibilityChanged: (info) {
          final visible = info.visibleFraction > 0;
          if (visible == _visible || !mounted) return;
          setState(() => _visible = visible);
          if (visible) unawaited(_claimIfVisible());
        },
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 8, 20, 4),
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
            decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        context.l10n.feedbackTitleAudioQuality,
                        style: OmiType.footnote.copyWith(fontWeight: FontWeight.w500),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        context.l10n.feedbackSubtitleAudioQuality,
                        style: OmiType.caption.copyWith(color: OmiColors.textSecondary),
                      ),
                    ],
                  ),
                ),
                OmiButton.secondary(
                  key: const ValueKey('recording_feedback_give_feedback'),
                  label: context.l10n.feedbackGiveFeedback,
                  size: OmiButtonSize.compact,
                  // The sheet is a chooser, not work: don't hand its future to
                  // OmiButton or the button would spin for as long as it's open.
                  onPressed: _saving || !_policyClaimed ? null : () => unawaited(_openFeedbackSheet()),
                ),
                IconButton(
                  tooltip: context.l10n.close,
                  onPressed: _saving || !_policyClaimed ? null : _dismiss,
                  icon: const Icon(Icons.close, size: 18),
                  color: OmiColors.textPrimary.withValues(alpha: 0.54),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _SummaryFeedbackPromptState extends State<SummaryFeedbackPrompt> {
  ProductAttempt? _attempt;
  bool _dismissed = false;
  bool _responded = false;
  bool _saving = false;
  bool? _eligible;
  bool _visible = false;
  bool _policyClaimed = false;
  Future<void>? _claimFuture;
  String? _feedbackId;
  int? _pendingValue;
  MobileFeedbackReason? _pendingReason;

  @override
  void initState() {
    super.initState();
    _loadEligibility();
  }

  @override
  void didUpdateWidget(covariant SummaryFeedbackPrompt oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.conversationId != widget.conversationId) {
      _attempt?.complete(ProductOutcome.superseded);
      _attempt = null;
      _dismissed = false;
      _responded = false;
      _saving = false;
      _eligible = null;
      _visible = false;
      _policyClaimed = false;
      _claimFuture = null;
      _feedbackId = null;
      _pendingValue = null;
      _pendingReason = null;
      _loadEligibility();
    }
  }

  Future<void> _loadEligibility() async {
    final id = widget.conversationId;
    if (id == null || id.isEmpty) return;
    final identityEpoch = AnalyticsManager.identityEpoch;
    final eligible = await FeedbackPromptPolicy.instance.canShow(id);
    if (!mounted || id != widget.conversationId || identityEpoch != AnalyticsManager.identityEpoch) return;
    setState(() => _eligible = eligible);
  }

  Future<void> _claimIfVisible() {
    if (!_visible || _policyClaimed || _eligible != true) return Future<void>.value();
    final pending = _claimFuture;
    if (pending != null) return pending;
    final id = widget.conversationId;
    if (id == null || id.isEmpty) return Future<void>.value();
    final identityEpoch = AnalyticsManager.identityEpoch;
    late final Future<void> tracked;
    tracked = _performClaim(id, identityEpoch).whenComplete(() {
      if (identical(_claimFuture, tracked)) _claimFuture = null;
    });
    _claimFuture = tracked;
    return tracked;
  }

  Future<void> _performClaim(String id, int identityEpoch) async {
    bool claimed;
    try {
      claimed = await FeedbackPromptPolicy.instance.claim(id);
    } catch (_) {
      claimed = false;
    }
    if (!mounted || id != widget.conversationId || identityEpoch != AnalyticsManager.identityEpoch) return;
    if (!claimed) {
      setState(() => _eligible = false);
      return;
    }
    setState(() => _policyClaimed = true);
    _ensureExposed();
  }

  void _ensureExposed() {
    if (_attempt != null || _dismissed || _responded || _eligible != true || !_visible || !_policyClaimed) return;
    final id = widget.conversationId;
    if (id == null || id.isEmpty) return;
    _attempt = ProductTelemetry.instance.start(
      ProductJourney.summaryFeedback,
      surface: ProductSurface.conversationDetail,
      objectId: RecordReference.fromId(id),
    );
  }

  Future<void> _submit(int value, {MobileFeedbackReason? reason}) async {
    if (_saving || _responded) return;
    final id = widget.conversationId;
    if (id == null || id.isEmpty) return;
    final identityEpoch = AnalyticsManager.identityEpoch;
    await _claimIfVisible();
    if (!mounted || id != widget.conversationId || identityEpoch != AnalyticsManager.identityEpoch) return;
    _ensureExposed();
    if (_attempt == null) return;
    if (_pendingValue != value || _pendingReason != reason) {
      _feedbackId = const Uuid().v4();
      _pendingValue = value;
      _pendingReason = reason;
    }
    final feedbackId = _feedbackId;
    final attempt = _attempt;
    setState(() => _saving = true);
    MobileFeedbackReceipt? receipt;
    try {
      receipt = await (widget.submitFeedback ?? submitMobileFeedback)(
        kind: MobileFeedbackKind.summaryHelpfulness,
        targetKind: MobileFeedbackTargetKind.conversation,
        targetId: id,
        value: value,
        reason: reason,
        feedbackId: feedbackId,
        correlationId: _attempt?.correlationId,
      );
    } catch (_) {
      receipt = null;
    }
    if (!mounted) return;
    if (identityEpoch != AnalyticsManager.identityEpoch || !identical(attempt, _attempt)) {
      attempt?.complete(ProductOutcome.superseded);
      if (identical(attempt, _attempt)) {
        setState(() => _saving = false);
        _attempt = null;
      }
      return;
    }
    if (receipt == null) {
      _attempt?.complete(ProductOutcome.failure, failure: ProductFailure.unknown);
      _attempt = null;
      setState(() => _saving = false);
      return;
    }
    _attempt?.complete(ProductOutcome.success);
    unawaited(FeedbackPromptPolicy.instance.recordDecision(id));
    if (value > 0) {
      ProductTelemetry.instance.value(
        ProductValue.feedbackHelpful,
        surface: ProductSurface.conversationDetail,
        objectId: RecordReference.fromId(id),
      );
    }
    setState(() {
      _responded = true;
      _saving = false;
    });
  }

  Future<void> _dismiss() async {
    if (_responded || _dismissed) return;
    final id = widget.conversationId;
    if (id == null || id.isEmpty) return;
    final identityEpoch = AnalyticsManager.identityEpoch;
    await _claimIfVisible();
    if (!mounted || id != widget.conversationId || identityEpoch != AnalyticsManager.identityEpoch) return;
    _ensureExposed();
    _attempt?.complete(ProductOutcome.cancelled);
    unawaited(FeedbackPromptPolicy.instance.recordDecision(id));
    setState(() => _dismissed = true);
  }

  /// Opens the quick feedback sheet. Picking an option there submits through
  /// [_submit]; closing the sheet without a choice leaves the prompt as-is.
  Future<void> _openFeedbackSheet() async {
    if (_saving || !_policyClaimed) return;
    await showFeedbackReasonSheet(
      context,
      title: context.l10n.wasThisHelpful,
      population: FeedbackReasonPopulation.summary,
      onSubmit: (value, reason) => _submit(value, reason: reason),
    );
  }

  @override
  void dispose() {
    if (!_responded && !_dismissed && _attempt != null) {
      _attempt!.complete(ProductOutcome.unobserved);
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (widget.conversationId == null ||
        widget.conversationId!.isEmpty ||
        _dismissed ||
        _responded ||
        _eligible != true) {
      return const SliverToBoxAdapter(child: SizedBox.shrink());
    }
    return SliverToBoxAdapter(
      child: VisibilityDetector(
        key: ValueKey('summary-feedback-visibility-${widget.conversationId}'),
        onVisibilityChanged: (info) {
          final visible = info.visibleFraction > 0;
          if (visible == _visible || !mounted) return;
          setState(() => _visible = visible);
          if (visible) unawaited(_claimIfVisible());
        },
        child: _buildPrompt(context),
      ),
    );
  }

  Widget _buildPrompt(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(20, 12, 20, 8),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
        child: Row(
          children: [
            Expanded(
              child: Text(
                context.l10n.wasThisHelpful,
                style: TextStyle(
                  color: OmiColors.textPrimary,
                  fontSize: 14, // omi-ux-allow: font-size-literal -- pre-existing label style; no 14pt OmiType token
                  fontWeight: FontWeight.w500,
                ),
              ),
            ),
            OmiButton.secondary(
              key: const ValueKey('summary_feedback_give_feedback'),
              label: context.l10n.feedbackGiveFeedback,
              size: OmiButtonSize.compact,
              // The sheet is a chooser, not work: don't hand its future to
              // OmiButton or the button would spin for as long as it's open.
              onPressed: _saving || !_policyClaimed ? null : () => unawaited(_openFeedbackSheet()),
            ),
            IconButton(
              tooltip: context.l10n.close,
              onPressed: _saving || !_policyClaimed ? null : _dismiss,
              icon: const Icon(Icons.close, size: 18),
              color: OmiColors.textPrimary.withValues(alpha: 0.54),
            ),
          ],
        ),
      ),
    );
  }
}
