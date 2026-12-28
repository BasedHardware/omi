// Opens an agent from a chat card, which knows it only by its id.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:url_launcher/url_launcher.dart';

import 'package:omi/pages/settings/connect_agent/agent_page.dart';
import 'package:omi/pages/settings/connect_agent/agents_controller.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// Opens the place where the agent [id] answers: ChatGPT or Claude itself, for any other agent its page in Omi.
Future<void> openAgentById(BuildContext context, String id) async {
  final hosted = HostedAgent.byId(id);
  if (hosted == null) return _openAgentPage(context, id);
  final opened = await launchUrl(hosted.answersUrl, mode: LaunchMode.externalApplication);
  if (!opened && context.mounted) {
    OmiFeedback.error(context, context.l10n.chatAppsCouldNotOpen(hosted.displayName));
  }
}

/// Resolves once the page is there, not when it closes.
Future<void> _openAgentPage(BuildContext context, String id) async {
  final agents = AgentsController();
  await agents.load();
  if (!context.mounted) return agents.dispose();
  final connections = agents.connections;
  final agent = connections?.linkedAgents.where((agent) => connections.buttonIdOf(agent) == id).firstOrNull;
  // An agent that was disconnected since has no page any more.
  final page = agent == null ? const IntegrationsPage() : AgentPage(agents: agents, agent: agent);
  unawaited(routeToPage(context, page).whenComplete(agents.dispose));
}
