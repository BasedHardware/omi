import 'package:flutter/material.dart';

import 'package:url_launcher/url_launcher.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/connect_agent/agent_actions.dart';
import 'package:omi/pages/settings/connect_agent/agent_key_sheet.dart';
import 'package:omi/pages/settings/connect_agent/agents_controller.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/connect_agent/disconnect_agent_button.dart';
import 'package:omi/pages/settings/integration_row.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

/// An agent once it is connected, or has a key it has not used: whether it answers the pendant button, what to
/// try with it, and how to disconnect it.
class AgentPage extends StatelessWidget {
  const AgentPage({super.key, required this.agents, required this.agent, this.guest});

  final AgentsController agents;
  final ConnectableAgent agent;
  final GuestAgent? guest;

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: agents,
      builder: (context, _) {
        final agent = this.agent;
        final guest = this.guest;
        final connections = agents.connections!;
        final link = connections.linkOf(agent);
        return Scaffold(
          appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(guest?.displayName ?? agent.displayName)),
          body: ListView(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, OmiSpacing.xxl),
            children: [
              _Status(agent: agent, guest: guest, link: link, lastUsedAt: _lastUsedAt(connections)),
              const SizedBox(height: OmiSpacing.xl),
              // An agent that has not used its key yet has nothing to take the button with.
              if (link == AgentLink.connected && _canTakeButton) ...[
                _PendantButton(agents: agents, agent: agent, guest: guest),
                const SizedBox(height: OmiSpacing.xl),
              ],
              if (agent == HostedAgent.chatGpt && guest == null) ...[
                const _ChatGptExamples(),
                const SizedBox(height: OmiSpacing.xl),
              ],
              // Dot shares ChatGPT's connection, so someone who subscribed a Work chat earlier can point the
              // button at their Dot from here.
              if (guest == GuestAgent.dot && link == AgentLink.connected && connections.takesButton(agent)) ...[
                OmiButton.secondary(
                  key: const ValueKey('dot_setup_button'),
                  label: context.l10n.connectDotSetUp,
                  expand: true,
                  onPressed: () => setUpAgent(context, agents, agent, guest: guest),
                ),
                const SizedBox(height: OmiSpacing.xs),
              ],
              // A key made elsewhere gets no new link, which would make a second agent under its name.
              if (agent is KeyAgent && !agent.isManual && connections.keyFor(agent) != null) ...[
                OmiButton.secondary(
                  key: const ValueKey('agent_key_reconnect'),
                  label: context.l10n.connectAgentNewLinkShort,
                  expand: true,
                  onPressed: () => showAgentKeySheet(context, agents, agent),
                ),
                const SizedBox(height: OmiSpacing.xs),
              ],
              if (link != AgentLink.none)
                DisconnectAgentButton(agents: agents, agent: agent, onDisconnected: () => omiPop(context)),
            ],
          ),
        );
      },
    );
  }

  bool get _canTakeButton => switch (agent) {
        HostedAgent() => true,
        KeyAgent(:final supportsLeadAgent) => supportsLeadAgent,
      };

  /// When a key agent last read Omi. The others sign in, and Omi does not show when they did.
  DateTime? _lastUsedAt(AgentConnections connections) => switch (agent) {
        final KeyAgent agent when agent != KeyAgent.muse => connections.keyFor(agent)?.lastUsedAt,
        _ => null,
      };
}

class _Status extends StatelessWidget {
  const _Status({required this.agent, this.guest, required this.link, required this.lastUsedAt});

  final ConnectableAgent agent;
  final GuestAgent? guest;
  final AgentLink link;
  final DateTime? lastUsedAt;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final guest = this.guest;
    final connected = link == AgentLink.connected;
    final color = connected ? OmiColors.success : OmiColors.textSecondary;
    final lastUsed = lastUsedAt;
    final status = switch (link) {
      AgentLink.none => l10n.deviceLinkNotConnected,
      AgentLink.waiting => l10n.connectAgentWaitingToConnect,
      AgentLink.needsReconnect => l10n.chatGptNeedsReconnect,
      AgentLink.connected when agent == HostedAgent.chatGpt => l10n.chatGptConnectedEverywhere,
      AgentLink.connected when lastUsed != null =>
        l10n.connectAgentLastUsed(OmiDateFormat.of(context).timestamp(lastUsed.toLocal())),
      AgentLink.connected => l10n.connected,
    };
    return Row(
      children: [
        guest != null ? AgentLogo.forGuest(guest, size: 56) : AgentLogo.forAgent(agent, size: 56),
        const SizedBox(width: OmiSpacing.md),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(guest?.displayName ?? agent.displayName, style: OmiType.title2),
              const SizedBox(height: OmiSpacing.xs),
              Row(
                children: [
                  if (connected) ...[
                    Icon(Icons.check_circle, size: 16, color: color),
                    const SizedBox(width: OmiSpacing.xs),
                  ],
                  Flexible(child: Text(status, style: OmiType.subhead.copyWith(color: color))),
                ],
              ),
            ],
          ),
        ),
      ],
    );
  }
}

/// Whether [agent] answers the pendant button, and a test while it does.
class _PendantButton extends StatefulWidget {
  const _PendantButton({required this.agents, required this.agent, this.guest});

  final AgentsController agents;
  final ConnectableAgent agent;
  final GuestAgent? guest;

  @override
  State<_PendantButton> createState() => _PendantButtonState();
}

class _PendantButtonState extends State<_PendantButton> {
  bool _testing = false;
  LeadAgentTestResult? _result;

  /// Set when Omi could not run the test, so there is no [_result].
  Object? _failure;

