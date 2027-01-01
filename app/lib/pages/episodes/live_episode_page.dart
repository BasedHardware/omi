import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/speaker_labels.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/episode.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/pages/conversation_capturing/capture_recovery_status.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_scrolling_header.dart';
import 'package:omi/pages/chat/chat_route.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/pages/home/widgets/page_rail_foot.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_chip.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_tabs.dart';
import 'package:omi/pages/conversations/capture_state_labels.dart';
import 'package:omi/pages/conversations/home_rows.dart';
import 'package:omi/pages/conversations/widgets/live_conversation_pause_button.dart';
import 'package:omi/pages/episodes/live_preview_setup_row.dart';
import 'package:omi/pages/episodes/episode_presentation.dart';
import 'package:omi/pages/episodes/episode_content.dart';
import 'package:omi/pages/episodes/finish_capture.dart';
import 'package:omi/pages/episodes/live_episode_clock.dart';
import 'package:omi/pages/episodes/previous_episode_link.dart';
import 'package:omi/pages/episodes/live_transcript_view.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/episode_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/pages/conversations/widgets/live_conversation_end_button.dart';
import 'package:omi/pages/conversations/widgets/live_running_length.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/services/capture/finish_outcome.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/conversations/conversation_title.dart';
import 'package:omi/utils/live_start_anchor.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/capture_sources.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart';
import 'package:omi/widgets/footer_glass.dart';
import 'package:omi/widgets/home_bottom_bar.dart' show kAskOmiGlyph;
import 'package:omi/widgets/top_bar_glass.dart';

/// Switch the home IndexedStack to Home (the conversation list) *before* popping the live route so
/// the user lands there with no flash of the previous page.
void switchHomeToConversationsTab(BuildContext context) {
  context.read<HomeProvider>().setIndex(HomeProvider.homeTab);
}

enum LiveEpisodeTab { summary, transcript }

/// What the episodes-off (and v3) live page shell shows. A record, so the select compares values.
typedef _LegacyShell = ({
  bool paused,
  bool callActive,
  bool verified,
  CaptureDisplayState state,
  Duration? bufferingFor,
  String? source,
  bool hasCapture,
  bool canPause,
});

/// The one live page, opened from Home's live row, the record button, notifications and the
/// capture deep link.
///
/// With episodes on (the server's capability) it is the live episode: today's conversation page in a
/// live state, Summary (running notes and captured tasks) and the
/// live Transcript, with "Wrap up now" at the bottom and Pause in the ⋯ menu. With episodes off it
/// is today's live capture page, unchanged: the transcript with Pause and Finish.
///
/// Experimental design, on a v3 account: one look for a conversation in progress, whether or not the
/// server has made it yet. Until it has, this page draws the conversation page's layout (the title,
/// Summary and Transcript, Pause and End on glass) over the phone's own live lines. Once the server
/// lists the conversation in progress, as Home's live row would show it, the page becomes that
/// conversation's page in place, on Transcript, with no navigation; it stays that page from then on.
class LiveEpisodePage extends StatefulWidget implements OmiPanePage {
  /// It becomes the conversation's page in place, on the same provider.
  @override
  Object get paneGroup => ConversationDetailPage.group;

  @override
  Object? get paneKey => topConversationId;

  @override
  bool get sideRail => true;

  const LiveEpisodePage({
    super.key,
    this.topConversationId,
    this.rejectSpeaker,
    this.initialTab = LiveEpisodeTab.summary,
  });

  final String? topConversationId;
  final SpeakerRejectionCall? rejectSpeaker;
  final LiveEpisodeTab initialTab;

  @override
  State<LiveEpisodePage> createState() => LiveEpisodePageState();
}

class LiveEpisodePageState extends State<LiveEpisodePage> with SingleTickerProviderStateMixin {
  late final TabController _tabs;
  EpisodeProvider? _episodes;
  bool _mutePending = false;
  bool _finishing = false;

  /// The transcript on screen at the last Finish, kept until the server answers (and after a
  /// failure, with [_retryPending] so the next Finish sends it again).
  HeldCapture? _held;
  bool _retryPending = false;
  Timer? _tick;

  /// v3: Home stops re-reading the conversation in progress while this page covers it, so the page
  /// re-reads it itself; its title lands here when the server names it.
  Timer? _v3Refresh;
  Timer? _fallbackRefresh;
  AppLifecycleListener? _fallbackLifecycle;
  bool _fallbackActive = false;

  // The capture poll stops after the first segment. Fetch later batch finals while this page is visible.
  void _syncFallbackRefresh() {
    if (!_fallbackActive || WidgetsBinding.instance.lifecycleState != AppLifecycleState.resumed) {
      _fallbackRefresh?.cancel();
      _fallbackRefresh = null;
    } else if (_fallbackRefresh == null && !_released) {
      scheduleMicrotask(_refreshFinals);
      _fallbackRefresh = Timer.periodic(const Duration(seconds: 15), (_) => _refreshFinals());
    }
  }

  void _refreshFinals() {
    if (_released || !mounted || !_fallbackActive) return;
    if (WidgetsBinding.instance.lifecycleState != AppLifecycleState.resumed ||
        ModalRoute.isCurrentOf(context) != true) {
      return;
    }
    unawaited(context.read<CaptureProvider>().refreshInProgressConversations());
  }

  /// Experimental design: the server's conversation this page has become. Never cleared: the
  /// conversation page follows its own conversation from here, as when opened from Home's row.
  ServerConversation? _handedOver;
  bool _released = false;

  /// Whether the Listening layout was on screen before the conversation page took over.
  bool _shellShown = false;

  /// The hand-over to the conversation page is scheduled for after this frame.
  bool _handingOver = false;

  /// The conversation page's provider had the conversation before the page was built.
  bool _primed = false;

