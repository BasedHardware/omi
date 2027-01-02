// The chat page: transcript list, composer, send pipeline, and scroll
// anchoring for /v2/messages chat.
//
// Sends are turn-fenced (_sendTurn) so a stale async continuation cannot land
// after a newer send, and draft text survives app kill until a send is
// accepted. List/layout changes must keep
// app/test/widgets/chat_scroll_layout_test.dart green -- it pins the
// scroll-extent behavior single-message pumps miss.
import 'package:omi/pages/chat/widgets/chat_budget_pause.dart';
import 'dart:async';

import 'package:omi/pages/paywall/value_moment_paywall.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/foundation.dart' show defaultTargetPlatform;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';

import 'package:collection/collection.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';
import 'package:pull_down_button/pull_down_button.dart';
import 'package:uuid/uuid.dart';
import 'package:visibility_detector/visibility_detector.dart';

import 'package:omi/backend/http/api/messages.dart';
import 'package:omi/services/chat_location_service.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/pages/apps/widgets/capability_apps_page.dart';
import 'package:omi/pages/chat/chat_scroll_policy.dart';
import 'package:omi/pages/chat/widgets/ai_message.dart';
import 'package:omi/pages/chat/widgets/jump_to_latest_button.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/pages/chat/widgets/user_message.dart';
import 'package:omi/pages/chat/widgets/voice_recorder_widget.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/pages/chat/widgets/chat_starters.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/services/integrations/apple_health_service.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/pages/apps/widgets/app_actions.dart';
import 'package:omi/pages/chat/widgets/chat_apps_drawer.dart';
import 'package:omi/pages/chat/widgets/chat_composer_parts.dart';
import 'package:omi/pages/chat/widgets/chat_chrome.dart';
import 'package:omi/pages/chat/widgets/chat_entrance.dart';

import 'package:omi/ui/ui.dart';

/// Whether a chat 402 may offer plans. A paying reader (or a build the server hides plans from) hit a
/// limit no purchase lifts, so they never get an upsell. Waits for the first subscription read so a
/// paying reader is not taken for free, and offers nothing while the plan is still unknown (a failed
/// read); a known plan is used at once while a refresh runs behind it.
@visibleForTesting
Future<bool> chatQuotaUpsellAllowed(UsageProvider usage) async {
  if (usage.subscription == null) {
    await usage.fetchSubscription();
  } else {
    unawaited(usage.fetchSubscription());
  }
  final subscription = usage.subscription;
  return subscription != null && usage.showSubscriptionUI && !subscription.subscription.plan.isPaid;
}

class ChatPage extends StatefulWidget {
  final bool isPivotBottom;
  final String? autoMessage;
  final String? initialDraft;
  final bool autoStartVoice;
  final ChatPageContext? initialChatContext;

  /// Beside Home with nothing opened yet. It has no close control, and nothing happens on its own
  /// that the reader would only expect after opening chat: no health sync, no plans sheet.
  final bool resting;

  const ChatPage({
    super.key,
    this.isPivotBottom = false,
    this.autoMessage,
    this.initialDraft,
    this.autoStartVoice = false,
    this.initialChatContext,
    this.resting = false,
  });

  @override
  State<ChatPage> createState() => ChatPageState();
}

class ChatPageState extends State<ChatPage> with AutomaticKeepAliveClientMixin, WidgetsBindingObserver {
  /// The chat that owns read-aloud. A closing chat outlives the one that takes over while it slides
  /// away, and must not switch the new one's off.
  static ChatPageState? _reader;

  TextEditingController textController = TextEditingController();
  late ScrollController scrollController;
  late FocusNode textFieldFocusNode;

  bool _isInitialLoad = true;
  bool _hasInitialScrolled = false;
  double _lastBottomInset = 0;
  MessageProvider? _messageProvider;

  ChatScrollMode _chatScrollMode = ChatScrollMode.followingBottom;
  bool _showLatestJump = false;
  Timer? _latestJumpIdleTimer;
  final List<Timer> _pendingScrollTimers = [];
  bool _postFrameScrollPending = false;
  bool _postFrameScrollAnimated = false;
  bool _postFrameScrollForce = false;
  final List<Timer> _ownedLifecycleTimers = [];
  bool _isProgrammaticScroll = false;
  int _lastObservedMessageCount = 0;
  int _sendTurn = 0;
  String? _lastObservedMessageId;
  int _lastObservedTextLength = 0;
  int _lastObservedContentBlockCount = 0;

  var prefs = SharedPreferencesUtil();
  late List<App> apps;

  final scaffoldKey = GlobalKey<ScaffoldState>();

  /// The composer's laid-out height, so a toast floats above it instead of covering the field and Send.
  final GlobalKey _composerKey = GlobalKey();
  final ValueNotifier<double> _composerHeight = ValueNotifier<double>(0);

  String? _selectedContext;
  bool _quotaSheetShown = false;
  // Removing the About chip relaxes retrieval only. The sheet keeps its thread.
  bool get _conversationThread => widget.initialChatContext?.conversationSessionId != null;
  ChatPageContext? _chatScope;
  Timer? _draftSaveTimer;
  // The account this composer was opened for. Its draft is never saved under any other.
  late final String _ownerUid;
  bool get _ownsDraft => prefs.uid.isNotEmpty && prefs.uid == _ownerUid;

  @override
  bool get wantKeepAlive => true;

  @override
  void initState() {
    _ownerUid = prefs.uid;
    WidgetsBinding.instance.addObserver(this);
    unawaited(ChatLocationService.instance.refreshIfNeeded());
    _chatScope = widget.initialChatContext;
    if (widget.initialDraft != null) {
      textController.text = widget.initialDraft!;
    } else if (!_conversationThread && prefs.chatMessageDraft.isNotEmpty) {
      // Keep typed input across app close/kill; cleared only after a send is
      // accepted (see _sendMessageUtil).
      textController.text = prefs.chatMessageDraft;
    }
    if (!_conversationThread) textController.addListener(_scheduleDraftSave);
    apps = prefs.appsList;
    scrollController = ScrollController();
    textFieldFocusNode = FocusNode();
    textFieldFocusNode.addListener(() {
      if (textFieldFocusNode.hasFocus) {
        if (widget.resting) _syncHealthOnce();
        // Keep the live edge visible when the keyboard opens only if the reader is following.
        _scheduleModeAwareScroll(delayMs: 300, animated: true);
      }
    });

    _measureComposer();
    SchedulerBinding.instance.addPostFrameCallback((_) async {
      if (!mounted) return;
      var provider = context.read<MessageProvider>();
      _messageProvider = provider;
      _reader = this;
      provider.readAloud.active = true;
      // Listen for quota exceeded from any send path (text or voice)
      provider.addListener(_onMessageProviderChanged);
      _observeMessagesForAutoScroll(provider);
      // Every entry resumes the current conversation, including while a reply or voice send is active.
      if (provider.messages.isEmpty && !provider.isFreshChat) {
        provider.refreshMessages();
      }
      if (!_conversationThread) provider.fetchChatApps();
      // Sync Apple Health data if connected (ensures fresh data for health queries)
      if (!widget.resting) _syncHealthOnce();
      // Auto-start voice recording if requested (e.g., from home chat bar mic button)
      if (widget.autoStartVoice && _isInitialLoad) {
        _runLater(const Duration(milliseconds: 300), () {
          context.read<VoiceRecorderProvider>().startRecording();
        });
      } else if (_isInitialLoad && widget.initialDraft != null) {
        // Auto-focus the text field only on initial load, not on app switches
        _runLater(const Duration(milliseconds: 300), () {
          final voiceRecorderProvider = context.read<VoiceRecorderProvider>();
          if (!voiceRecorderProvider.isActive && _isInitialLoad) {
            textFieldFocusNode.requestFocus();
          }
        });
      }
      // Handle auto-message from notification (e.g., daily reflection or goal advice)
      // This sends a message FROM Omi AI, not from the user
      if (widget.autoMessage != null && widget.autoMessage!.isNotEmpty && mounted) {
        // Wait for messages to load first, then add auto-message
        _runLater(const Duration(milliseconds: 800), () {
          final aiMessage = ServerMessage(
            const Uuid().v4(),
            DateTime.now(),
            widget.autoMessage!,
            MessageSender.ai,
            MessageType.text,
            null,
            false,
            [],
            [],
            [],
            askForNps: false,
          );
          context.read<MessageProvider>().addMessage(aiMessage);
          // Scroll after the message is added and rendered only while following.
          _scheduleModeAwareScroll(delayMs: 100);
        });
      }
    });
    super.initState();
  }

