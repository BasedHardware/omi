// The one-time Home page that invites someone to use Omi from ChatGPT, Claude or another agent,
// shown after their first day (ConnectAiPrompt decides when). Each row opens the same connect sheet
// Settings › Connect an Agent uses.

import 'package:flutter/material.dart';

import 'package:omi/pages/settings/connect_agent/agent_key_sheet.dart';
import 'package:omi/pages/settings/connect_agent/chatgpt_connect_sheet.dart';
import 'package:omi/pages/settings/connect_agent/claude_connect_sheet.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/connect_agent/settings_gear_hint.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// How the Connect AI prompt closed.
enum ConnectAiPromptOutcome {
  /// Something got connected and the person tapped Done.
  connected('connected'),

  /// "I Don't Use AI Tools".
  noAiTools('no_ai_tools'),

  /// The close X or system back, with nothing connected.
  dismissed('dismissed');

  const ConnectAiPromptOutcome(this.wireName);

  final String wireName;
}

typedef ConnectAiPromptTrack = void Function(String event, Map<String, dynamic> properties);

void _platformTrack(String event, Map<String, dynamic> properties) =>
    PlatformManager.instance.analytics.track(event, properties: properties);

/// "Bring Omi into the AI you already use": the one-time page Home shows after the first day
/// ([ConnectAiPrompt] decides when). One page for someone who does not use AI tools; each row opens
/// the same connect sheet Settings › Connect an Agent uses, and nothing is created until the person
/// taps inside one. Closing it with the X says where to find it again.
class ConnectAiPromptPage extends StatefulWidget {
  const ConnectAiPromptPage({super.key, this.service, this.track = _platformTrack});

  /// Test seam; production uses the live API.
  final AgentConnectService? service;
  final ConnectAiPromptTrack track;

  /// Shows the page full screen over [context]. When it was closed with the X (nothing connected,
  /// and not "I Don't Use AI Tools"), points at the Settings gear behind [settingsAnchor], where the
  /// same connections live; without a gear on screen it says so in a notice instead.
  static Future<ConnectAiPromptOutcome> present(
    BuildContext context, {
    AgentConnectService? service,
    ConnectAiPromptTrack track = _platformTrack,
    GlobalKey? settingsAnchor,
  }) async {
    track('Connect AI Prompt Shown', const {});
    final outcome = await Navigator.of(context).push<ConnectAiPromptOutcome>(
          omiPageRoute(
            fullscreenDialog: true,
            builder: (_) => ConnectAiPromptPage(service: service, track: track),
          ),
        ) ??
        ConnectAiPromptOutcome.dismissed;
    if (outcome == ConnectAiPromptOutcome.dismissed && context.mounted) {
      final l10n = context.l10n;
      final pointed = settingsAnchor != null &&
          await showSettingsGearHint(context, anchorKey: settingsAnchor, message: l10n.connectAiPromptGearHint);
      if (!pointed && context.mounted) {
        OmiFeedback.info(context, l10n.connectAiPromptSettingsHint(l10n.connectAnAgent));
      }
    }
    return outcome;
  }

  @override
  State<ConnectAiPromptPage> createState() => _ConnectAiPromptPageState();
}

class _ConnectAiPromptPageState extends State<ConnectAiPromptPage> with WidgetsBindingObserver {
  late final AgentConnectService _service = widget.service ?? AgentConnectService();

  /// Home only offers this page when nothing is connected, so it starts empty and catches up.
  AgentConnections _connections = const AgentConnections(chatGptGrantIds: [], agentKeys: {});
  int _loadGeneration = 0;

