import 'package:flutter/material.dart';

import 'package:url_launcher/url_launcher.dart';

import 'package:omi/pages/settings/connect_agent/agent_actions.dart';
import 'package:omi/pages/settings/connect_agent/agent_row.dart';
import 'package:omi/pages/settings/connect_agent/agents_controller.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The agents Integrations does not list by itself, most used first, and a way to connect any other agent with
/// a copied prompt.
class MoreAgentsPage extends StatelessWidget {
  const MoreAgentsPage({super.key, required this.agents});

  final AgentsController agents;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    AgentRow listed(ComputerAgent agent) => AgentRow(agents: agents, agent: KeyAgent.listed(agent));
    return Scaffold(
      appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(l10n.moreAgents)),
      body: ListenableBuilder(
        listenable: agents,
        builder: (context, _) => ListView(
          padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, OmiSpacing.xxl),
          children: [
            OmiSettingsGroup(
              children: [
                listed(ComputerAgent.grokBot),
                AgentRow.guest(agents: agents, guest: GuestAgent.dot),
                AgentRow.guest(agents: agents, guest: GuestAgent.duet),
                listed(ComputerAgent.hermes),
                listed(ComputerAgent.instinct),
                listed(ComputerAgent.openClaw),
                for (final agent in agents.connections?.customAgents ?? const <KeyAgent>[])
                  AgentRow(agents: agents, agent: agent),
                OmiSettingsRow(
                  key: const ValueKey('connect_agent_add'),
                  leading: const AgentLogo(null, icon: Icons.add),
                  title: l10n.connectAgentAdd,
                  onTap: () => addAgent(context, agents),
                ),
              ],
            ),
            const SizedBox(height: OmiSpacing.xl),
            Center(
              child: OmiButton.tertiary(
                label: l10n.connectAgentDevelopers,
                size: OmiButtonSize.compact,
                icon: Icons.open_in_new,
                onPressed: () => launchUrl(developerHomeUrl, mode: LaunchMode.externalApplication),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// The web developer home: MCP and Developer API keys and their setup prompts.
final developerHomeUrl = Uri.parse('https://app.omi.me/developers');
