import 'package:flutter/material.dart';

import 'package:url_launcher/url_launcher.dart';

import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/mcp_config.dart';

/// The Claude path: Claude has no one-tap listing for Omi, so the person adds Omi as a custom
/// connector. One button copies Omi's server URL and opens Claude's "Add custom connector" form;
/// Claude then sends them through Omi's sign-in, which creates the grant. Nothing is made on Omi's
/// side by this sheet, and the caller reloads its state when the app returns to the foreground.
///
/// When Claude already holds a grant, the sheet also offers Disconnect. Resolves `true` after one.
Future<bool?> showClaudeConnectSheet(
  BuildContext context, {
  required AgentConnectService service,
  AgentConnections? connections,
  VoidCallback? onOpened,
}) {
  return showOmiSheet<bool>(
    context: context,
    builder: (context) => ClaudeConnectSheet(service: service, connections: connections, onOpened: onOpened),
  );
}

class ClaudeConnectSheet extends StatefulWidget {
  const ClaudeConnectSheet({super.key, required this.service, this.connections, this.onOpened});

  final AgentConnectService service;
  final AgentConnections? connections;

  /// Called once Claude opened, for callers that count it.
  final VoidCallback? onOpened;

  @override
  State<ClaudeConnectSheet> createState() => _ClaudeConnectSheetState();
}

class _ClaudeConnectSheetState extends State<ClaudeConnectSheet> {
  bool _disconnecting = false;

  Future<void> _disconnect() async {
    final connections = widget.connections;
    if (connections == null) return;
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.disconnectClaudeQuestion,
      message: l10n.disconnectClaudeMessage,
      confirmLabel: l10n.disconnect,
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    setState(() => _disconnecting = true);
    try {
      await widget.service.disconnectClaude(connections);
      if (mounted) Navigator.of(context).pop(true);
    } catch (_) {
      if (!mounted) return;
      setState(() => _disconnecting = false);
      OmiFeedback.error(context, l10n.connectAgentActionFailed, actionLabel: l10n.tryAgain, onAction: _disconnect);
    }
  }

  /// Copies the server URL first, so it is on the clipboard whether or not Claude opens.
  Future<void> _copyAndOpen() async {
    final l10n = context.l10n;
    await OmiClipboard.copy(context, widget.service.mcpServerUrl, what: l10n.serverUrl);
    final opened = await launchUrl(claudeConnectorUrl, mode: LaunchMode.externalApplication);
    if (!mounted) return;
    if (opened) {
      widget.onOpened?.call();
      Navigator.of(context).pop();
    } else {
      OmiFeedback.error(context, l10n.chatAppsCouldNotOpen(claudeBrandName));
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final canDisconnect = widget.connections?.claudeConnected ?? false;
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const SizedBox(height: OmiSpacing.sm),
          Row(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              AgentLogo(AgentLogos.omi, size: 56),
              const Padding(
                padding: EdgeInsets.symmetric(horizontal: OmiSpacing.md),
                child: Icon(Icons.sync_alt, semanticLabel: null),
              ),
              AgentLogo(AgentLogos.claude, size: 56),
            ],
          ),
          const SizedBox(height: OmiSpacing.lg),
          Text(l10n.connectClaudeTitle, style: OmiType.title2, textAlign: TextAlign.center),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            l10n.connectClaudeSubtitle,
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: OmiSpacing.xl),
          AgentSetupStep(number: 1, title: l10n.connectClaudeStepCopy, body: l10n.connectClaudeStepCopyBody),
          const SizedBox(height: OmiSpacing.md),
          AgentSetupStep(number: 2, title: l10n.connectClaudeStepAdd, body: l10n.connectClaudeStepAddBody),
          const SizedBox(height: OmiSpacing.md),
          AgentSetupStep(number: 3, title: l10n.connectClaudeStepApprove, body: l10n.connectClaudeStepApproveBody),
          const SizedBox(height: OmiSpacing.lg),
          Text(
            l10n.connectClaudeClientIdHint(kMcpOAuthClientId),
            style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
          ),
          const SizedBox(height: OmiSpacing.lg),
          OmiButton(
            key: const ValueKey('connect_claude_open'),
            label: l10n.connectClaudeOpen,
            icon: Icons.open_in_new,
            expand: true,
            onPressed: _copyAndOpen,
          ),
          if (canDisconnect) ...[
            const SizedBox(height: OmiSpacing.xs),
            OmiButton.destructive(
              key: const ValueKey('connect_claude_disconnect'),
              label: l10n.disconnectClaude,
              expand: true,
              isLoading: _disconnecting,
              // Block-bodied: a Future-returning handler would spin while the confirm dialog is open.
              onPressed: _disconnecting
                  ? null
                  : () {
                      _disconnect();
                    },
            ),
          ],
          const SizedBox(height: OmiSpacing.md),
        ],
      ),
    );
  }
}