  /// The conversation in progress as Home's live row would show it: listed, not hidden, not failed.
  static ServerConversation? shownLive(ConversationsV3Provider? v3) {
    if (v3 == null || !v3.v3) return null;
    final live = v3.live;
    if (live == null || live.v3?.homeHidden == true || isFailedConversation(live)) return null;
    return live;
  }

  /// Gives up what this page holds for the live capture view: its timers, the episode watch and its
  /// count as an open capture page. At dispose, and when the conversation page takes over (it keeps
  /// its own).
  void _release() {
    if (_released) return;
    _released = true;
    _tick?.cancel();
    _v3Refresh?.cancel();
    _fallbackRefresh?.cancel();
    _fallbackLifecycle?.dispose();
    _episodes?.unwatch();
    ListenClientState.instance.capturePageClosed();
  }

  @override
  void initState() {
    super.initState();
    // The experimental design opens on Transcript, as a conversation in progress does on its page.
    final transcriptFirst = widget.initialTab == LiveEpisodeTab.transcript || ExperimentalDesign.enabled;
    _tabs = TabController(length: 2, vsync: this, initialIndex: transcriptFirst ? 1 : 0);
    ListenClientState.instance.capturePageOpened();
    _fallbackLifecycle = AppLifecycleListener(onStateChange: (_) => _syncFallbackRefresh());
    _episodes = context.read<EpisodeProvider?>();
    _episodes?.watch();
    // The running length and "updated N min ago" move on their own.
    _tick = Timer.periodic(const Duration(seconds: 30), (_) {
      if (mounted) setState(() {});
    });
    // Armed for every account: the v3 switch may answer after the page opens. Each tick reads only
    // for a v3 account, with the app in the foreground and this page on top, as Home's own read does.
    final v3 = context.read<ConversationsV3Provider?>();
    if (v3 != null) {
      _v3Refresh = Timer.periodic(const Duration(seconds: 15), (_) {
        if (!mounted || !v3.v3 || !OmiPanes.isVisible(context)) return;
        final lifecycle = WidgetsBinding.instance.lifecycleState;
        if (lifecycle != null && lifecycle != AppLifecycleState.resumed) return;
        unawaited(v3.refresh());
      });
    }
  }

  @override
  void dispose() {
    _release();
    _endWait.cancel();
    _letWordsGo();
    _shellScroll.dispose();
    _tabs.dispose();
    super.dispose();
  }

  Future<void> _toggleMute(CaptureProvider provider) async {
    if (_mutePending) return;
    setState(() => _mutePending = true);
    try {
      OmiHaptics.medium();
      if (provider.isPaused) {
        await provider.resumeCapture(source: CaptureMuteSource.livePage);
      } else {
        await provider.pauseCapture(source: CaptureMuteSource.livePage);
      }
    } catch (_) {
      if (mounted) OmiFeedback.error(context, context.l10n.somethingWentWrong);
    } finally {
      if (mounted) setState(() => _mutePending = false);
    }
  }

  @visibleForTesting
  Future<void> debugStopConversation(CaptureProvider provider) => _stopConversation(provider);

  /// Finish (and Wrap Up Now): the one stop. No confirmation: it is explicit. It processes the
  /// conversation (a phone recording stops first) and opens it: its page when the server already
  /// made it, otherwise a processing page that turns into it ([finishLiveCapture],
  /// [presentFinishOutcome]). Until the server answers, and after a failure, the transcript the
  /// reader saw stays on screen; a failure keeps them here with Try Again, which sends it again.
  Future<void> _stopConversation(CaptureProvider provider) async {
    // One Finish at a time: a second tap while the first is processing would pop Home before the
    // conversation's page opens.
    if (_finishing || !mounted) return;
    final now = holdCapture(provider);
    final before = _held;
    final run = ++_finishRun;
    setState(() {
      _finishing = true;
      _held = before == null
          ? now
          : now == null
              ? before
              : (segments: [...before.segments, ...now.segments], photos: [...before.photos, ...now.photos]);
    });
    if (ExperimentalDesign.enabled) {
      // The words on screen stay until the server has accepted the End and this page has closed.
      _releaseWords ??= provider.livePreview?.holdEndCut();
      // No answer for a minute: End is free again, without a word. The request is not cancelled,
      // and its late success still closes the page.
      _endWait.start(onUnlock: () {
        // The next tap sends the same End again, though nothing new was heard since.
        _retryPending = true;
        if (mounted) setState(() => _finishing = false);
      });
    }
    var stays = false;
    var reported = false;
    try {
      final outcome = await finishLiveCapture(
        context,
        provider,
        episodes: _episodes,
        retry: _retryPending,
        liveConversationId: ownedLiveFinishId(context, provider),
      );
      if (!mounted) return;
      // A later tap took over (after the silent unlock): this one speaks only if it succeeded.
      if (run != _finishRun && (outcome is FinishFailed || outcome is FinishNotReceived)) return;
      reported = true;
      stays = presentFinishOutcome(
        context,
        outcome,
        entry: FinishEntry.livePage,
        onRetry: () => _stopConversation(provider),
      );
      _retryPending = stays;
    } finally {
      if (mounted && (reported || run == _finishRun)) {
        setState(() {
          _finishing = false;
          if (!stays) _held = null;
        });
        if (stays || !reported) {
          _endWait.stop();
          _letWordsGo();
        } else {
          // Closing: the button keeps its look, and the words go when the page is gone.
          _endWait.settle();
        }
      }
    }
  }

  // Experimental design: the wait shown on End, and the live words kept on screen meanwhile.
  late final EndWait _endWait = EndWait(() {
    if (mounted) setState(() {});
  });
  VoidCallback? _releaseWords;
  int _finishRun = 0;

  void _letWordsGo() {
    _releaseWords?.call();
    _releaseWords = null;
  }

