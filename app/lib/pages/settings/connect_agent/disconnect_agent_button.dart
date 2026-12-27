import 'package:flutter/material.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/connect_agent/agents_controller.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Disconnects [agent] after asking, and calls [onDisconnected] once nothing it was given works any more.
class DisconnectAgentButton extends StatefulWidget {
  const DisconnectAgentButton({super.key, required this.agents, required this.agent, required this.onDisconnected});

  final AgentsController agents;
  final ConnectableAgent agent;
  final VoidCallback onDisconnected;

  @override
  State<DisconnectAgentButton> createState() => _DisconnectAgentButtonState();
}

class _DisconnectAgentButtonState extends State<DisconnectAgentButton> {
  bool _working = false;

  /// An agent that holds a key has it revoked; the others are disconnected.
  ({String label, String question, String message, String confirm}) _copy(AppLocalizations l10n) {
    final name = widget.agent.displayName;
    return switch (widget.agent) {
      HostedAgent.chatGpt => (
          label: l10n.disconnectChatGpt,
          question: l10n.disconnectChatGptQuestion,
          message: l10n.disconnectChatGptMessage,
          confirm: l10n.disconnect,
        ),
      HostedAgent.claude => (
          label: l10n.disconnectClaude,
          question: l10n.disconnectClaudeQuestion,
          message: l10n.disconnectClaudeMessage,
          confirm: l10n.disconnect,
        ),
      KeyAgent() when widget.agent == KeyAgent.muse => (
          label: l10n.disconnect,
          question: l10n.disconnectAgentQuestion(name),
          message: l10n.revokeAgentKeyMessage(name),
          confirm: l10n.disconnect,
        ),
      KeyAgent() => (
          label: l10n.revoke,
          question: l10n.revokeAgentKeyQuestion(name),
          message: l10n.revokeAgentKeyMessage(name),
          confirm: l10n.revoke,
        ),
    };
  }

  Future<void> _disconnect() async {
    final l10n = context.l10n;
    final copy = _copy(l10n);
    final confirmed = await showOmiConfirm(
      context,
      title: copy.question,
      message: copy.message,
      confirmLabel: copy.confirm,
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    setState(() => _working = true);
    try {
      await widget.agents.disconnect(widget.agent);
      if (mounted) widget.onDisconnected();
    } catch (_) {
      if (!mounted) return;
      setState(() => _working = false);
      OmiFeedback.error(context, l10n.connectAgentActionFailed, actionLabel: l10n.tryAgain, onAction: _disconnect);
    }
  }

  @override
  Widget build(BuildContext context) {
    return OmiButton.destructive(
      key: const ValueKey('agent_disconnect'),
      label: _copy(context.l10n).label,
      expand: true,
      isLoading: _working,
      // Block-bodied: a Future-returning handler would spin while the question is open.
      onPressed: _working
          ? null
          : () {
              _disconnect();
            },
    );
  }
}