  void _onMessageProviderChanged() {
    final provider = context.read<MessageProvider>();
    _observeMessagesForAutoScroll(provider);
    // At rest a limit reached earlier waits until the reader sends something here.
    if (widget.resting && _sendTurn == 0) return;
    if (mounted && provider.isChatQuotaExceeded && !_quotaSheetShown) {
      _quotaSheetShown = true;
      if (provider.chatAtCap == null) _showPlansSheetOnQuotaExceeded();
    } else if (!provider.isChatQuotaExceeded) {
      _quotaSheetShown = false;
    }
  }

  /// Coalesce draft writes; SharedPreferences on every keystroke is wasteful.
  void _scheduleDraftSave() {
    _draftSaveTimer?.cancel();
    _draftSaveTimer = Timer(const Duration(milliseconds: 300), _persistDraft);
  }

  void _persistDraft() {
    if (!mounted || !_ownsDraft) return;
    prefs.chatMessageDraft = textController.text;
  }

  /// The keyboard shrinks the viewport after the initial jump to the bottom,
  /// which leaves the transcript parked mid-way (the list keeps its pixel offset
  /// while maxScrollExtent grows). Re-pin to the live edge on every inset change
  /// while the reader is following, so opening chat always lands on the last
  /// message regardless of keyboard animation timing.
  @override
  void didChangeMetrics() {
    final view = View.of(context);
    final bottomInset = view.viewInsets.bottom / view.devicePixelRatio;
    if ((bottomInset - _lastBottomInset).abs() < 1) return;
    _lastBottomInset = bottomInset;
    if (_chatScrollMode != ChatScrollMode.followingBottom) return;
    _schedulePostFrameModeAwareScroll();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      unawaited(ChatLocationService.instance.refreshIfNeeded());
    }
    final readAloud = _messageProvider?.readAloud;
    if (readAloud == null || _reader != this) return;
    readAloud.active = state == AppLifecycleState.resumed;
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    if (_reader == this) {
      _reader = null;
      _messageProvider?.readAloud.active = false;
    }
    _messageProvider?.removeListener(_onMessageProviderChanged);
    _cancelOwnedLifecycleTimers();
    _latestJumpIdleTimer?.cancel();
    _cancelPendingScrolls();
    _draftSaveTimer?.cancel();
    if (!_conversationThread) _persistDraft();
    textController.dispose();
    scrollController.dispose();
    textFieldFocusNode.dispose();
    _composerHeight.dispose();
    super.dispose();
  }

  /// Reads the composer's height after layout. It grows with the draft, attachments and chips.
  void _measureComposer() {
    SchedulerBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final box = _composerKey.currentContext?.findRenderObject();
      _composerHeight.value = box is RenderBox && box.hasSize ? box.size.height : 0;
    });
  }

  /// Where this page's own toasts are shown from: inside the body, so they clear the composer too.
  BuildContext get _toastContext => _composerKey.currentContext ?? context;

  void _runLater(Duration delay, VoidCallback callback) {
    late final Timer timer;
    timer = Timer(delay, () {
      _ownedLifecycleTimers.remove(timer);
      if (!mounted) return;
      callback();
    });
    _ownedLifecycleTimers.add(timer);
  }

  void _cancelOwnedLifecycleTimers() {
    for (final timer in _ownedLifecycleTimers) {
      timer.cancel();
    }
    _ownedLifecycleTimers.clear();
  }

  bool _healthSynced = false;

  void _syncHealthOnce() {
    if (_healthSynced) return;
    _healthSynced = true;
    _syncAppleHealthIfConnected();
  }

  void _syncAppleHealthIfConnected() async {
    final appleHealthService = AppleHealthService();
    if (appleHealthService.isAvailable) {
      final integrationProvider = context.read<IntegrationProvider>();
      await integrationProvider.ensureLoaded();
      if (!mounted) return;
      if (integrationProvider.isAppConnected(IntegrationApp.appleHealth)) {
        debugPrint('🍎 [Apple Health] Starting auto-sync on chat open…');
        final success = await appleHealthService.syncHealthDataToBackend(days: 7);
        debugPrint('🍎 [Apple Health] Auto-sync ${success ? "completed" : "failed"}');
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final docked = widget.resting || OmiPanes.isDocked(context);
    final rail = OmiSideRail.shownIn(context);

    return ChatEntrance(
      child: Selector2<MessageProvider, ConnectivityProvider, Object>(
        // Streamed text belongs to its message slot, not the header, composer,
        // or transcript membership. Keep this key independent of reply text.
        selector: (_, provider, connectivity) => (
          provider,
          provider.messages,
          provider.messages.length,
          provider.messages.isEmpty ? null : _chatMessageRowKey(provider.messages.last),
          provider.isLoadingMessages,
          provider.hasCachedMessages,
          provider.isClearingChat,
          provider.firstTimeLoadingText,
          provider.historyProblem,
          provider.hasOlderMessages,
          provider.loadingOlderMessages,
          provider.canSwitchChat,
          provider.chatApps,
          provider.chatApps.length,
          provider.chatAtCap,
          provider.chatMutationInProgress,
          provider.canStopReply,
          provider.sendingMessage,
          provider.isUploadingFiles,
          provider.selectedFiles.length,
          connectivity.isConnected,
        ),
        builder: (context, _, child) {
          final provider = context.read<MessageProvider>();
          final connectivityProvider = context.read<ConnectivityProvider>();
          // Empty, the sheet is glass over the blurred page underneath (chat_route.dart); once there
          // is a transcript it turns solid so long answers stay readable.
          final isGlass = provider.messages.isEmpty && !provider.isLoadingMessages && !provider.isClearingChat;
          final historyFailed = provider.historyProblem != null && !provider.isLoadingMessages;
          final historyError =
              OmiErrorState(message: context.l10n.somethingWentWrong, onRetry: provider.refreshMessages);
          final greeting = ChatGreeting(isConnected: connectivityProvider.isConnected, name: prefs.givenName);
          return AnimatedContainer(
            duration: const Duration(milliseconds: 260),
            curve: Curves.easeOut,
            // Docked there is no page underneath to look through to.
            color: isGlass && !docked ? Colors.transparent : OmiColors.surface0,
            child: _sideRail(_ShortWindow(
              child: Scaffold(
                key: scaffoldKey,
                backgroundColor: Colors.transparent,
                appBar: ChatHeader(provider: provider, docked: docked, closable: !widget.resting, rail: rail),
                endDrawer: ChatAppsDrawer(
                  onSelectApp:
                      _conversationThread ? null : (id) => _handleAppSelection(id, context.read<AppProvider>()),
                  onEnableApps: _navigateToChatAppsPage,
                  onDisableApp: _disableChatApp,
                  onClearChat: _showClearChatDialog,
                ),
                onEndDrawerChanged: (isOpened) {
                  if (isOpened) {
                    // Unfocus text field when drawer opens
                    textFieldFocusNode.unfocus();
                  }
                },
                // Toasts float above the composer instead of covering it (ux-contract §6).
                body: ValueListenableBuilder<double>(
                  valueListenable: _composerHeight,
                  builder: (context, composerHeight, child) {
                    // A toast already sits above the safe area, which the composer's height includes.
                    final clearance = composerHeight - MediaQuery.paddingOf(context).bottom;
                    return OmiFeedbackClearance(bottom: clearance > 0 ? clearance : 0, child: child!);
                  },
                  child: GestureDetector(
                    onTap: () {
                      // Hide keyboard when tapping outside textfield
                      FocusScope.of(context).unfocus();
                    },
                    child: Column(
                      children: [
                        // Hidden while its retry runs: the loading state below is the one indicator.
                        if (historyFailed && provider.messages.isNotEmpty)
                          _HiddenWhenShort(tight: true, child: historyError),
                        if (provider.hasOlderMessages)
                          _HiddenWhenShort(
                            child: TextButton(
                              key: const Key('chat_load_older'),
                              onPressed: provider.loadingOlderMessages || !provider.canSwitchChat
                                  ? null
                                  : () => _loadOlderMessages(provider),
                              child: provider.loadingOlderMessages
                                  ? const OmiSpinner(size: OmiSpinnerSize.small)
                                  : Text(context.l10n.showMore),
                            ),
                          ),
                        // Messages area - takes up remaining space
                        Expanded(
                          child: provider.isLoadingMessages && !provider.hasCachedMessages
                              ? OmiLoadingState(label: provider.firstTimeLoadingText)
                              : provider.isClearingChat
                                  ? OmiLoadingState(label: context.l10n.deletingMessages)
                                  : (provider.messages.isEmpty)
                                      ? historyFailed
                                          // One scroll view: at the largest text the two do not fit together.
                                          ? SingleChildScrollView(
                                              child: Column(children: [
                                              if (_conversationThread)
                                                _HiddenWhenShort(tight: true, child: historyError)
                                              else
                                                historyError,
                                              greeting,
                                            ]))
                                          : greeting
                                      : _buildTranscript(provider),
                        ),
                        const ChatBudgetPause(),
                        // Measured on every size change (a longer draft, an attachment, a chip).
                        NotificationListener<SizeChangedLayoutNotification>(
                          onNotification: (_) {
                            _measureComposer();
                            return true;
                          },
                          child: SizeChangedLayoutNotifier(
                            child: KeyedSubtree(
                              key: _composerKey,
                              child: _ComposerRoom(
                                headerHeight: ChatHeader(provider: provider, rail: rail).preferredSize.height,
                                child: _buildComposer(context, provider, connectivityProvider),
                              ),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            )),
          );
        },
      ),
    );
  }

  /// iPhone Duo's side strip: Close at the top and the mic at the foot. The chat resting beside Home
  /// has nothing to close.
  Widget _sideRail(Widget child) => OmiSideRail(
        leave: widget.resting ? null : const OmiCloseButton.circled(key: Key('chat_close'), diameter: kOmiMinTapTarget),
        foot: [if (OmiSideRail.shownIn(context)) _railMic()],
        child: child,
      );

  /// Whether the mic stands at the foot of the side rail instead of in the composer: until something
  /// is typed, said or being answered, and while no keyboard covers the rail's foot.
  bool _micInRail(BuildContext context, MessageProvider provider, {required bool voiceActive, required String draft}) =>
      OmiSideRail.shownIn(context) &&
      MediaQuery.viewInsetsOf(context).bottom == 0 &&
      provider.chatAtCap == null &&
      !provider.canStopReply &&
      !voiceActive &&
      draft.isEmpty;

  Widget _railMic() => Consumer<VoiceRecorderProvider>(
        builder: (context, voice, _) => ValueListenableBuilder<TextEditingValue>(
          valueListenable: textController,
          builder: (context, value, _) {
            final provider = context.read<MessageProvider>();
            if (!_micInRail(context, provider, voiceActive: voice.isActive, draft: value.text)) {
              return const SizedBox.shrink();
            }
            return OmiRailPrimaryButton(
              key: const Key('chat_rail_mic'),
              icon: const FaIcon(FontAwesomeIcons.microphone, size: 22),
              label: context.l10n.startVoiceRecording,
              onPressed: () => _startVoice(voice),
            );
          },
        ),
      );

  void _startVoice(VoiceRecorderProvider voice) {
    OmiHaptics.light();
    FocusScope.of(context).unfocus();
    voice.startRecording();
  }

  Future<void> _loadOlderMessages(MessageProvider provider) async {
    final before = scrollController.hasClients ? scrollController.position.maxScrollExtent : 0.0;
    final offset = scrollController.hasClients ? scrollController.offset : 0.0;
    _chatScrollMode = ChatScrollMode.freeScrolling;
    await provider.loadOlderMessages();
    if (!mounted) return;
    if (provider.historyProblem != null) OmiFeedback.error(_toastContext, context.l10n.somethingWentWrong);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !scrollController.hasClients) return;
      final max = scrollController.position.maxScrollExtent;
      scrollController.jumpTo((offset + max - before).clamp(0.0, max));
    });
  }

  bool get _hasDayScope => _chatScope?.startDate != null || _chatScope?.endDate != null;

  Widget _buildTranscript(MessageProvider provider) {
    // Keyboard animation changes constraints, not transcript membership.
    final messageKeys = [for (final message in provider.messages) _chatMessageRowKey(message)];
    return LayoutBuilder(
      builder: (context, constraints) {
        return Theme(
          data: Theme.of(context).copyWith(
            textSelectionTheme: TextSelectionThemeData(
              selectionColor: OmiColors.textPrimary.withValues(alpha: 0.3),
              selectionHandleColor: OmiColors.accent,
            ),
          ),
          // Tight width: under the Column's loose constraints this Stack
          // otherwise shrink-wraps to its only non-positioned child (the
          // jump-to-latest chip, ~100pt), and every message collapses to a
          // character-wide column whenever that chip is visible.
          child: SizedBox(
            width: constraints.maxWidth,
            child: Stack(
              alignment: Alignment.bottomCenter,
              children: [
                Positioned.fill(
                  child: NotificationListener<ScrollNotification>(
                    onNotification: _handleScrollNotification,
                    child: ListView.custom(
                      controller: scrollController,
                      padding: EdgeInsets.fromLTRB(
                          18,
                          16,
                          18,
                          ChatScrollPolicy.transcriptBottomPadding +
                              (_hasDayScope ? MediaQuery.textScalerOf(context).scale(16) + 44 : 0)),
                      childrenDelegate: _StableChatMessageDelegate(
                        messageKeys: messageKeys,
                        builder: (context, chatIndex) {
                          if (!_hasInitialScrolled && provider.messages.isNotEmpty) {
                            _hasInitialScrolled = true;
                            _schedulePostFrameModeAwareScroll();
                          }
                          return _ChatMessageSlot(
                            key: messageKeys[chatIndex],
                            index: chatIndex,
                            sendMessage: _sendMessageUtil,
                            onAskOmi: (text) {
                              setState(() {
                                _selectedContext = text;
                              });
                              textFieldFocusNode.requestFocus();
                            },
                            updateConversation: (ServerConversation conversation) {
                              context.read<ConversationProvider>().updateConversation(conversation);
                            },
                            onRetry: _retryReply,
                          );
                        },
                      ),
                    ),
                  ),
                ),
                Column(mainAxisSize: MainAxisSize.min, children: [
                  if (_chatScrollMode == ChatScrollMode.freeScrolling && _showLatestJump) _buildJumpToLatestButton(),
                  if (_hasDayScope)
                    Padding(
                        padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
                        child: _ComposerChip(
                            label: context.l10n.chatScopeAbout(_chatScope!.title ?? context.l10n.yourDaysTitle),
                            onRemove: () => setState(() => _chatScope = null))),
                ]),
              ],
            ),
          ),
        );
      },
    );
  }

  /// The composer card: the field (or the voice waveform) on top; attach, who answers, and the
  /// mic or send button underneath.
  Widget _buildComposer(BuildContext context, MessageProvider provider, ConnectivityProvider connectivityProvider) {
    if (provider.chatAtCap != null) return const SizedBox.shrink();
    return Consumer<VoiceRecorderProvider>(
      builder: (context, voiceRecorderProvider, child) {
        final voiceActive = voiceRecorderProvider.isActive;
        final recording = voiceRecorderProvider.state == VoiceRecorderState.recording;
        return Column(
          mainAxisSize: MainAxisSize.min,
          // Painted from the card up, so its shadow dims the transcript but not the chips above it.
          verticalDirection: VerticalDirection.up,
          children: [
            // Selected images display above the composer
            const ChatSelectedFilesStrip(),
            if (!connectivityProvider.isConnected) const _OfflineHint(),
            // Scope chip (#4515) — clears an active conversation scope (Ask about this) or a run of
            // days chosen in Your days.
            Builder(
              builder: (context) {
                final scope = _chatScope;
                final hasConversation = scope?.type == 'conversation' && (scope?.id?.isNotEmpty ?? false);
                final hasDays = scope != null && (scope.startDate != null || scope.endDate != null);
                if (hasDays && provider.messages.isNotEmpty) return const SizedBox.shrink();
                if (!hasConversation && !hasDays) return const SizedBox.shrink();
                final l10n = context.l10n;
                return Padding(
                  padding: const EdgeInsets.fromLTRB(16, 4, 16, 0),
                  // Never wider than the page: a long title ends in an ellipsis, before the remove control.
                  child: Align(
                    alignment: AlignmentDirectional.centerStart,
                    child: _ComposerChip(
                      label: l10n.chatScopeAbout(scope!.title ?? l10n.conversationTab),
                      onRemove: () => setState(() => _chatScope = null),
                    ),
                  ),
                );
              },
            ),
            if (provider.messages.isEmpty && !provider.isLoadingMessages && !provider.isClearingChat)
              _HiddenWhenShort(
                child: ChatSuggestions(
                  isConnected: connectivityProvider.isConnected,
                  hasExistingData: _chatScope != null ||
                      (context.watch<ConversationProvider?>()?.conversations.isNotEmpty ?? false) ||
                      (context.watch<MemoriesProvider?>()?.memories.isNotEmpty ?? false),
                  onSelected: (prompt) {
                    textController.value = TextEditingValue(
                      text: prompt,
                      selection: TextSelection.collapsed(offset: prompt.length),
                    );
                    textFieldFocusNode.requestFocus();
                    OmiHaptics.selection();
                  },
                ),
              ),
            ChatComposerEntrance(
              bottom: true,
              maintainBottomViewPadding: false,
              child: Container(
                // Beside iPhone Duo's strip it is level with the mic in the rail; over a keyboard it keeps its gap.
                margin: EdgeInsets.fromLTRB(
                  10,
                  provider.selectedFiles.isNotEmpty ? 0 : 8,
                  10,
                  OmiPanes.besideStrip(context) && MediaQuery.viewInsetsOf(context).bottom == 0 ? 0 : 10,
                ),
                padding: const EdgeInsets.fromLTRB(16, 8, 6, 4),
                decoration: BoxDecoration(
                  color: OmiColors.surface1,
                  borderRadius: const BorderRadius.all(Radius.circular(24)),
                  border: Border.all(color: OmiColors.border),
                  boxShadow: kChatComposerShadow,
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (_selectedContext != null && !voiceActive)
                      _SelectedTextChip(
                        text: _selectedContext!,
                        onRemove: () => setState(() => _selectedContext = null),
                      ),
                    if (voiceActive)
                      Padding(
                        padding: const EdgeInsets.only(right: 10, top: 4),
                        child: VoiceRecorderWidget(
                          onTranscriptReady: (transcript, autoSend) {
                            // Home's mic opens chat with the saved draft already in the box: keep it, and
                            // never send words the person has not seen beside the dictation.
                            final typed = textController.text;
                            textController.text = VoiceRecorderProvider.appendDictation(typed, transcript);
                            voiceRecorderProvider.close();
                            context.read<MessageProvider>().setNextMessageOriginIsVoice(true);
                            if (autoSend && typed.trim().isEmpty && transcript.trim().isNotEmpty) {
                              _sendMessageUtil(transcript.trim());
                            }
                          },
                          onClose: () {
                            voiceRecorderProvider.close();
                          },
                        ),
                      )
                    else
                      Theme(
                        data: Theme.of(context).copyWith(
                          textSelectionTheme: TextSelectionThemeData(
                            selectionColor: OmiColors.textSecondary.withValues(alpha: 0.4),
                            selectionHandleColor: OmiColors.textPrimary,
                          ),
                        ),
                        child: Builder(
                          builder: (context) => TextField(
                            key: const ValueKey('omi.chat.input'),
                            enabled: true,
                            controller: textController,
                            focusNode: textFieldFocusNode,
                            obscureText: false,
                            textAlign: TextAlign.start,
                            decoration: InputDecoration(
                              hintText: context.l10n.askAnything,
                              hintStyle: OmiType.callout.copyWith(color: OmiColors.textTertiary),
                              border: InputBorder.none,
                              focusedBorder: InputBorder.none,
                              enabledBorder: InputBorder.none,
                              contentPadding: const EdgeInsets.only(top: 6, bottom: 4, right: 10),
                              isDense: true,
                            ),
                            minLines: 1,
                            maxLines: _ShortWindow.of(context) == null && !isLargeText(context) ? 8 : 3,
                            keyboardType: TextInputType.multiline,
                            textCapitalization: TextCapitalization.sentences,
                            style: OmiType.callout.copyWith(height: 1.3),
                          ),
                        ),
                      ),
                    Row(
                      children: [
                        Transform.translate(
                          // The 36pt circle sits on the card's inner margin, not the 44pt target's.
                          offset: const Offset(-10, 0),
                          child: voiceActive
                              ? ChatComposerSideButton(
                                  key: const ValueKey('omi.chat.voice.discard'),
                                  icon: const Icon(Icons.close),
                                  label: context.l10n.chatDiscardRecording,
                                  onPressed: () {
                                    OmiHaptics.light();
                                    voiceRecorderProvider.discardRecording();
                                  },
                                )
                              : _buildAttachButton(context, provider),
                        ),
                        if (!voiceActive)
                          Transform.translate(offset: const Offset(-10, 0), child: _buildAppChip(context, provider)),
                        const Spacer(),
                        // Stop fills the draft; Send transcribes and sends.
                        if (recording)
                          ChatComposerRoundButton(
                            buttonKey: const ValueKey('omi.chat.voice.transcribe'),
                            icon: const Icon(Icons.stop),
                            label: context.l10n.stopRecording,
                            onPressed: () {
                              OmiHaptics.light();
                              voiceRecorderProvider.processRecording();
                            },
                          ),
                        if (recording)
                          ChatComposerRoundButton(
                            buttonKey: const ValueKey('omi.chat.voice.send'),
                            icon: const FaIcon(FontAwesomeIcons.arrowUp),
                            label: context.l10n.chatSendMessage,
                            onPressed: () {
                              OmiHaptics.medium();
                              voiceRecorderProvider.requestAutoSendOnNextTranscript();
                              voiceRecorderProvider.processRecording();
                            },
                          ),
                        // Mic and send follow the draft. Keeping that listen local avoids
                        // rebuilding the transcript on every keystroke.
                        if (!voiceActive)
                          ValueListenableBuilder<TextEditingValue>(
                            valueListenable: textController,
                            builder: (context, value, child) {
                              // While Omi answers, the empty composer offers Stop.
                              if (value.text.isEmpty && provider.canStopReply) {
                                return ChatComposerRoundButton(
                                  buttonKey: const ValueKey('omi.chat.stop'),
                                  icon: const Icon(Icons.stop),
                                  label: context.l10n.stop,
                                  onPressed: () {
                                    OmiHaptics.light();
                                    provider.stopReply();
                                  },
                                );
                              }
                              if (_micInRail(context, provider, voiceActive: voiceActive, draft: value.text)) {
                                return const SizedBox.shrink();
                              }
                              if (value.text.isEmpty) {
                                return ChatComposerRoundButton(
                                  icon: const FaIcon(FontAwesomeIcons.microphone),
                                  label: context.l10n.startVoiceRecording,
                                  onPressed: () => _startVoice(voiceRecorderProvider),
                                );
                              }
                              final hasText = value.text.trim().isNotEmpty;
                              // A message sent while Omi answers replaces that reply.
                              if (!hasText || (provider.sendingMessage && !provider.canStopReply)) {
                                return const SizedBox.shrink();
                              }
                              final canSend = !provider.isUploadingFiles &&
                                  connectivityProvider.isConnected &&
                                  provider.chatAtCap == null;
                              return ChatComposerRoundButton(
                                buttonKey: const ValueKey('omi.chat.send'),
                                icon: const FaIcon(FontAwesomeIcons.arrowUp),
                                label: context.l10n.chatSendMessage,
                                onPressed: canSend
                                    ? () {
                                        OmiHaptics.medium();
                                        final message = value.text.trim();
                                        if (message.isEmpty) return;
                                        _sendMessageUtil(message);
                                      }
                                    : null,
                              );
                            },
                          ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          ].reversed.toList(),
        );
      },
    );
  }

  /// [needs] is the iOS permission [pick] asks for; the photo and file pickers and Android need none.
  Future<void> _attach(void Function(MessageProvider messages) pick, {Permission? needs}) async {
    if (!mounted) return;
    // Refused by the phone: [pick] only says so.
    final refused = needs != null &&
        defaultTargetPlatform == TargetPlatform.iOS &&
        ValueMomentPaywall.mayReachPro(context, ProMoment.chatAttachment) &&
        await ValueMomentPaywall.refused(needs);
    if (!mounted || !refused && !await ValueMomentPaywall.proMoment(context, ProMoment.chatAttachment)) return;
    if (mounted) pick(context.read<MessageProvider>());
  }

  Widget _buildAttachButton(BuildContext context, MessageProvider provider) {
    return PullDownButton(
      itemBuilder: (context) => [
        PullDownMenuItem(
          title: context.l10n.takePhoto,
          iconWidget: const FaIcon(FontAwesomeIcons.camera, size: 16),
          onTap: () {
            OmiHaptics.selection();
            unawaited(_attach((messages) => messages.captureImage(), needs: Permission.camera));
          },
        ),
        PullDownMenuItem(
          title: context.l10n.photoLibrary,
          iconWidget: const FaIcon(FontAwesomeIcons.images, size: 16),
          onTap: () {
            OmiHaptics.selection();
            unawaited(_attach((messages) => messages.selectImage()));
          },
        ),
        PullDownMenuItem(
          title: context.l10n.chooseFile,
          iconWidget: const FaIcon(FontAwesomeIcons.folder, size: 16),
          onTap: () {
            OmiHaptics.selection();
            unawaited(_attach((messages) => messages.selectFile()));
          },
        ),
      ],
      position: PullDownMenuPosition.automatic,
      buttonBuilder: (context, showMenu) => ChatComposerSideButton(
        icon: const FaIcon(FontAwesomeIcons.paperclip),
        label: context.l10n.chatAddAttachment,
        onPressed: () async {
          OmiHaptics.light();
          if (provider.selectedFiles.length > 3) {
            OmiFeedback.info(context, context.l10n.maxFilesLimit);
            return;
          }
          if (textFieldFocusNode.hasFocus) {
            FocusScope.of(context).unfocus();
            await Future.delayed(const Duration(milliseconds: 280));
            if (!context.mounted) return;
          }
          showMenu();
        },
      ),
    );
  }

  /// Omi, or the chat app picked for this thread; opens the chat apps drawer.
  Widget _buildAppChip(BuildContext context, MessageProvider provider) {
    return Consumer<AppProvider>(
      builder: (context, appProvider, _) {
        final selectedApp = provider.chatApps.firstWhereOrNull((app) => app.id == appProvider.selectedChatAppId);
        return ChatAppChip(
          name: selectedApp != null ? selectedApp.getName() : context.l10n.omiAppName,
          avatar: selectedApp != null ? ChatAppAvatar(app: selectedApp) : const ChatOmiAvatar(),
          onPressed: () {
            OmiHaptics.selection();
            // Dismiss the keyboard before opening the drawer, once the scaffold has settled.
            FocusScope.of(context).unfocus();
            WidgetsBinding.instance.addPostFrameCallback((_) => scaffoldKey.currentState?.openEndDrawer());
          },
        );
      },
    );
  }

  _sendMessageUtil(String text) async {
    var provider = context.read<MessageProvider>();
    // A paused chat sends nothing, so nothing may be consumed or shown as sent.
    if (provider.chatAtCap != null) return;
    // A new message while Omi is still answering stops that reply first. The
    // earlier message stays in the thread, so the next reply sees both.
    if (provider.canStopReply && !provider.isUploadingFiles) {
      final draft = textController.text;
      textController.clear();
      await provider.stopReply(superseded: true);
      if (!mounted) return;
      if (provider.chatMutationInProgress) {
        if (textController.text.isEmpty) textController.text = draft;
        return;
      }
    }
    // Guard against re-entry (rapid double-tap of send, voice→transcribeSuccess
    // race firing onTranscriptReady twice, etc.). Without this the chat could
    // submit the same text twice and the AI replies twice.
    // `isSwitchingChatApp` fences the whole app-switch window (raised when the
    // selection changes, cleared when the bootstrap read settles): a send in
    // that window would append the turn to the previous app's transcript while
    // the picker already shows the new app. Same-thread loading does not block
    // sending.
    if (provider.chatMutationInProgress || provider.isClearingChat || provider.isSwitchingChatApp) return;
    String? currentContext = _selectedContext;
    setState(() {
      _selectedContext = null;
    });
    // Remove focus from text field
    FocusManager.instance.primaryFocus?.unfocus();
    // Flush the composer draft synchronously: a pending debounce save must not
    // race the send. The persisted copy now provably holds this send's text,
    // so the post-send decision below can compare against it exactly.
    final draftText = textController.text;
    _draftSaveTimer?.cancel();
    if (!_conversationThread && _ownsDraft) prefs.chatMessageDraft = draftText;
    if (currentContext != null) {
      text = 'Context: "$currentContext"\n\n$text';
    }

    provider.setSendingMessage(true);
    provider.beginChatTurn();
    provider.addMessageLocally(text);
    textController.clear();

    _resumeFollowingAndScroll(delayMs: 300, animated: true);

    final turn = ++_sendTurn;
    final messageCountBeforeReply = provider.messages.length;
    await provider.sendMessageStreamToServer(text, context: _chatScope);

    // Plans sheet is shown reactively via _onMessageProviderChanged listener

    // A newer message may already own the composer if this reply was replaced.
    if (turn != _sendTurn) return;
    provider.clearSelectedFiles();
    provider.setSendingMessage(false);
    if (_conversationThread || !_ownsDraft) return;
    // The persisted draft is cleared only once the server accepted the send: a
    // reply that arrived and did not fail. A failed reply, a quota refusal (no
    // reply at all) or an interrupted send keeps the draft so the text
    // survives a kill and is restored on reopen.
    final reply = provider.messages.length > messageCountBeforeReply ? provider.messages.last : null;
    final accepted = reply != null && !provider.isReplyFailed(reply) && !provider.isChatQuotaExceeded;
    _draftSaveTimer?.cancel();
    // Never clobber a newer draft the user typed while this reply streamed:
    // the persisted copy is only replaced when it still holds this send's
    // composer text (accepted: clear it; failed: keep it restorable).
    final persisted = prefs.chatMessageDraft;
    if (persisted == draftText) {
      if (accepted) prefs.chatMessageDraft = '';
    } else if (persisted.isEmpty && !accepted) {
      prefs.chatMessageDraft = draftText;
    }
  }

  /// Sends the message behind a failed reply again (the reply's Try Again).
  Future<void> _retryReply(ServerMessage failed) async {
    final provider = context.read<MessageProvider>();
    if (provider.chatMutationInProgress || provider.isClearingChat || provider.isSwitchingChatApp) return;
    provider.setSendingMessage(true);
    _resumeFollowingAndScroll(animated: true);
    await provider.retryFailedReply(failed);
  }

  Future<void> _showPlansSheetOnQuotaExceeded() async {
    if (!mounted) return;
    final usage = context.read<UsageProvider>();
    if (!await chatQuotaUpsellAllowed(usage) || !mounted) return;
    if (await PaywallRouter.openVariant(context, source: 'chat_quota_exceeded')) return;
    if (!mounted) return;
    PlatformManager.instance.analytics.paywallOpened(
      'chat_quota_exceeded',
      currentPlan: usage.subscription?.subscription.plan.wireName ?? 'unknown',
    );
    final title = await plansSheetTitle(context);
    if (!mounted) return;
    showOmiSheet<void>(
      context: context,
      title: title,
      padding: EdgeInsets.zero,
      builder: (_) => const _PlansSheetWrapper(analyticsSource: 'chat_quota_exceeded'),
    );
  }

  sendInitialAppMessage(App? app) async {
    // The provider outlives this page: release the composer even if the page closes mid-request.
    final provider = context.read<MessageProvider>();
    provider.setSendingMessage(true);
    _resumeFollowingAndScroll();
    try {
      final message = await getInitialAppMessage(app?.id);
      if (!mounted) return;
      provider.addMessage(message);
      _resumeFollowingAndScroll();
    } finally {
      provider.setSendingMessage(false);
    }
  }

  void _observeMessagesForAutoScroll(MessageProvider provider) {
    final messages = provider.messages;
    final count = messages.length;
    final lastMessage = messages.isNotEmpty ? messages.last : null;
    final lastId = lastMessage?.id;
    final textLength = lastMessage?.text.length ?? 0;
    final thinkingCount = lastMessage?.thinkings.length ?? 0;

    final addedMessages = count > _lastObservedMessageCount;
    final lastMessageChanged = lastId != _lastObservedMessageId;
    final streamedTextChanged = lastId == _lastObservedMessageId && textLength != _lastObservedTextLength;
    final streamedBlocksChanged = lastId == _lastObservedMessageId && thinkingCount != _lastObservedContentBlockCount;

    _lastObservedMessageCount = count;
    _lastObservedMessageId = lastId;
    _lastObservedTextLength = textLength;
    _lastObservedContentBlockCount = thinkingCount;

    if (count == 0) return;

    if (addedMessages && !_hasInitialScrolled) {
      _hasInitialScrolled = true;
      _schedulePostFrameModeAwareScroll();
      return;
    }

    if (_chatScrollMode == ChatScrollMode.followingBottom &&
        (addedMessages || lastMessageChanged || streamedTextChanged || streamedBlocksChanged)) {
      _schedulePostFrameModeAwareScroll(animated: streamedTextChanged || streamedBlocksChanged);
    }
  }

  bool _handleScrollNotification(ScrollNotification notification) {
    if (notification.depth != 0) return false;

    final isUserScroll = notification is UserScrollNotification && notification.direction != ScrollDirection.idle;
    final isDragScroll = notification is ScrollUpdateNotification && notification.dragDetails != null;

    if (_isProgrammaticScroll && !isUserScroll && !isDragScroll) return false;

    final next = ChatScrollPolicy.nextMode(
      current: _chatScrollMode,
      isUserOrDragScroll: isUserScroll || isDragScroll,
      atLiveEdge: ChatScrollPolicy.atLiveEdge(notification.metrics),
    );
    if (next == null) {
      if (_chatScrollMode == ChatScrollMode.freeScrolling && (isUserScroll || isDragScroll)) {
        _showLatestJumpOnActivity();
      }
      return false;
    }

    _chatScrollMode = next;
    _cancelPendingScrolls();
    if (next == ChatScrollMode.freeScrolling) {
      _showLatestJumpOnActivity();
    } else {
      _latestJumpIdleTimer?.cancel();
      _showLatestJump = false;
    }
    if (mounted) setState(() {});
    return false;
  }

  void _showLatestJumpOnActivity() {
    _latestJumpIdleTimer?.cancel();
    if (!_showLatestJump) {
      _showLatestJump = true;
      if (mounted) setState(() {});
    }
    _latestJumpIdleTimer = Timer(const Duration(milliseconds: 2500), () {
      if (!mounted || _chatScrollMode != ChatScrollMode.freeScrolling) return;
      setState(() => _showLatestJump = false);
    });
  }

  Widget _buildJumpToLatestButton() {
    return ChatJumpToLatestButton(label: context.l10n.latest, onTap: () => _resumeFollowingAndScroll(animated: true));
  }

  void scrollToBottomOnSend() {
    _resumeFollowingAndScroll(animated: true);
  }

  void _resumeFollowingAndScroll({int delayMs = 0, bool animated = false}) {
    _cancelPendingScrolls();
    _latestJumpIdleTimer?.cancel();
    _showLatestJump = false;
    _chatScrollMode = ChatScrollMode.followingBottom;
    if (mounted) setState(() {});
    _scheduleModeAwareScroll(delayMs: delayMs, animated: animated, force: true);
  }

  void _schedulePostFrameModeAwareScroll({bool animated = false, bool force = false}) {
    _postFrameScrollAnimated = _postFrameScrollAnimated || animated;
    _postFrameScrollForce = _postFrameScrollForce || force;
    if (_postFrameScrollPending) return;
    _postFrameScrollPending = true;
    SchedulerBinding.instance.addPostFrameCallback((_) {
      _postFrameScrollPending = false;
      final shouldAnimate = _postFrameScrollAnimated;
      final shouldForce = _postFrameScrollForce;
      _postFrameScrollAnimated = false;
      _postFrameScrollForce = false;
      if (!mounted) return;
      _scheduleModeAwareScroll(delayMs: 0, animated: shouldAnimate, force: shouldForce);
    });
  }

  void _scheduleModeAwareScroll({int delayMs = 50, bool animated = false, bool force = false}) {
    final timer = Timer(Duration(milliseconds: delayMs), () {
      _pendingScrollTimers.removeWhere((candidate) => !candidate.isActive);
      if (!mounted) return;
      _scrollToBottom(animated: animated, force: force);
    });
    _pendingScrollTimers.add(timer);
  }

  void _cancelPendingScrolls() {
    _postFrameScrollAnimated = false;
    _postFrameScrollForce = false;
    for (final timer in _pendingScrollTimers) {
      timer.cancel();
    }
    _pendingScrollTimers.clear();
  }

  void scrollToBottom({bool animated = false}) {
    _scrollToBottom(animated: animated);
  }

  void _scrollToBottom({bool animated = false, bool force = false}) {
    if (!scrollController.hasClients) return;
    if (!force && _chatScrollMode != ChatScrollMode.followingBottom) return;

    final position = scrollController.position;
    final target = position.maxScrollExtent;
    final distance = (target - position.pixels).abs();
    if (distance <= 20) return;

    _isProgrammaticScroll = true;

    if (distance > 350 || !animated || MediaQuery.disableAnimationsOf(context)) {
      scrollController.jumpTo(target);
      _isProgrammaticScroll = false;
      return;
    }

    scrollController
        .animateTo(target, duration: const Duration(milliseconds: 220), curve: Curves.easeOut)
        .whenComplete(() => _isProgrammaticScroll = false);
  }

  void _handleAppSelection(String? val, AppProvider provider) {
    if (val == null || val == provider.selectedChatAppId) {
      return;
    }

    // Unfocus the text field to prevent keyboard issues
    textFieldFocusNode.unfocus();

    // select app by id
    _selectApp(val, provider);
  }

  Future<void> _showClearChatDialog() async {
    if (!mounted) return;
    final l10n = context.l10n;
    // While Omi answers the chat cannot be cleared; say why instead of ignoring the tap (H3).
    if (!context.read<MessageProvider>().canSwitchChat) {
      OmiFeedback.info(_toastContext, l10n.waitForOmiToFinish);
      return;
    }
    // Clearing cannot be undone: confirm every time, with the verb on the button.
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.clearChatQuestion,
      message: l10n.clearChatConfirm,
      confirmLabel: l10n.clearChat,
      destructive: true,
    );
    if (confirmed && mounted) context.read<MessageProvider>().clearChat();
  }

  Future<void> _navigateToChatAppsPage() async {
    if (!mounted) return;

    PlatformManager.instance.analytics.pageOpened('Chat Apps');
    // Navigate to chat capability apps page
    await routeToPage(
      context,
      CapabilityAppsPage(
        capability: AppCapability(id: 'chat', title: context.l10n.chatAssistantsTitle),
        apps: const [],
      ),
    );

    // Refresh chat apps when returning from the page
    if (mounted) {
      _refreshChatAppsFromLocal();
    }
  }

  void _refreshChatAppsFromLocal() {
    // Get enabled chat apps from local AppProvider immediately
    final appProvider = context.read<AppProvider>();
    final messageProvider = context.read<MessageProvider>();

    // Filter apps that are enabled and work with chat
    final localChatApps = appProvider.apps.where((app) => app.enabled && app.worksWithChat()).toList();

    // Update immediately with local data
    messageProvider.setChatApps(localChatApps);
  }

  /// Disables a chat app everywhere, with Undo (the same action as Disable on its detail page).
  Future<void> _disableChatApp(App app) async {
    final messageProvider = context.read<MessageProvider>();
    scaffoldKey.currentState?.closeEndDrawer(); // close the drawer so the Undo toast is visible
    await disableAppWithUndo(
      context,
      app,
      onHidden: () => messageProvider.removeChatApp(app.id),
      onRestored: () {
        if (messageProvider.chatApps.every((a) => a.id != app.id)) {
          messageProvider.setChatApps(List.of(messageProvider.chatApps)..add(app));
        }
      },
    );
  }

  void _selectApp(String appId, AppProvider appProvider) async {
    if (!mounted) return;

    // Mark that we're no longer on initial load to prevent auto-focus
    _isInitialLoad = false;

    // Store references before async operation
    final messageProvider = mounted ? context.read<MessageProvider>() : null;
    if (messageProvider == null) return;
    if (!messageProvider.canSwitchChat || context.read<VoiceRecorderProvider>().isActive) {
      // A switch now would mix two chats; say why the tap did nothing (H3).
      OmiFeedback.info(_toastContext, context.l10n.waitForOmiToFinish);
      return;
    }

    // Fence sends for the whole switch, starting here: after the selection
    // changes below there is a deliberate pre-read delay, and a send landing
    // in that window would target the new app while the old app's transcript
    // is still on screen (the later bootstrap read then returns early because
    // the send made chatMutationInProgress true, leaving the mixed transcript).
    messageProvider.markPendingAppSwitch();
    messageProvider.notifySwitchingChatApp();

    // Set the selected app
    appProvider.setSelectedChatAppId(appId);

    // Add a small delay to let the keyboard animation complete
    // This prevents the widget from being unmounted during the keyboard transition
    await Future.delayed(const Duration(milliseconds: 100));

    // Check if widget is still mounted after delay
    if (!mounted) return;

    // Perform async operation
    await messageProvider.refreshMessages(dropdownSelected: true);

    // Check if widget is still mounted before proceeding
    if (!mounted) return;

    // Get the selected app and send initial message if needed
    var app = appProvider.getSelectedApp();
    messageProvider.greetIfEmpty(app);
  }
}

/// "You're offline" above the composer; Send is disabled until the connection returns.
class _OfflineHint extends StatelessWidget {
  const _OfflineHint();

  @override
  Widget build(BuildContext context) {
    return Semantics(
      liveRegion: true,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, 0),
        child: Row(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            ExcludeSemantics(child: Icon(Icons.cloud_off_rounded, size: 14, color: OmiColors.textTertiary)),
            const SizedBox(width: 6),
            Flexible(
              child: Text(
                context.l10n.chatOfflineHint,
                style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
                textAlign: TextAlign.center,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// A small chip above or inside the composer with a remove control (the conversation scope).
class _ComposerChip extends StatelessWidget {
  const _ComposerChip({required this.label, required this.onRemove});

  final String label;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: label,
      hint: MaterialLocalizations.of(context).deleteButtonTooltip,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onRemove,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: kOmiMinTapTarget),
          child: Center(
            widthFactor: 1,
            heightFactor: 1,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: 6),
              decoration: BoxDecoration(
                color: OmiColors.surface2,
                borderRadius: OmiRadius.lgAll,
                border: Border.all(color: OmiColors.textTertiary),
              ),
              child: ExcludeSemantics(
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Flexible(
                      child: Text(
                        label,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: OmiType.footnote.copyWith(fontWeight: FontWeight.w500),
                      ),
                    ),
                    const SizedBox(width: 6),
                    Icon(Icons.close, size: 14, color: OmiColors.textSecondary),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The quoted text the next message asks about ("Ask Omi" on a selection), with a remove control.
class _SelectedTextChip extends StatelessWidget {
  const _SelectedTextChip({required this.text, required this.onRemove});

  final String text;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.xxs, left: 2),
      child: Container(
        decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.lgAll),
        padding: const EdgeInsets.only(left: OmiSpacing.sm),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            ExcludeSemantics(child: Icon(Icons.subdirectory_arrow_right, size: 14, color: OmiColors.textSecondary)),
            const SizedBox(width: OmiSpacing.xs),
            Flexible(
              child: Text(
                text,
                style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, fontWeight: FontWeight.w500),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ),
            OmiIconButton(
              icon: const Icon(Icons.close, size: 16),
              label: context.l10n.chatRemoveSelectedText,
              color: OmiColors.textSecondary,
              onPressed: onRemove,
            ),
          ],
        ),
      ),
    );
  }
}

class _PlansSheetWrapper extends StatefulWidget {
  const _PlansSheetWrapper({this.analyticsSource = 'chat_quota_exceeded'});

  final String analyticsSource;

  @override
  State<_PlansSheetWrapper> createState() => _PlansSheetWrapperState();
}

class _PlansSheetWrapperState extends State<_PlansSheetWrapper> with TickerProviderStateMixin {
  late AnimationController _waveController;
  late AnimationController _arrowController;
  late AnimationController _notesController;
  late Animation<double> _arrowAnimation;

  @override
  void initState() {
    super.initState();
    _waveController = AnimationController(vsync: this, duration: const Duration(seconds: 2))..repeat();
    _arrowController = AnimationController(vsync: this, duration: const Duration(milliseconds: 800))..repeat();
    _notesController = AnimationController(vsync: this, duration: const Duration(seconds: 3))..repeat();
    _arrowAnimation = Tween<double>(
      begin: 0,
      end: 10,
    ).animate(CurvedAnimation(parent: _arrowController, curve: Curves.easeInOut));
  }

  @override
  void dispose() {
    _waveController.dispose();
    _arrowController.dispose();
    _notesController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return PlansSheet(
      waveController: _waveController,
      notesController: _notesController,
      arrowController: _arrowController,
      arrowAnimation: _arrowAnimation,
      analyticsSource: widget.analyticsSource,
    );
  }
}

/// Row identity for the transcript sliver. Persisted messages use their id.
/// Placeholder replies all keep id `0000`, so those rows use the message object.
Key _chatMessageRowKey(ServerMessage message) => message.isEmpty ? ObjectKey(message) : ValueKey<String>(message.id);

/// Same identity as [_chatMessageRowKey], namespaced for persisted ids so the
/// visibility detector does not share a key with the row widget.
Key _chatMessageVisibilityKey(ServerMessage message) =>
    message.isEmpty ? ObjectKey(message) : ValueKey<String>('chat-result-visibility-${message.id}');

/// Keeps already-built chat rows when a reply is appended or an existing
/// identity stays put. Relocation looks up these keys, because placeholder
/// ids are not unique. Content changes reach the row through [_ChatMessageSlot].
class _StableChatMessageDelegate extends SliverChildBuilderDelegate {
  _StableChatMessageDelegate({required List<Key> messageKeys, required NullableIndexedWidgetBuilder builder})
      : _messageKeys = messageKeys,
        super(
          builder,
          childCount: messageKeys.length,
          findChildIndexCallback: (Key key) {
            final index = messageKeys.indexOf(key);
            return index < 0 ? null : index;
          },
        );

  final List<Key> _messageKeys;

  @override
  bool shouldRebuild(covariant _StableChatMessageDelegate oldDelegate) {
    if (identical(_messageKeys, oldDelegate._messageKeys)) return false;
    final previous = oldDelegate._messageKeys;
    if (_messageKeys.length < previous.length) return true;
    for (var i = 0; i < previous.length; i++) {
      if (_messageKeys[i] != previous[i]) return true;
    }
    return false;
  }
}

class _ChatMessageSlot extends StatelessWidget {
  const _ChatMessageSlot({
    super.key,
    required this.index,
    required this.sendMessage,
    required this.onAskOmi,
    required this.updateConversation,
    required this.onRetry,
  });

  final int index;
  final Function(String) sendMessage;
  final Function(String)? onAskOmi;
  final Function(ServerConversation) updateConversation;
  final Future<void> Function(ServerMessage message) onRetry;

  @override
  Widget build(BuildContext context) {
    context.select<MessageProvider, int>((provider) {
      if (index >= provider.messages.length) return -1;
      return _chatMessageSignature(provider, index);
    });
    final provider = context.read<MessageProvider>();
    if (index >= provider.messages.length) return const SizedBox.shrink();
    final message = provider.messages[index];
    final last = index == provider.messages.length - 1;
    final messageBody = message.sender == MessageSender.ai
        ? AIMessage(
            showTypingIndicator: provider.showTypingIndicator && last,
            showThinkingAfterText: provider.agentThinkingAfterText,
            message: message,
            sendMessage: sendMessage,
            onAskOmi: onAskOmi,
            displayOptions: provider.messages.length <= 1,
            appSender: provider.messageSenderApp(message.appId),
            updateConversation: updateConversation,
            setMessageNps: (int value, {String? reason}) => provider.setMessageNps(message, value, reason: reason),
            replyFailed: provider.isReplyFailed(message),
            replyFailure: provider.replyFailure(message),
            onRetry: provider.canRetryReply(message) ? () => onRetry(message) : null,
          )
        : HumanMessage(message: message, onAskOmi: onAskOmi);
    return VisibilityDetector(
      key: _chatMessageVisibilityKey(message),
      onVisibilityChanged: (info) {
        if (message.sender == MessageSender.ai && !message.isEmpty && info.visibleFraction > 0 && context.mounted) {
          provider.markChatResultVisible(message.id);
        }
      },
      child: Padding(
        key: _chatMessageRowKey(message),
        padding: EdgeInsets.only(bottom: index == 0 ? 16 : 0, top: last ? 8 : 16),
        child: messageBody,
      ),
    );
  }
}

int _chatMessageSignature(MessageProvider provider, int index) {
  final message = provider.messages[index];
  final last = index == provider.messages.length - 1;
  final app = provider.messageSenderApp(message.appId);
  return Object.hashAll([
    identityHashCode(message),
    message.id,
    message.text,
    message.sender,
    message.type,
    message.appId,
    message.rating,
    message.askForNps,
    message.memoryAction,
    message.thinkings.length,
    message.thinkings.isEmpty ? '' : message.thinkings.last,
    message.files.length,
    message.files.map((file) => '${file.id}:${file.thumbnail != null}').join('|'),
    message.memories.length,
    message.contentBlocks.length,
    identityHashCode(message.chartData),
    identityHashCode(message.evidenceEnvelope),
    app?.id,
    app?.name,
    last && provider.showTypingIndicator,
    last && provider.agentThinkingAfterText,
    provider.messages.length <= 1,
    provider.isReplyFailed(message),
    provider.replyFailure(message),
    provider.canRetryReply(message),
    last,
  ]);
}

/// How much height the page has above the keyboard, when that is little: an unfolded phone held
/// sideways keeps about 300pt while typing. Null when there is plenty. It sits above the [Scaffold],
/// which hides the keyboard's height from its body, and only what reads it follows the keyboard.
class _ShortWindow extends StatelessWidget {
  const _ShortWindow({required this.child});

  static const double _plenty = 400;

  /// Below this, over a keyboard, an error above the transcript and a full composer do not both fit.
  static const double _plentyForError = 560;

  final Widget child;

  static bool _isTight(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<_ShortWindowHeight>()?.tight ?? false;

  static double? of(BuildContext context) => context.dependOnInheritedWidgetOfExactType<_ShortWindowHeight>()?.height;

  @override
  Widget build(BuildContext context) {
    final keyboard = MediaQuery.viewInsetsOf(context).bottom;
    final height = MediaQuery.sizeOf(context).height - keyboard - MediaQuery.paddingOf(context).top;
    return _ShortWindowHeight(
        height: height < _plenty ? height : null,
        // Without a keyboard the error stays: its Try Again must not be lost in a window that is always tight.
        tight: height < _plenty || keyboard > 0 && height < _plentyForError,
        child: child);
  }
}

class _ShortWindowHeight extends InheritedWidget {
  const _ShortWindowHeight({required this.height, required this.tight, required super.child});

  final double? height;
  final bool tight;

  @override
  bool updateShouldNotify(_ShortWindowHeight oldWidget) => height != oldWidget.height || tight != oldWidget.tight;
}

/// Gives its space to the composer while the window is short; it is back when the keyboard closes.
class _HiddenWhenShort extends StatelessWidget {
  const _HiddenWhenShort({this.tight = false, required this.child});

  /// Also hidden over a keyboard that leaves the window only tight.
  final bool tight;
  final Widget child;

  @override
  Widget build(BuildContext context) =>
      (tight ? _ShortWindow._isTight(context) : _ShortWindow.of(context) != null) ? const SizedBox.shrink() : child;
}

/// Keeps the composer inside a short window: attachments and chips above the field scroll, and the
/// field with its Send button stays at the bottom.
class _ComposerRoom extends StatelessWidget {
  const _ComposerRoom({required this.headerHeight, required this.child});

  final double headerHeight;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final height = _ShortWindow.of(context);
    return ConstrainedBox(
      constraints: BoxConstraints(
        maxHeight: height == null ? double.infinity : (height - headerHeight).clamp(0.0, double.infinity),
      ),
      child: SingleChildScrollView(
        reverse: true,
        primary: false,
        physics: height == null ? const NeverScrollableScrollPhysics() : null,
        clipBehavior: height == null ? Clip.none : Clip.hardEdge,
        child: child,
      ),
    );
  }
}
