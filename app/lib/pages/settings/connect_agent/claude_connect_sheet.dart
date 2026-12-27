import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:url_launcher/url_launcher.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/schema/lead_agent.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/connect_agent/agents_controller.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/mcp_config.dart';

/// Connects Claude in two stages. First Omi as a custom connector, because Claude has no one-tap listing for
/// Omi: one button copies the server link and opens Claude's form, and Claude sends the person through Omi's
/// sign-in. Then a routine that Omi can start when the pendant button is pressed: Claude shows its token and
/// address once it is made, and the person copies both back here.
///
/// The sheet closes with `true` once Claude takes the button.
Future<bool?> showClaudeConnectSheet(BuildContext context, AgentsController agents) {
  return showOmiSheet<bool>(context: context, builder: (context) => ClaudeConnectSheet(agents: agents));
}

class ClaudeConnectSheet extends StatefulWidget {
  const ClaudeConnectSheet({super.key, required this.agents});

  final AgentsController agents;

  @override
  State<ClaudeConnectSheet> createState() => _ClaudeConnectSheetState();
}

class _ClaudeConnectSheetState extends State<ClaudeConnectSheet> with ClosesWhenSetUp {
  /// Everything pasted so far: Claude shows the token and the address in two places, and a phone copies one
  /// thing at a time. The server finds both in it.
  final _pasted = <String>[];
  bool _hasToken = false;
  bool _openedRoutine = false;
  bool _saving = false;
  String? _problem;

  @override
  AgentsController get agents => widget.agents;

  @override
  bool isSetUp(AgentConnections connections) => connections.takesButton(HostedAgent.claude);

  bool get _connected => agents.connections?.linkOf(HostedAgent.claude) == AgentLink.connected;

  /// Copies the server URL first, so it is on the clipboard whether or not Claude opens.
  Future<void> _openConnector() async {
    await OmiClipboard.copy(context, agents.service.mcpServerUrl, what: context.l10n.serverUrl);
    await _launch(claudeConnectorUrl);
  }

  /// Copies what the routine should do, then opens Claude's form for it. The form takes nothing from its link.
  Future<void> _openRoutine() async {
    final l10n = context.l10n;
    final ButtonAgentSetup setup;
    try {
      setup = await agents.service.buttonSetup(HostedAgent.claude);
    } catch (error) {
      Logger.debug('Loading the Claude setup failed: ${error.runtimeType}');
      if (!mounted) return;
      OmiFeedback.error(context, l10n.connectAgentActionFailed, actionLabel: l10n.tryAgain, onAction: _openRoutine);
      return;
    }
    if (!mounted) return;
    await OmiClipboard.copy(context, setup.message);
    if (await _launch(Uri.parse(setup.url)) && mounted) setState(() => _openedRoutine = true);
  }

  Future<bool> _launch(Uri url) async {
    final opened = await launchUrl(url, mode: LaunchMode.externalApplication);
    if (!opened && mounted) OmiFeedback.error(context, context.l10n.chatAppsCouldNotOpen(claudeBrandName));
    if (opened) agents.expectChange();
    return opened;
  }

  Future<void> _paste() async {
    final l10n = context.l10n;
    final text = (await Clipboard.getData(Clipboard.kTextPlain))?.text?.trim() ?? '';
    if (!mounted) return;
    if (text.isEmpty) return setState(() => _problem = l10n.connectClaudePasteEmpty);
    if (!_pasted.contains(text)) _pasted.add(text);
    setState(() {
      _saving = true;
      _problem = null;
    });
    try {
      await agents.service.connectClaudeRoutine(_pasted.join('\n'));
      await agents.load();
    } on ButtonAgentException catch (error) {
      if (!mounted) return;
      setState(() {
        final onlyAddressLeft = error.reason == 'routine_id_missing';
        // With the token just in, the next step says what is left.
        _problem = onlyAddressLeft && !_hasToken ? null : _problemFor(error.reason, l10n);
        _hasToken = _hasToken || onlyAddressLeft;
        // Claude refused this pair, so the next one starts clean.
        if (error.reason == 'routine_rejected') {
          _pasted.clear();
          _hasToken = false;
        }
      });
    } catch (error) {
      Logger.debug('Saving the Claude routine failed: ${error.runtimeType}');
      if (mounted) setState(() => _problem = l10n.connectAgentActionFailed);
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  String _problemFor(String? reason, AppLocalizations l10n) => switch (reason) {
        'routine_token_missing' => l10n.connectClaudeTokenMissing,
        'routine_id_missing' => l10n.connectClaudeLinkMissing,
        'routine_rejected' => l10n.connectClaudeRejected,
        _ => l10n.connectAgentActionFailed,
      };

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          AgentSetupHeader(agent: HostedAgent.claude, title: l10n.connectClaudeTitle),
          ..._connected ? _routine(l10n) : _connector(l10n),
          const SizedBox(height: OmiSpacing.md),
        ],
      ),
    );
  }

  List<Widget> _connector(AppLocalizations l10n) => [
        AgentSetupStep(number: 1, title: l10n.connectClaudeStepCopy, detail: agents.service.mcpServerUrl),
        const SizedBox(height: OmiSpacing.md),
        AgentSetupStep(number: 2, title: l10n.connectClaudeStepAdd),
        const SizedBox(height: OmiSpacing.md),
        AgentSetupStep(number: 3, title: l10n.connectClaudeStepApprove),
        const SizedBox(height: OmiSpacing.lg),
        Text(
          l10n.connectClaudeClientIdHint(kMcpOAuthClientId),
          style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
        ),
        const SizedBox(height: OmiSpacing.lg),
        OmiButton(
          key: const ValueKey('connect_claude_open'),
          label: l10n.connectClaudeOpen,
          expand: true,
          onPressed: _openConnector,
        ),
      ];

  List<Widget> _routine(AppLocalizations l10n) {
    final open = OmiButton(
      key: const ValueKey('connect_claude_open_routine'),
      label: l10n.chatAppsOpenApp(claudeBrandName),
      variant: _openedRoutine ? OmiButtonVariant.secondary : OmiButtonVariant.primary,
      expand: true,
      onPressed: _saving ? null : _openRoutine,
    );
    final paste = OmiButton(
      key: const ValueKey('connect_claude_paste'),
      label: l10n.paste,
      variant: _openedRoutine ? OmiButtonVariant.primary : OmiButtonVariant.secondary,
      expand: true,
      isLoading: _saving,
      onPressed: _saving ? null : _paste,
    );
    return [
      AgentSetupStep(number: 1, title: l10n.connectClaudeStepRoutine, done: _hasToken),
      const SizedBox(height: OmiSpacing.md),
      AgentSetupStep(number: 2, title: l10n.connectClaudeStepApi, done: _hasToken),
      const SizedBox(height: OmiSpacing.md),
      AgentSetupStep(number: 3, title: l10n.connectClaudeStepToken, done: _hasToken),
      const SizedBox(height: OmiSpacing.md),
      AgentSetupStep(number: 4, title: l10n.connectClaudeStepLink),
      if (_problem case final problem?) ...[
        const SizedBox(height: OmiSpacing.md),
        Semantics(
          liveRegion: true,
          child: Text(problem, style: OmiType.footnote.copyWith(color: OmiColors.danger)),
        ),
      ],
      const SizedBox(height: OmiSpacing.xl),
      ..._openedRoutine
          ? [paste, const SizedBox(height: OmiSpacing.xs), open]
          : [open, const SizedBox(height: OmiSpacing.xs), paste],
    ];
  }
}
