import 'dart:async';

import 'package:flutter/material.dart';

import 'package:url_launcher/url_launcher.dart';

import 'package:omi/pages/settings/connection_row.dart';
import 'package:omi/pages/settings/connect_agent/add_agent_sheet.dart';
import 'package:omi/pages/settings/connect_agent/agent_key_sheet.dart';
import 'package:omi/pages/settings/connect_agent/chatgpt_connect_sheet.dart';
import 'package:omi/pages/settings/connect_agent/chatgpt_page.dart';
import 'package:omi/pages/settings/connect_agent/claude_connect_sheet.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/connect_agent/muse_connect_sheet.dart';
import 'package:omi/pages/settings/connect_agent/pendant_button_card.dart';
import 'package:omi/pages/settings/connect_agent/pendant_button_picker_sheet.dart';
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// Product names; never translated. Dot runs inside ChatGPT and Duet inside Claude, so each
/// reaches Omi through that app's connection.
const dotBrandName = 'Dot';
const duetBrandName = 'Duet';

/// A setup Connect an Agent opens on arrival, for a caller that already knows what the person
/// picked (onboarding's grid).
enum ConnectAgentStart {
  chatGpt,
  claude,
  muse,
  grokBot(ComputerAgent.grokBot),
  instinct(ComputerAgent.instinct),
  hermes(ComputerAgent.hermes),
  openClaw(ComputerAgent.openClaw);

  const ConnectAgentStart([this.agent]);

  /// The listed agent behind a key-prompt start; null for ChatGPT, Claude and Muse.
  final ComputerAgent? agent;
}

/// Connect an Agent: ChatGPT in one tap, Claude and Muse through Omi's sign-in, and agents with
/// their own computer through a copy-paste prompt that carries a one-time key link. Any number of
/// agents that are not listed can be added by name. Reloads when the app returns to the
/// foreground, so an approval made in another app shows up on return.
class ConnectAgentPage extends StatefulWidget {
  const ConnectAgentPage({
    super.key,
    this.service,
    this.surface = AgentConnectOptionTappedSurface.settings,
    this.start,
  });

  /// Test seam; production uses the live API.
  final AgentConnectService? service;

  /// Where the page was opened from, for analytics.
  final AgentConnectOptionTappedSurface surface;

  /// The setup to open once the list has loaded; null shows the list only.
  final ConnectAgentStart? start;

  @override
  State<ConnectAgentPage> createState() => _ConnectAgentPageState();
}

