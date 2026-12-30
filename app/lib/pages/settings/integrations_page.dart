import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:permission_handler/permission_handler.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/paywall/value_moment_paywall.dart';
import 'package:omi/pages/settings/apple_health_detail_page.dart';
import 'package:omi/pages/settings/connect_agent/agent_actions.dart';
import 'package:omi/pages/settings/connect_agent/agent_row.dart';
import 'package:omi/pages/settings/connect_agent/agents_controller.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/connect_agent/more_agents_page.dart';
import 'package:omi/pages/settings/connection_row.dart';
import 'package:omi/pages/settings/device_calendar_detail_page.dart';
import 'package:omi/pages/settings/google_calendar_selection_page.dart';
import 'package:omi/pages/settings/integration_row.dart';
import 'package:omi/pages/settings/more_apps_page.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/services/integrations/apple_health_service.dart';
import 'package:omi/services/integrations/connection_wait.dart';
import 'package:omi/services/integrations/gmail_service.dart';
import 'package:omi/services/integrations/google_calendar_service.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/product_telemetry.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

enum IntegrationApp { appleHealth, googleCalendar, gmail, deviceCalendar }

// Enable mobile Gmail only once the Google OAuth verification is complete.
const _mobileGmailOAuthEnabled = bool.fromEnvironment('OMI_MOBILE_GMAIL_OAUTH_ENABLED');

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
}

/// Everything the person connects to Omi: their agents, and the apps Omi reads. What is connected comes first,
/// then the most used; the rest is one tap away in More Agents and More Apps.
class IntegrationsPage extends StatefulWidget {
  const IntegrationsPage({
    super.key,
    this.service,
    this.surface = AgentConnectOptionTappedSurface.settings,
    this.start,
  });

  /// Test seam; production uses the live API.
  final AgentConnectService? service;

  /// Where the page was opened from. Onboarding asks about agents only, so it shows no apps.
  final AgentConnectOptionTappedSurface surface;

  /// The agent to open once the list has loaded, for a caller that knows what the person picked.
  final ConnectableAgent? start;

  @override
  State<IntegrationsPage> createState() => _IntegrationsPageState();
}

class _IntegrationsPageState extends State<IntegrationsPage> with WidgetsBindingObserver {
  late final AgentsController _agents;
  final Map<IntegrationApp, ProductAttempt> _pendingIntegrationAttempts = {};
  final Map<IntegrationApp, ConnectionWait> _connectionWaits = {};
  bool _startingAuth = false;

  bool get _isMobile =>
      !kIsWeb && (defaultTargetPlatform == TargetPlatform.iOS || defaultTargetPlatform == TargetPlatform.android);

  bool get _showsApps => widget.surface != AgentConnectOptionTappedSurface.onboarding;

  @override
  void initState() {
    super.initState();
    PlatformManager.instance.analytics.integrationsPageOpened();
    WidgetsBinding.instance.addObserver(this);
    _agents = AgentsController(service: widget.service, surface: widget.surface)
      ..onButtonMoved = (name, previousId) {
        if (mounted) showButtonMoved(context, _agents, name, previousId);
      };
    unawaited(_loadAgents());
    // Schedule loading for after the first frame to avoid setState during build
    WidgetsBinding.instance.addPostFrameCallback((_) => _loadFromBackend());
  }

