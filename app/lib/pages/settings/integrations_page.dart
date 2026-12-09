import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/apps/add_app.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/integrations/connection_wait.dart';
import 'package:omi/pages/apps/add_mcp_server_page.dart';
import 'package:omi/pages/apps/explore_install_page.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/pages/settings/apple_health_detail_page.dart';
import 'package:omi/pages/settings/chat_apps/chat_apps_page.dart';
import 'package:omi/pages/settings/device_calendar_detail_page.dart';
import 'package:omi/pages/settings/integration_selection_card.dart';
import 'package:omi/pages/settings/google_calendar_selection_page.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/services/integrations/apple_health_service.dart';
import 'package:omi/services/integrations/gmail_service.dart';
import 'package:omi/services/integrations/google_calendar_service.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/product_telemetry.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/shimmer_with_timeout.dart';

enum IntegrationApp { appleHealth, googleCalendar, gmail, deviceCalendar }

enum _IntegrationAuthOutcome { alreadyAuthenticated, cancelled, started, failed }

extension IntegrationAppExtension on IntegrationApp {
  String get displayName {
    switch (this) {
      case IntegrationApp.googleCalendar:
        return 'Google Calendar';
      case IntegrationApp.gmail:
        return 'Gmail';
      case IntegrationApp.appleHealth:
        return 'Apple Health';
      case IntegrationApp.deviceCalendar:
        return defaultTargetPlatform == TargetPlatform.iOS ? 'Apple Calendar' : 'Device Calendar';
    }
  }

  /// Name shown in the disconnect confirmation. Gmail and Google Calendar share a
  /// single Google grant, so disconnecting either one drops both.
  String get disconnectDisplayName {
    switch (this) {
      case IntegrationApp.gmail:
      case IntegrationApp.googleCalendar:
        return 'Gmail and Google Calendar';
      case IntegrationApp.appleHealth:
      case IntegrationApp.deviceCalendar:
        return displayName;
    }
  }

  String get key {
    switch (this) {
      case IntegrationApp.googleCalendar:
        return 'google_calendar';
      case IntegrationApp.gmail:
        return 'gmail';
      case IntegrationApp.appleHealth:
        return 'apple_health';
      case IntegrationApp.deviceCalendar:
        return 'device_calendar';
    }
  }

  String? get logoPath {
    switch (this) {
      case IntegrationApp.googleCalendar:
        // Use logo from assets - file is google-calendar.png
        // Direct path works even if not in generated assets file
        return 'assets/integration_app_logos/google-calendar.png';
      case IntegrationApp.gmail:
        return 'assets/integration_app_logos/gmail-logo.jpeg';
      case IntegrationApp.appleHealth:
        // Use logo from assets - file is apple-health-logo.png
        return 'assets/integration_app_logos/apple-health-logo.png';
      case IntegrationApp.deviceCalendar:
        return null;
    }
  }

  IconData get icon {
    switch (this) {
      case IntegrationApp.googleCalendar:
        return Icons.calendar_today;
      case IntegrationApp.gmail:
        return Icons.mail;
      case IntegrationApp.appleHealth:
        return Icons.favorite; // Heart icon for health
      case IntegrationApp.deviceCalendar:
        return Icons.calendar_month_rounded;
    }
  }

  Color get iconColor {
    switch (this) {
      case IntegrationApp.googleCalendar:
        return const Color(0xFF4285F4); // omi-ux-allow: color-literal -- third-party brand colour
      case IntegrationApp.gmail:
        return const Color(0xFFEA4335); // omi-ux-allow: color-literal -- third-party brand colour
      case IntegrationApp.appleHealth:
        return const Color(0xFFFF2D55); // omi-ux-allow: color-literal -- third-party brand colour
      case IntegrationApp.deviceCalendar:
        return const Color(0xFFFF3B30); // omi-ux-allow: color-literal -- system calendar brand colour
    }
  }

  bool get isAvailable {
    // Apple Health checks platform availability at runtime in the service.
    return true;
  }

  /// Whether the row is listed at all: device calendars exist only on phones.
  bool get isListed {
    switch (this) {
      case IntegrationApp.deviceCalendar:
        return defaultTargetPlatform == TargetPlatform.iOS || defaultTargetPlatform == TargetPlatform.android;
      case IntegrationApp.appleHealth:
      case IntegrationApp.googleCalendar:
      case IntegrationApp.gmail:
        return true;
    }
  }
}

