import 'dart:async';

import 'package:flutter/material.dart';

import 'package:app_links/app_links.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/action_items.dart' as action_items_api;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/core/launch_pendant_connect.dart';
import 'package:omi/mobile/mobile_app.dart';
import 'package:omi/pages/action_items/widgets/accept_shared_tasks_sheet.dart';
import 'package:omi/pages/apps/app_detail/app_detail.dart';
import 'package:omi/pages/settings/asana_settings_page.dart';
import 'package:omi/pages/settings/clickup_settings_page.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/pages/settings/usage_page.dart';
import 'package:omi/pages/home/home_deep_links.dart';
import 'package:omi/pages/home/home_navigation.dart';
import 'package:omi/pages/settings/wrapped_2025_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/account_cutover/account_cutover_gate.dart';
import 'package:omi/services/auth/put_off_deletion.dart';
import 'package:omi/services/time_zone_sync.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';
import 'package:omi/services/external_haptic_trigger.dart';
import 'package:omi/services/integrations/asana_service.dart';
import 'package:omi/services/integrations/clickup_service.dart';
import 'package:omi/services/integrations/google_tasks_service.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/integrations/todoist_service.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class AppShell extends StatefulWidget {
  const AppShell({super.key});

  @override
  State<AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<AppShell> {
  late AppLinks _appLinks;
  StreamSubscription<Uri>? _linkSubscription;
  Future<void>? _subscriptionReady;
  final Completer<void> _disposed = Completer<void>();
  bool _deepLinksStarted = false;

  /// The account this shell already loaded. Someone can sign in after the shell opened, so the account
  /// gate asks for the setup again when it lets them in.
  String? _setUpOwner;

  Future<void> initDeepLinks() async {
    _appLinks = AppLinks();

    // Handle initial link (cold start — app launched by deep link)
    final initialUri = await _appLinks.getInitialLink();
    // Android and iOS also emit the initial link on the stream. Submit a claim only there.
    Uri? openedInitial;
    if (initialUri != null && initialUri.path != '/claim-pro') {
      Logger.debug('onInitialAppLink');
      openedInitial = initialUri;
      openAppLink(initialUri);
    }

    // Handle subsequent links (warm start — app already running)
    _linkSubscription = _appLinks.uriLinkStream
        .distinct((previous, next) => next.path != '/claim-pro' && isRepeatedAppLink(previous, next))
        .listen((uri) {
      // The stream's first event repeats a cold start's link: open it once.
      final initial = openedInitial;
      openedInitial = null;
      if (initial != null && isRepeatedAppLink(initial, uri)) return;
      Logger.debug('onAppLink');
      openAppLink(uri);
    });
  }

  /// The places Omi's own links open (see [openAppLink]).
  static const Set<String> _appLinkRoutes = {'action-items', 'capture', 'conversation', 'conversations', 'settings'};

  /// Links that push a page of the signed-in app.
  static const Set<String> _signedInLinks = {'apps', 'wrapped', 'unlimited'};

  void openAppLink(Uri uri) async {
    final auth = context.read<AuthenticationProvider>();
    final signedInOwner = auth.isSignedIn() ? SharedPreferencesUtil().uid : null;
    if (signedInOwner != null) {
      final deletion = await auth.checkAccountDeletion();
      if (!mounted || SharedPreferencesUtil().uid != signedInOwner) return;
      if (deletion is! ApiSuccess<AccountDeletionStatus> || !opensAccount(deletion.data)) return;
    }
    final externalHapticResult = await runExternalHapticTrigger(
      uri,
      deviceId: SharedPreferencesUtil().btDevice.id,
      // Any web page can open this link: only a signed-in owner's link may buzz, and only a pendant
      // that is already connected. A link never starts a connection or overrides a manual disconnect.
      trusted: signedInOwner != null,
      playHaptic: (deviceId, level) async {
        try {
          final connection = await ServiceManager.instance().device.ensureConnection(deviceId);
          if (connection == null) return false;
          final transport = connection.transport;
          // Watch and Ray-Ban transports implement writeCharacteristic as a
          // successful no-op, so performPlayToSpeakerHaptic would report
          // played without a motor write. Only a native BLE transport that
          // actually exposes the speaker haptic characteristic may proceed.
          if (transport is! NativeBleTransport ||
              !transport.hasCharacteristic(speakerDataStreamServiceUuid, speakerDataStreamCharacteristicUuid)) {
            return false;
          }
          return connection.performPlayToSpeakerHaptic(level);
        } catch (e) {
          Logger.debug('External haptic trigger failed: $e');
          return false;
        }
      },
    );
    if (!mounted) return;
    if (externalHapticResult != ExternalHapticTriggerResult.notHandled) {
      Logger.debug('External haptic trigger result: $externalHapticResult');
      return;
    }

    // Omi's own links (the Home Screen widgets): <scheme>://app/<route> opens that place in Home —
    // To do, a conversation, the Conversations tab, device settings.
    if (uri.host == 'app' && _appLinkRoutes.contains(uri.pathSegments.firstOrNull)) {
      await HomeNavigation.openRoute(uri.hasQuery ? '${uri.path}?${uri.query}' : uri.path);
      return;
    }
    // h.omi.me item links (chat edit receipts, messaging channels) open the item in Home.
    final itemRoute = HomeDeepLink.itemRouteFromAppLink(uri);
    if (itemRoute != null) {
      if (uri.path == '/claim-pro') {
        await HomeNavigation.openClaim(itemRoute,
            canOpen: () =>
                auth.isSignedIn() && (signedInOwner == null || SharedPreferencesUtil().uid == signedInOwner));
        return;
      }
      await HomeNavigation.openRoute(itemRoute);
      return;
    }
    if (uri.pathSegments.isEmpty) {
      Logger.debug('No path segments in URI');
      return;
    }
    if (_signedInLinks.contains(uri.pathSegments.first) && !auth.isSignedIn()) return;

    if (uri.pathSegments.first == 'apps' && uri.pathSegments.length > 1) {
      if (mounted) {
        var app = await context.read<AppProvider>().getAppFromId(uri.pathSegments[1]);
        if (app != null) {
          PlatformManager.instance.analytics.track('App Opened From DeepLink', properties: {'appId': app.id});
          if (mounted) {
            routeToPage(context, AppDetailPage(app: app));
          }
        } else {
          Logger.debug('App not found: ${uri.pathSegments[1]}');
          if (mounted) {
            AppSnackbar.showSnackbarError(context.l10n.appNotAvailable);
          }
        }
      }
    } else if (uri.pathSegments.first == 'wrapped') {
      if (mounted) {
        PlatformManager.instance.analytics.track('Wrapped Opened From DeepLink');
        routeToPage(context, const Wrapped2025Page());
      }
    } else if (uri.pathSegments.first == 'tasks' && uri.pathSegments.length > 1) {
      if (mounted) {
        final token = uri.pathSegments[1];
        // The token is a capability: anyone holding it can read and accept the tasks. Never send it.
        PlatformManager.instance.analytics.track('Shared Tasks Opened From DeepLink');
        _handleSharedTasksDeepLink(token);
      }
    } else if (uri.pathSegments.first == 'unlimited') {
      // This destination needs the server's paid-surface policy, rather than
      // support identity readiness. Other links need only hydrated caches.
      await _subscriptionReady;
      if (mounted) {
        if (!context.read<UsageProvider>().showSubscriptionUI) return;
        final plan = context.read<UsageProvider>().subscription?.subscription.plan.wireName ?? 'unknown';
        PlatformManager.instance.analytics.track('Plans Opened From DeepLink');
        PlatformManager.instance.analytics.paywallOpened('unlimited_deeplink', currentPlan: plan);
        routeToPage(context, const UsagePage(showUpgradeDialog: true, paywallSource: 'unlimited_deeplink'));
      }
    } else if (uri.host == 'todoist' && uri.pathSegments.isNotEmpty && uri.pathSegments.first == 'callback') {
      // Handle Todoist OAuth callback
      final error = uri.queryParameters['error'];
      if (error != null) {
        Logger.debug('Todoist OAuth error: $error');
        AppSnackbar.showSnackbarError(context.l10n.failedToConnectTodoist);
        return;
      }

      final success = uri.queryParameters['success'];
      if (success == 'true') {
        Logger.debug('Todoist OAuth successful (tokens in Firebase)');
        _handleTodoistCallback();
      } else {
        Logger.debug('Todoist callback received but no success flag');
      }
    } else if (uri.host == 'asana' && uri.pathSegments.isNotEmpty && uri.pathSegments.first == 'callback') {
      // Handle Asana OAuth callback
      final error = uri.queryParameters['error'];
      if (error != null) {
        Logger.debug('Asana OAuth error: $error');
        AppSnackbar.showSnackbarError(context.l10n.failedToConnectAsana);
        return;
      }

      final success = uri.queryParameters['success'];
      final requiresSetup = uri.queryParameters['requires_setup'];
      if (success == 'true') {
        Logger.debug('Asana OAuth successful (tokens in Firebase)');
        _handleAsanaCallback(requiresSetup == 'true');
      } else {
        Logger.debug('Asana callback received but no success flag');
      }
    } else if (uri.host == 'google-tasks' && uri.pathSegments.isNotEmpty && uri.pathSegments.first == 'callback') {
      // Handle Google Tasks OAuth callback
      final error = uri.queryParameters['error'];
      if (error != null) {
        Logger.debug('Google Tasks OAuth error: $error');
        AppSnackbar.showSnackbarError(context.l10n.failedToConnectGoogleTasks);
        return;
      }

      final success = uri.queryParameters['success'];
      if (success == 'true') {
        Logger.debug('Google Tasks OAuth successful (tokens in Firebase)');
        _handleGoogleTasksCallback();
      } else {
        Logger.debug('Google Tasks callback received but no success flag');
      }
    } else if (uri.host == 'clickup' && uri.pathSegments.isNotEmpty && uri.pathSegments.first == 'callback') {
      // Handle ClickUp OAuth callback
      final error = uri.queryParameters['error'];
      if (error != null) {
        Logger.debug('ClickUp OAuth error: $error');
        AppSnackbar.showSnackbarError(context.l10n.failedToConnectClickUp);
        return;
      }

      final success = uri.queryParameters['success'];
      final requiresSetup = uri.queryParameters['requires_setup'];
      if (success == 'true') {
        Logger.debug('ClickUp OAuth successful (tokens in Firebase)');
        _handleClickUpCallback(requiresSetup == 'true');
      } else {
        Logger.debug('ClickUp callback received but no success flag');
      }
    } else if (uri.host == 'google_calendar' && uri.pathSegments.isNotEmpty && uri.pathSegments.first == 'callback') {
      await _handleOAuthCallback(uri, 'Google', 'Google Calendar', _handleGoogleCalendarCallback);
    } else {
      Logger.debug('Unknown link');
    }
  }

  Future<void> _handleOAuthCallback(
    Uri uri,
    String errorDisplayName,
    String oauthLogName,
    Future<void> Function() onSuccess,
  ) async {
    final error = uri.queryParameters['error'];
    if (error != null) {
      Logger.debug('$oauthLogName OAuth error: $error');
      AppSnackbar.showSnackbarError(context.l10n.failedToConnectServiceWithError(errorDisplayName, error));
      return;
    }

    final success = uri.queryParameters['success'];
    if (success == 'true') {
      Logger.debug('$oauthLogName OAuth successful (tokens in Firebase)');
      await onSuccess();
    } else {
      Logger.debug('$oauthLogName callback received but no success flag');
    }
  }

  Future<void> _handleSharedTasksDeepLink(String token) async {
    final Map<String, dynamic>? data;
    try {
      data = await action_items_api.getSharedActionItems(token);
    } catch (e) {
      Logger.debug('Shared tasks did not load: $e');
      if (mounted) AppSnackbar.showSnackbarError(context.l10n.checkConnectionTryAgain);
      return;
    }
    if (!mounted) return;

    if (data == null) {
      AppSnackbar.showSnackbarError(context.l10n.sharedTasksLinkExpired);
      return;
    }

    showOmiSurfaceSheet<void>(
      context: context,
      surface: () => Colors.transparent,
      showDragHandle: false,
      builder: (ctx) => AcceptSharedTasksSheet(
        token: token,
        senderName: data!['sender_name'] ?? context.l10n.sharedTasksUnknownSender,
        tasks: (data['tasks'] as List<dynamic>? ?? [])
            .map((t) => {'description': t['description'] ?? '', 'due_at': t['due_at']})
            .toList(),
        onAccepted: () {
          // Refresh action items after accepting
          if (mounted) {
            context.read<ActionItemsProvider>().forceRefreshActionItems();
          }
        },
      ),
    );
  }

  Future<void> _handleTodoistCallback() async {
    final todoistService = TodoistService();
    final success = await todoistService.handleCallback();

    if (!mounted) return;

    if (success) {
      PlatformManager.instance.analytics.taskIntegrationEnabled(appName: 'todoist', success: true);
      Logger.debug('✓ Todoist authentication completed successfully');
      Logger.debug('✓ Task integration enabled: Todoist - authentication complete');
      AppSnackbar.showSnackbar(context.l10n.successfullyConnectedTodoist);

      // Notify task integration provider to refresh UI from Firebase
      context.read<TaskIntegrationProvider>().refresh();
    } else {
      PlatformManager.instance.analytics.taskIntegrationAuthFailed(appName: 'todoist');
      Logger.debug('Failed to complete Todoist authentication');
      AppSnackbar.showSnackbarError(context.l10n.failedToConnectTodoistRetry);
    }
  }

  Future<void> _handleAsanaCallback(bool requiresSetup) async {
    final asanaService = AsanaService();
    final success = await asanaService.handleCallback();

    if (!mounted) return;

    if (success) {
      PlatformManager.instance.analytics.taskIntegrationEnabled(appName: 'asana', success: true);
      Logger.debug('✓ Asana authentication completed successfully');
      Logger.debug('✓ Task integration enabled: Asana - authentication complete');
      // Signed in, but not connected until there is a place to send tasks.
      final provider = context.read<TaskIntegrationProvider>();
      await provider.refresh();
      if (!mounted) return;
      if (requiresSetup && !provider.namesDestination(TaskIntegrationApp.asana)) {
        routeToPage(context, const AsanaSettingsPage());
      } else if (provider.isAppConnected(TaskIntegrationApp.asana)) {
        AppSnackbar.showSnackbar(context.l10n.successfullyConnectedAsana);
      }
    } else {
      PlatformManager.instance.analytics.taskIntegrationAuthFailed(appName: 'asana');
      Logger.debug('Failed to complete Asana authentication');
      AppSnackbar.showSnackbarError(context.l10n.failedToConnectAsanaRetry);
    }
  }

  Future<void> _handleGoogleTasksCallback() async {
    final googleTasksService = GoogleTasksService();
    final success = await googleTasksService.handleCallback();

    if (!mounted) return;

    if (success) {
      PlatformManager.instance.analytics.taskIntegrationEnabled(appName: 'google_tasks', success: true);
      Logger.debug('✓ Google Tasks authentication completed successfully');
      Logger.debug('✓ Task integration enabled: Google Tasks - authentication complete');
      AppSnackbar.showSnackbar(context.l10n.successfullyConnectedGoogleTasks);

      // Notify task integration provider to refresh UI from Firebase
      context.read<TaskIntegrationProvider>().refresh();
    } else {
      PlatformManager.instance.analytics.taskIntegrationAuthFailed(appName: 'google_tasks');
      Logger.debug('Failed to complete Google Tasks authentication');
      AppSnackbar.showSnackbarError(context.l10n.failedToConnectGoogleTasksRetry);
    }
  }

  Future<void> _handleClickUpCallback(bool requiresSetup) async {
    final clickupService = ClickUpService();
    final success = await clickupService.handleCallback();

    if (!mounted) return;

    if (success) {
      PlatformManager.instance.analytics.taskIntegrationEnabled(appName: 'clickup', success: true);
      Logger.debug('✓ ClickUp authentication completed successfully');
      Logger.debug('✓ Task integration enabled: ClickUp - authentication complete');
      // Signed in, but not connected until there is a place to send tasks.
      final provider = context.read<TaskIntegrationProvider>();
      await provider.refresh();
      if (!mounted) return;
      if (requiresSetup && !provider.namesDestination(TaskIntegrationApp.clickup)) {
        routeToPage(context, const ClickUpSettingsPage());
      } else if (provider.isAppConnected(TaskIntegrationApp.clickup)) {
        AppSnackbar.showSnackbar(context.l10n.successfullyConnectedClickUp);
      }
    } else {
      PlatformManager.instance.analytics.taskIntegrationAuthFailed(appName: 'clickup');
      Logger.debug('Failed to complete ClickUp authentication');
      AppSnackbar.showSnackbarError(context.l10n.failedToConnectClickUpRetry);
    }
  }

  Future<void> _handleGoogleCalendarCallback() async {
    if (!mounted) return;

    try {
      // Capture provider before async operation to avoid use_build_context_synchronously
      final integrationProvider = context.read<IntegrationProvider>();

      // IntegrationProvider.loadFromBackend() fetches all connection statuses
      // and syncs SharedPreferences for backward compatibility
      await integrationProvider.loadFromBackend(forceRefresh: true);

      if (!mounted) return;
      Logger.debug('✓ Google authentication completed successfully');
      AppSnackbar.showSnackbar(context.l10n.successfullyConnectedGoogle);
    } catch (e) {
      Logger.debug('Error handling Google Calendar callback: $e');
      if (mounted) {
        AppSnackbar.showSnackbarError(context.l10n.failedToRefreshGoogleStatus);
      }
    }
  }

  @override
  void initState() {
    super.initState();
    // Not a frame callback: a background relaunch draws no frame to run one on.
    unawaited(_connectSavedPendantAtLaunch());
    WidgetsBinding.instance.addPostFrameCallback((_) => _start());
  }

  Future<void> _start({bool admitted = false}) async {
    final ready = await _initializeProviders(admitted: admitted);
    // Start deep link handling AFTER providers are ready,
    // so getInitialLink() doesn't race against cache loading (#4763)
    if (mounted && ready && !_deepLinksStarted) {
      _deepLinksStarted = true;
      initDeepLinks();
    }
  }

  Future<void> _connectSavedPendantAtLaunch() async {
    final auth = context.read<AuthenticationProvider>();
    final cutover = AccountCutoverRuntime.instance;
    try {
      await connectSavedPendantAtLaunch(
        signedIn: auth.isSignedIn(),
        owner: () => SharedPreferencesUtil().uid,
        deletion: auth.checkAccountDeletion,
        cutover: cutover,
        cutoverAllows: () => cutover.decision == AccountCutoverGateDecision.allowProductTraffic,
        opensHome: MobileApp.opensHome,
        active: () => mounted,
        disposed: _disposed.future,
        connect: () => context.read<DeviceProvider>().initiateConnection('AppLaunch', boundDeviceOnly: true),
      );
    } catch (e) {
      Logger.debug('Launch pendant connect failed: $e');
    }
  }

  Future<bool> _initializeProviders({required bool admitted}) async {
    if (!mounted) return false;
    final isSignedIn = context.read<AuthenticationProvider>().isSignedIn();
    if (isSignedIn) {
      final owner = SharedPreferencesUtil().uid;
      if (!admitted) {
        final deletion = await context.read<AuthenticationProvider>().checkAccountDeletion();
        if (!mounted || SharedPreferencesUtil().uid != owner) return false;
        if (deletion is! ApiSuccess<AccountDeletionStatus> || !opensAccount(deletion.data)) return false;
      }
      if (_setUpOwner == owner) return false;
      _setUpOwner = owner;
      final homeProvider = context.read<HomeProvider>();
      homeProvider.setupHasSpeakerProfile();
      // Not awaited: the picker must not open on the bundled list while the
      // served one is in flight, but the rest of startup should not wait.
      homeProvider.loadLanguagesThenSetupPrimary();
      context.read<UserProvider>().initialize();
      context.read<PeopleProvider>().initialize();
      // Not awaited: it fetches a token, and startup must not wait for that. Chat waits for it.
      unawaited(PlatformManager.instance.intercom.syncCurrentUser().catchError((Object e) {
        Logger.debug('Failed to identify the Intercom user: ${e.runtimeType}');
      }));

      context.read<MessageProvider>().setMessagesFromCache();
      context.read<AppProvider>().setAppsFromCache();
      context.read<MessageProvider>().refreshMessages();
      _subscriptionReady = context.read<UsageProvider>().fetchSubscription();
      context.read<TaskIntegrationProvider>().loadFromBackend();
      // Same fire-and-forget as task integrations: chat/settings must not
      // treat an empty in-memory map as "not connected" after process death.
      context.read<IntegrationProvider>().loadFromBackend();

      NotificationService.instance.saveNotificationToken();
      unawaited(TimeZoneSync.instance.syncIfChanged());
    } else {
      if (!PlatformManager.instance.isAnalyticsSupported) {
        await PlatformManager.instance.intercom.loginUnidentifiedUser();
      }
      if (!mounted) return false;
    }
    PlatformManager.instance.intercom.setUserAttributes();
    return true;
  }

  @override
  void dispose() {
    _disposed.complete();
    _linkSubscription?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return MobileApp(onAdmitted: () => _start(admitted: true));
  }
}
