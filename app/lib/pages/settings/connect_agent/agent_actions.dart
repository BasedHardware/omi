// What a tap on an agent does, shared by Integrations, More Agents and an agent's own page.

import 'package:flutter/material.dart';

import 'package:omi/pages/settings/connect_agent/add_agent_sheet.dart';
import 'package:omi/pages/settings/connect_agent/agent_key_sheet.dart';
import 'package:omi/pages/settings/connect_agent/agent_page.dart';
import 'package:omi/pages/settings/connect_agent/agents_controller.dart';
import 'package:omi/pages/settings/connect_agent/chatgpt_connect_sheet.dart';
import 'package:omi/pages/settings/connect_agent/claude_connect_sheet.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// Opens [agent]: its own page when it is connected or on its way, its setup otherwise. [tapped] is false when
/// another tap was already counted for it.
Future<void> openAgent(
  BuildContext context,
  AgentsController agents,
  ConnectableAgent agent, {
  GuestAgent? guest,
  bool tapped = true,
}) async {
  final label = guest?.name ?? agent.label;
  agents.track(
    AgentConnectOptionTappedOption.values.firstWhere(
      (option) => option.wireName == label,
      orElse: () => AgentConnectOptionTappedOption.custom,
    ),
    tapped: tapped,
  );
  switch (agents.connections?.linkOf(agent)) {
    case null:
      return;
    case AgentLink.none || AgentLink.needsReconnect:
      await setUpAgent(context, agents, agent, guest: guest);
    case AgentLink.waiting || AgentLink.connected:
      await routeToPage(context, AgentPage(agents: agents, agent: agent, guest: guest));
  }
}

/// Connects [agent] and gives it the pendant button, from wherever it is now. Resolves whether that finished
/// while the setup was open.
Future<bool> setUpAgent(
  BuildContext context,
  AgentsController agents,
  ConnectableAgent agent, {
  GuestAgent? guest,
}) async {
  final key = agent is KeyAgent ? agents.connections?.keyFor(agent) : null;
  final finished = await switch (agent) {
    HostedAgent.chatGpt => showChatGptConnectSheet(context, agents, guest: guest),
    HostedAgent.claude => showClaudeConnectSheet(context, agents, guest: guest),
    // It has a key that works, so only the button is missing.
    KeyAgent() when key?.lastUsedAt != null || agent.isManual => showVoiceSetupSheet(context, agents, agent),
    KeyAgent() => showAgentKeySheet(context, agents, agent),
  };
  if (!context.mounted) return finished ?? false;
  if (finished != true) {
    // Something may have been connected whichever way the sheet closed.
    await reloadAgents(context, agents);
    return false;
  }
  // The one that took the button has said so already.
  if (!(agents.connections?.hasButton(agent) ?? false)) {
    OmiFeedback.confirm(context, context.l10n.connectedToApp(guest?.displayName ?? agent.displayName));
  }
  return true;
}

/// Adds an agent that is not listed. ChatGPT, Claude, Muse or a listed agent opens its own path, so a person who
/// types "Muse" still gets Muse's sign-in.
Future<void> addAgent(BuildContext context, AgentsController agents) async {
  agents.track(AgentConnectOptionTappedOption.addAgent);
  final connections = agents.connections;
  if (connections == null) return;
  final name = await showAddAgentSheet(
    context,
    takenNames: {
      for (final agent in connections.customAgents)
        if (!agent.isManual) agent.name.toLowerCase(),
    },
  );
  if (name == null || !context.mounted) return;
  final wanted = name.toLowerCase();
  final guest = GuestAgent.values.where((guest) => guest.name == wanted).firstOrNull;
  final hosted = guest?.host ?? HostedAgent.values.where((agent) => agent.label == wanted).firstOrNull;
  final agent = hosted ?? KeyAgent.named(name);
  await openAgent(context, agents, agent, guest: guest, tapped: agent is HostedAgent || agent == KeyAgent.muse);
}

/// Reads the list again and says so when that fails, so a stale row is never shown as current without a word.
Future<void> reloadAgents(BuildContext context, AgentsController agents) async {
  if (await agents.load() || agents.failed || !context.mounted) return;
  final l10n = context.l10n;
  OmiFeedback.error(
    context,
    l10n.connectAgentLoadFailed,
    actionLabel: l10n.tryAgain,
    onAction: () {
      if (context.mounted) reloadAgents(context, agents);
    },
  );
}

/// Sends the pendant button to the agent [id] names, or back to Omi. Shows the choice at once.
Future<bool> setPendantButton(BuildContext context, AgentsController agents, String? id) => applyOmiSetting<String?>(
      context,
      setting: 'pendant_button',
      previous: agents.connections?.leadAgentId,
      next: id,
      show: agents.showLead,
      save: agents.saveLead,
    );

/// Says that [name] took the pendant button once it was set up. Undo gives it back to [previousId].
void showButtonMoved(BuildContext context, AgentsController agents, String name, String? previousId) {
  OmiFeedback.undo(
    context,
    context.l10n.pendantButtonPressOnce(name),
    icon: Icons.touch_app_outlined,
    onUndo: () {
      if (context.mounted) setPendantButton(context, agents, previousId);
    },
  );
}
