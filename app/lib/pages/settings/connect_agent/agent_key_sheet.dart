import 'package:flutter/material.dart';

import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/pages/settings/connect_agent/agents_controller.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

/// Connects an agent that runs on its own computer. The sheet previews the prompt; the key and its
/// one-time link are made only on Copy Prompt, so opening and closing the sheet creates nothing. It
/// closes with `true` once the agent works with that key.
///
/// A key made here never revokes another: the agent's older key keeps working until the agent has
/// used the new one, and the list then retires it ([AgentConnectService.load]).
///
/// Muse reads Omi through a sign-in and needs its key for the pendant button only, so its sheet also
/// lists the steps of that sign-in until it is done.
Future<bool?> showAgentKeySheet(BuildContext context, AgentsController agents, KeyAgent agent) {
  return showOmiSheet<bool>(context: context, builder: (context) => AgentKeySheet(agents: agents, agent: agent));
}

class AgentKeySheet extends StatefulWidget {
  const AgentKeySheet({super.key, required this.agents, required this.agent});

  final AgentsController agents;
  final KeyAgent agent;

  @override
  State<AgentKeySheet> createState() => _AgentKeySheetState();
}

class _AgentKeySheetState extends State<AgentKeySheet> with ClosesWhenSetUp {
  PreparedAgentPrompt? _prepared;
  bool _working = false;
  bool _keyCopied = false;

  /// Keys made here, by id. Any of them may be the one the agent takes.
  final _made = <String>{};

  /// Whether Muse had signed in when the sheet opened. Its prompt does not change while it is on screen.
  late final bool _signedIn = _isMuse && agents.connections?.linkOf(KeyAgent.muse) == AgentLink.connected;

  @override
  AgentsController get agents => widget.agents;

  bool get _isMuse => widget.agent == KeyAgent.muse;

  @override
  bool isSetUp(AgentConnections connections) => connections.keys.any((key) =>
      _made.contains(key.id) && key.lastUsedAt != null && (isVoiceReady(key) || !widget.agent.supportsLeadAgent));

  /// First tap makes the key and link and copies; later taps copy the same prompt again.
  Future<void> _copy() async {
    final prepared = _prepared;
    if (prepared != null) {
      await OmiClipboard.copy(context, prepared.prompt, what: context.l10n.prompt);
      return;
    }
    await _makeAndCopy();
  }

  /// A fresh link for an agent whose last link expired or was opened already. The key behind the
  /// previous link stays until the agent uses a newer one.
  Future<void> _newLink() => _makeAndCopy();

  AgentKeyCreatedAgent get _eventAgent => AgentKeyCreatedAgent.values.firstWhere(
        (value) => value.wireName == widget.agent.label,
        orElse: () => AgentKeyCreatedAgent.custom,
      );