  final GlobalKey _shellKey = GlobalKey();
  final ConversationScrollingHeaderController _shellScroll = ConversationScrollingHeaderController(1);

  /// The Listening layout is still drawn over the conversation page that replaces it.
  bool _covering = false;

  /// The conversation page's Star, menu and Ask Omi keep the Listening layout's unusable look.
  bool _chromeDimmed = false;

  /// Frames the conversation page spends under the Listening layout: it measures its header on
  /// the first and places its transcript at the newest line on the next ones, and draws no
  /// transcript until then.
  static const _coveredFrames = 4;

  /// The Listening layout fades out over the conversation page: its live words give way to the
  /// stored lines, and whatever the two have in the same place (top bar, title, footer) stays still.
  bool _shellFading = false;

  /// How long the Listening layout takes to fade away; the buttons fade to usable in the same time.
  static const shellFade = GlassStyle.dimFade;

  Widget _shellLayer() => IgnorePointer(
        key: const ValueKey('live_shell_layer'),
        ignoring: _shellFading,
        child: AnimatedOpacity(
          opacity: _shellFading ? 0 : 1,
          duration: shellFade,
          curve: Curves.easeOut,
          onEnd: () {
            if (mounted && _shellFading && _covering) setState(() => _covering = false);
          },
          child: KeyedSubtree(key: _shellKey, child: _shell()),
        ),
      );

  Widget _shell() => Builder(
        builder: (context) {
          final hasCapture = context.select<CaptureProvider, bool>(_hasCapture);
          final canPause = context.select<CaptureProvider, bool>(
            (c) => EpisodePresentation.canPause(c) && !c.isCallActive,
          );
          final paused = context.select<CaptureProvider, bool>(LiveConversationPauseButton.readerPaused);
          return _sideRail(
            _conversationShell(context, hasCapture: hasCapture, canPause: canPause, paused: paused),
            canPause: canPause && (hasCapture || _finishing || _held != null),
            paused: paused,
            onPause: _mutePending || _finishing ? null : () => _toggleMute(context.read<CaptureProvider>()),
            // Dimmed, as in the bar, until the server has the conversation to ask about.
            askEnabled: false,
          );
        },
      );

  /// Experimental design: the Listening layout becomes the conversation page without a frame that
  /// is neither. The conversation page is built under the Listening layout, which stays on screen
  /// until that page is whole (its provider primed, its header measured, its transcript at the
  /// newest line); then the Listening layout fades away over it while the page's buttons fade from
  /// the Listening layout's unusable look to usable.
  Future<void> _handOver(ServerConversation live) async {
    if (!mounted) return;
    ConversationDetailPage.prime(context, live);
    setState(() {
      _handedOver = live;
      _primed = true;
      _covering = true;
      _chromeDimmed = true;
    });
    for (var frame = 0; frame < _coveredFrames; frame++) {
      await WidgetsBinding.instance.endOfFrame;
      if (!mounted) return;
    }
    // The conversation page counts itself as an open capture page by now.
    _release();
    setState(() {
      _shellFading = true;
      _chromeDimmed = false;
    });
  }

  static bool _hasCapture(CaptureProvider capture) =>
      capture.liveCaptureSource != null || capture.segments.isNotEmpty || capture.photos.isNotEmpty;

  // One group for the page's frosted controls, top bar and footer: one read of the page for all.
  @override
  Widget build(BuildContext context) => FooterGlassGroup(child: _page(context));

  Widget _page(BuildContext context) {
    final fallback = context.select<CaptureProvider, bool>((c) => c.livePreview?.vendorFallbackActive == true);
    if (_fallbackActive != fallback) {
      _fallbackActive = fallback;
      _syncFallbackRefresh();
    }
    final design = ExperimentalDesign.of(context);
    if (_handedOver == null && design && !_finishing && _held == null) {
      final live = context.select<ConversationsV3Provider?, ServerConversation?>(shownLive);
      if (live != null && !_shellShown) {
        // Opened when the server already lists it: the conversation page from the first frame.
        _handedOver = live;
        // After this frame: the conversation page counts itself as an open capture page first.
        WidgetsBinding.instance.addPostFrameCallback((_) => _release());
      } else if (live != null && !_handingOver) {
        _handingOver = true;
        WidgetsBinding.instance.addPostFrameCallback((_) => unawaited(_handOver(live)));
      }
    }
    final handedOver = _handedOver;
    if (handedOver != null) {
      final page = ConversationDetailPage(
        key: ValueKey('live_page_conversation_${handedOver.id}'),
        conversation: handedOver,
        initialTab: ConversationTab.transcript,
        // The Listening layout had no tabs: they grow in under the Live tag.
        revealTabs: _shellShown,
        primed: _primed,
        chromeDimmed: _chromeDimmed,
      );
      // Opened when the server already listed it: only the conversation page, from the first frame.
      if (!_primed) return page;
      return Stack(
        fit: StackFit.expand,
        children: [
          page,
          // The Listening layout stays on top, unchanged, while the page under it lays itself out,
          // then fades away over it.
          if (_covering) _shellLayer(),
        ],
      );
    }
    final episodes = context.watch<EpisodeProvider?>();
    if (episodes == null || !episodes.enabled) {
      if (design && context.select<ConversationsV3Provider?, bool>((p) => p?.v3 ?? false)) {
        _shellShown = true;
        // The same place in the tree as while it covers the conversation page ([_handOver]), so
        // its transcript keeps its scroll position through the hand-over.
        return Stack(fit: StackFit.expand, children: [_shellLayer()]);
      }
      // v3 accounts always land here: their EpisodeProvider is suppressed. The shell (app bar,
      // Pause and Finish) selects only what it shows; the transcript subscribes itself. A
      // whole-page Consumer rebuilt the Scaffold on every capture notify (ingress health,
      // metrics, socket state) while a pendant streamed.
      return Builder(
        builder: (context) => _legacyPage(
          context,
          context.select<CaptureProvider, _LegacyShell>(
            (c) => (
              paused: c.isPaused,
              callActive: c.isCallActive,
              verified: c.pendantCaptureVerified,
              state: EpisodePresentation.displayState(c),
              bufferingFor: c.customSttBufferingDuration,
              source: c.liveCaptureSource,
              hasCapture: _hasCapture(c),
              canPause: EpisodePresentation.canPause(c),
            ),
          ),
        ),
      );
    }
    // The shell rebuilds only when its own state changes (anything capturing, the listening
    // state, pausability). Segment, photo, metric and progress notifies land in the selects
    // below: the transcript subscribes itself, and the summary and header select the
    // transcript version. A capture notifies several times a minute while live.
    final (listening, hasCapture, canPause) = context.select<CaptureProvider, (bool, bool, bool)>(
      (c) => (
        EpisodePresentation.isListening(EpisodePresentation.displayState(c)),
        _hasCapture(c),
        EpisodePresentation.canPause(c),
      ),
    );
    final (paused, callActive) = context.select<CaptureProvider, (bool, bool)>((c) => (c.isPaused, c.isCallActive));
    return _sideRail(
      _episodePage(context, episodes, listening, hasCapture, canPause),
      canPause: canPause,
      paused: paused || callActive,
      onPause: _mutePending || callActive ? null : () => _toggleMute(context.read<CaptureProvider>()),
    );
  }

