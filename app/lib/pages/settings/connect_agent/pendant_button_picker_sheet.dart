// Pendant Button picker sheet in Connect an Agent (TestFlight only).
// Owns choosing who answers the pendant button and testing delivery to the agent chosen now.

import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/connect_agent/pendant_button_card.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

/// What the person chose: the key to answer the pendant button (null is Omi), or, with
/// [setUpAgent], to set up an agent that is not offered yet.
typedef PendantButtonChoice = ({String? keyId, bool setUpAgent});

/// Lets the person pick who answers the pendant button: Omi, or an agent that takes voice now. An
/// agent already chosen stays listed when it does not, so it can be seen and switched away from.
/// Resolves to null when dismissed. [sendTest] tests delivery to the chosen agent, inside the sheet.
Future<PendantButtonChoice?> showPendantButtonPicker(
  BuildContext context, {
  required AgentConnections connections,
  required Future<LeadAgentTestResult> Function() sendTest,
}) {
  return showOmiSheet<PendantButtonChoice>(
    context: context,
    title: context.l10n.pendantButtonTitle,
    padding: const EdgeInsets.only(bottom: OmiSpacing.md),
    builder: (_) => _PendantButtonPickerBody(connections: connections, sendTest: sendTest),
  );
}

class _PendantButtonPickerBody extends StatefulWidget {
  const _PendantButtonPickerBody({required this.connections, required this.sendTest});

  final AgentConnections connections;
  final Future<LeadAgentTestResult> Function() sendTest;

  @override
  State<_PendantButtonPickerBody> createState() => _PendantButtonPickerBodyState();
}

class _PendantButtonPickerBodyState extends State<_PendantButtonPickerBody> {
  bool _testing = false;
  LeadAgentTestResult? _result;

  /// Set when Omi could not run the test, so there is no [_result].
  Object? _failure;

  Future<void> _sendTest() async {
    setState(() {
      _testing = true;
      _result = null;
      _failure = null;
    });
    LeadAgentTestResult? result;
    Object? failure;
    try {
      result = await widget.sendTest();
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

  void _choose(String? keyId) => Navigator.of(context).pop((keyId: keyId, setUpAgent: false));

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final current = widget.connections.leadAgentKey;
    final offered = [
      if (current != null && !isVoiceReady(current)) current,
      ...widget.connections.voiceReadyKeys,
    ];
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
              onTap: () => _choose(null),
            ),
          ),
          for (final key in offered) ...[
            Semantics(
              selected: key.id == current?.id,
              child: _agentRow(
                context,
                key,
                sharesName: offered.where((other) => _name(other) == _name(key)).length > 1,
                trailing: check(key.id == current?.id),
                onTap: () => _choose(key.id),
              ),
            ),
            if (key.id == current?.id) _testRow(l10n),
          ],
          OmiSettingsRow(
            key: const ValueKey('pendant_button_set_up'),
            leading: const AgentLogo(null, icon: Icons.add),
            title: l10n.pendantButtonSetUpAgent,
            showChevron: false,
            onTap: () => Navigator.of(context).pop((keyId: null, setUpAgent: true)),
          ),
        ],
      ),
    );
  }

  /// Indented so its icon starts under the chosen agent's name: an action on that agent, not
  /// another one to pick.
  Widget _testRow(AppLocalizations l10n) {
    final outcome = _outcome(l10n);
    return Padding(
      padding: const EdgeInsetsDirectional.only(start: OmiSpacing.xxl + OmiSpacing.md),
      child: Semantics(
        liveRegion: outcome != null,
        child: OmiSettingsRow(
          key: const ValueKey('pendant_button_test'),
          leading: const Icon(Icons.send),
          title: l10n.pendantButtonSendTest,
          subtitle: outcome?.label,
          subtitleLeading: outcome?.icon,
          trailing: _testing ? const OmiSpinner(size: OmiSpinnerSize.small) : null,
          showChevron: false,
          onTap: _testing ? null : _sendTest,
        ),
      ),
    );
  }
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