class IntegrationsPage extends StatefulWidget {
  const IntegrationsPage({super.key});

  @override
  State<IntegrationsPage> createState() => _IntegrationsPageState();
}

class _IntegrationsPageState extends State<IntegrationsPage> with WidgetsBindingObserver {
  final Map<IntegrationApp, ProductAttempt> _pendingIntegrationAttempts = {};
  final Map<IntegrationApp, ConnectionWait> _connectionWaits = {};
  bool _startingAuth = false;

  @override
  void initState() {
    super.initState();
    PlatformManager.instance.analytics.integrationsPageOpened();
    WidgetsBinding.instance.addObserver(this);
    // Schedule loading for after the first frame to avoid setState during build
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _loadFromBackend();
      unawaited(_loadApps());
    });
  }

  /// The app catalog below the connected services (what the Apps tab loaded).
  Future<void> _loadApps() async {
    try {
      await context.read<AppProvider>().ensureCatalogLoaded();
    } catch (e, s) {
      Logger.handle(e, s, message: 'Error loading the app catalog on Integrations');
    }
  }

  @override
  void dispose() {
    for (final attempt in _pendingIntegrationAttempts.values) {
      attempt.complete(ProductOutcome.unobserved, failure: ProductFailure.incomplete);
    }
    _pendingIntegrationAttempts.clear();
    for (final wait in _connectionWaits.values) {
      wait.cancel();
    }
    _connectionWaits.clear();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      // Refresh when app comes back from background (e.g., after OAuth)
      for (final wait in _connectionWaits.values) {
        wait.refresh();
      }
      _loadFromBackend(forceRefresh: true);
    }
  }

  Future<void> _loadFromBackend({bool forceRefresh = false}) async {
    if (!mounted) return;
    unawaited(context.read<MessagingChannelsProvider>().load());
    // IntegrationProvider.loadFromBackend() already fetches all connection statuses
    // and syncs SharedPreferences for backward compatibility with services
    await context.read<IntegrationProvider>().loadFromBackend(forceRefresh: forceRefresh);
    _resolvePendingIntegrationAttempts();
  }

  void _resolvePendingIntegrationAttempts() {
    // The waiter's fresh probe owns attempt completion; these calls only request
    // another read after lifecycle/catalog changes.
    for (final wait in _connectionWaits.values) {
      wait.refresh();
    }
  }

  void _waitForIntegration(IntegrationApp app, ProductAttempt attempt) {
    _connectionWaits.remove(app)?.cancel();
    _pendingIntegrationAttempts.remove(app)?.complete(ProductOutcome.superseded);
    _pendingIntegrationAttempts[app] = attempt;
    final uid = SharedPreferencesUtil().uid;
    final provider = context.read<IntegrationProvider>();
    final wait = ConnectionWait(
      isCurrent: () => mounted && SharedPreferencesUtil().uid == uid,
      // A probe waits for every integration's status read; it must outlive their shared budget.
      probeTimeout: provider.statusTimeout + const Duration(seconds: 5),
      probe: () async {
        await provider.loadFromBackend(forceRefresh: true, silent: true);
        if (provider.hasStatusError(app)) return ConnectionProbe.failed;
        if (provider.isLoading) return ConnectionProbe.pending;
        return provider.isAppConnected(app) ? ConnectionProbe.connected : ConnectionProbe.pending;
      },
    );
    _connectionWaits[app] = wait;
    unawaited(wait.start().then((outcome) {
      if (!mounted || !identical(_connectionWaits[app], wait)) return;
      _connectionWaits.remove(app);
      _pendingIntegrationAttempts.remove(app);
      if (outcome == ConnectionWaitOutcome.connected) {
        attempt.complete(ProductOutcome.success);
        PlatformManager.instance.analytics.integrationConnectSucceeded(integrationName: app.displayName);
        OmiFeedback.confirm(context, context.l10n.connectedToApp(app.displayName));
      } else if (outcome == ConnectionWaitOutcome.cancelled) {
        attempt.complete(ProductOutcome.superseded);
      } else {
        attempt.complete(ProductOutcome.failure,
            failure: outcome == ConnectionWaitOutcome.timedOut ? ProductFailure.timeout : ProductFailure.network);
        OmiFeedback.error(context, context.l10n.connectionErrorDesc);
      }
    }));
  }

  Future<void> _connectApp(IntegrationApp app) async {
    if (!app.isAvailable) {
      return;
    }
    if (_startingAuth) return;
    _startingAuth = true;
    try {
      final attempt = ProductTelemetry.instance.start(
        ProductJourney.integrationConnect,
        surface: ProductSurface.integration,
      );
      PlatformManager.instance.analytics.integrationConnectAttempted(integrationName: app.displayName);

      if (app == IntegrationApp.googleCalendar) {
        final service = GoogleCalendarService();
        final uid = SharedPreferencesUtil().uid;
        final outcome = await _handleAuthFlow(app, service.isAuthenticated,
            () => service.authenticate(isCurrent: () => mounted && SharedPreferencesUtil().uid == uid));
        _completeIntegrationAttempt(attempt, app, outcome);
        return;
      }

      if (app == IntegrationApp.gmail) {
        final service = GmailService();
        final uid = SharedPreferencesUtil().uid;
        final outcome = await _handleAuthFlow(app, service.isAuthenticated,
            () => service.authenticate(isCurrent: () => mounted && SharedPreferencesUtil().uid == uid));
        _completeIntegrationAttempt(attempt, app, outcome);
        return;
      }

      if (app == IntegrationApp.deviceCalendar) {
        await _openDeviceCalendarDetail();
        if (mounted && context.read<IntegrationProvider>().isAppConnected(app)) {
          attempt.complete(ProductOutcome.success);
        } else {
          attempt.complete(ProductOutcome.cancelled);
        }
        return;
      }

      if (app == IntegrationApp.appleHealth) {
        await _openAppleHealthDetail();
        if (mounted && context.read<IntegrationProvider>().isAppConnected(app)) {
          attempt.complete(ProductOutcome.success);
        } else {
          attempt.complete(ProductOutcome.failure, failure: ProductFailure.permissionDenied);
        }
        return;
      }
      attempt.complete(ProductOutcome.failure, failure: ProductFailure.unknown);
    } finally {
      _startingAuth = false;
    }
  }

  void _completeIntegrationAttempt(ProductAttempt attempt, IntegrationApp app, _IntegrationAuthOutcome outcome) {
    switch (outcome) {
      case _IntegrationAuthOutcome.alreadyAuthenticated:
        attempt.complete(ProductOutcome.success);
      case _IntegrationAuthOutcome.started:
        if (mounted) {
          _waitForIntegration(app, attempt);
        } else {
          attempt.complete(ProductOutcome.unobserved, failure: ProductFailure.incomplete);
        }
      case _IntegrationAuthOutcome.cancelled:
        attempt.complete(ProductOutcome.cancelled);
      case _IntegrationAuthOutcome.failed:
        attempt.complete(ProductOutcome.failure, failure: ProductFailure.network);
    }
  }

  Future<void> _openAppleHealthDetail() async {
    if (!AppleHealthService().isAvailable) {
      if (mounted) {
        OmiFeedback.error(context, context.l10n.appleHealthNotAvailable);
      }
      return;
    }
    await routeToPage(context, const AppleHealthDetailPage());
    if (mounted) await _loadFromBackend();
  }

  Future<void> _openDeviceCalendarDetail() async {
    await routeToPage(context, const DeviceCalendarDetailPage());
    if (mounted) await _loadFromBackend();
  }

  Future<_IntegrationAuthOutcome> _handleAuthFlow(
    IntegrationApp app,
    bool isAuthenticated,
    Future<bool> Function() authenticate,
  ) async {
    if (isAuthenticated) return _IntegrationAuthOutcome.alreadyAuthenticated;

    final shouldAuth = await _showAuthDialog(app);
    if (!shouldAuth) return _IntegrationAuthOutcome.cancelled;
    if (!mounted) return _IntegrationAuthOutcome.failed;

    final success = await authenticate();
    if (success) {
      if (mounted) OmiFeedback.info(context, context.l10n.completeAuthInBrowser);
      Logger.debug('✓ Integration enabled: ${app.displayName} (${app.key}) - authentication in progress');
      return _IntegrationAuthOutcome.started;
    } else {
      PlatformManager.instance.analytics.integrationConnectFailed(integrationName: app.displayName);
      if (mounted) OmiFeedback.error(context, context.l10n.failedToStartAuth(app.displayName));
      return _IntegrationAuthOutcome.failed;
    }
  }

  Future<void> _disconnectApp(IntegrationApp app) async {
    final confirmed = await showOmiConfirm(
      context,
      title: context.l10n.disconnectAppTitle(app.disconnectDisplayName),
      message: context.l10n.disconnectAppMessage(app.disconnectDisplayName),
      confirmLabel: context.l10n.disconnect,
      destructive: true,
    );
    if (!confirmed || !mounted) return;

    if (app == IntegrationApp.googleCalendar) {
      await _handleDisconnect(app, GoogleCalendarService().disconnect);
    } else if (app == IntegrationApp.gmail) {
      await _handleDisconnect(app, GmailService().disconnect);
    } else if (app == IntegrationApp.appleHealth) {
      final success = await context.read<IntegrationProvider>().deleteConnection(IntegrationApp.appleHealth.key);
      if (success) PlatformManager.instance.analytics.integrationDisconnected(integrationName: 'Apple Health');
      if (!mounted) return;
      if (success) {
        OmiFeedback.confirm(context, context.l10n.disconnectedFrom(IntegrationApp.appleHealth.displayName));
      } else {
        OmiFeedback.error(context, context.l10n.failedToDisconnect);
      }
    }
  }

  Future<void> _handleDisconnect(IntegrationApp app, Future<bool> Function() disconnect) async {
    // Capture the provider before the async gap to avoid use_build_context_synchronously
    final integrationProvider = context.read<IntegrationProvider>();

    final success = await disconnect();
    if (success) {
      PlatformManager.instance.analytics.integrationDisconnected(integrationName: app.displayName);
      // Re-read every row: Gmail and Google Calendar share one grant, so dropping
      // either one also disconnects the other.
      if (mounted) {
        await integrationProvider.loadFromBackend();
      }
      if (mounted) OmiFeedback.confirm(context, context.l10n.disconnectedFrom(app.displayName));
    } else {
      if (mounted) OmiFeedback.error(context, context.l10n.failedToDisconnect);
    }
  }

  Future<bool> _showAuthDialog(IntegrationApp app) {
    return showOmiConfirm(
      context,
      title: context.l10n.connectTo(app.displayName),
      message: context.l10n.authAccessMessage(app.displayName),
      confirmLabel: context.l10n.continueAction,
    );
  }

  bool _isAppConnected(IntegrationApp app) {
    // Use provider to get connection status so it updates reactively
    return context.read<IntegrationProvider>().isAppConnected(app);
  }

  Widget _buildShimmerButton() {
    return ShimmerWithTimeout(
      baseColor: OmiColors.surface2,
      highlightColor: OmiColors.surface3,
      child: Container(
        width: 80,
        height: 32,
        decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.pillAll),
      ),
    );
  }

  Widget _fallbackIcon(IntegrationApp app, bool isAvailable) {
    return Container(
      decoration: BoxDecoration(
        color: isAvailable ? app.iconColor.withValues(alpha: 0.2) : OmiColors.surface2,
        borderRadius: OmiRadius.smAll,
      ),
      child: Icon(app.icon, color: isAvailable ? app.iconColor : OmiColors.textTertiary, size: 24),
    );
  }

  /// One tappable row: the whole row is the button, announced with its trailing action.
  Widget _buildRow({required Widget leading, required String title, required Widget trailing, VoidCallback? onTap}) {
    return MergeSemantics(
      child: Semantics(
        button: true,
        child: InkWell(
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: OmiSpacing.md),
            child: Row(
              children: [
                ExcludeSemantics(child: SizedBox(width: 40, height: 40, child: leading)),
                const SizedBox(width: OmiSpacing.md),
                Expanded(child: Text(title, style: OmiType.body)),
                trailing,
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildAppTile(IntegrationApp app, bool isLoading) {
    final isConnected = _isAppConnected(app);
    final statusError = context.read<IntegrationProvider>().hasStatusError(app);
    final isAvailable = app.isAvailable;

    final Widget trailing;
    if (isLoading) {
      trailing = _buildShimmerButton();
    } else if (statusError) {
      trailing = IntegrationStatusChip(context.l10n.tryAgain, tone: IntegrationChipTone.muted);
    } else if (!isAvailable) {
      trailing = IntegrationStatusChip(context.l10n.comingSoon, tone: IntegrationChipTone.muted);
    } else if (!isConnected) {
      trailing = IntegrationStatusChip(context.l10n.connect);
    } else {
      trailing = IntegrationStatusChip(context.l10n.disconnect, tone: IntegrationChipTone.danger);
    }

    return _buildRow(
      leading: app.logoPath != null
          ? ClipRRect(
              borderRadius: OmiRadius.smAll,
              child: Image.asset(
                app.logoPath!,
                width: 40,
                height: 40,
                fit: BoxFit.contain,
                errorBuilder: (context, error, stackTrace) => _fallbackIcon(app, isAvailable),
              ),
            )
          : _fallbackIcon(app, isAvailable),
      title: app.displayName,
      trailing: trailing,
      onTap: isAvailable
          ? () {
              if (isLoading) return;
              if (statusError) {
                _loadFromBackend();
                return;
              }

              if (app == IntegrationApp.appleHealth) {
                _openAppleHealthDetail();
                return;
              }

              if (app == IntegrationApp.deviceCalendar) {
                if (isConnected) {
                  _openDeviceCalendarDetail();
                } else {
                  _connectApp(app);
                }
                return;
              }

              if (isConnected) {
                // Show disconnect dialog
                _disconnectApp(app);
              } else {
                _connectApp(app);
              }
            }
          : null,
    );
  }

  Widget _buildCreateYourOwnAppTile() {
    return _buildRow(
      leading: Container(
        decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.smAll),
        child: Icon(Icons.add_circle_outline, color: OmiColors.textPrimary, size: 24),
      ),
      title: context.l10n.createYourOwnApp,
      trailing: Icon(Icons.chevron_right, color: OmiColors.textTertiary, size: 20),
      onTap: () => routeToPage(context, const AddAppPage(presetExternalIntegration: true)),
    );
  }

  Widget _buildAddMcpServerTile() {
    return _buildRow(
      leading: Container(
        decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.smAll),
        child: Icon(Icons.cable_rounded, color: OmiColors.textPrimary, size: 22),
      ),
      title: context.l10n.addMcpServer,
      trailing: Icon(Icons.chevron_right, color: OmiColors.textTertiary, size: 20),
      onTap: () {
        PlatformManager.instance.analytics.pageOpened('Add MCP Server');
        routeToPage(context, const AddMcpServerPage());
      },
    );
  }

  /// Connected services first, then the whole app catalog (it was the Apps tab until 2026-09-29).
  @override
  Widget build(BuildContext context) {
    // Watch provider to rebuild when it changes
    final provider = context.watch<IntegrationProvider>();
    final isLoading = provider.isLoading || !provider.hasLoaded;

    return Scaffold(
      appBar: AppBar(leading: const OmiBackButton(), title: Text(context.l10n.integrations)),
      body: SafeArea(
        bottom: false,
        child: ExploreInstallPage(
          leadingSlivers: [
            const SliverToBoxAdapter(child: SizedBox(height: OmiSpacing.sm)),
            SliverPadding(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.lg),
              sliver: SliverList.list(
                children: [
                  if (provider.hasLoadError)
                    Padding(
                        padding: const EdgeInsets.only(bottom: OmiSpacing.md),
                        child: Semantics(
                            liveRegion: true, child: Text(context.l10n.connectionErrorDesc, style: OmiType.subhead))),
                  const ChatAppsIntegrationsEntry(),
                  OmiSettingsGroup(children: [
                    if (!isLoading && provider.isAppConnected(IntegrationApp.googleCalendar))
                      OmiSettingsRow(
                        key: const ValueKey('google_calendar_selection_entry'),
                        leading: const Icon(Icons.calendar_today),
                        title: context.l10n.calendarSettings,
                        onTap: () => routeToPage(context, const GoogleCalendarSelectionPage()),
                      ),
                    OmiSettingsRow(
                      key: const ValueKey('task_integrations_entry'),
                      leading: const Icon(Icons.checklist_rounded),
                      title: context.l10n.taskIntegrations,
                      onTap: () => routeToPage(context, const TaskIntegrationsPage()),
                    ),
                  ]),
                  const SizedBox(height: OmiSpacing.md),
                  // Hide Gmail while Google CASA verification for gmail.readonly is pending,
                  // unless the user already holds a connected grant carrying the scope.
                  ...IntegrationApp.values
                      .where((app) => app.isListed && (app != IntegrationApp.gmail || provider.isAppConnected(app)))
                      .map((app) => _buildAppTile(app, isLoading)),
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xs),
                    child: Divider(color: OmiColors.border, thickness: 1),
                  ),
                  _buildCreateYourOwnAppTile(),
                  _buildAddMcpServerTile(),
                ],
              ),
            ),
            const SliverToBoxAdapter(child: SizedBox(height: OmiSpacing.lg)),
          ],
        ),
      ),
    );
  }
}