  /// The person asked for this agent, so it gets the button even when another one was chosen before.
  Future<void> _setUp() async {
    final agents = widget.agents;
    if (!await setUpAgent(context, agents, widget.agent, guest: widget.guest) || !mounted) return;
    final connections = agents.connections!;
    if (!connections.hasButton(widget.agent)) {
      await setPendantButton(context, agents, connections.buttonIdOf(widget.agent));
    }
  }

  Future<void> _switch(bool on) async {
    setState(() {
      _result = null;
      _failure = null;
    });
    await setPendantButton(context, widget.agents, on ? widget.agents.connections!.buttonIdOf(widget.agent) : null);
  }

  Future<void> _sendTest() async {
    setState(() {
      _testing = true;
      _result = null;
      _failure = null;
    });
    LeadAgentTestResult? result;
    Object? failure;
    try {
      result = await widget.agents.service.testLeadAgent();
    } catch (error) {
      Logger.debug('Lead Agent test failed: $error');
      failure = error;
    }
    if (!mounted) return;
    setState(() {
      _testing = false;
      _result = result;
      _failure = failure;
    });
  }

  /// What the last test came to, or null before one has finished.
  ({String label, Widget icon})? _outcome(AppLocalizations l10n) {
    ({String label, Widget icon}) line(String label, IconData icon, Color color) =>
        (label: label, icon: Icon(icon, size: 14, color: color));
    ({String label, Widget icon}) failed(String label) => line(label, Icons.error_outline, OmiColors.danger);
    ({String label, Widget icon}) waiting(String label) => line(label, Icons.error_outline, OmiColors.warning);

    if (_failure case final failure?) {
      final limited = failure is LeadAgentTestException && failure.statusCode == 429;
      return failed(limited ? l10n.pendantButtonTestRateLimited : l10n.pendantButtonTestFailed);
    }
    final result = _result;
    if (result == null) return null;
    if (result.ok) {
      final latency = result.latencyMs;
      final label = result.mode == McpVoiceInbox.longPoll
          ? l10n.leadAgentSentTo(result.agentName)
          : latency == null
              ? l10n.pendantButtonTestDelivered
              : l10n.pendantButtonTestDeliveredIn(latency);
      return line(label, Icons.check_circle, OmiColors.success);
    }
    // A webhook is the agent's own affair; the person never set one up for ChatGPT or Claude.
    if (widget.agent is HostedAgent) return failed(l10n.pendantButtonTestFailed);
    final error = result.error ?? '';
    return switch (error) {
      'not_configured' => waiting(l10n.pendantButtonTestNotConfigured),
      'not_listening' => waiting(l10n.pendantButtonTestNotListening),
      'wake_unavailable' => failed(l10n.pendantButtonTestWakeUnavailable),
      'timeout' => failed(l10n.pendantButtonTestTimeout),
      'webhook_url_rejected' => failed(l10n.pendantButtonTestUrlRejected),
      _ when error.startsWith('HTTP ') => failed(l10n.pendantButtonTestStatus(error.substring('HTTP '.length))),
      _ => failed(l10n.pendantButtonTestFailed),
    };
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final connections = widget.agents.connections!;
    // Dot subscribes directly via MCP Events; Duet shares Claude's OAuth connection, while the button runs a Claude
    // routine.
    final buttonTarget = widget.guest == GuestAgent.dot ? widget.guest!.displayName : widget.agent.displayName;
    final detail = l10n.pendantButtonPressOnce(buttonTarget);
    if (!connections.takesButton(widget.agent)) {
      return OmiSettingsGroup(
        children: [
          IntegrationRow(
            key: const ValueKey('pendant_button_set_up'),
            title: l10n.pendantButtonTitle,
            detail: detail,
            action: l10n.connect,
            onTap: _setUp,
          ),
        ],
      );
    }
    final on = connections.hasButton(widget.agent);
    final outcome = _outcome(l10n);
    return OmiSettingsGroup(
      children: [
        OmiSettingsRow.toggle(
          key: const ValueKey('pendant_button_switch'),
          title: l10n.pendantButtonTitle,
          subtitle: detail,
          value: on,
          onChanged: _switch,
        ),
        // Until the choice is saved, a test would reach whoever had the button before.
        if (on)
          Semantics(
            liveRegion: outcome != null,
            child: OmiSettingsRow(
              key: const ValueKey('pendant_button_test'),
              title: l10n.pendantButtonSendTest,
              subtitle: outcome?.label,
              subtitleLeading: outcome?.icon,
              trailing: _testing ? const OmiSpinner(size: OmiSpinnerSize.small) : null,
              showChevron: false,
              onTap: _testing || widget.agents.isSavingLead ? null : _sendTest,
            ),
          ),
      ],
    );
  }
}

/// Questions to try, each opening ChatGPT with it typed in.
class _ChatGptExamples extends StatelessWidget {
  const _ChatGptExamples();

  Future<void> _ask(BuildContext context, String question) async {
    final opened = await launchUrl(chatGptPromptUrl(question), mode: LaunchMode.externalApplication);
    if (!opened && context.mounted) {
      OmiFeedback.error(context, context.l10n.chatAppsCouldNotOpen(chatGptBrandName));
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return OmiSettingsGroup(
      header: l10n.tryAskingChatGpt,
      footer: l10n.tryAskingChatGptFooter,
      children: [
        for (final example in [l10n.chatGptExampleMeetings, l10n.chatGptExampleTasks, l10n.chatGptExampleGoals])
          OmiSettingsRow(
            title: example,
            trailing: Icon(Icons.open_in_new, size: 18, color: OmiColors.textTertiary),
            onTap: () => _ask(context, example),
          ),
      ],
    );
  }
}
