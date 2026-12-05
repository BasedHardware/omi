import 'package:flutter/material.dart';

import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_page.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// Shows two example notifications before opening the agent picker shared with Settings.
class AiToolsStep extends StatefulWidget {
  const AiToolsStep({super.key, required this.goNext, this.gate, this.service});

  final VoidCallback goNext;
  final AgentCardGate? gate;
  final AgentConnectService? service;

  @override
  State<AiToolsStep> createState() => _AiToolsStepState();
}

class _AiToolsStepState extends State<AiToolsStep> {
  bool _picking = false;

  void _continue() {
    (widget.gate ?? AgentCardGate.instance).deferAfterOnboarding();
    widget.goNext();
  }

  Future<void> _choose() async {
    if (_picking) return;
    OmiHaptics.selection();
    setState(() => _picking = true);
    try {
      await routeToPage(
        context,
        ConnectAgentPage(surface: AgentConnectOptionTappedSurface.onboarding, service: widget.service),
      );
      if (mounted) {
        (widget.gate ?? AgentCardGate.instance).refresh();
        _continue();
      }
    } finally {
      if (mounted) setState(() => _picking = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return OnboardingStep(
      card: OnboardingCard(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.xl, OmiSpacing.xl, OmiSpacing.xl, OmiSpacing.xs),
        crossAxisAlignment: CrossAxisAlignment.stretch,
        content: [
          Semantics(
            label: [chatGptBrandName, claudeBrandName, museBrandName, ...ComputerAgent.values.map((a) => a.brandName)]
                .join(', '),
            child: Wrap(
              alignment: WrapAlignment.center,
              spacing: OmiSpacing.xs,
              runSpacing: OmiSpacing.xs,
              children: [
                AgentLogo(AgentLogos.chatGpt),
                AgentLogo(AgentLogos.claude),
                AgentLogo(AgentLogos.muse),
                for (final agent in ComputerAgent.values) AgentLogo.forAgent(KeyAgent.listed(agent)),
              ],
            ),
          ),
          const SizedBox(height: OmiSpacing.xl),
          Semantics(
            header: true,
            child: Text(l10n.connectAgentIntroTitle, style: OmiType.largeTitle, textAlign: TextAlign.center),
          ),
          const SizedBox(height: OmiSpacing.lg),
          Text(l10n.connectAgentExampleNotifications, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
          const SizedBox(height: OmiSpacing.xs),
          _ExampleNotification(
              agent: claudeBrandName, logo: AgentLogos.claude, message: l10n.connectAgentPricingExample),
          const SizedBox(height: OmiSpacing.xs),
          _ExampleNotification(agent: museBrandName, logo: AgentLogos.muse, message: l10n.connectAgentGiftExample),
          const SizedBox(height: OmiSpacing.lg),
        ],
        footer: [
          OmiButton(
            key: const Key('ai_tools_choose'),
            label: l10n.connectAgentChoose,
            expand: true,
            onPressed: _picking ? null : _choose,
          ),
          OmiButton(
            key: const Key('ai_tools_skip'),
            variant: OmiButtonVariant.tertiary,
            label: l10n.notNow,
            expand: true,
            onPressed: _picking
                ? null
                : () {
                    OmiHaptics.selection();
                    _continue();
                  },
          ),
        ],
      ),
    );
  }
}

class _ExampleNotification extends StatelessWidget {
  const _ExampleNotification({required this.agent, required this.logo, required this.message});

  final String agent;
  final String logo;
  final String message;

  @override
  Widget build(BuildContext context) {
    return MergeSemantics(
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
        decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(children: [
              AgentLogo(logo, size: 20),
              const SizedBox(width: OmiSpacing.xs),
              Expanded(child: Text(agent, style: OmiType.headline)),
            ]),
            const SizedBox(height: OmiSpacing.xxs),
            Text(message, style: OmiType.callout),
          ],
        ),
      ),
    );
  }
}
