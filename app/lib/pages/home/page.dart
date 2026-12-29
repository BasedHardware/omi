// The home page: capture start/stop entry point, permission gating,
// foreground-service lifecycle, and on-device transcription wiring.
//
// Foreground-service and location decisions read actual system permission
// state rather than the stored flag (the OS may have revoked a granted
// permission), and the static FGS call here stays an App UI handoff -- capture
// ownership belongs to CaptureSessionOwner (app/lib/services/capture/OWNERSHIP.md).
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/services/custom_stt_backlog/custom_stt_backlog_runner.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_capability_telemetry.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/time_zone_sync.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';
import 'package:omi/pages/conversations/home/home_setup_reminder.dart';
import 'package:flutter/scheduler.dart';

import 'package:flutter_foreground_task/flutter_foreground_task.dart';
import 'package:geolocator/geolocator.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';
import 'package:upgrader/upgrader.dart';

import 'package:omi/services/onboarding_sync_runtime.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/pages/action_items/action_items_page.dart';
import 'package:omi/pages/chat/chat_route.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/pages/action_items/widgets/task_selection_action_bar.dart';
import 'package:omi/pages/apps/widgets/persona_sources_sheet.dart';
import 'package:omi/pages/conversations/widgets/merge_action_bar.dart';
import 'package:omi/pages/home/home_content.dart';
import 'package:omi/pages/home/widgets/home_tab_switcher.dart';
import 'package:omi/pages/home/widgets/cloud_window_ending_row.dart';
import 'package:omi/pages/home/widgets/pendant_stop_question.dart';
import 'package:omi/pages/home/home_widgets_publisher.dart';
import 'package:omi/pages/home/plan_refresh_on_resume.dart';
import 'package:omi/pages/home/shortcut_refresh.dart';
import 'package:omi/pages/phone_calls/active_call_banner.dart';
import 'package:omi/pages/home/widgets/recap_notification_sheet.dart';
import 'package:omi/pages/settings/connect_agent/settings_gear_hint.dart';
import 'package:omi/pages/settings/daily_summary_detail_page.dart';
import 'package:omi/pages/settings/settings_drawer.dart';
import 'package:omi/pages/search/global_search.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/announcement_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/services/integrations/apple_reminders_sync_service.dart';
import 'package:omi/services/integrations/device_calendar_service.dart';
import 'package:omi/services/notifications/recap_notification_ask.dart';
import 'package:omi/services/quick_actions_service.dart';
import 'package:omi/utils/device.dart';
import 'package:omi/utils/platform/platform_service.dart';
import 'package:omi/services/announcement_service.dart';
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/account_cutover/account_cutover_blocking_gate.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/wals/recording_transfer_coordinator.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/audio/foreground.dart';
import 'package:omi/utils/analytics/background_resource_telemetry.dart';
import 'package:omi/utils/analytics/background_checkpoint_store.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/footer_glass.dart';
import 'package:omi/widgets/top_bar_glass.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';
import 'package:omi/widgets/shimmer_with_timeout.dart';
import 'package:omi/widgets/upgrade_alert.dart';
import 'package:omi/widgets/home_bottom_bar.dart';
import 'package:omi/pages/your_days/your_days_page.dart';
import 'package:omi/pages/settings/settings_attention.dart';
import 'package:omi/widgets/header_circle_button.dart';
import 'package:omi/pages/onboarding/interactive_device_onboarding/interactive_device_onboarding_wrapper.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/ui/ui.dart';
import 'home_deep_links.dart';
import 'home_navigation.dart';
import 'home_prompt_gate.dart';
import 'home_trial_sheet_on_launch.dart';
import 'widgets/battery_info_widget.dart';

class HomePageWrapper extends StatefulWidget {
  final String? navigateToRoute;
  const HomePageWrapper({super.key, this.navigateToRoute});

  @override
  State<HomePageWrapper> createState() => _HomePageWrapperState();
}

class _HomePageWrapperState extends State<HomePageWrapper> {
  @override
  Widget build(BuildContext context) {
    // Self-gate so onboarding/pushAndRemoveUntil destinations cannot boot
    // product traffic while cutover enforcement is blocking.
    return AccountCutoverBlockingGate(
      productBuilder: (context) => _HomePageProduct(navigateToRoute: widget.navigateToRoute),
    );
  }
}

class _HomePageProduct extends StatefulWidget {
  const _HomePageProduct({this.navigateToRoute});

  final String? navigateToRoute;

  @override
  State<_HomePageProduct> createState() => _HomePageProductState();
}

class _HomePageProductState extends State<_HomePageProduct> {
  String? _navigateToRoute;

  @override
  void initState() {
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      if (mounted) {
        unawaited(NotificationUtil.clearLaunchBadge());
        context.read<DeviceProvider>().initiateConnection('HomePageWrapper', boundDeviceOnly: true);
      }
      unawaited(TimeZoneSync.instance.syncIfChanged());
      unawaited(LeadAgentState.instance.refresh());
      // Throttled and fail-soft: never blocks capture or the home surface.
      unawaited(DeviceCalendarService().syncIfDue());
      // Check actual system permission state — the SharedPreferences flag may
      // be stale (e.g. user granted via Settings > Permissions, or reinstall).
      final notifGranted = await Permission.notification.isGranted;
      if (!mounted) return;
      if (notifGranted) {
        SharedPreferencesUtil().notificationsEnabled = true;
        NotificationService.instance.register();
        NotificationService.instance.saveNotificationToken();
      }
    });
    _navigateToRoute = widget.navigateToRoute;
    super.initState();
  }

  @override
  Widget build(BuildContext context) {
    final home = HomePage(navigateToRoute: _navigateToRoute);
    return OmiPaneHost(
      // A cold-start link can still be resolving when the launch prompt becomes due.
      primary: HomeDeepLink.parse(_navigateToRoute) == null ? HomeTrialSheetOnLaunch(child: home) : home,
      companion: (_) => const ChatPage(resting: true),
      sideRail: true,
    );
  }
}