  /// For an agent that keeps secrets only in a vault the person fills in and cannot open a link:
  /// makes a key and copies the secret itself, after saying where it may go.
  Future<void> _copyKeyInstead() async {
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.connectAgentCopyKeyQuestion,
      message: l10n.connectAgentCopyKeyMessage(widget.agent.name),
      confirmLabel: l10n.connectAgentCopyKey,
    );
    if (!confirmed || !mounted) return;
    setState(() => _working = true);
    try {
      final created = await agents.service.createRawKey(widget.agent);
      if (!mounted) {
        // Closed before the key arrived: its secret was never copied, so the key must not linger.
        await _discard(created.id);
        return;
      }
      const TypedEvents().emit(AgentKeyCreated(agent: _eventAgent, method: AgentKeyCreatedMethod.key));
      await OmiClipboard.copy(context, created.key, what: l10n.connectAgentKeyWhat);
      _expect(created.id);
      if (mounted) {
        setState(() {
          _working = false;
          _keyCopied = true;
        });
      }
    } catch (_) {
      if (!mounted) return;
      setState(() => _working = false);
      OmiFeedback.error(context, l10n.connectAgentPrepareFailed);
    }
  }

  /// The agent runs the prompt on its own computer, so the list has to be asked whether it worked.
  void _expect(String keyId) {
    _made.add(keyId);
    agents.expectChange();
  }

  /// Revokes a key nobody received, best effort, and lets the list behind the closed sheet catch up.
  Future<void> _discard(String keyId) async {
    try {
      await agents.service.revokeKey(keyId);
      await agents.load();
    } catch (error) {
      Logger.debug('Revoking an unused agent key failed: ${error.runtimeType}');
    }
  }

  Future<void> _makeAndCopy() async {
    final l10n = context.l10n;
    setState(() => _working = true);
    try {
      final prepared = await agents.service.preparePrompt(widget.agent, signedIn: _signedIn);
      const TypedEvents().emit(AgentKeyCreated(agent: _eventAgent, method: AgentKeyCreatedMethod.prompt));
      if (!mounted) {
        // Closed while the link was being made: nobody received it, so its key must not linger.
        await _discard(prepared.keyId);
        return;
      }
      setState(() {
        _prepared = prepared;
        _working = false;
      });
      await OmiClipboard.copy(context, prepared.prompt, what: l10n.prompt);
      _expect(prepared.keyId);
    } catch (_) {
      if (!mounted) {
        // Closed while the link was being made and the link then failed: preparePrompt already
        // deleted the key it made, but the list behind the sheet reloaded while that key existed
        // and would keep showing it as waiting for the agent.
        await agents.load();
        return;
      }
      setState(() => _working = false);
      OmiFeedback.error(context, l10n.connectAgentPrepareFailed, actionLabel: l10n.tryAgain, onAction: _copy);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final agent = widget.agent;
    final name = agent.name;
    final prepared = _prepared;
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const SizedBox(height: OmiSpacing.sm),
          Row(
            children: [
              AgentLogo.forAgent(agent, size: 48),
              const SizedBox(width: OmiSpacing.md),
              Expanded(
                child: Text(l10n.connectAgentNamed(name), style: OmiType.title3),
              ),
            ],
          ),
          const SizedBox(height: OmiSpacing.lg),
          if (_isMuse && !_signedIn) ...[
            AgentSetupStep(number: 1, title: l10n.connectMuseStepPrompt),
            const SizedBox(height: OmiSpacing.md),
            AgentSetupStep(number: 2, title: l10n.connectMuseStepClientId, detail: museClientId),
            const SizedBox(height: OmiSpacing.md),
            AgentSetupStep(number: 3, title: l10n.connectMuseStepApprove),
            const SizedBox(height: OmiSpacing.lg),
          ],
          if (prepared != null) ...[
            Container(
              padding: const EdgeInsets.all(OmiSpacing.md),
              decoration: BoxDecoration(color: OmiColors.successSurface, borderRadius: OmiRadius.mdAll),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Icon(Icons.lock_outline, size: 20, color: OmiColors.success),
                  const SizedBox(width: OmiSpacing.md),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          l10n.connectAgentKeyCreated(agent.keyName),
                          style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600),
                        ),
                        const SizedBox(height: 2),
                        Text(l10n.connectAgentLinkOnce, style: OmiType.footnote),
                      ],
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: OmiSpacing.md),
          ],
          OmiSectionHeader(l10n.prompt),
          AgentPromptPreview(
            prompt: prepared?.prompt ?? agents.service.previewPrompt(agent, signedIn: _signedIn),
            maxHeight: _isMuse ? 160 : 220,
          ),
          const SizedBox(height: OmiSpacing.lg),
          OmiButton(
            key: const ValueKey('agent_key_copy_prompt'),
            label: l10n.copyPrompt,
            icon: Icons.copy,
            expand: true,
            isLoading: _working,
            onPressed: _working ? null : _copy,
          ),
          if (prepared != null) ...[
            const SizedBox(height: OmiSpacing.xs),
            OmiButton.tertiary(
              key: const ValueKey('agent_key_new_link'),
              label: l10n.connectAgentNewLinkShort,
              expand: true,
              onPressed: _working ? null : _newLink,
            ),
          ],
          const SizedBox(height: OmiSpacing.xs),
          if (_isMuse && !_signedIn)
            OmiButton.secondary(
              key: const ValueKey('connect_muse_copy_client_id'),
              label: l10n.connectMuseCopyClientId,
              expand: true,
              onPressed: () => OmiClipboard.copy(context, museClientId, what: l10n.connectMuseClientIdWhat),
            )
          else
            OmiButton.tertiary(
              key: const ValueKey('agent_key_copy_key'),
              label: l10n.connectAgentCopyKey,
              expand: true,
              onPressed: _working ? null : _copyKeyInstead,
            ),
          if (_keyCopied)
            Text(
              l10n.connectAgentKeyCopiedNote,
              key: const ValueKey('agent_key_copy_key_note'),
              style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
              textAlign: TextAlign.center,
            ),
          const SizedBox(height: OmiSpacing.md),
        ],
      ),
    );
  }
}

/// Lets an agent that is connected take the pendant button: the person pastes one more prompt to it. Closes with
/// `true` once the agent takes it.
Future<bool?> showVoiceSetupSheet(BuildContext context, AgentsController agents, KeyAgent agent) {
  return showOmiSheet<bool>(context: context, builder: (context) => VoiceSetupSheet(agents: agents, agent: agent));
}

class VoiceSetupSheet extends StatefulWidget {
  const VoiceSetupSheet({super.key, required this.agents, required this.agent});

  final AgentsController agents;
  final KeyAgent agent;

  @override
  State<VoiceSetupSheet> createState() => _VoiceSetupSheetState();
}

class _VoiceSetupSheetState extends State<VoiceSetupSheet> with ClosesWhenSetUp {
  @override
  AgentsController get agents => widget.agents;

  @override
  bool isSetUp(AgentConnections connections) => connections.takesButton(widget.agent);

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final agent = widget.agent;
    final McpApiKey? key = agents.connections?.keyFor(agent);
    final prompt = agents.service.voiceSetupPrompt(agent, keyPrefix: key?.keyPrefix);
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          AgentSetupHeader(agent: agent, title: l10n.pendantButtonPressOnce(agent.name)),
          Text(
            l10n.leadAgentNeedsSetup(agent.name),
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
          ),
          const SizedBox(height: OmiSpacing.md),
          AgentPromptPreview(prompt: prompt, maxHeight: 160),
          const SizedBox(height: OmiSpacing.lg),
          OmiButton(
            key: const ValueKey('lead_agent_copy_setup'),
            label: l10n.leadAgentCopySetupPrompt,
            icon: Icons.copy,
            expand: true,
            onPressed: () async {
              await OmiClipboard.copy(context, prompt, what: l10n.prompt);
              agents.expectChange();
            },
          ),
          const SizedBox(height: OmiSpacing.md),
        ],
      ),
    );
  }
}
