import 'package:flutter/material.dart';

import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/connect_agent/pendant_button_card.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// What the person chose: the key to answer the pendant button (null is Omi), or, with
/// [setUpAgent], to set up an agent that is not offered yet.
typedef PendantButtonChoice = ({String? keyId, bool setUpAgent});

/// Lets the person pick who answers the pendant button: Omi, or an agent that takes voice now. An
/// agent already chosen stays listed when it does not, so it can be seen and switched away from.
/// Resolves to null when dismissed.
Future<PendantButtonChoice?> showPendantButtonPicker(BuildContext context, {required AgentConnections connections}) {
  final l10n = context.l10n;
  final current = connections.leadAgentKey;
  final ready = connections.voiceReadyKeys;
  final offered = [
    if (current != null && !isVoiceReady(current)) current,
    ...ready,
  ];
  return showOmiSheet<PendantButtonChoice>(
    context: context,
    title: l10n.pendantButtonTitle,
    padding: const EdgeInsets.only(bottom: OmiSpacing.md),
    builder: (sheetContext) {
      void choose(String? keyId) => Navigator.of(sheetContext).pop((keyId: keyId, setUpAgent: false));
      Widget? check(bool selected) => selected ? Icon(Icons.check, color: OmiColors.textPrimary, size: 20) : null;
      return SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Semantics(
              selected: current == null,
              child: OmiSettingsRow(
                key: const ValueKey('pendant_button_pick_omi'),
                leading: AgentLogo(AgentLogos.omi),
                title: l10n.pendantButtonOmi,
                subtitle: l10n.pendantButtonOmiDetail,
                trailing: check(current == null),
                showChevron: false,
                onTap: () => choose(null),
              ),
            ),
            for (final key in offered)
              Semantics(
                selected: key.id == current?.id,
                child: _agentRow(
                  sheetContext,
                  key,
                  sharesName: offered.where((other) => _name(other) == _name(key)).length > 1,
                  trailing: check(key.id == current?.id),
                  onTap: () => choose(key.id),
                ),
              ),
            OmiSettingsRow(
              key: const ValueKey('pendant_button_set_up'),
              leading: const AgentLogo(null, icon: Icons.add),
              title: l10n.pendantButtonSetUpAgent,
              showChevron: false,
              onTap: () => Navigator.of(sheetContext).pop((keyId: null, setUpAgent: true)),
            ),
          ],
        ),
      );
    },
  );
}

String _name(McpApiKey key) => KeyAgent.forKey(key).name.toLowerCase();

/// [sharesName] adds the shown part of the key, the only thing that tells two such agents apart.
Widget _agentRow(
  BuildContext context,
  McpApiKey key, {
  required bool sharesName,
  required Widget? trailing,
  required VoidCallback onTap,
}) {
  final l10n = context.l10n;
  final agent = KeyAgent.forKey(key);
  final status = pendantButtonStatus(l10n, key);
  final away = isVoiceReady(key) && key.voiceInbox?.mode != McpVoiceInbox.webhook && !key.voiceInbox!.listening;
  final label = away ? l10n.leadAgentStatusVoiceReady : status.label;
  return OmiSettingsRow(
    key: ValueKey('pendant_button_pick_${key.id}'),
    leading: AgentLogo.forAgent(agent),
    title: agent.name,
    subtitle: sharesName ? '$label · ${key.keyPrefix}' : label,
    subtitleLeading: OmiStatusDot(status.color),
    trailing: trailing,
    showChevron: false,
    onTap: onTap,
  );
}
