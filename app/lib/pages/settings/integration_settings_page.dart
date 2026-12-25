import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/settings/connection_row.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_service.dart';

/// Saves the list or workspace a person picked. The first pick finishes connecting the app.
Future<bool> saveTaskDestination(BuildContext context, TaskIntegrationApp app, Map<String, dynamic> destination) async {
  final provider = context.read<TaskIntegrationProvider>();
  final finishing = !provider.isAppConnected(app) || provider.owesDefault(app);
  final saved = await provider.saveDestination(app, destination);
  if (!context.mounted) return saved;
  if (!saved) {
    OmiFeedback.error(context, context.l10n.connectionErrorDesc);
  } else if (finishing) {
    _confirmDefault(context, provider, app);
  }
  return saved;
}

/// Says whether [app] now gets the tasks. When only that part failed, the list stays chosen and one
/// tap tries again.
void _confirmDefault(BuildContext context, TaskIntegrationProvider provider, TaskIntegrationApp app) {
  if (!provider.owesDefault(app)) {
    if (!provider.isAppConnected(app)) return; // Removed while the choice was on its way.
    OmiFeedback.confirm(context, context.l10n.connectedToApp(app.displayName));
    return;
  }
  OmiFeedback.error(
    context,
    context.l10n.taskAppNotDefault(app.displayName),
    actionLabel: context.l10n.tryAgain,
    onAction: () => unawaited(() async {
      final isDefault = await provider.retryDefault(app);
      // Another app was chosen since: this one no longer waits for anything.
      if (context.mounted && (isDefault || provider.owesDefault(app))) _confirmDefault(context, provider, app);
    }()),
  );
}

class IntegrationSettingsPage extends StatefulWidget {
  final String appName;
  final String appKey;

  /// Resolves false when the account is still connected.
  final Future<bool> Function() disconnectService;
  final List<Widget> children;
  final bool showRefresh;
  final VoidCallback? onRefresh;
  final String? infoText;

  const IntegrationSettingsPage({
    super.key,
    required this.appName,
    required this.appKey,
    required this.disconnectService,
    this.children = const [],
    this.showRefresh = false,
    this.onRefresh,
    this.infoText,
  });

  @override
  State<IntegrationSettingsPage> createState() => _IntegrationSettingsPageState();
}

class _IntegrationSettingsPageState extends State<IntegrationSettingsPage> {
  bool _disconnecting = false;

  /// Confirms first, then shows the button's spinner only while the disconnect itself runs.
  Future<void> _disconnect() async {
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.disconnectFromApp(widget.appName),
      message: l10n.disconnectFromAppDesc(widget.appName),
      confirmLabel: l10n.disconnect,
      destructive: true,
    );
    if (!confirmed || !mounted) return;

    final provider = context.read<TaskIntegrationProvider>();
    final navigator = Navigator.of(context);
    setState(() => _disconnecting = true);
    try {
      final disconnected = await widget.disconnectService();
      if (!mounted) return;
      if (!disconnected) {
        OmiFeedback.error(context, l10n.failedToDisconnect);
        return;
      }
      await provider.deleteConnection(widget.appKey);
      if (provider.selectedApp.key == widget.appKey) {
        final candidates = TaskIntegrationApp.values.where((app) {
          if (!app.isAvailable) return false;
          if (!PlatformService.isApple && app == TaskIntegrationApp.appleReminders) return false;
          if (app.key == widget.appKey) return false;
          return provider.isAppConnected(app);
        });
        final fallback = candidates.isNotEmpty ? candidates.first : null;
        if (fallback != null) {
          await provider.setSelectedApp(fallback);
          Logger.debug('Task integration disabled: ${widget.appName} - switched to ${fallback.key}');
        } else {
          Logger.debug('Task integration disabled: ${widget.appName} - no active integration selected');
        }
      }
      provider.refresh();
      if (!mounted) return;
      OmiFeedback.confirm(context, l10n.disconnectedFrom(widget.appName));
      navigator.pop();
    } finally {
      if (mounted) setState(() => _disconnecting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final app = TaskIntegrationApp.values.firstWhere((app) => app.key == widget.appKey);
    final status = context.watch<TaskIntegrationProvider>().statusOf(app);
    return Scaffold(
      appBar: AppBar(
        leading: const OmiBackButton(),
        title: Text(context.l10n.appSettings(widget.appName)),
        actions: [
          if (widget.showRefresh)
            OmiIconButton(icon: const Icon(Icons.refresh), label: context.l10n.refresh, onPressed: widget.onRefresh),
        ],
      ),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(OmiSpacing.lg),
          children: [
            // Status and what the connection does, in one row; Disconnect follows the content
            // instead of sitting at the bottom of an otherwise empty screen.
            OmiSettingsGroup(
              children: [
                OmiSettingsRow(
                  title: widget.appName,
                  status: ConnectionStatusLabel(status),
                  subtitle: status == ConnectionStatus.connected
                      ? widget.infoText ?? context.l10n.actionItemsSyncedTo(widget.appName)
                      : null,
                ),
              ],
            ),
            if (widget.children.isNotEmpty) ...[
              const SizedBox(height: OmiSpacing.xl),
              Column(crossAxisAlignment: CrossAxisAlignment.start, children: widget.children),
            ],
            const SizedBox(height: OmiSpacing.xl),
            OmiButton.destructive(
              label: context.l10n.disconnect,
              icon: Icons.logout,
              // Not the future: the button spins only while the disconnect runs, not while the
              // confirm dialog is open.
              onPressed: () => unawaited(_disconnect()),
              isLoading: _disconnecting,
              expand: true,
            ),
          ],
        ),
      ),
    );
  }
}