class HomePage extends StatefulWidget {
  final String? navigateToRoute;
  const HomePage({super.key, this.navigateToRoute});

  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> with WidgetsBindingObserver, TickerProviderStateMixin {
  CaptureProvider? _foregroundCapture;
  ForegroundUtil foregroundUtil = ForegroundUtil();

  final _upgrader = MyUpgrader(debugLogging: false, debugDisplayOnce: false);
  bool scriptsInProgress = false;
  StreamSubscription? _notificationStreamSubscription;

  final GlobalKey<HomeContentPageState> _homeContentPageKey = GlobalKey<HomeContentPageState>();
  final GlobalKey<State<ActionItemsPage>> _actionItemsPageKey = GlobalKey<State<ActionItemsPage>>();
  // Keep the IndexedStack slots stable, but defer constructing non-selected
  // tabs until the user visits them. Once created, a tab remains in the stack
  // so its scroll position and other state are preserved.
  final List<Widget?> _pages = List<Widget?>.filled(HomeProvider.tabCount, null);
  final Set<int> _scheduledPageInitializations = <int>{};

  // Freemium switch handler for auto-switch dialogs
  OnDeviceRunner? _onDeviceRunner;
  CustomSttBacklogRunner? _customSttBacklogRunner;
  UsageProvider? _overflowUsage;
  VoidCallback? _overflowEntitlementListener;
  final FreemiumSwitchHandler _freemiumHandler = FreemiumSwitchHandler();

  // Holds startup prompts while recording, on a call or during a firmware update.
  final HomePromptGate _promptGate = HomePromptGate();

  late final BackgroundResourceTelemetry _backgroundResourceTelemetry = BackgroundResourceTelemetry(
    checkpointStore: PreferencesBackgroundCheckpointStore(),
    ownerKey: () => AnalyticsManager.currentIdentity ?? '',
    identityEpoch: () => AnalyticsManager.identityEpoch,
    enabled: () => AnalyticsManager.identityKnown && AnalyticsManager.trackingEnabled,
    emit: (eventName, properties) => PlatformManager.instance.analytics.track(eventName, properties: properties),
    // PackageInfo build number, cached before UI start. Same source as the
    // app_build super-property, readable before AnalyticsManager finishes init.
    currentBuild: () => PlatformManager.instance.appBuild,
  );

  CaptureProvider? _captureProvider;
  late final VoidCallback _releaseFeedbackClearance;
  Timer? _announcementTimer;

  /// The Settings gear, so a one-time callout can point at it ([SettingsGearAnchor]).
  final GlobalKey _settingsButtonKey = GlobalKey();

  /// A second home-prompt check on a cold open, after the trial sheet has had time to decide.
  Timer? _homePromptsRecheckTimer;
  Timer? _homeWidgetFreshnessTimer;

  void _ensurePageInitialized(int pageIndex) {
    if (pageIndex < 0 || pageIndex >= _pages.length || _pages[pageIndex] != null) return;

    switch (pageIndex) {
      case HomeProvider.homeTab:
        _pages[pageIndex] = HomeContentPage(key: _homeContentPageKey);
        break;
      case HomeProvider.tasksTab:
        _pages[pageIndex] = ActionItemsPage(key: _actionItemsPageKey);
        break;
    }
  }

  void _schedulePageInitialization(int pageIndex) {
    if (pageIndex < 0 || pageIndex >= _pages.length || _pages[pageIndex] != null) return;
    if (!_scheduledPageInitializations.add(pageIndex)) return;

    WidgetsBinding.instance.addPostFrameCallback((_) {
      _scheduledPageInitializations.remove(pageIndex);
      if (!mounted || _pages[pageIndex] != null) return;
      setState(() => _ensurePageInitialized(pageIndex));
    });
    // Navigation may happen between frames; request the skeleton/destination frame.
    WidgetsBinding.instance.ensureVisualUpdate();
  }

  List<Widget> _buildPages(int selectedIndex) {
    _schedulePageInitialization(selectedIndex);
    return [
      for (var index = 0; index < _pages.length; index++)
        TickerMode(
          enabled: index == selectedIndex,
          child: RepaintBoundary(child: _pages[index] ?? const _TabLoadingSkeleton()),
        ),
    ];
  }

  void _scrollToTop(int pageIndex) {
    switch (pageIndex) {
      case HomeProvider.homeTab:
        _homeContentPageKey.currentState?.scrollToTop();
        break;
      case HomeProvider.tasksTab:
        final actionItemsState = _actionItemsPageKey.currentState;
        if (actionItemsState != null) {
          (actionItemsState as dynamic).scrollToTop();
        }
        break;
    }
  }

  BackgroundResourceSnapshot _captureBackgroundResourceSnapshot({
    CaptureProvider? captureProvider,
    DeviceProvider? deviceProvider,
    bool foregroundTaskRunning = false,
    int backgroundDisconnectCount = 0,
    int connectionTimeoutCount = 0,
    int failToConnectCount = 0,
    int reconnectCount = 0,
    int maxReconnectDurationMs = 0,
    int reconnectionCountTotal = 0,
    int failToConnectCountTotal = 0,
    bool bleHistorySaturated = false,
    int nativeBackgroundBytesConsumed = 0,
    int nativeBackgroundPacketsConsumed = 0,
  }) {
    final capture = captureProvider ?? Provider.of<CaptureProvider>(context, listen: false);
    final devices = deviceProvider ?? Provider.of<DeviceProvider>(context, listen: false);
    final device = devices.connectedDevice ?? devices.pairedDevice;
    return BackgroundResourceSnapshot(
      bleBytesReceived: capture.lifetimeBleBytesReceived,
      websocketBytesSent: capture.lifetimeWsSocketBytesSent,
      recordingState: capture.recordingState.name,
      deviceConnected: devices.isConnected,
      deviceType: device?.type.name ?? 'none',
      batchModeEnabled: SharedPreferencesUtil().batchModeEnabled,
      foregroundTaskRunning: foregroundTaskRunning,
      backgroundDisconnectCount: backgroundDisconnectCount,
      connectionTimeoutCount: connectionTimeoutCount,
      failToConnectCount: failToConnectCount,
      reconnectCount: reconnectCount,
      maxReconnectDurationMs: maxReconnectDurationMs,
      reconnectionCountTotal: reconnectionCountTotal,
      failToConnectCountTotal: failToConnectCountTotal,
      bleHistorySaturated: bleHistorySaturated,
      nativeBackgroundBytesConsumed: nativeBackgroundBytesConsumed,
      nativeBackgroundPacketsConsumed: nativeBackgroundPacketsConsumed,
      diagnosticsDeviceId: device?.id,
    );
  }

  Future<BackgroundResourceSnapshot> _loadBackgroundResourceSnapshot(
    DateTime backgroundStartedAt,
    BackgroundResourceSnapshot startSnapshot,
  ) async {
    final captureProvider = Provider.of<CaptureProvider>(context, listen: false);
    final deviceProvider = Provider.of<DeviceProvider>(context, listen: false);
    final diagnosticsDeviceId = startSnapshot.diagnosticsDeviceId;
    var foregroundTaskRunning = false;
    try {
      foregroundTaskRunning = await FlutterForegroundTask.isRunningService;
    } catch (_) {}

    var backgroundDisconnectCount = 0;
    var connectionTimeoutCount = 0;
    var failToConnectCount = 0;
    var reconnectCount = 0;
    var maxReconnectDurationMs = 0;
    var reconnectionCountTotal = 0;
    var failToConnectCountTotal = 0;
    var bleHistorySaturated = false;
    var nativeBackgroundBytesConsumed = 0;
    var nativeBackgroundPacketsConsumed = 0;

    if (Platform.isIOS && diagnosticsDeviceId != null) {
      try {
        final diagnostics = await BleHostApi().getDeviceDiagnostics(diagnosticsDeviceId);
        final startMs = backgroundStartedAt.millisecondsSinceEpoch;
        final recentEvents =
            diagnostics.disconnectHistory.where((event) => event.timestamp >= startMs && !event.isManual).toList();
        final backgroundEvents =
            recentEvents.where((event) => event.appState == 'background' || event.appState == 'inactive').toList();
        backgroundDisconnectCount = backgroundEvents.where((event) => event.eventType == 'disconnect').length;
        failToConnectCount = backgroundEvents.where((event) => event.eventType == 'fail_to_connect').length;
        connectionTimeoutCount =
            backgroundEvents.where((event) => event.reason.toLowerCase().contains('timeout')).length;
        final reconnectedEvents = backgroundEvents.where((event) => event.timeToReconnectMs > 0).toList();
        reconnectCount = reconnectedEvents.length;
        for (final event in reconnectedEvents) {
          if (event.timeToReconnectMs > maxReconnectDurationMs) {
            maxReconnectDurationMs = event.timeToReconnectMs;
          }
        }
        reconnectionCountTotal = diagnostics.reconnectionCount;
        failToConnectCountTotal = diagnostics.failToConnectCount;
        bleHistorySaturated = diagnostics.disconnectHistory.length >= 20 &&
            diagnostics.disconnectHistory.every((event) => event.timestamp >= startMs);
        nativeBackgroundBytesConsumed = diagnostics.nativeBackgroundBytesConsumed;
        nativeBackgroundPacketsConsumed = diagnostics.nativeBackgroundPacketsConsumed;
      } catch (_) {}
    }

    return _captureBackgroundResourceSnapshot(
      captureProvider: captureProvider,
      deviceProvider: deviceProvider,
      foregroundTaskRunning: foregroundTaskRunning,
      backgroundDisconnectCount: backgroundDisconnectCount,
      connectionTimeoutCount: connectionTimeoutCount,
      failToConnectCount: failToConnectCount,
      reconnectCount: reconnectCount,
      maxReconnectDurationMs: maxReconnectDurationMs,
      reconnectionCountTotal: reconnectionCountTotal,
      failToConnectCountTotal: failToConnectCountTotal,
      bleHistorySaturated: bleHistorySaturated,
      nativeBackgroundBytesConsumed: nativeBackgroundBytesConsumed,
      nativeBackgroundPacketsConsumed: nativeBackgroundPacketsConsumed,
    );
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    super.didChangeAppLifecycleState(state);
    final uid = SharedPreferencesUtil().uid;
    if (uid.isNotEmpty) {
      final setup = HomeSetupReminder(uid);
      if (state == AppLifecycleState.paused) setup.recordActivity(clock.now());
      if (state == AppLifecycleState.resumed) setup.beginVisit(clock.now());
    }
    // The person can swipe the app away from here: send the delete an Undo toast still holds.
    if (state == AppLifecycleState.hidden || state == AppLifecycleState.detached) OmiFeedback.commitUndo();
    String event = '';
    if (state == AppLifecycleState.paused) {
      event = 'App is paused';
      if (mounted) {
        _backgroundResourceTelemetry.onPaused(_captureBackgroundResourceSnapshot());
        Provider.of<CaptureProvider>(context, listen: false).setMetricsAppActive(false);
      }
    } else if (state == AppLifecycleState.resumed) {
      event = 'App is resumed';
      _homePromptShownThisOpen = false;
      unawaited(_maybeOfferHomePrompts());
      unawaited(_syncNotificationsTurnedOnElsewhere());
      unawaited(TimeZoneSync.instance.syncIfChanged());
      unawaited(LeadAgentState.instance.refresh());
      // Throttled and fail-soft: never blocks capture or the home surface.
      unawaited(DeviceCalendarService().syncIfDue());

      // Reload convos
      if (mounted) {
        Provider.of<ConversationProvider>(context, listen: false).refreshConversations();
        final captureProvider = Provider.of<CaptureProvider>(context, listen: false);
        captureProvider.setMetricsAppActive(true);
        unawaited(_backgroundResourceTelemetry.onResumed(_loadBackgroundResourceSnapshot));
        captureProvider.refreshInProgressConversations();
        captureProvider.onAppResumed();
        _scheduleHomeWidgetFreshness(context.read<ActionItemsProvider>());
        context.read<DeviceProvider>().checkPausedReminder();
        _checkPendantStopQuestion(context.read<DeviceProvider>());
        // Pick up any batch recordings the native layer wrote while backgrounded/closed.
        Provider.of<LocalRecordingsProvider>(context, listen: false).refresh();
        if (context.read<HomeProvider>().selectedIndex == HomeProvider.tasksTab) {
          unawaited(context.read<ActionItemsProvider>().forceRefreshActionItems());
        }
      }
      // Sync Apple Reminders on foreground resume
      if (mounted && PlatformService.isApple) {
        final taskProvider = Provider.of<TaskIntegrationProvider>(context, listen: false);
        if (taskProvider.selectedApp == TaskIntegrationApp.appleReminders) {
          AppleRemindersSyncService().syncOnForegroundResume().then((_) {
            if (mounted) {
              Provider.of<ActionItemsProvider>(context, listen: false).forceRefreshActionItems();
            }
          });
        }
      }
    } else if (state == AppLifecycleState.hidden) {
      event = 'App is hidden';
    } else if (state == AppLifecycleState.detached) {
      event = 'App is detached';
    } else {
      return;
    }
    Logger.debug(event);
    PlatformManager.instance.crashReporter.logInfo(event);
  }

  bool? previousConnection;

  void _onReceiveTaskData(dynamic data) async {
    if (data is! Map<String, dynamic>) return;
    if (data['recordingSyncWake'] == true) {
      await RecordingTransferCoordinator.instance.wake(WakeTrigger.periodic);
      return;
    }
    if (!(data.containsKey('latitude') && data.containsKey('longitude'))) return;
    await updateUserGeolocation(
      geolocation: Geolocation(
        latitude: data['latitude'],
        longitude: data['longitude'],
        accuracy: data['accuracy'],
        altitude: data['altitude'],
        time: DateTime.parse(data['time']).toUtc(),
      ),
    );
  }

  HomeProvider? _homeForNewest;

  void _showNewest() => WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _scrollToTop(HomeProvider.homeTab);
      });

  @override
  void initState() {
    SettingsGearAnchor.current = _settingsButtonKey;
    ListenClientState.startSurfaceReporting();
    _homeForNewest = context.read<HomeProvider?>()?..onShowNewest = _showNewest;
    unawaited(
      _backgroundResourceTelemetry.recoverInterrupted(
        launchContext: classifyBackgroundInterruptLaunch(
          processAlreadyObserved: BackgroundInterruptProcessLaunch.peek(),
        ),
      ),
    );
    final setupOwner = SharedPreferencesUtil().uid;
    if (setupOwner.isNotEmpty) HomeSetupReminder(setupOwner).beginVisit(clock.now());
    SharedPreferencesUtil().onboardingCompleted = true;
    unawaited(OnboardingSyncRuntime.enqueue(completed: true));

    // A link the shell was opened with: select its tab now (parent), open its page after start-up.
    final initialLink = HomeDeepLink.parse(widget.navigateToRoute);
    final homePageIdx = initialLink?.tabIndex ?? 0;

    // Home controller
    context.read<HomeProvider>().selectedIndex = homePageIdx;
    _ensurePageInitialized(homePageIdx);
    WidgetsBinding.instance.addObserver(this);

    WidgetsBinding.instance.addPostFrameCallback((_) async {
      // Android needs a foreground service to keep capture/location work alive.
      // On iOS this plugin boots a second Flutter engine; conversation location
      // is captured directly at recording start and first transcript instead.
      if (Platform.isAndroid) {
        final permission = await Geolocator.checkPermission();
        if (mounted && (permission == LocationPermission.always || permission == LocationPermission.whileInUse)) {
          _foregroundCapture = context.read<CaptureProvider>();
          await _foregroundCapture!.setHomeForegroundRequired(true);
        }
      } else if (Platform.isIOS) {
        // Stop a headless foreground-task engine persisted by an older build.
        // Native BLE/audio background modes continue to own active capture.
        await ForegroundUtil.stopForegroundTask();
      }
      if (mounted) {
        final owner = SharedPreferencesUtil().uid;
        final localRecordings = context.read<LocalRecordingsProvider>();
        final syncProvider = context.read<SyncProvider>();
        unawaited(localRecordings.refresh().then((_) async {
          if (mounted && SharedPreferencesUtil().uid == owner) await syncProvider.refreshWals();
        }).catchError((Object error) {
          Logger.debug('Home: pending recordings refresh deferred: $error');
        }));
        await Provider.of<HomeProvider>(context, listen: false).setUserPeople();
      }
      if (mounted && WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) {
        await context.read<CaptureProvider>().resumeAfterSilence();
      }
      if (mounted) {
        await Provider.of<CaptureProvider>(
          context,
          listen: false,
        ).streamDeviceRecording(device: Provider.of<DeviceProvider>(context, listen: false).capabilityNormalizedDevice);
      }

      if (!mounted || initialLink == null) return;
      await openHomeDeepLink(context, initialLink, openSettings: _openSettings, openSearch: _openSearch);
    });

    HomeNavigation.register(_openRoute);
    _listenToMessagesFromNotification();
    _listenToFreemiumThreshold();
    _checkForAnnouncements();
    _registerAutoSyncCallback();
    _initQuickActions();
    _startHomeWidgets();
    // Toasts float above the chat bar on Home while this shell is the visible route.
    _releaseFeedbackClearance = OmiFeedback.claimBottomClearance((ctx) {
      final onHome = ctx.read<HomeProvider>().selectedIndex == HomeProvider.homeTab;
      final clearance = onHome && _askOmiAtFoot ? homeChatBarClearance(ctx) : homeBottomClearance(ctx);
      return clearance - homeBottomInset(ctx);
    });
    super.initState();

    // After init
    FlutterForegroundTask.addTaskDataCallback(_onReceiveTaskData);
  }

  /// Opens a link inside this shell (notification taps, quick actions, app links): its tab first,
  /// then its page — never a second Home (nav #3, #18).
  Future<bool> _openRoute(String route, {bool Function()? canOpen}) async {
    final link = HomeDeepLink.parse(route);
    if (link == null || !mounted || (canOpen != null && !canOpen())) return false;
    final tab = link.tabIndex;
    if (tab != null) {
      _ensurePageInitialized(tab);
      context.read<HomeProvider>().setIndex(tab);
    }
    return openHomeDeepLink(context, link, openSettings: _openSettings, openSearch: _openSearch, canOpen: canOpen);
  }

  /// Opens the search overlay over the shell, optionally with a query already typed (a `/search`
  /// link or a quick action).
  Future<void> _openSearch({String? query}) async {
    OmiHaptics.selection();
    PlatformManager.instance.analytics.pageOpened('Search');
    await showGlobalSearch(context, initialQuery: query);
  }

  /// Opens Settings, and once the reader is back on Home restarts capture if they changed the
  /// language, speech profile or transcription model (onboarding-home #25: compare after the sheet
  /// closes, not the moment it opens).
  Future<void> _openSettings() async {
    final prefs = SharedPreferencesUtil();
    final language = prefs.userPrimaryLanguage;
    final hasSpeech = prefs.hasSpeakerProfile;
    final transcriptModel = prefs.transcriptionModel;
    await SettingsDrawer.show(context);
    if (!mounted) return;
    if (language != prefs.userPrimaryLanguage ||
        hasSpeech != prefs.hasSpeakerProfile ||
        transcriptModel != prefs.transcriptionModel) {
      context.read<CaptureProvider>().onRecordProfileSettingChanged();
    }
  }

  /// Startup prompts (changelog, announcements, device tutorial, firmware notices) go through
  /// [PromptQueue]: one at a time, never while recording, on a call or during a firmware update.
  void _checkForAnnouncements() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _promptGate.attach(
        capture: Provider.of<CaptureProvider>(context, listen: false),
        device: Provider.of<DeviceProvider>(context, listen: false),
      );
      _announcementTimer?.cancel();
      _announcementTimer = Timer(const Duration(seconds: 2), () {
        if (!mounted) return;

        unawaited(_maybeOfferHomePrompts());
        // The trial sheet may still be waiting on the subscription (up to 6 s); look again once it
        // has decided, so an open it did not use is not lost.
        _homePromptsRecheckTimer?.cancel();
        _homePromptsRecheckTimer = Timer(const Duration(seconds: 8), () {
          if (mounted) unawaited(_maybeOfferHomePrompts());
        });

        final announcementProvider = Provider.of<AnnouncementProvider>(context, listen: false);
        final deviceProvider = Provider.of<DeviceProvider>(context, listen: false);
        PromptQueue.instance.enqueue(
          'home-announcements',
          PromptPriority.normal,
          show: (_) async {
            if (!mounted) return;
            await AnnouncementService().checkAndShowAnnouncements(
              context,
              announcementProvider,
              connectedDevice: deviceProvider.connectedDevice,
            );
          },
        );

        _checkPendantStopQuestion(deviceProvider);

        // Register callback for device connection to check firmware announcements and device onboarding
        deviceProvider.onDeviceConnected = (BtDevice device) {
          _onDeviceConnectedForAnnouncements(device);
          _checkDeviceOnboarding(device);
        };

        // Also check if already connected right now
        if (deviceProvider.isConnected && deviceProvider.connectedDevice != null) {
          _checkDeviceOnboarding(deviceProvider.connectedDevice!);
        }
      });
    });
  }

  /// Notifications turned on in iOS Settings (the recap ask's Open Settings, or on their own) are
  /// registered when the reader comes back, not only at the next cold start.
  Future<void> _syncNotificationsTurnedOnElsewhere() async {
    if (SharedPreferencesUtil().notificationsEnabled) return;
    if (!await Permission.notification.isGranted) return;
    SharedPreferencesUtil().notificationsEnabled = true;
    NotificationService.instance.register();
    NotificationService.instance.saveNotificationToken();
  }

  /// One of Home's own one-time prompts (the daily-recap notification ask, Connect AI) already
  /// showed on this open; the other waits for a later one instead of following straight after.
  bool _homePromptShownThisOpen = false;

  /// Ask Omi is open in the other pane, so Home does not draw its own bar for it.
  bool _askOmiBeside = false;

  /// iPhone Duo's side strip holds the top bar's buttons, the tabs and Ask Omi.
  bool _rail = false;

  bool get _askOmiAtFoot => !_askOmiBeside && !_rail;
  bool _wasOnTop = true;

  bool _homeIsVisible() => mounted && (ModalRoute.of(context)?.isCurrent ?? false);

  /// Home's route animation that runs while another page covers it. When it settles back to
  /// dismissed, Home is on top again: a prompt that waited for Home ([_homeIsVisible]) can show now.
  Animation<double>? _coveredBy;

  void _onCoverChanged(AnimationStatus status) {
    if (status == AnimationStatus.dismissed) PromptQueue.instance.pump();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _askOmiBeside = OmiPanes.askOmiBeside(context);
    _rail = OmiSideRail.shownIn(context);
    final route = ModalRoute.of(context);
    // A page that stood beside Home never covered it, so no animation says it left.
    final onTop = route?.isCurrent ?? true;
    if (onTop && !_wasOnTop && OmiPanes.twoPane(context)) {
      WidgetsBinding.instance.addPostFrameCallback((_) => PromptQueue.instance.pump());
    }
    _wasOnTop = onTop;
    final covered = route?.secondaryAnimation;
    if (!identical(covered, _coveredBy)) {
      _coveredBy?.removeStatusListener(_onCoverChanged);
      _coveredBy = covered?..addStatusListener(_onCoverChanged);
    }
  }

  Future<void> _maybeOfferHomePrompts() async {
    _maybeOpenCloudWindowPage();
    await _maybeAskPersonaSources();
    await _maybeAskRecapNotifications();
    // Already queued from an earlier open that Home was covered for: try them again now.
    PromptQueue.instance.pump();
  }

  /// The first open on the last day of a new Omi's cloud week shows what ends and what continues,
  /// once per window ([CloudWindowEnding]); Home's row opens it again.
  void _maybeOpenCloudWindowPage() {
    if (!mounted) return;
    CloudWindowEnding.openOnce(
      context,
      canShowNow: _homeIsVisible,
      onShown: () => _homePromptShownThisOpen = true,
    );
  }

  /// The in-context notification ask: the first open after a daily recap exists while
  /// notifications are off ([RecapNotificationAsk]).
  Future<void> _maybeAskRecapNotifications() async {
    final ask = RecapNotificationAsk.instance;
    final uid = SharedPreferencesUtil().uid;
    final check = await ask.check();
    if (check == null || !mounted) return;
    PromptQueue.instance.enqueue(
      'recap-notifications',
      PromptPriority.low + 1,
      canShowNow: _homeIsVisible,
      show: (_) async {
        if (!mounted || SharedPreferencesUtil().uid != uid || ask.isDone || _homePromptShownThisOpen) return;
        _homePromptShownThisOpen = true;
        final outcome = await showRecapNotificationSheet(context, check: check);
        if (!mounted || SharedPreferencesUtil().uid != uid || outcome == RecapNotificationOutcome.dismissed) return;
        ask.markDone();
        if (outcome == RecapNotificationOutcome.viewRecap) {
          await routeToPage(context, DailySummaryDetailPage(summaryId: check.recap.id, summary: check.recap));
        }
      },
    );
  }

  /// Asks the owner of a public persona what it may use, once ([PersonaSourcesAsk]).
  Future<void> _maybeAskPersonaSources() async {
    final ask = PersonaSourcesAsk.instance;
    final uid = SharedPreferencesUtil().uid;
    final persona = await ask.check();
    if (persona == null || !mounted) return;
    PromptQueue.instance.enqueue(
      PersonaSourcesAsk.promptId,
      PromptPriority.low + 2,
      canShowNow: _homeIsVisible,
      show: (_) async {
        // It may have waited behind a recording: the owner can have answered in Settings since.
        final current = await ask.check();
        if (current == null || !mounted || SharedPreferencesUtil().uid != uid || _homePromptShownThisOpen) return;
        if (!_homeIsVisible() || PromptQueue.instance.blocked()) return;
        _homePromptShownThisOpen = true;
        await ask.show(context, current);
      },
    );
  }

  void _checkPendantStopQuestion(DeviceProvider deviceProvider) {
    final prefs = SharedPreferencesUtil();
    final uid = prefs.uid;
    PendantStopQuestion.enqueue(
      queue: PromptQueue.instance,
      absence: PendantAbsence.instance,
      uid: uid,
      isCurrentUser: () => mounted && prefs.uid == uid,
      isOnboarded: () => prefs.onboardingCompleted,
      isForeground: () => WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed,
      connected: () => deviceProvider.isConnected || deviceProvider.connectedDevice != null,
      readPlan: () => context.read<UsageProvider>().subscription?.subscription.plan,
    );
  }

  bool _deviceOnboardingShown = false;

  void _checkDeviceOnboarding(BtDevice device) async {
    if (device.type != DeviceType.omi) return;
    if (!mounted) return;

    // Onboarding is the CV1 consumer-pendant button tutorial. DevKit/Glass/Neo/
    // Friend all also enumerate as DeviceType.omi, so only proceed for a positively
    // identified CV1. pairedDevice has the GATT model by now.
    final pairedModel = Provider.of<DeviceProvider>(context, listen: false).pairedDevice?.modelNumber;
    if (!DeviceUtils.isOmiCv1(modelNumber: pairedModel, deviceName: device.name)) return;

    if (_deviceOnboardingShown) return;
    if (SharedPreferencesUtil().deviceOnboardingCompleted) return;

    // Double-check with Firestore
    final state = await getUserOnboardingState();
    if (state?['device_onboarding_completed'] == true) {
      SharedPreferencesUtil().deviceOnboardingCompleted = true;
      return;
    }

    if (!mounted || _deviceOnboardingShown) return;
    _deviceOnboardingShown = true;
    PromptQueue.instance.enqueue(
      'device-tutorial',
      PromptPriority.normal,
      // The tutorial needs the pendant in hand; wait while it is disconnected.
      canShowNow: () => mounted && context.read<DeviceProvider>().isConnected,
      show: (_) async {
        if (!mounted || SharedPreferencesUtil().deviceOnboardingCompleted) return;
        await routeToPage(context, const InteractiveDeviceOnboardingWrapper(), fullWindow: true);
      },
    );
  }

  void _registerAutoSyncCallback() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final deviceProvider = Provider.of<DeviceProvider>(context, listen: false);
      final syncProvider = Provider.of<SyncProvider>(context, listen: false);
      deviceProvider.onOfflineDataDetected = (device, fileCount, totalBytes) {
        // Custom STT users sync manually (with confirmation) — never auto-sync,
        // since offline files are transcribed on Omi and count toward the limit.
        if (SharedPreferencesUtil().useCustomStt) {
          Logger.debug('HomePage: Auto-sync skipped, custom STT provider enabled');
          return;
        }
        // Omi users can disable auto-sync from device settings. Defaults to on.
        if (!SharedPreferencesUtil().autoSyncOfflineRecordings) {
          Logger.debug('HomePage: Auto-sync skipped, disabled by user');
          return;
        }
        if (!syncProvider.isSyncing) {
          Logger.debug('HomePage: Auto-sync triggered ($fileCount files, $totalBytes bytes)');
          syncProvider.syncWals(trigger: WakeTrigger.deviceConnected);
        }
      };
    });
  }

  /// The iOS Home Screen widgets (Devices, Up next, Latest) follow what this Home shows.
  HomeWidgetsPublisher? _homeWidgets;

  void _startHomeWidgets() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || _homeWidgets != null) return;
      final tasks = context.read<ActionItemsProvider>();
      _scheduleHomeWidgetFreshness(tasks);
      _homeWidgets = HomeWidgetsPublisher(
        devices: context.read<DeviceProvider>(),
        tasks: tasks,
        conversations: context.read<ConversationProvider>(),
        l10n: () => context.l10n,
        dates: () => OmiDateFormat.of(context),
      )..start();
    });
  }

  void _scheduleHomeWidgetFreshness(ActionItemsProvider tasks) {
    _homeWidgetFreshnessTimer?.cancel();
    // Admit optional freshness between frames, after animations/scroll settling.
    // scheduleTask(Priority.idle) repeatedly posts zero-delay timers while an
    // animation is active; a bounded check avoids that work (and fake-clock spin).
    final deadline = DateTime.now().add(const Duration(seconds: 10));
    _homeWidgetFreshnessTimer = Timer.periodic(const Duration(milliseconds: 250), (timer) {
      if (!mounted) {
        timer.cancel();
        return;
      }
      // A repeating animation (e.g. a fresh conversation status indicator)
      // may never let the scheduler go idle; freshness is still worth more
      // than waiting for quiescence indefinitely, so admit it at the deadline.
      final pastDeadline = DateTime.now().isAfter(deadline);
      final scheduler = SchedulerBinding.instance;
      if ((!pastDeadline && (scheduler.hasScheduledFrame || scheduler.transientCallbackCount > 0))) return;
      timer.cancel();
      _homeWidgetFreshnessTimer = null;
      unawaited(tasks.ensureLoaded(showShimmer: false));
    });
  }

  void _initQuickActions() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      QuickActionsService.instance.initialize(context);
    });
  }

  void _onDeviceConnectedForAnnouncements(BtDevice device) {
    if (!mounted) return;

    final announcementProvider = Provider.of<AnnouncementProvider>(context, listen: false);
    PromptQueue.instance.enqueue(
      'firmware-announcements',
      PromptPriority.high,
      show: (_) async {
        if (!mounted) return;
        await AnnouncementService().showFirmwareUpdateAnnouncements(
          context,
          announcementProvider,
          device.firmwareRevision,
          device.modelNumber,
        );
      },
    );
  }

  void _listenToFreemiumThreshold() {
    // Listen to capture provider for freemium threshold events
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;

      _captureProvider = Provider.of<CaptureProvider>(context, listen: false);
      _captureProvider!.addListener(_onCaptureProviderChanged);
      final onDevice = OnDeviceTranscriptionController.instance;
      final usage = context.read<UsageProvider>();
      void updateEntitlement() {
        final held = onDevice.isActive ? usage.subscription?.heldAudio : null;
        onDevice.updateEntitlement(
          atCap: usage.isOutOfCredits || (usage.subscription?.processingBacklog?.isCapped ?? held?.retainLive ?? false),
          paid: usage.subscription?.subscription.plan.isPaid ?? false,
        );
      }

      updateEntitlement();
      _overflowUsage = usage;
      final capture = _captureProvider!;
      usage.onPhoneChoiceChanged = () => unawaited(capture.onTranscriptionSettingsChanged());
      _overflowEntitlementListener = () {
        updateEntitlement();
        unawaited(OnDeviceCapabilityTelemetry.instance.report(usage.subscription));
        if (mounted) _freemiumHandler.checkAndShowPaywall(context, _captureProvider!);
      };
      usage.addListener(_overflowEntitlementListener!);
      onDevice.ensureLoaded().then((_) {
        if (!mounted) return;
        updateEntitlement();
        unawaited(usage.refreshIfCloudHeldMissed());
        unawaited(OnDeviceCapabilityTelemetry.instance.report(usage.subscription));
        // Phone-first: audio the server kept on this phone needs the runner even for readers who
        // never chose on-device transcription.
        if (!onDevice.isActive && !onDevice.phoneFirstActive) return;
        final sync = ServiceManager.instance().wal.getSyncs().phone;
        if (sync is LocalWalSyncImpl) {
          _onDeviceRunner = OnDeviceRunner(
            sync: sync,
            controller: onDevice,
            publish: (row) {
              if (!mounted) return;
              context.read<ConversationProvider>().upsertConversation(row);
              unawaited(context.read<LocalRecordingsProvider>().refresh());
            },
          );
          unawaited(_onDeviceRunner!.start());
        }
      });
      // Saved recordings to the user's own STT server. It checks the setting on every run, so it
      // always runs and does nothing while the route is off.
      final backlogSync = ServiceManager.instance().wal.getSyncs().phone;
      if (backlogSync is LocalWalSyncImpl && _customSttBacklogRunner == null) {
        _customSttBacklogRunner = CustomSttBacklogRunner(
          sync: backlogSync,
          publish: (row) {
            if (!mounted) return;
            context.read<ConversationProvider>().upsertConversation(row);
            unawaited(context.read<LocalRecordingsProvider>().refresh());
          },
        )..start();
      }
      // Connect freemium session reset callback
      _captureProvider!.onFreemiumSessionReset = () {
        _freemiumHandler.resetDialogFlag();
      };
    });
  }

  void _onCaptureProviderChanged() {
    if (!mounted || _captureProvider == null) return;

    _freemiumHandler.checkAndShowPaywall(context, _captureProvider!);
  }

  void _listenToMessagesFromNotification() {
    _notificationStreamSubscription = NotificationService.instance.listenForServerMessages.listen((message) {
      if (mounted) {
        var selectedApp = Provider.of<AppProvider>(context, listen: false).getSelectedApp();
        if (selectedApp == null || message.appId == selectedApp.id) {
          Provider.of<MessageProvider>(context, listen: false).addMessage(message);
        }
        // chatPageKey.currentState?.scrollToBottom();
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final content = MyUpgradeAlert(
      upgrader: _upgrader,
      dialogStyle: Platform.isIOS ? UpgradeDialogStyle.cupertino : UpgradeDialogStyle.material,
      child: Consumer<ConnectivityProvider>(
        builder: (ctx, connectivityProvider, child) {
          bool isConnected = connectivityProvider.isConnected;
          previousConnection ??= true;

          if (previousConnection != isConnected &&
              connectivityProvider.isInitialized &&
              connectivityProvider.previousConnection != isConnected) {
            previousConnection = isConnected;
            if (isConnected) {
              Future.delayed(Duration.zero, () {
                WidgetsBinding.instance.addPostFrameCallback((_) async {
                  if (!mounted) return;

                  final convoProvider = ctx.read<ConversationProvider>();
                  final messageProvider = ctx.read<MessageProvider>();

                  if (convoProvider.conversations.isEmpty) {
                    await convoProvider.getInitialConversations();
                  } else {
                    // Force refresh when internet connection is restored
                    await convoProvider.forceRefreshConversations();
                  }

                  if (messageProvider.messages.isEmpty) {
                    await messageProvider.refreshMessages();
                  }
                });
              });
            }
          }
          return child!;
        },
        child: Selector<HomeProvider, int>(
          selector: (_, homeProvider) => homeProvider.selectedIndex,
          builder: (context, selectedIndex, _) {
            final onHome = selectedIndex == HomeProvider.homeTab;
            // D6: Android back on Tasks returns to Home before it leaves the app.
            return PopScope(
              canPop: onHome,
              onPopInvokedWithResult: (didPop, _) {
                if (didPop || onHome) return;
                OmiHaptics.selection();
                context.read<HomeProvider>().setIndex(HomeProvider.homeTab);
                _schedulePageInitialization(HomeProvider.homeTab);
              },
              child: HomeBackdrop(
                child: _sideRail(Scaffold(
                  backgroundColor: OmiColors.isFresh ? Colors.transparent : OmiColors.surface0,
                  resizeToAvoidBottomInset: false,
                  appBar: _rail ? null : _buildAppBar(context),
                  body: GestureDetector(
                    onTap: () => primaryFocus?.unfocus(),
                    child: Stack(
                      children: [
                        Column(
                          children: [
                            // No trailing actions: Tasks keeps its own (Add, More, Projects) in its page
                            // header, each of them once, so the switcher is the same line on both tabs.
                            if (_rail)
                              _railHeader(onHome ? context.l10n.home : context.l10n.tasks)
                            else
                              HomeTabSwitcher(onTabTap: _onTabTap),
                            if (onHome)
                              Selector<ConversationProvider, (DateTime?, DateTime?)>(
                                selector: (_, provider) => (provider.selectedStartDate, provider.selectedEndDate),
                                builder: (context, range, _) {
                                  final start = range.$1;
                                  if (start == null) return const SizedBox.shrink();
                                  final provider = context.read<ConversationProvider>();
                                  return Padding(
                                    padding: const EdgeInsets.fromLTRB(OmiSpacing.md, 0, OmiSpacing.md, OmiSpacing.xs),
                                    child: Align(
                                      alignment: Alignment.centerLeft,
                                      child: OmiDateFilterChip(
                                        key: const ValueKey('home_date_filter'),
                                        start: start,
                                        end: range.$2,
                                        onClear: () => unawaited(provider.clearDateFilter()),
                                      ),
                                    ),
                                  );
                                },
                              ),
                            // Home shows an active call in its capture row; Tasks gets the slim bar.
                            if (!onHome) const ActiveCallTopBar(),
                            Expanded(
                              child: IndexedStack(index: selectedIndex, children: _buildPages(selectedIndex)),
                            ),
                          ],
                        ),
                        if (onHome && _askOmiAtFoot)
                          Consumer<HomeProvider>(
                            builder: (context, home, child) {
                              if (home.isChatFieldFocused || home.isMemoriesSearchFieldFocused) {
                                return const SizedBox.shrink();
                              }
                              return child!;
                            },
                            child: Stack(
                              children: [
                                const HomeChatBarBackdrop(),
                                Positioned(
                                  left: 16,
                                  right: 16,
                                  bottom: homeChatBarOffset(context),
                                  child: OmiReadableWidth(
                                    maxWidth: OmiReadableWidth.control,
                                    child: _buildChatBar(context),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        // Merge action bar - replaces the chat bar while conversations are selected
                        if (onHome) const Positioned(left: 0, right: 0, bottom: 0, child: MergeActionBar()),
                        // Task selection action bar - at the bottom of Tasks while tasks are selected.
                        if (!onHome) const Positioned(left: 0, right: 0, bottom: 0, child: TaskSelectionActionBar()),
                      ],
                    ),
                  ),
                )),
              ),
            );
          },
        ),
      ),
    );
    // The widget tree constructed without throwing: Home built successfully.
    // Marking here (not in initState, not in a post-frame callback) means a
    // build exception skips the mark — Flutter catches rebuild errors and
    // post-frame callbacks still fire after them, so neither of those proves
    // success. A later Home then truthfully classifies as cold_start.
    BackgroundInterruptProcessLaunch.mark();
    // One group for the page's frosted controls, top bar and footer: one read of the page for all.
    return HomeShortcutListener(child: PlanRefreshOnResume(child: FooterGlassGroup(child: content)));
  }

  void _onTabTap(int index, bool isRepeat) {
    if (index == HomeProvider.tasksTab) {
      unawaited(context.read<ActionItemsProvider>().forceRefreshActionItems());
    }
    if (isRepeat) {
      _scrollToTop(index);
    } else {
      // Change pages immediately; an unvisited destination paints the existing skeleton for one
      // frame before mounting.
      context.read<HomeProvider>().setIndex(index);
      _schedulePageInitialization(index);
    }
  }

  /// The shell in iPhone Duo's side strip: calendar, search and settings, then the tabs, and Ask Omi
  /// at the foot on both of them.
  Widget _sideRail(Widget child) => OmiSideRail(
        actions: _rail ? _topBarButtons(context, diameter: kMinTapTarget) : const [],
        foot: [
          if (_rail) HomeRailTabs(onTabTap: _onTabTap),
          if (_rail && !_askOmiBeside)
            OmiRailPrimaryButton(
              key: const ValueKey('home_ask_omi_bar'),
              icon: const FaIcon(kAskOmiGlyph, size: 21),
              label: context.l10n.askOmi,
              onPressed: _openChat,
            ),
        ],
        child: child,
      );

  /// The one line left at the top of the shell: where you are, and the device.
  Widget _railHeader(String title) => Padding(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.md, OmiSpacing.md, OmiSpacing.xs),
        child: Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Flexible(
              child: Semantics(
                header: true,
                child: Text(
                  title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: OmiType.title2.copyWith(fontWeight: FontWeight.w700),
                ),
              ),
            ),
            const SizedBox(width: OmiSpacing.sm),
            const Flexible(child: BatteryInfoWidget()),
          ],
        ),
      );

  /// Chat opens as a sheet that rises over Home (see chat_route.dart); the mic opens it listening.
  void _openChat({bool voice = false}) {
    OmiHaptics.selection();
    PlatformManager.instance.analytics.bottomNavigationTabClicked(voice ? 'Chat Voice' : 'Chat');
    openChatSheet(context, ChatPage(isPivotBottom: false, autoStartVoice: voice));
  }

  Widget _buildChatBar(BuildContext context) {
    return HomeAskOmiButton(onTap: _openChat);
  }

  /// The calendar button opens Your days: the week's recaps and the month's heat map. A run of days
  /// chosen there filters this list, as the old date picker did.
  Future<void> _openCalendar(BuildContext context) async {
    final provider = context.read<ConversationProvider>();
    await routeToPage(
      context,
      YourDaysPage(onShowRange: (start, end) {
        if (!context.mounted) return;
        context.read<HomeProvider>().setIndex(HomeProvider.homeTab);
        unawaited(provider.filterConversationsByDateRange(start, end));
      }),
    );
  }

  static Widget _trailing(bool glass, List<Widget> buttons) => glass
      ? Padding(
          padding: const EdgeInsets.only(right: (kMinTapTarget - kHeaderCircleDiameter) / 2),
          child: TopBarGlass(children: buttons),
        )
      : Row(children: buttons);

  /// Calendar, search and settings, in the top bar or the side rail.
  List<Widget> _topBarButtons(BuildContext context, {Color? fill, double diameter = kHeaderCircleDiameter}) => [
        HeaderCircleButton(
          color: fill,
          diameter: diameter,
          key: const ValueKey('home_calendar_button'),
          semanticLabel: context.l10n.yourDaysTitle,
          icon: FaIcon(FontAwesomeIcons.calendar, size: 16, color: OmiColors.textSecondary),
          onTap: () {
            OmiHaptics.selection();
            unawaited(_openCalendar(context));
          },
        ),
        // Search: conversations, recaps, tasks and memories, from any page of the shell.
        HeaderCircleButton(
          color: fill,
          diameter: diameter,
          key: const ValueKey('home_search_button'),
          semanticLabel: context.l10n.search,
          icon: Icon(Icons.search, size: 20, color: OmiColors.textSecondary),
          onTap: () => unawaited(_openSearch()),
        ),
        // Settings button, always visible. Its dot (SettingsAttentionBuilder) is orange when something in
        // Settings needs the reader and accent for an update; Home itself never shows those.
        SettingsGearButton(
          key: _settingsButtonKey,
          fill: fill,
          diameter: diameter,
          onTap: () {
            OmiHaptics.selection();
            PlatformManager.instance.analytics.pageOpened('Settings');
            unawaited(_openSettings());
          },
        ),
      ];

  PreferredSizeWidget _buildAppBar(BuildContext context) {
    // Experimental design: the trailing buttons share one capsule in the footer's style.
    final glass = ExperimentalDesign.of(context);
    final fill = glass ? Colors.transparent : null;
    return AppBar(
      clipBehavior: glass ? Clip.none : null,
      automaticallyImplyLeading: false,
      backgroundColor: OmiColors.isFresh ? Colors.transparent : Theme.of(context).colorScheme.surface,
      // The trailing buttons paint 36pt circles inside 44pt touch targets, so the
      // title gives up the 4pt the last target overhangs by. The circles stay on
      // the 16pt margin the rest of the screen uses.
      titleSpacing: NavigationToolbar.kMiddleSpacing - (kMinTapTarget - kHeaderCircleDiameter) / 2,
      title: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          // The pill gives way first, so the trailing targets fit narrow screens and large text.
          const Flexible(
            child: Padding(
              padding: EdgeInsets.only(left: (kMinTapTarget - kHeaderCircleDiameter) / 2),
              child: BatteryInfoWidget(),
            ),
          ),
          _trailing(glass, _topBarButtons(context, fill: fill)),
        ],
      ),
      elevation: 0,
      centerTitle: true,
    );
  }

  @override
  void dispose() {
    if (SettingsGearAnchor.current == _settingsButtonKey) SettingsGearAnchor.current = null;
    _coveredBy?.removeStatusListener(_onCoverChanged);
    if (_homeForNewest?.onShowNewest == _showNewest) _homeForNewest?.onShowNewest = null;
    HomeNavigation.unregister(_openRoute);
    _promptGate.detach();
    // These prompts close over this Home; a later Home (after sign-out and sign-in) enqueues its own.
    for (final id in const [
      'home-announcements',
      'device-tutorial',
      'firmware-announcements',
      'recap-notifications',
      CloudWindowEnding.promptId,
      PersonaSourcesAsk.promptId,
      PendantStopQuestion.promptId,
    ]) {
      PromptQueue.instance.remove(id);
    }
    _releaseFeedbackClearance();
    _announcementTimer?.cancel();
    _announcementTimer = null;
    _homePromptsRecheckTimer?.cancel();
    _homePromptsRecheckTimer = null;
    _homeWidgetFreshnessTimer?.cancel();
    _homeWidgetFreshnessTimer = null;
    WidgetsBinding.instance.removeObserver(this);
    // Cancel stream subscription to prevent memory leak
    _notificationStreamSubscription?.cancel();
    // Remove capture provider listener using stored reference
    if (_captureProvider != null) {
      _captureProvider!.removeListener(_onCaptureProviderChanged);
      _captureProvider!.onFreemiumSessionReset = null;
      _captureProvider = null;
    }
    // Remove device provider callback
    try {
      final deviceProvider = Provider.of<DeviceProvider>(context, listen: false);
      deviceProvider.onDeviceConnected = null;
      deviceProvider.onOfflineDataDetected = null;
    } catch (_) {}
    QuickActionsService.instance.reset();
    _homeWidgets?.dispose();
    // Clean up freemium handler
    if (_overflowEntitlementListener != null) _overflowUsage?.removeListener(_overflowEntitlementListener!);
    _overflowUsage?.onPhoneChoiceChanged = null;
    _onDeviceRunner?.dispose();
    _customSttBacklogRunner?.dispose();
    _freemiumHandler.dispose();
    // Remove foreground task callback to prevent memory leak
    FlutterForegroundTask.removeTaskDataCallback(_onReceiveTaskData);
    unawaited(_foregroundCapture?.setHomeForegroundRequired(false));
    super.dispose();
  }
}

class _TabLoadingSkeleton extends StatelessWidget {
  const _TabLoadingSkeleton();

  @override
  Widget build(BuildContext context) {
    return IgnorePointer(
      child: ListView.builder(
        physics: const NeverScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(20, 24, 20, 120),
        itemCount: 5,
        itemBuilder: (context, index) => Padding(
          padding: const EdgeInsets.only(bottom: 14),
          child: ShimmerWithTimeout(
            baseColor: OmiColors.surface1,
            highlightColor: OmiColors.surface2,
            child: Container(
              height: index == 0 ? 34 : 76,
              width: double.infinity,
              decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
            ),
          ),
        ),
      ),
    );
  }
}
