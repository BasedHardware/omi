import 'package:flutter/material.dart';

import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/services/agent_connect/agent_prompts.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The Muse path: Muse connects through Omi's sign-in. The person pastes a short prompt into Muse,
/// types Omi's client ID when Muse asks for it, and approves Omi's consent page; that approval is
/// the grant. Nothing is made on Omi's side by this sheet.
///
/// When Muse already holds a grant, the sheet says so and offers Disconnect, with the setup one tap
/// away. Resolves `true` after a disconnect.
Future<bool?> showMuseConnectSheet(
  BuildContext context, {
  required AgentConnectService service,
  AgentConnections? connections,
}) {
  return showOmiSheet<bool>(
    context: context,
    builder: (context) => MuseConnectSheet(service: service, connections: connections),
  );
}

class MuseConnectSheet extends StatefulWidget {
  const MuseConnectSheet({super.key, required this.service, this.connections});

  final AgentConnectService service;
  final AgentConnections? connections;

  @override
  State<MuseConnectSheet> createState() => _MuseConnectSheetState();
}

class _MuseConnectSheetState extends State<MuseConnectSheet> {
  bool _disconnecting = false;

  /// The person asked to see the setup again while Muse is connected.
  bool _setupRequested = false;

  Future<void> _disconnect() async {
    final connections = widget.connections;
    if (connections == null) return;
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.disconnectAgentQuestion(museBrandName),
      message: l10n.revokeAgentKeyMessage(museBrandName),
      confirmLabel: l10n.disconnect,
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    setState(() => _disconnecting = true);
    try {
      await widget.service.disconnectMuse(connections);
      if (mounted) Navigator.of(context).pop(true);
    } catch (_) {
      if (!mounted) return;
      setState(() => _disconnecting = false);
      OmiFeedback.error(context, l10n.connectAgentActionFailed, actionLabel: l10n.tryAgain, onAction: _disconnect);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final connected = widget.connections?.museConnected ?? false;
    final showSetup = !connected || _setupRequested;
    final prompt = buildOauthAgentPrompt(widget.service.mcpServerUrl, clientId: museClientId);
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const SizedBox(height: OmiSpacing.sm),
          Row(
            children: [
              AgentLogo(AgentLogos.muse, size: 48),
              const SizedBox(width: OmiSpacing.md),
              Expanded(
                child: Text(
                  connected ? l10n.connectAgentActiveTitle(museBrandName) : l10n.connectAgentNamed(museBrandName),
                  style: OmiType.title3,
                ),
              ),
            ],
          ),
          const SizedBox(height: OmiSpacing.lg),
          if (showSetup) ...[
            AgentSetupStep(number: 1, title: l10n.connectMuseStepPrompt),
            const SizedBox(height: OmiSpacing.md),
            AgentSetupStep(number: 2, title: l10n.connectMuseStepClientId, detail: museClientId),
            const SizedBox(height: OmiSpacing.md),
            AgentSetupStep(number: 3, title: l10n.connectMuseStepApprove),
            const SizedBox(height: OmiSpacing.lg),
            OmiSectionHeader(l10n.prompt),
            AgentPromptPreview(prompt: prompt, maxHeight: 160),
            const SizedBox(height: OmiSpacing.lg),
            OmiButton(
              key: const ValueKey('connect_muse_copy_prompt'),
              label: l10n.copyPrompt,
              icon: Icons.copy,
              expand: true,
              onPressed: () => OmiClipboard.copy(context, prompt, what: l10n.prompt),
            ),
            const SizedBox(height: OmiSpacing.xs),
            OmiButton.secondary(
              key: const ValueKey('connect_muse_copy_client_id'),
              label: l10n.connectMuseCopyClientId,
              expand: true,
              onPressed: () => OmiClipboard.copy(context, museClientId, what: l10n.connectMuseClientIdWhat),
            ),
          ] else
            OmiButton.secondary(
              key: const ValueKey('connect_muse_show_setup'),
              label: l10n.setupInstructions,
              expand: true,
              onPressed: _disconnecting ? null : () => setState(() => _setupRequested = true),
            ),
          if (connected) ...[
            const SizedBox(height: OmiSpacing.xs),
            OmiButton.destructive(
              key: const ValueKey('connect_muse_disconnect'),
              label: l10n.disconnect,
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
