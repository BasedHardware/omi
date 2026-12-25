import 'package:flutter/material.dart';

import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Makes a connected agent the Lead Agent, which receives what the person says to their pendant.
/// An agent that has not set up voice can still be chosen (messages wait for it); the sheet then
/// offers the prompt that sets it up.
class LeadAgentControls extends StatefulWidget {
  const LeadAgentControls({
    super.key,
    required this.agent,
    required this.keyId,
    required this.service,
    required this.isLeadAgent,
    required this.voiceReady,
    this.keyPrefix,
  });

  final KeyAgent agent;
  final String keyId;
  final AgentConnectService service;
  final bool isLeadAgent;
  final bool voiceReady;

  /// The shown part of the key, which the setup prompt names.
  final String? keyPrefix;

  @override
  State<LeadAgentControls> createState() => _LeadAgentControlsState();
}

class _LeadAgentControlsState extends State<LeadAgentControls> {
  late bool _isLead = widget.isLeadAgent;
  bool _saving = false;

  Future<void> _setLead(bool lead) async {
    final l10n = context.l10n;
    setState(() {
      _isLead = lead;
      _saving = true;
    });
    try {
      await widget.service.setLeadAgent(lead ? widget.keyId : null);
      if (mounted) setState(() => _saving = false);
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _isLead = !lead;
        _saving = false;
      });
      OmiFeedback.error(
        context,
        l10n.connectAgentActionFailed,
        actionLabel: l10n.tryAgain,
        onAction: () {
          if (mounted) _setLead(lead);
        },
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final name = widget.agent.name;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        OmiSettingsGroup(
          children: [
            OmiSettingsRow.toggle(
              key: const ValueKey('lead_agent_toggle'),
              title: l10n.leadAgentTitle,
              subtitle: l10n.leadAgentDescription(name),
              value: _isLead,
              onChanged: _saving ? null : _setLead,
            ),
          ],
        ),
        if (!widget.voiceReady) ...[
          const SizedBox(height: OmiSpacing.md),
          Text(
            l10n.leadAgentNeedsSetup(name),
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
        ],
      ],
    );
  }
}
