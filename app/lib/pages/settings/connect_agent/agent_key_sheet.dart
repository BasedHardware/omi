import 'package:flutter/material.dart';

import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Connects an agent that runs on its own computer. The sheet previews the prompt; the key and its
/// one-time link are made only on Copy Prompt, so opening and closing the sheet creates nothing.
///
/// A key made here never revokes another: the agent's older key keeps working until the agent has
/// used the new one, and the list then retires it ([AgentConnectService.load]).
Future<void> showAgentKeySheet(
  BuildContext context, {
  required KeyAgent agent,
  required AgentConnectService service,
  VoidCallback? onDiscarded,
}) {
  return showOmiSheet<void>(
    context: context,
    builder: (context) => AgentKeySheet(agent: agent, service: service, onDiscarded: onDiscarded),
  );
}

class AgentKeySheet extends StatefulWidget {
  const AgentKeySheet({super.key, required this.agent, required this.service, this.onDiscarded});

  final KeyAgent agent;
  final AgentConnectService service;

  /// Called after a key made for a sheet that has since closed is revoked, so the list catches up.
  final VoidCallback? onDiscarded;

  @override
  State<AgentKeySheet> createState() => _AgentKeySheetState();
}

class _AgentKeySheetState extends State<AgentKeySheet> {
  PreparedAgentPrompt? _prepared;
  bool _working = false;
  bool _keyCopied = false;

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
      final created = await widget.service.createRawKey(widget.agent);
      if (!mounted) {
        // Closed before the key arrived: its secret was never copied, so the key must not linger.
        final onDiscarded = widget.onDiscarded;
        widget.service.revokeKey(created.id).then((_) => onDiscarded?.call(), onError: (_) {});
        return;
      }
      const TypedEvents().emit(AgentKeyCreated(agent: _eventAgent, method: AgentKeyCreatedMethod.key));
      await OmiClipboard.copy(context, created.key, what: l10n.connectAgentKeyWhat);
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