  Future<void> _loadAgents() async {
    await _agents.load();
    final start = widget.start;
    if (start != null && mounted && _agents.connections != null) await openAgent(context, _agents, start);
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
    _agents.dispose();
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
      // An approval made in another app shows up on return.
      reloadAgents(context, _agents);
    }
  }

  Future<void> _loadFromBackend({bool forceRefresh = false}) async {
    if (!mounted || !_showsApps) return;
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
    if (_startingAuth) return;
    _startingAuth = true;
    try {
      if (app == IntegrationApp.googleCalendar ||
          app == IntegrationApp.deviceCalendar &&
              ValueMomentPaywall.mayReachPro(context, ProMoment.calendar) &&
              !await ValueMomentPaywall.refused(Permission.calendarFullAccess)) {
        if (!mounted) return;
        await ValueMomentPaywall.proMoment(context, ProMoment.calendar);
        if (!mounted) return;
      }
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

  /// Resolves whether [app] was disconnected.
  Future<bool> _disconnectApp(IntegrationApp app) async {
    final confirmed = await showOmiConfirm(
      context,
      title: context.l10n.disconnectAppTitle(app.disconnectDisplayName),
      message: context.l10n.disconnectAppMessage(app.disconnectDisplayName),
      confirmLabel: context.l10n.disconnect,
      destructive: true,
    );
    if (!confirmed || !mounted) return false;

    final integrationProvider = context.read<IntegrationProvider>();
    final success = await integrationProvider.deleteConnection(app.key);
    if (success) {
      PlatformManager.instance.analytics.integrationDisconnected(integrationName: app.displayName);
      // Gmail and Google Calendar share one grant. Refresh both statuses after deletion.
      if (mounted && (app == IntegrationApp.googleCalendar || app == IntegrationApp.gmail)) {
        await integrationProvider.loadFromBackend(forceRefresh: true);
      }
      if (mounted) OmiFeedback.confirm(context, context.l10n.disconnectedFrom(app.displayName));
    } else {
      if (mounted) OmiFeedback.error(context, context.l10n.failedToDisconnect);
    }
    return success;
  }

  Future<bool> _showAuthDialog(IntegrationApp app) {
    return showOmiConfirm(
      context,
      title: context.l10n.connectTo(app.displayName),
      message: context.l10n.authAccessMessage(app.displayName),
      confirmLabel: context.l10n.continueAction,
    );
  }

  Future<void> _openGoogleCalendar() async {
    await routeToPage(
      context,
      GoogleCalendarSelectionPage(onDisconnect: () => _disconnectApp(IntegrationApp.googleCalendar)),
    );
    if (mounted) await _loadFromBackend();
  }

  /// What a tap does while [app] works: its settings, or for Gmail, which has none, the way out.
  void _openConnected(IntegrationApp app) {
    switch (app) {
      case IntegrationApp.appleHealth:
        _openAppleHealthDetail();
      case IntegrationApp.deviceCalendar:
        _openDeviceCalendarDetail();
      case IntegrationApp.googleCalendar:
        _openGoogleCalendar();
      case IntegrationApp.gmail:
        _disconnectApp(app);
    }
  }

  Widget _appRow(IntegrationProvider provider, IntegrationApp app) {
    final l10n = context.l10n;
    final failed = provider.hasStatusError(app);
    final available = provider.isAppAvailable(app);
    final status = provider.statusOf(app);
    final connected = status == ConnectionStatus.connected;
    final stopped = available && status == ConnectionStatus.reconnect;
    return IntegrationRow(
      key: ValueKey('integration_${app.key}'),
      leading: IntegrationAppLogo(app),
      title: app.displayName,
      detail: stopped ? l10n.activityNeedsAttention : null,
      detailColor: stopped ? OmiColors.warning : null,
      isLoading: provider.isLoading || !provider.hasLoaded,
      action: failed
          ? l10n.tryAgain
          : available
              ? status.action(context)
              : null,
      value: available ? (connected ? l10n.connected : null) : l10n.comingSoon,
      onTap: failed
          ? _loadFromBackend
          : !available
              ? null
              : () => connected ? _openConnected(app) : _connect(app),
    );
  }

  /// Apple Health asks on its own page, so it opens that instead of a sign-in.
  void _connect(IntegrationApp app) => app == IntegrationApp.appleHealth ? _openAppleHealthDetail() : _connectApp(app);

  Widget _agentsGroup(BuildContext context) {
    final l10n = context.l10n;
    if (_agents.failed) {
      return OmiSettingsGroup(
        header: l10n.connectAgentAgents,
        children: [
          IntegrationRow(
            key: const ValueKey('agents_load_failed'),
            title: l10n.connectAgentLoadFailed,
            action: l10n.tryAgain,
            onTap: _loadAgents,
          ),
        ],
      );
    }
    final linked = _agents.connections?.linkedAgents ?? const <ConnectableAgent>[];
    return OmiSettingsGroup(
      header: l10n.connectAgentAgents,
      children: [
        for (final agent in linked) AgentRow(agents: _agents, agent: agent),
        for (final agent in const <ConnectableAgent>[HostedAgent.chatGpt, HostedAgent.claude, KeyAgent.muse])
          if (!linked.contains(agent)) AgentRow(agents: _agents, agent: agent),
        OmiSettingsRow(
          key: const ValueKey('more_agents'),
          leading: const AgentLogo(null, icon: Icons.more_horiz),
          title: l10n.moreAgents,
          onTap: () => routeToPage(context, MoreAgentsPage(agents: _agents)),
        ),
      ],
    );
  }

  Widget _appsGroup(BuildContext context) {
    final l10n = context.l10n;
    final provider = context.watch<IntegrationProvider>();
    // A phone offers Google Calendar only to someone who already uses it.
    final showGoogleCalendar =
        !_isMobile || provider.statusOf(IntegrationApp.googleCalendar) != ConnectionStatus.notConnected;
    return OmiSettingsGroup(
      header: l10n.apps,
      children: [
        if (_isMobile) _appRow(provider, IntegrationApp.deviceCalendar),
        if (defaultTargetPlatform == TargetPlatform.iOS) _appRow(provider, IntegrationApp.appleHealth),
        if (showGoogleCalendar) _appRow(provider, IntegrationApp.googleCalendar),
        if (!_isMobile || _mobileGmailOAuthEnabled) _appRow(provider, IntegrationApp.gmail),
        OmiSettingsRow(
          key: const ValueKey('more_apps'),
          leading: const AgentLogo(null, icon: Icons.more_horiz),
          title: l10n.moreApps,
          onTap: () => routeToPage(context, const MoreAppsPage()),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(context.l10n.integrations)),
      body: RefreshIndicator(
        onRefresh: () => Future.wait([_loadFromBackend(forceRefresh: true), reloadAgents(context, _agents)]),
        child: ListView(
          padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, OmiSpacing.xxl),
          children: [
            ListenableBuilder(listenable: _agents, builder: (context, _) => _agentsGroup(context)),
            if (_showsApps) ...[
              const SizedBox(height: OmiSpacing.xl),
              _appsGroup(context),
            ],
          ],
        ),
      ),
    );
  }
}

/// An app's icon in the same shape as an agent's. The phone's own calendar is drawn with today's date, as on
/// the home screen.
class IntegrationAppLogo extends StatelessWidget {
  const IntegrationAppLogo(this.app, {super.key});

  final IntegrationApp app;

  static const _size = 32.0;

  @override
  Widget build(BuildContext context) {
    final path = app.logoPath;
    if (path != null) return AgentLogo(path, icon: app.icon);
    final now = DateTime.now();
    return ExcludeSemantics(
      child: MediaQuery.withNoTextScaling(
        child: Container(
          width: _size,
          height: _size,
          decoration: BoxDecoration(
            color: Colors.white, // omi-ux-allow: color-literal -- the calendar icon is white in both themes
            borderRadius: BorderRadius.circular(_size * 0.225),
            border: Border.all(color: OmiColors.border, width: 0.5),
          ),
          child: FittedBox(
            fit: BoxFit.scaleDown,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  OmiDateFormat.of(context).weekdayShort(now).toUpperCase(),
                  style: const TextStyle(
                    fontSize: 7, // omi-ux-allow: font-size-literal -- drawn inside the calendar icon
                    height: 1.1,
                    fontWeight: FontWeight.w700,
                    color: Color(0xFFFF3B30), // omi-ux-allow: color-literal -- the calendar icon's own red
                  ),
                ),
                Text(
                  '${now.day}',
                  style: const TextStyle(
                    fontSize: 17, // omi-ux-allow: font-size-literal -- drawn inside the calendar icon
                    height: 1.1,
                    color: Colors.black, // omi-ux-allow: color-literal -- the calendar icon is white in both themes
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