class _ConnectAgentPageState extends State<ConnectAgentPage> with WidgetsBindingObserver {
  late final AgentConnectService _service = widget.service ?? AgentConnectService();
  AgentConnections? _connections;
  bool _failed = false;
  int _loadGeneration = 0;
  bool _started = false;
  bool _recordedOnboardingChoice = false;
  int _savingLeadAgent = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _load();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    // Something may have been connected here: Home's agent card checks again.
    AgentCardGate.instance.refresh();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _load();
  }

  /// Reloads from the server. A failed reload after the first load keeps the list but says so,
  /// so a stale row is never shown as current without a word.
  Future<void> _load() async {
    // A reload that finishes after a newer one started must not overwrite the newer result.
    final generation = ++_loadGeneration;
    try {
      final connections = await _service.load();
      if (!mounted || generation != _loadGeneration) return;
      setState(() {
        _connections = connections;
        _failed = false;
      });
      if (!_started && widget.start != null) {
        _started = true;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _openStart(widget.start!);
        });
      }
    } catch (_) {
      if (!mounted || generation != _loadGeneration) return;
      if (_connections == null) {
        setState(() => _failed = true);
      } else {
        final l10n = context.l10n;
        OmiFeedback.error(context, l10n.connectAgentLoadFailed, actionLabel: l10n.tryAgain, onAction: _load);
      }
    }
  }

  Future<void> _openStart(ConnectAgentStart start) => switch (start) {
        ConnectAgentStart.chatGpt => _openChatGpt(),
        ConnectAgentStart.claude => _openClaude(),
        ConnectAgentStart.muse => _openMuse(),
        _ => _openAgent(KeyAgent.listed(start.agent!)),
      };

  void _track(AgentConnectOptionTappedOption option, {bool tapped = true}) {
    if (tapped) const TypedEvents().emit(AgentConnectOptionTapped(surface: widget.surface, option: option));
    if (option == AgentConnectOptionTappedOption.addAgent) return;
    // Preserve the single onboarding answer at the point an actual agent is chosen.
    if (widget.surface != AgentConnectOptionTappedSurface.onboarding || _recordedOnboardingChoice) return;
    _recordedOnboardingChoice = true;
    final tool = switch (option) {
      AgentConnectOptionTappedOption.chatgpt || AgentConnectOptionTappedOption.dot => AiTool.chatgpt,
      AgentConnectOptionTappedOption.claude || AgentConnectOptionTappedOption.duet => AiTool.claude,
      AgentConnectOptionTappedOption.custom || AgentConnectOptionTappedOption.addAgent => AiTool.other,
      _ => AiTool.personalAgents,
    };
    AgentCardGate.instance.saveAiTools({tool});
    const TypedEvents().emit(OnboardingAiToolsAnswered(
      chatgpt: tool == AiTool.chatgpt,
      claude: tool == AiTool.claude,
      codingAgents: false,
      personalAgents: tool == AiTool.personalAgents,
      other: tool == AiTool.other,
      none: false,
    ));
  }

  Future<void> _openChatGpt({AgentConnectOptionTappedOption option = AgentConnectOptionTappedOption.chatgpt}) async {
    _track(option);
    final connections = _connections;
    if (connections == null) return;
    if (connections.chatGptConnected && !connections.chatGptNeedsReconnect) {
      final disconnected = await routeToPage(context, ChatGptPage(service: _service, connections: connections));
      if (disconnected == true) {
        // The grants are gone whatever the reload says.
        if (mounted) setState(() => _connections = _connections?.withoutChatGpt());
        await _load();
      }
    } else {
      // A partial grant (needs reconnect) is still live: the sheet offers Disconnect for it.
      final disconnected = await showChatGptConnectSheet(context, service: _service, connections: connections);
      if (disconnected == true) {
        if (mounted) setState(() => _connections = _connections?.withoutChatGpt());
        await _load();
      }
    }
  }

  Future<void> _openClaude({AgentConnectOptionTappedOption option = AgentConnectOptionTappedOption.claude}) async {
    _track(option);
    final disconnected = await showClaudeConnectSheet(context, service: _service, connections: _connections);
    if (disconnected == true) {
      // The grants are gone whatever the reload says.
      if (mounted) setState(() => _connections = _connections?.withoutClaude());
      await _load();
    }
  }

  Future<void> _openMuse() async {
    _track(AgentConnectOptionTappedOption.muse);
    final disconnected = await showMuseConnectSheet(context, service: _service, connections: _connections);
    if (disconnected == true && mounted) setState(() => _connections = _connections?.withoutMuse());
    await _load();
  }

  /// Chooses who answers the pendant button. The card shows the choice at once; a save the server
  /// refuses puts the old one back and says so.
  Future<void> _pickPendantAgent() async {
    final connections = _connections;
    if (connections == null) return;
    final choice = await showPendantButtonPicker(
      context,
      connections: connections,
      sendTest: _service.testLeadAgent,
    );
    if (choice == null || !mounted) return;
    if (choice.setUpAgent) return OmiFeedback.info(context, context.l10n.pendantButtonSetUpHint);
    final current = _connections?.leadAgentKey?.id;
    if (choice.keyId == current) return;
    await applyOmiSetting<String?>(
      context,
      setting: 'pendant_button',
      previous: current,
      next: choice.keyId,
      show: (keyId) {
        if (mounted) setState(() => _connections = _connections?.withLeadAgent(keyId));
      },
      save: _saveLeadAgent,
    );
  }

  Future<bool> _saveLeadAgent(String? keyId) async {
    if (mounted) setState(() => _savingLeadAgent++);
    try {
      await _service.setLeadAgent(keyId);
      unawaited(_load());
      return true;
    } finally {
      if (mounted) setState(() => _savingLeadAgent--);
    }
  }

  Future<void> _openAgent(KeyAgent agent, {bool track = true}) async {
    _track(
      AgentConnectOptionTappedOption.values.firstWhere(
        (value) => value.wireName == agent.label,
        orElse: () => AgentConnectOptionTappedOption.custom,
      ),
      tapped: track,
    );
    final key = _connections?.keyFor(agent);
    var newLink = key == null;
    if (key != null) {
      final action = await showActiveAgentSheet(
        context,
        agent: agent,
        keyId: key.id,
        lastUsedAt: key.lastUsedAt,
        service: _service,
        voiceReady: isVoiceReady(key),
        keyPrefix: key.keyPrefix,
      );
      // The key is gone whatever the reload says.
      if (action == ActiveAgentAction.revoked && mounted) {
        setState(() => _connections = _connections?.withoutAgentKey(agent));
      }
      newLink = action == ActiveAgentAction.newLink;
    }
    if (newLink && mounted) {
      await showAgentKeySheet(
        context,
        agent: agent,
        service: _service,
        onDiscarded: () {
          if (mounted) _load();
        },
      );
    }
    // A sheet may have made or revoked a key, whichever way it closed.
    await _load();
  }

  /// Adds an agent that is not listed. A name that is ChatGPT, Claude, Muse or a listed agent opens
  /// that agent's own path, so a person who types "Muse" still gets Muse's sign-in.
  Future<void> _addAgent() async {
    _track(AgentConnectOptionTappedOption.addAgent);
    final connections = _connections;
    if (connections == null) return;
    final name = await showAddAgentSheet(
      context,
      takenNames: {
        for (final agent in connections.customAgents)
          if (!agent.isManual) agent.name.toLowerCase(),
      },
    );
    if (name == null || !mounted) return;
    switch (name.toLowerCase()) {
      case 'chatgpt':
        return _openChatGpt();
      case 'claude':
        return _openClaude();
      case 'muse':
        return _openMuse();
      case 'dot':
        return _openChatGpt(option: AgentConnectOptionTappedOption.dot);
      case 'duet':
        return _openClaude(option: AgentConnectOptionTappedOption.duet);
    }
    return _openAgent(KeyAgent.named(name), track: false);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final connections = _connections;
    return Scaffold(
      appBar: AppBar(leading: const OmiBackButton(), title: Text(l10n.connectAnAgent)),
      body: connections == null
          ? (_failed
              ? OmiErrorState(message: l10n.connectAgentLoadFailed, onRetry: _load, retryLabel: l10n.tryAgain)
              : const OmiLoadingState())
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(
                padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, OmiSpacing.xxl),
                children: [
                  if (_service.leadAgentEnabled) ...[
                    PendantButtonCard(
                      leadAgentKey: connections.leadAgentKey,
                      saving: _savingLeadAgent > 0,
                      onPick: _pickPendantAgent,
                    ),
                    const SizedBox(height: OmiSpacing.xl),
                  ],
                  OmiSettingsGroup(
                    header: l10n.connectAgentChatApps,
                    children: [
                      OmiSettingsRow(
                        key: const ValueKey('connect_agent_chatgpt'),
                        leading: AgentLogo(AgentLogos.chatGpt),
                        title: chatGptBrandName,
                        status: connections.chatGptNeedsReconnect
                            ? ConnectionStatusLabel(ConnectionStatus.reconnect, detail: l10n.chatGptNeedsReconnect)
                            : _status(connections.chatGptConnected),
                        trailing: connections.chatGptNeedsReconnect
                            ? _connectButton(_openChatGpt, label: l10n.reconnect)
                            : (connections.chatGptConnected ? null : _connectButton(_openChatGpt)),
                        onTap: _openChatGpt,
                      ),
                      OmiSettingsRow(
                        key: const ValueKey('connect_agent_claude'),
                        leading: AgentLogo(AgentLogos.claude),
                        title: claudeBrandName,
                        status: _status(connections.claudeConnected),
                        trailing: connections.claudeConnected ? null : _connectButton(_openClaude),
                        onTap: _openClaude,
                      ),
                      _viaRow(
                        key: 'connect_agent_dot',
                        logo: AgentLogos.chatGpt,
                        name: dotBrandName,
                        connected: connections.chatGptConnected && !connections.chatGptNeedsReconnect,
                        onTap: () => _openChatGpt(option: AgentConnectOptionTappedOption.dot),
                      ),
                      _viaRow(
                        key: 'connect_agent_duet',
                        logo: AgentLogos.claude,
                        name: duetBrandName,
                        connected: connections.claudeConnected,
                        onTap: () => _openClaude(option: AgentConnectOptionTappedOption.duet),
                      ),
                    ],
                  ),
                  const SizedBox(height: OmiSpacing.xl),
                  OmiSettingsGroup(
                    header: l10n.connectAgentAgents,
                    children: [
                      OmiSettingsRow(
                        key: const ValueKey('connect_agent_muse'),
                        leading: AgentLogo(AgentLogos.muse),
                        title: museBrandName,
                        status: _status(connections.museConnected),
                        trailing: connections.museConnected ? null : _connectButton(_openMuse),
                        onTap: _openMuse,
                      ),
                      for (final agent in ComputerAgent.values) _agentRow(context, KeyAgent.listed(agent), connections),
                    ],
                  ),
                  const SizedBox(height: OmiSpacing.xl),
                  OmiSettingsGroup(
                    header: l10n.connectAgentYourAgents,
                    children: [
                      for (final agent in connections.customAgents) _agentRow(context, agent, connections),
                      OmiSettingsRow(
                        key: const ValueKey('connect_agent_add'),
                        leading: const AgentLogo(null, icon: Icons.add),
                        title: l10n.connectAgentAdd,
                        onTap: _addAgent,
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

  Widget _status(bool connected) =>
      ConnectionStatusLabel(connected ? ConnectionStatus.connected : ConnectionStatus.notConnected);

  /// An agent that reaches Omi through another app's connection (Dot through ChatGPT, Duet through
  /// Claude). Tapping it opens that app's path.
  Widget _viaRow({
    required String key,
    required String logo,
    required String name,
    required bool connected,
    required VoidCallback onTap,
  }) {
    return OmiSettingsRow(
      key: ValueKey(key),
      leading: AgentLogo(logo),
      title: name,
      status: _status(connected),
      trailing: connected ? null : _connectButton(onTap),
      onTap: onTap,
    );
  }

  Widget _agentRow(BuildContext context, KeyAgent agent, AgentConnections connections) {
    final key = connections.keyFor(agent);
    // Two keys made elsewhere may share a name, so their rows are told apart by key.
    final id =
        agent.isManual ? 'manual_${agent.manualKeyId}' : agent.listed?.name ?? 'custom_${agent.name.toLowerCase()}';
    return OmiSettingsRow(
      key: ValueKey('connect_agent_$id'),
      leading: AgentLogo.forAgent(agent),
      title: agent.name,
      status: ConnectionStatusLabel(
        key?.lastUsedAt == null ? ConnectionStatus.notConnected : ConnectionStatus.connected,
        detail: agentRowSubtitle(context, agent, connections, leadAgentEnabled: _service.leadAgentEnabled),
      ),
      trailing: key == null ? _connectButton(() => _openAgent(agent)) : null,
      onTap: () => _openAgent(agent),
    );
  }

  Widget _connectButton(VoidCallback onPressed, {String? label}) =>
      OmiButton(label: label ?? context.l10n.connect, size: OmiButtonSize.compact, onPressed: onPressed);
}