  Widget _previewSetupRow(BuildContext context) {
    if (!Platform.isIOS || _handedOver != null) return const SizedBox.shrink();
    final active =
        !_finishing && _held == null && context.select<CaptureProvider, bool>((c) => c.livePreviewNeedsSetup);
    return LivePreviewSetupRow(active: active);
  }

  /// Instead of the top bar beside a side rail: the conversation page's gap above its title.
  static const _railGap = PreferredSize(preferredSize: Size.fromHeight(16), child: SizedBox.expand());

  // --------------------------------------------------------------------------- episodes off

  /// The capture page in iPhone Duo's side strip: Back at the top, Pause and Ask Omi at the foot.
  /// Finish keeps its word and stays in the page, so reaching for Ask Omi never ends a recording.
  Widget _sideRail(
    Widget page, {
    required bool canPause,
    required bool paused,
    required VoidCallback? onPause,
    bool askEnabled = true,
  }) {
    final l10n = context.l10n;
    return OmiSideRail(
      leave: const OmiBackButton.circled(diameter: kOmiMinTapTarget),
      foot: [
        if (canPause)
          OmiRailSecondaryButton(
            key: const Key('capture_pause_button'),
            icon: Icon(paused ? Icons.play_arrow_rounded : Icons.pause_rounded, size: 26),
            label: paused ? l10n.resume : l10n.pause,
            onPressed: onPause,
          ),
        const PageRailTabs(),
        OmiRailPrimaryButton(
          key: const Key('live_rail_ask_omi'),
          icon: const FaIcon(kAskOmiGlyph, size: 21),
          label: l10n.askOmi,
          onPressed: !askEnabled
              ? null
              : () {
                  OmiHaptics.selection();
                  openChatSheet(context, const ChatPage(isPivotBottom: false));
                },
        ),
      ],
      child: page,
    );
  }

  Widget _legacyPage(BuildContext context, _LegacyShell shell) {
    final effectivelyMuted = shell.paused || shell.callActive;
    final hasControls = shell.hasCapture || _finishing || _held != null;
    return _sideRail(
      _legacyScaffold(context, shell),
      canPause: shell.canPause && hasControls,
      paused: effectivelyMuted,
      onPause: _mutePending || shell.callActive ? null : () => _toggleMute(context.read<CaptureProvider>()),
    );
  }

