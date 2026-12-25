// Top-level Pendant Button card in Connect an Agent (TestFlight only).
// Owns displaying the active pendant voice destination and running one-tap delivery tests.

import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/mcp_api.dart';
import 'package:omi/backend/schema/mcp_api_key.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

/// How the agent holding [key] receives the pendant button now, in words and as a dot colour.
({String label, Color color}) pendantButtonStatus(AppLocalizations l10n, McpApiKey key) {
  if (!isVoiceReady(key)) return (label: l10n.pendantButtonNeedsSetup, color: OmiColors.warning);
  final inbox = key.voiceInbox!;
  if (inbox.mode == McpVoiceInbox.webhook) return (label: l10n.pendantButtonLiveWebhook, color: OmiColors.success);
  if (inbox.listening) return (label: l10n.pendantButtonLiveListening, color: OmiColors.success);
  return (label: l10n.pendantButtonQueuing, color: OmiColors.textTertiary);
}

/// Who answers the pendant button, and one tap to check that it reaches them. The only place that
/// says so; TestFlight only.
class PendantButtonCard extends StatefulWidget {
  const PendantButtonCard({
    super.key,
    required this.leadAgentKey,
    required this.saving,
    required this.onPick,
    required this.sendTest,
  });

  /// The key pendant questions go to; null when Omi answers them.
  final McpApiKey? leadAgentKey;

  /// Whether a new choice is still being saved: until then a test would reach the previous agent.
  final bool saving;
  final VoidCallback onPick;
  final Future<LeadAgentTestResult> Function() sendTest;

  @override
  State<PendantButtonCard> createState() => _PendantButtonCardState();
}

class _PendantButtonCardState extends State<PendantButtonCard> {
  bool _testing = false;
  LeadAgentTestResult? _result;

  /// Set when Omi could not run the test, so there is no [_result].
  Object? _failure;

  /// A result that arrives after the agent changed belongs to the previous agent.
  int _testGeneration = 0;

  @override
  void didUpdateWidget(PendantButtonCard oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.leadAgentKey?.id == widget.leadAgentKey?.id) return;
    _testGeneration++;
    _testing = false;
    _result = null;
    _failure = null;
  }

  Future<void> _sendTest() async {
    final generation = ++_testGeneration;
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
    if (!mounted || generation != _testGeneration) return;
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

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final key = widget.leadAgentKey;
    final agent = key == null ? null : KeyAgent.forKey(key);
    final status = key == null ? null : pendantButtonStatus(l10n, key);
    final outcome = _outcome(l10n);
    return OmiSettingsGroup(
      header: l10n.pendantButtonTitle,
      children: [
        OmiSettingsRow(
          key: const ValueKey('pendant_button_destination'),
          leading: agent == null ? AgentLogo(AgentLogos.omi) : AgentLogo.forAgent(agent),
          title: agent?.name ?? l10n.pendantButtonOmi,
          subtitle: status?.label ?? l10n.pendantButtonOmiDetail,
          subtitleLeading: status == null ? null : OmiStatusDot(status.color),
          onTap: widget.saving ? null : widget.onPick,
          showChevron: true,
        ),
        if (key != null)
          Semantics(
            liveRegion: outcome != null,
            child: OmiSettingsRow(
              key: const ValueKey('pendant_button_test'),
              leading: const AgentLogo(null, icon: Icons.send),
              title: l10n.pendantButtonSendTest,
              subtitle: outcome?.label,
              subtitleLeading: outcome?.icon,
              trailing: _testing ? const OmiSpinner(size: OmiSpinnerSize.small) : null,
              showChevron: false,
              onTap: _testing || widget.saving ? null : _sendTest,
            ),
          ),
      ],
    );
  }
}