  /// The headline scrolls away; past it, the bar shows the page's name, as Settings does.
  final ScrollController _scroll = ScrollController();
  bool _headlineScrolledAway = false;
  bool _closed = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _scroll.addListener(_onScroll);
    _load();
  }

  void _onScroll() {
    final away = _scroll.hasClients && _scroll.offset > 56;
    if (away != _headlineScrolledAway) setState(() => _headlineScrolledAway = away);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _scroll.dispose();
    super.dispose();
  }

  /// ChatGPT and Claude are approved in their own apps; coming back is when they show as connected.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _load();
  }

  Future<void> _load() async {
    final generation = ++_loadGeneration;
    try {
      final connections = await _service.load();
      if (!mounted || generation != _loadGeneration) return;
      setState(() => _connections = connections);
    } catch (_) {
      // The rows still work on the last known state; say the refresh failed, as Settings does.
      if (!mounted || generation != _loadGeneration) return;
      final l10n = context.l10n;
      OmiFeedback.error(context, l10n.connectAgentLoadFailed, actionLabel: l10n.tryAgain, onAction: _load);
    }
  }

  /// Any agent holds a key made here or earlier (waiting or in use).
  bool get _agentConnected => _connections.agentKeys.isNotEmpty;

  bool get _anyConnected => _connections.chatGptConnected || _connections.claudeConnected || _agentConnected;

  void _close(ConnectAiPromptOutcome outcome) {
    if (_closed) return;
    _closed = true;
    widget.track('Connect AI Prompt Closed', {
      'outcome': outcome.wireName,
      'chatgpt': _connections.chatGptConnected,
      'claude': _connections.claudeConnected,
      'agent': _agentConnected,
      'agents': [for (final agent in _connections.agentKeys.keys) agent.name],
    });
    Navigator.of(context).pop(outcome);
  }

  /// The X (or system back): with something connected it closes like Done, so no Settings hint.
  ConnectAiPromptOutcome get _xOutcome =>
      _anyConnected ? ConnectAiPromptOutcome.connected : ConnectAiPromptOutcome.dismissed;

  void _tapped(String option, {ComputerAgent? agent}) =>
      widget.track('Connect AI Prompt Option Tapped', {'option': option, if (agent != null) 'agent': agent.name});

  Future<void> _openChatGpt() async {
    _tapped('chatgpt');
    final disconnected = await showChatGptConnectSheet(context, service: _service, connections: _connections);
    if (disconnected == true && mounted) setState(() => _connections = _connections.withoutChatGpt());
    await _load();
  }

  Future<void> _openClaude() async {
    _tapped('claude');
    final disconnected = await showClaudeConnectSheet(context, service: _service, connections: _connections);
    if (disconnected == true && mounted) setState(() => _connections = _connections.withoutClaude());
    await _load();
  }

  Future<void> _openAgent(ComputerAgent agent) async {
    _tapped('agent', agent: agent);
    final key = _connections.agentKeys[agent];
    if (key == null) {
      await showAgentKeySheet(context, agent: agent, service: _service, onDiscarded: () {
        if (mounted) _load();
      });
    } else {
      final revoked = await showActiveAgentSheet(
        context,
        agent: agent,
        keyId: key.id,
        lastUsedAt: key.lastUsedAt,
        service: _service,
      );
      if (revoked == true && mounted) setState(() => _connections = _connections.withoutAgentKey(agent));
    }
    // A sheet may have made or revoked a key, whichever way it closed.
    await _load();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final connections = _connections;
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _close(_xOutcome);
      },
      child: Scaffold(
        appBar: AppBar(
          automaticallyImplyLeading: false,
          title: AnimatedOpacity(
            opacity: _headlineScrolledAway ? 1 : 0,
            duration: OmiMotion.of(context).quick,
            child: Text(l10n.connectAnAgent),
          ),
          actions: [
            OmiCloseButton(
              key: const ValueKey('connect_ai_prompt_close'),
              onPressed: () => _close(_xOutcome),
            ),
          ],
        ),
        body: SafeArea(
          top: false,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Expanded(
                child: ListView(
                  controller: _scroll,
                  padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, OmiSpacing.sm, OmiSpacing.lg, OmiSpacing.xl),
                  children: [
                    Semantics(
                      header: true,
                      child: Text(l10n.connectAiPromptTitle, style: OmiType.title1),
                    ),
                    const SizedBox(height: OmiSpacing.sm),
                    Text(
                      l10n.connectAiPromptSubtitle,
                      style: OmiType.callout.copyWith(color: OmiColors.textSecondary),
                    ),
                    const SizedBox(height: OmiSpacing.xl),
                    OmiSettingsGroup(
                      children: [
                        _row(
                          key: 'connect_ai_prompt_chatgpt',
                          logo: AgentLogos.chatGpt,
                          title: chatGptBrandName,
                          detail: l10n.connectAiPromptChatGptDetail,
                          connected: connections.chatGptConnected && !connections.chatGptNeedsReconnect,
                          onTap: _openChatGpt,
                        ),
                        _row(
                          key: 'connect_ai_prompt_claude',
                          logo: AgentLogos.claude,
                          title: claudeBrandName,
                          detail: l10n.connectAiPromptClaudeDetail,
                          connected: connections.claudeConnected,
                          onTap: _openClaude,
                        ),
                      ],
                    ),
                    const SizedBox(height: OmiSpacing.xl),
                    OmiSettingsGroup(
                      header: l10n.connectAgentComputerAgents,
                      headerSubtitle: l10n.connectAgentComputerAgentsSubtitle,
                      children: [
                        for (final agent in ComputerAgent.values)
                          _row(
                            key: 'connect_ai_prompt_agent_${agent.name}',
                            logo: AgentLogos.forAgent(agent),
                            title: agent.brandName ?? l10n.connectAgentOtherAgent,
                            detail: agentRowSubtitle(context, agent, connections),
                            // Connected once the agent has used its key; until then the row says
                            // it is waiting.
                            connected: connections.agentKeys[agent]?.lastUsedAt != null,
                            onTap: () => _openAgent(agent),
                          ),
                      ],
                    ),
                  ],
                ),
              ),
              Padding(
                padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, 0, OmiSpacing.lg, OmiSpacing.md),
                child: _anyConnected
                    ? OmiButton(
                        key: const ValueKey('connect_ai_prompt_done'),
                        label: l10n.done,
                        expand: true,
                        onPressed: () => _close(ConnectAiPromptOutcome.connected),
                      )
                    : OmiButton.tertiary(
                        key: const ValueKey('connect_ai_prompt_no_ai_tools'),
                        label: l10n.connectAiPromptNoAiTools,
                        expand: true,
                        onPressed: () => _close(ConnectAiPromptOutcome.noAiTools),
                      ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _row({
    required String key,
    required String? logo,
    required String title,
    required String? detail,
    required bool connected,
    required VoidCallback onTap,
  }) {
    return OmiSettingsRow(
      key: ValueKey(key),
      leading: AgentLogo(logo, size: 40),
      title: title,
      subtitle: connected ? context.l10n.connected : detail,
      trailing: connected ? Icon(Icons.check_circle, color: OmiColors.success, size: 22) : null,
      showChevron: !connected,
      onTap: onTap,
    );
  }
}