  Widget _legacyScaffold(BuildContext context, _LegacyShell shell) {
    final effectivelyMuted = shell.paused || shell.callActive;
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: CaptureWedgeAppBar(
        showStatus: effectivelyMuted || shell.verified,
        state: shell.state,
        bufferingFor: shell.bufferingFor,
        sourceLabel: switch (shell.source) {
          null => null,
          final source => CaptureSources.label(context, source),
        },
      ),
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const _V3LiveTitle(),
          _previewSetupRow(context),
          Expanded(
            child: LiveTranscriptView(
              topConversationId: widget.topConversationId,
              rejectSpeaker: widget.rejectSpeaker,
              held: _held,
            ),
          ),
        ],
      ),
      floatingActionButtonLocation: FloatingActionButtonLocation.centerFloat,
      // Pause/Resume (a pause glyph: mics belong to Ask Omi) and Finish, the one stop.
      floatingActionButton: (shell.hasCapture || _finishing || _held != null)
          ? Row(
              mainAxisSize: MainAxisSize.min,
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                if (shell.canPause && !OmiSideRail.shownIn(context)) ...[
                  OmiIconButton.filled(
                    key: const Key('capture_pause_button'),
                    icon: Icon(effectivelyMuted ? Icons.play_arrow_rounded : Icons.pause_rounded, size: 26),
                    label: effectivelyMuted ? context.l10n.resume : context.l10n.pause,
                    diameter: 52,
                    fillColor: OmiColors.surface3,
                    onPressed:
                        _mutePending || shell.callActive ? null : () => _toggleMute(context.read<CaptureProvider>()),
                  ),
                  const SizedBox(width: OmiSpacing.sm),
                ],
                OmiButton(
                  key: const Key('process_now_button'),
                  label: context.l10n.finish,
                  leading: const Icon(Icons.check_rounded),
                  isLoading: _finishing,
                  onPressed: () => _stopConversation(context.read<CaptureProvider>()),
                ),
              ],
            )
          : null,
    );
  }

  // ------------------------------------------- experimental design, before the server's conversation

  /// The conversation page's layout for a capture the server has not made a conversation of yet:
  /// "Listening" as the title, Summary (it comes when the conversation ends) and Transcript (the
  /// phone's live lines), with Pause and End floating on glass.
  Widget _conversationShell(
    BuildContext context, {
    required bool hasCapture,
    required bool canPause,
    required bool paused,
  }) {
    final l10n = context.l10n;
    final barBottom =
        detailFloatingBarBottom(MediaQuery.viewPaddingOf(context).bottom, besideStrip: OmiPanes.besideStrip(context));
    final hasBar = hasCapture || _finishing || _held != null;
    final rail = OmiSideRail.shownIn(context);
    return Scaffold(
      key: const Key('live_conversation_shell'),
      backgroundColor: OmiColors.surface0,
      // As on the conversation page: the lines scroll behind the top bar's buttons.
      extendBodyBehindAppBar: true,
      // In the side rail, the conversation page's gap above its title.
      appBar: rail
          ? _railGap
          : AppBar(
              automaticallyImplyLeading: false,
              // The conversation page's top bar: no background, Back on a glass circle.
              forceMaterialTransparency: true,
              clipBehavior: Clip.none,
              leading: Align(
                alignment: AlignmentDirectional.centerEnd,
                child: TopBarGlass(
                  children: [OmiBackButton.circled(color: OmiColors.textSecondary, fillColor: Colors.transparent)],
                ),
              ),
              titleSpacing: 0,
              // Star and the menu hold their place from the start, as on the conversation page this page
              // becomes: faded and without a tap until the server has the conversation they act on.
              actions: [
                Padding(
                  padding: const EdgeInsets.only(right: OmiSpacing.md),
                  child: Center(
                    child: TopBarGlass(
                      key: const Key('live_shell_actions'),
                      dimmed: true,
                      children: [
                        OmiIconButton.filled(
                          key: const Key('live_shell_star'),
                          fillColor: Colors.transparent,
                          icon: const FaIcon(FontAwesomeIcons.star, size: 16),
                          label: l10n.starConversation,
                          color: OmiColors.textSecondary,
                          onPressed: null,
                        ),
                        OmiIconButton.filled(
                          key: const Key('live_shell_more'),
                          fillColor: Colors.transparent,
                          icon: const FaIcon(FontAwesomeIcons.ellipsisVertical, size: 16),
                          label: l10n.moreOptions,
                          color: OmiColors.textSecondary,
                          onPressed: null,
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
      body: Stack(
        children: [
          // The conversation page's header, as far as the phone knows it: the title and the Live
          // tag. No tabs: there is no summary until the server has the conversation. As on that
          // page it scrolls away with the lines, under the top bar's buttons, so a long transcript
          // sits the same before and after the hand-over.
          ConversationScrollingHeader(
            controller: _shellScroll,
            tabAnimation: const AlwaysStoppedAnimation<double>(0),
            // Inside the body: there the top padding is the status bar and the top bar it runs behind.
            header: Builder(
              builder: (context) => Padding(
                padding: EdgeInsets.fromLTRB(
                  OmiSpacing.md,
                  MediaQuery.paddingOf(context).top + OmiSpacing.xxs,
                  OmiSpacing.md,
                  OmiSpacing.sm,
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const _V3LiveTitle(padded: false),
                    const SizedBox(height: 14),
                    if (paused)
                      ConversationDetailChip.liveStatus(context,
                          key: const Key('live_conversation_shell_live_tag'), paused: true)
                    else
                      _liveTag(context),
                    _previewSetupRow(context),
                  ],
                ),
              ),
            ),
            body: ConversationScrollingHeader.tab(
              _shellScroll,
              0,
              LiveTranscriptView(
                topConversationId: widget.topConversationId,
                rejectSpeaker: widget.rejectSpeaker,
                jumpToLatestBottom: barBottom + detailFloatingBarHeight + 12,
                held: _held,
                headerScrolls: true,
              ),
            ),
          ),
          if (hasBar)
            Positioned(
              key: const ValueKey('live_conversation_shell_bar'),
              left: OmiSpacing.md,
              right: OmiSpacing.md,
              bottom: barBottom,
              child: Row(
                children: [
                  if (canPause && !rail)
                    Semantics(
                      button: true,
                      label: paused ? l10n.resume : l10n.pause,
                      excludeSemantics: true,
                      onTap: _mutePending || _finishing ? null : () => _toggleMute(context.read<CaptureProvider>()),
                      child: FooterGlassSurface(
                        key: const Key('capture_pause_button'),
                        height: detailFloatingBarHeight,
                        circle: true,
                        raised: true,
                        onTap: _mutePending || _finishing ? null : () => _toggleMute(context.read<CaptureProvider>()),
                        child: Icon(
                          paused ? Icons.play_arrow_rounded : Icons.pause_rounded,
                          size: 26,
                          color: OmiColors.textPrimary,
                        ),
                      ),
                    ),
                  if (canPause && !rail) const SizedBox(width: 10),
                  // Ask Omi holds its place in the bar from the start, as on the conversation page
                  // this page becomes: the glass faded and flat, its label dimmed, no tap and no press swell
                  // until the server has the conversation to ask about.
                  if (rail)
                    const Spacer()
                  else
                    Expanded(
                      child: Semantics(
                        button: true,
                        enabled: false,
                        label: l10n.askOmi,
                        excludeSemantics: true,
                        child: FooterGlassSurface(
                          key: const Key('live_shell_ask_omi'),
                          height: detailFloatingBarHeight,
                          raised: true,
                          swell: false,
                          dimmed: true,
                          child: Text(
                            l10n.askOmi,
                            maxLines: 1,
                            style: OmiType.headline.copyWith(color: OmiColors.textTertiary),
                          ),
                        ),
                      ),
                    ),
                  const SizedBox(width: 10),
                  Semantics(
                    button: true,
                    label: l10n.endConversation,
                    excludeSemantics: true,
                    onTap: _finishing ? null : () => _stopConversation(context.read<CaptureProvider>()),
                    child: GestureDetector(
                      key: const Key('process_now_button'),
                      behavior: HitTestBehavior.opaque,
                      onTap: _finishing ? null : () => _stopConversation(context.read<CaptureProvider>()),
                      child: Container(
                        height: detailFloatingBarHeight,
                        alignment: Alignment.center,
                        padding: const EdgeInsets.symmetric(horizontal: 22),
                        decoration: BoxDecoration(color: OmiColors.danger, borderRadius: OmiRadius.pillAll),
                        child: EndWaitLabel(
                          wait: _endWait,
                          child: Text(
                            l10n.endConversationShort,
                            maxLines: 1,
                            style: OmiType.headline.copyWith(color: Colors.white),
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }

  final LiveStartAnchor _shellStart = LiveStartAnchor();

  /// "● Live · 2m 14s", the conversation page's tag, as a running clock from the first live word of
  /// this stretch: about where the server's conversation will start, so the number carries on when
  /// the conversation page takes over. "● Live" alone until a word is heard. Without live words on
  /// this phone it counts from the capture's start.
  Widget _liveTag(BuildContext context) {
    context.select<CaptureProvider, DateTime?>((c) => c.liveCaptureStartedAt);
    final capture = context.read<CaptureProvider>();
    final preview = context.select<CaptureProvider, LivePreviewController?>(
      (c) => c.liveWordsShown ? c.livePreview : null,
    );
    return ListenableBuilder(
      listenable: preview ?? const AlwaysStoppedAnimation<double>(0),
      builder: (context, _) {
        DateTime? start;
        if (preview != null) {
          for (final line in preview.lines) {
            if (line.startedAt != null) {
              start = line.startedAt;
              break;
            }
          }
        } else {
          final now = LiveRunningLength.now();
          final elapsed = EpisodePresentation.elapsed(null, capture, now, anchor: _shellStart);
          if (elapsed > Duration.zero) start = now.subtract(elapsed);
        }
        return LiveRunningLength(startedAt: start, builder: _liveTagChip);
      },
    );
  }

  Widget _liveTagChip(BuildContext context, String length) => ConversationDetailChip.liveStatus(context,
      key: const Key('live_conversation_shell_live_tag'), paused: false, length: length);

  // --------------------------------------------------------------------------- episodes on

  Widget _episodePage(BuildContext context, EpisodeProvider episodes, bool listening, bool hasCapture, bool canPause) {
    final l10n = context.l10n;
    final episode = episodes.live;
    final now = episodes.now();
    return Scaffold(
      key: const Key('live_episode_page'),
      backgroundColor: OmiColors.surface0,
      // Back and Pause, the menu's one action, are in the side rail when there is one.
      appBar: OmiSideRail.shownIn(context)
          ? _railGap
          : AppBar(
              automaticallyImplyLeading: false,
              // Pinned and opaque in the page's own colour: the tabs' content scrolls beneath the
              // header, never visibly under it, and no scrolled-under tint sets the bar apart.
              backgroundColor: OmiColors.surface0,
              surfaceTintColor: Colors.transparent,
              scrolledUnderElevation: 0,
              leading: const Center(child: OmiBackButton.circled()),
              titleSpacing: 0,
              actions: [
                if (canPause)
                  Padding(
                    padding: const EdgeInsetsDirectional.only(end: OmiSpacing.xs),
                    child: OmiIconButton.filled(
                      key: const Key('live_episode_more'),
                      icon: const Icon(Icons.more_horiz_rounded, size: 20),
                      label: l10n.moreOptions,
                      onPressed: () => _openMenu(context, context.read<CaptureProvider>()),
                    ),
                  ),
              ],
            ),
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          ColoredBox(
            key: const Key('live_episode_pinned_header'),
            color: OmiColors.surface0,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                // Pinned above the tabs, so it scales only so far: at the largest sizes the
                // title would otherwise leave the tab content a sliver of the screen.
                MediaQuery.withClampedTextScaling(
                  maxScaleFactor: 2,
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      _header(context, episode, now, listening: listening),
                      _previewSetupRow(context),
                    ],
                  ),
                ),
                ConversationDetailTabs(controller: _tabs, onTap: (_) {}, showVisibility: false),
              ],
            ),
          ),
          Expanded(
            child: TabBarView(
              controller: _tabs,
              children: [
                // The running notes follow the episode (the 30-second poll and wrap-up), not
                // the transcript: lines arrive several times a minute, moments do not.
                _LiveSummaryTab(
                  episode: episode,
                  now: now,
                  unavailable: episodes.notesUnavailable(
                    captureStart: context.select<CaptureProvider, DateTime?>((c) => c.liveCaptureStartedAt),
                  ),
                  // The admitted preview session, when this capture has one: its on-device notes
                  // (So far) hang off it.
                  preview: context.select<CaptureProvider, LivePreviewController?>(
                    (c) => c.liveWordsShown && c.livePreview?.admitted == true ? c.livePreview : null,
                  ),
                  onDismiss: (item) => _dismiss(context, episodes, item),
                ),
                LiveTranscriptView(
                  topConversationId: widget.topConversationId,
                  rejectSpeaker: widget.rejectSpeaker,
                  episode: episode ?? _emptyEpisode(now),
                  onDismissItem: (item) => _dismiss(context, episodes, item),
                  jumpToLatestBottom: 120,
                  held: _held,
                ),
              ],
            ),
          ),
        ],
      ),
      bottomNavigationBar: hasCapture || _finishing || _held != null
          ? _wrapUpBar(context, episodes,
              paused: context.select<CaptureProvider, bool>((c) => c.isPaused),
              resumeInRail: canPause && OmiSideRail.shownIn(context))
          : null,
    );
  }

  /// A placeholder so the transcript draws the episode layout before the first moment lands.
  static Episode _emptyEpisode(DateTime now) => Episode(id: '', live: true, startedAt: now, lastActivityAt: now);

  Future<void> _dismiss(BuildContext context, EpisodeProvider episodes, EpisodeItem item) async {
    final ok = await episodes.dismissItem(item.id);
    if (!ok && context.mounted) OmiFeedback.error(context, context.l10n.somethingWentWrongTryAgain);
  }

  void _openMenu(BuildContext context, CaptureProvider provider) {
    final paused = provider.isPaused || provider.isCallActive;
    showOmiRowMenu(
      context,
      actions: [
        OmiMenuAction(
          icon: paused ? Icons.play_arrow_rounded : Icons.pause_rounded,
          label: paused ? context.l10n.resumeRecording : context.l10n.pauseRecording,
          onSelected: () => _toggleMute(provider),
        ),
      ],
    );
  }

  Widget _header(BuildContext context, Episode? episode, DateTime now, {required bool listening}) {
    final l10n = context.l10n;
    final dates = OmiDateFormat.of(context);
    // The header walks every line to name the participants; rebuild only when the
    // transcript (or the people list) actually changes, not on every capture notify.
    return Builder(
      builder: (context) {
        context.select<CaptureProvider, int>((c) => c.segmentsPhotosVersion);
        final provider = context.read<CaptureProvider>();
        final people = context.watch<PeopleProvider?>()?.people ?? SharedPreferencesUtil().cachedPeople;
        final anchor = context.read<EpisodeProvider?>()?.liveAnchor;
        final started =
            episode?.startedAt ?? now.subtract(EpisodePresentation.elapsed(null, provider, now, anchor: anchor));
        // Named from the transcript's own speaker resolution, so the header and the lines agree.
        final participants = _participantsMemo(provider, people);
        final state = context.select<CaptureProvider, CaptureDisplayState>(EpisodePresentation.displayState);
        final fallback = switch (state) {
          CaptureDisplayState.paused ||
          CaptureDisplayState.pausePending ||
          CaptureDisplayState.resumePending =>
            l10n.conversationTab,
          _ => l10n.episodeListeningNow,
        };
        final title = (episode?.title ?? '').trim().isEmpty ? fallback : episode!.title;
        final namesOthers = participants.length > (provider.segments.any((s) => s.isUser) ? 1 : 0);
        final meta = OmiType.subhead.copyWith(color: OmiColors.textSecondary);
        final names = namesOthers ? participants.join(', ') : '';
        final rest = listening ? l10n.episodeLiveSince(dates.time(started)) : (names.isEmpty ? '' : '· $names');
        return Padding(
          padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xxs, OmiSpacing.md, OmiSpacing.sm),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: OmiType.title1.copyWith(height: 1.15, letterSpacing: -0.4)),
              const SizedBox(height: OmiSpacing.xs),
              // One calm line, "Listening · 1h 36m · since 9:21 AM", ellipsized rather than wrapped.
              CaptureStateAnnouncement(
                message: listening ? l10n.episodeListeningNow : captureStateLabel(l10n, state),
                child: Row(
                  children: [
                    Flexible(
                      child: listening
                          ? LiveEpisodeClock(
                              clock: context.read<EpisodeProvider>().now,
                              builder: (context, time) {
                                final length = EpisodePresentation.runningLength(
                                    EpisodePresentation.elapsed(episode, provider, time, anchor: anchor), l10n);
                                return Text(
                                  '${l10n.listening} · $length',
                                  key: const Key('live_episode_status'),
                                  semanticsLabel:
                                      (episode == null ? l10n.episodeCaptureFor : l10n.episodeLiveFor)(length),
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: meta.copyWith(fontFeatures: const [FontFeature.tabularFigures()]),
                                );
                              },
                            )
                          : Text(captureStateLabel(l10n, state),
                              key: const Key('live_episode_status'),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: meta),
                    ),
                    if (rest.isNotEmpty) ...[
                      const SizedBox(width: 4),
                      Flexible(
                        child: Text(
                          rest,
                          key: const Key('live_episode_meta'),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: meta,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
              const PreviousEpisodeLink(),
            ],
          ),
        );
      },
    );
  }

  // The participant names walk every line, so they are rebuilt only when the transcript
  // version or the people list changes.
  int _participantsKey = -1;
  List<String>? _participantsCache;

  List<String> _participantsMemo(CaptureProvider capture, List<Person> people) {
    final key = Object.hash(capture.segmentsPhotosVersion, identityHashCode(people));
    if (_participantsKey != key || _participantsCache == null) {
      _participantsKey = key;
      _participantsCache = EpisodePresentation.participants(capture.segments, people, context.l10n);
    }
    return _participantsCache!;
  }

  Future<void> _resume(CaptureProvider provider) async {
    try {
      await provider.resumeCapture(source: CaptureMuteSource.livePage);
    } catch (_) {
      if (mounted) OmiFeedback.error(context, context.l10n.somethingWentWrong);
    }
  }

  /// Wrap up, or while paused one tap to resume first, with Wrap up beneath it.
  Widget _wrapUpBar(BuildContext context, EpisodeProvider episodes,
      {required bool paused, required bool resumeInRail}) {
    final l10n = context.l10n;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: OmiColors.surface0,
        border: Border(top: BorderSide(color: OmiColors.surface1)),
      ),
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, OmiSpacing.sm),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                l10n.episodeWrapsUpHint,
                textAlign: TextAlign.center,
                style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
              ),
              const SizedBox(height: OmiSpacing.xs),
              if (paused && !resumeInRail) ...[
                OmiButton(
                  key: const Key('episode_resume_button'),
                  label: l10n.resume,
                  expand: true,
                  onPressed: () => _resume(context.read<CaptureProvider>()),
                ),
                const SizedBox(height: OmiSpacing.xs),
              ],
              OmiButton(
                key: const Key('episode_wrap_up_button'),
                label: l10n.episodeWrapUpNow,
                expand: true,
                variant: paused ? OmiButtonVariant.secondary : OmiButtonVariant.primary,
                isLoading: episodes.wrappingUp || _finishing,
                onPressed: () => _stopConversation(context.read<CaptureProvider>()),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Summary of a live episode: the running notes and the tasks captured so far. The newest words
/// are on the Transcript tab.
class _LiveSummaryTab extends StatelessWidget {
  const _LiveSummaryTab({
    required this.episode,
    required this.now,
    required this.unavailable,
    required this.preview,
    required this.onDismiss,
  });

  final Episode? episode;
  final DateTime now;
  final bool unavailable;
  final LivePreviewController? preview;
  final ValueChanged<EpisodeItem> onDismiss;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final items = episode?.visibleItems ?? const <EpisodeItem>[];
    return ListView(
      key: const Key('live_episode_summary'),
      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.md, OmiSpacing.md, OmiSpacing.xl),
      children: [
        _SoFarCard(episode: episode, now: now, unavailable: unavailable, preview: preview),
        if (items.isNotEmpty) ...[
          EpisodeSectionTitle(l10n.tasks, count: items.length),
          EpisodeContentCard(
            children: [for (final item in items) EpisodeItemRow(item: item, now: now, onDismiss: onDismiss)],
          ),
        ],
      ],
    );
  }
}

class _SoFarCard extends StatelessWidget {
  const _SoFarCard({required this.episode, required this.now, required this.unavailable, required this.preview});

  final Episode? episode;
  final DateTime now;
  final bool unavailable;

  /// The admitted local-preview session, or null when this capture streams to the cloud.
  final LivePreviewController? preview;

  /// The card stays a glance while the episode runs; the full notes arrive when it wraps up.
  static const maxBullets = 4;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final bullets = episode?.bullets ?? const <String>[];
    final serverNotes = episode != null && bullets.isNotEmpty;
    // A preview session has no server running notes by design — the batch record
    // arrives at the end — so "aren't updating" would name a failure of something
    // that was never supposed to run.
    final notesUnavailable = unavailable && preview == null;
    return Container(
      key: const Key('live_episode_so_far'),
      padding: const EdgeInsets.all(OmiSpacing.md),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(l10n.episodeSoFar, style: OmiType.headline),
          if (notesUnavailable) ...[
            const SizedBox(height: OmiSpacing.xs),
            Text(
              l10n.episodeNotesUnavailable,
              key: const Key('episode_notes_unavailable'),
              style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
            ),
          ],
          if (serverNotes) ...[
            const SizedBox(height: 2),
            Text(
              EpisodePresentation.coversLabel(episode!, now, l10n, OmiDateFormat.of(context)),
              key: const Key('live_episode_so_far_covers'),
              style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
            ),
            const SizedBox(height: OmiSpacing.sm),
            // The newest notes: a long episode's earlier ones return with the full notes.
            EpisodeBullets(bullets.length > maxBullets ? bullets.sublist(bullets.length - maxBullets) : bullets),
          ] else if (preview != null) ...[
            // Notes drafted on this phone from the preview text; the quiet line while
            // there is nothing to draft (no engine, Apple Intelligence off, or the
            // first words not summarized yet). There is no cloud fallback.
            ListenableBuilder(
              listenable: preview!.notes,
              builder: (context, _) {
                final notes = preview!.notes;
                if (notes.bullets.isEmpty) {
                  return Padding(
                    key: const Key('episode_notes_start_with_transcript'),
                    padding: const EdgeInsets.only(top: OmiSpacing.xs),
                    child: Text(
                      l10n.episodeNotesStartWithTranscript,
                      style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
                    ),
                  );
                }
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  key: const Key('episode_on_device_notes'),
                  children: [
                    const SizedBox(height: OmiSpacing.sm),
                    EpisodeBullets(notes.bullets.take(maxBullets).toList()),
                  ],
                );
              },
            ),
          ] else if (!unavailable) ...[
            const SizedBox(height: OmiSpacing.xs),
            Text(l10n.episodeNotesSoon, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
          ],
        ],
      ),
    );
  }
}

/// v3: the conversation in progress's title over its transcript, "Listening" (Home's live row title)
/// until the server names it. Nothing for an account off v3.
class _V3LiveTitle extends StatelessWidget {
  const _V3LiveTitle({this.padded = true});

  /// False when the caller lays the title out in a header of its own.
  final bool padded;

  @override
  Widget build(BuildContext context) {
    final (v3, title) = context.select<ConversationsV3Provider?, (bool, String)>((p) {
      final live = p?.live;
      return (p?.v3 ?? false, live == null ? '' : presentableConversationTitle(live));
    });
    if (!v3) return const SizedBox.shrink();
    final paused = context.select<CaptureProvider, bool>(LiveConversationPauseButton.readerPaused);
    return Padding(
      key: const Key('live_page_v3_title'),
      padding: padded ? const EdgeInsetsDirectional.fromSTEB(16, 4, 16, 8) : EdgeInsets.zero,
      child: Text(
        title.isEmpty ? (paused ? context.l10n.conversationTab : context.l10n.listening) : title,
        // In the conversation layout "Listening" stands in for a title, in the ink the conversation
        // page gives its empty title field, so the word does not change colour at the hand-over.
        style: OmiType.title1.copyWith(
          height: 1.15,
          letterSpacing: -0.4,
          color: title.isEmpty && !padded ? OmiColors.textTertiary : null,
        ),
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
    );
  }
}
