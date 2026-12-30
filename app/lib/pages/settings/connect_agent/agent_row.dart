import 'package:flutter/material.dart';

import 'package:omi/pages/settings/connect_agent/agent_actions.dart';
import 'package:omi/pages/settings/connect_agent/agents_controller.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/integration_row.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// One agent in Integrations or More Agents. The one that has the pendant button says so in place of
/// "Connected".
class AgentRow extends StatelessWidget {
  AgentRow({required this.agents, required this.agent})
      : guest = null,
        super(key: ValueKey('connect_agent_${_id(agent)}'));

  /// Dot or Duet: connected when its host is, and opens the same path.
  AgentRow.guest({required this.agents, required GuestAgent this.guest})
      : agent = guest.host,
        super(key: ValueKey('connect_agent_${guest.name}'));

  final AgentsController agents;
  final ConnectableAgent agent;
  final GuestAgent? guest;

  /// Two keys made elsewhere may share a name, so their rows are told apart by key.
  static String _id(ConnectableAgent agent) => switch (agent) {
        HostedAgent(:final label) => label,
        KeyAgent(manualKeyId: final id?) => 'manual_$id',
        KeyAgent(listed: final listed?) => listed.name,
        KeyAgent() when agent == KeyAgent.muse => agent.label,
        KeyAgent(:final name) => 'custom_${name.toLowerCase()}',
      };

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final guest = this.guest;
    final connections = agents.connections;
    final link = connections?.linkOf(agent);
    final hasButton = guest == null && (connections?.hasButton(agent) ?? false);
    final answers = hasButton && connections!.takesButton(agent);
    final (detail, color) = switch (link) {
      AgentLink.needsReconnect => (l10n.chatGptNeedsReconnect, OmiColors.warning),
      AgentLink.waiting => (l10n.connectAgentWaitingToConnect, null),
      AgentLink.connected when answers => (l10n.pendantButtonOmiDetail, OmiColors.success),
      AgentLink.connected when hasButton => (l10n.pendantButtonNeedsSetup, OmiColors.warning),
      _ => (null, null),
    };
    return IntegrationRow(
      leading: guest != null ? AgentLogo.forGuest(guest) : AgentLogo.forAgent(agent),
      title: guest?.displayName ?? agent.displayName,
      isLoading: link == null,
      action: switch (link) {
        AgentLink.none => l10n.connect,
        AgentLink.needsReconnect => l10n.reconnect,
        _ => null,
      },
      value: link == AgentLink.connected && detail == null ? l10n.connected : null,
      detail: detail,
      detailColor: color,
      onTap: () => openAgent(context, agents, agent, guest: guest),
    );
  }
}