  Future<void> _makeAndCopy() async {
    final l10n = context.l10n;
    setState(() => _working = true);
    try {
      final prepared = await widget.service.preparePrompt(widget.agent);
      const TypedEvents().emit(AgentKeyCreated(agent: _eventAgent, method: AgentKeyCreatedMethod.prompt));
      if (!mounted) {
        // Closed while the link was being made: nobody received it, so its key must not linger.
        final onDiscarded = widget.onDiscarded;
        widget.service.revokeKey(prepared.keyId).then((_) => onDiscarded?.call(), onError: (_) {});
        return;
      }
      setState(() {
        _prepared = prepared;
        _working = false;
      });
      await OmiClipboard.copy(context, prepared.prompt, what: l10n.prompt);
    } catch (_) {
      if (!mounted) {
        // Closed while the link was being made and the link then failed: preparePrompt already
        // deleted the key it made, but the list behind the sheet reloaded while that key existed
        // and would keep showing it as waiting for the agent.
        widget.onDiscarded?.call();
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
          AgentPromptPreview(prompt: prepared?.prompt ?? widget.service.previewPrompt(agent)),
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

/// What the person chose on an agent's sheet.
enum ActiveAgentAction { revoked, newLink }

/// An agent that already holds a key: when it was last used, a new link, and Revoke. A key made
/// outside Connect an Agent gets no new link, which would make a second agent under its name.
Future<ActiveAgentAction?> showActiveAgentSheet(
  BuildContext context, {
  required KeyAgent agent,
  required String keyId,
  required DateTime? lastUsedAt,
  required AgentConnectService service,
  bool voiceReady = false,
  String? keyPrefix,
}) {
  return showOmiSheet<ActiveAgentAction>(
    context: context,
    builder: (context) => ActiveAgentSheet(
      agent: agent,
      keyId: keyId,
      lastUsedAt: lastUsedAt,
      service: service,
      voiceReady: voiceReady,
      keyPrefix: keyPrefix,
    ),
  );
}

class ActiveAgentSheet extends StatefulWidget {
  const ActiveAgentSheet({
    super.key,
    required this.agent,
    required this.keyId,
    required this.lastUsedAt,
    required this.service,
    this.voiceReady = false,
    this.keyPrefix,
  });

  final KeyAgent agent;
  final String keyId;
  final DateTime? lastUsedAt;
  final AgentConnectService service;

  /// Whether the agent has set up a way to receive pendant voice questions.
  final bool voiceReady;

  /// The shown part of the key.
  final String? keyPrefix;

  @override
  State<ActiveAgentSheet> createState() => _ActiveAgentSheetState();
}

class _ActiveAgentSheetState extends State<ActiveAgentSheet> {
  bool _revoking = false;

  String get _name => widget.agent.name;

  Future<void> _revoke() async {
    final l10n = context.l10n;
    final confirmed = await showOmiConfirm(
      context,
      title: l10n.revokeAgentKeyQuestion(_name),
      message: l10n.revokeAgentKeyMessage(_name),
      confirmLabel: l10n.revoke,
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    setState(() => _revoking = true);
    try {
      await widget.service.revokeAgent(widget.agent, shownKeyId: widget.keyId);
      if (mounted) Navigator.of(context).pop(ActiveAgentAction.revoked);
    } catch (_) {
      if (!mounted) return;
      setState(() => _revoking = false);
      OmiFeedback.error(context, l10n.connectAgentActionFailed, actionLabel: l10n.tryAgain, onAction: _revoke);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final lastUsed = widget.lastUsedAt;
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const SizedBox(height: OmiSpacing.sm),
          Row(
            children: [
              AgentLogo.forAgent(widget.agent, size: 48),
              const SizedBox(width: OmiSpacing.md),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      lastUsed == null ? l10n.connectAgentWaitingTitle(_name) : l10n.connectAgentActiveTitle(_name),
                      style: OmiType.title3,
                    ),
                    const SizedBox(height: 2),
                    Text(
                      lastUsed == null
                          ? l10n.connectAgentWaitingToConnect
                          : l10n.connectAgentLastUsed(OmiDateFormat.of(context).timestamp(lastUsed.toLocal())),
                      style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: OmiSpacing.xl),
          // An agent that has not used its key yet has nothing to receive voice with. Which agent
          // answers the pendant is chosen on the page, in the Pendant Button card.
          if (widget.service.leadAgentEnabled &&
              widget.agent.supportsLeadAgent &&
              !widget.voiceReady &&
              (lastUsed != null || widget.agent.isManual)) ...[
            Text(
              l10n.leadAgentNeedsSetup(_name),
              style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
            ),
            const SizedBox(height: OmiSpacing.sm),
            OmiButton(
              key: const ValueKey('lead_agent_copy_setup'),
              label: l10n.leadAgentCopySetupPrompt,
              icon: Icons.copy,
              expand: true,
              onPressed: () => OmiClipboard.copy(
                context,
                widget.service.voiceSetupPrompt(widget.agent, keyPrefix: widget.keyPrefix),
                what: l10n.prompt,
              ),
            ),
            const SizedBox(height: OmiSpacing.xl),
          ],
          if (!widget.agent.isManual) ...[
            OmiButton.secondary(
              key: const ValueKey('agent_key_reconnect'),
              label: l10n.connectAgentNewLinkShort,
              expand: true,
              onPressed: _revoking ? null : () => Navigator.of(context).pop(ActiveAgentAction.newLink),
            ),
            const SizedBox(height: OmiSpacing.xs),
          ],
          OmiButton.destructive(
            key: const ValueKey('agent_key_revoke'),
            label: l10n.revoke,
            expand: true,
            isLoading: _revoking,
            onPressed: _revoking ? null : _revoke,
          ),
          const SizedBox(height: OmiSpacing.md),
        ],
      ),
    );
  }
}
