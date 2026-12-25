// Top-level Pendant Button card in Connect an Agent (TestFlight only).
// Owns the single row that names the active pendant voice destination and opens its picker.

import 'package:flutter/material.dart';

import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// How the agent holding [key] receives the pendant button now, in words and as a dot colour.
({String label, Color color}) pendantButtonStatus(AppLocalizations l10n, McpApiKey key) {
  if (!isVoiceReady(key)) return (label: l10n.pendantButtonNeedsSetup, color: OmiColors.warning);
  final inbox = key.voiceInbox!;
  if (inbox.mode == McpVoiceInbox.webhook) return (label: l10n.pendantButtonLiveWebhook, color: OmiColors.success);
  if (inbox.listening) return (label: l10n.pendantButtonLiveListening, color: OmiColors.success);
  return (label: l10n.pendantButtonQueuing, color: OmiColors.textTertiary);
}

/// Who answers the pendant button; tapping it opens the picker, which also tests delivery. The only
/// place that says so; TestFlight only.
class PendantButtonCard extends StatelessWidget {
  const PendantButtonCard({super.key, required this.leadAgentKey, required this.saving, required this.onPick});

  /// The key pendant questions go to; null when Omi answers them.
  final McpApiKey? leadAgentKey;

  /// Whether a new choice is still being saved: until then a test would reach the previous agent.
  final bool saving;
  final VoidCallback onPick;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final key = leadAgentKey;
    final agent = key == null ? null : KeyAgent.forKey(key);
    final status = key == null ? null : pendantButtonStatus(l10n, key);
    return OmiSettingsGroup(
      header: l10n.pendantButtonTitle,
      children: [
        OmiSettingsRow(
          key: const ValueKey('pendant_button_destination'),
          leading: agent == null ? AgentLogo(AgentLogos.omi) : AgentLogo.forAgent(agent),
          title: agent?.name ?? l10n.pendantButtonOmi,
          subtitle: status?.label ?? l10n.pendantButtonOmiDetail,
          subtitleLeading: status == null ? null : OmiStatusDot(status.color),
          onTap: saving ? null : onPick,
          showChevron: true,
        ),
      ],
    );
  }
}
