// Onboarding's "Which AI do you use?" step: a grid of AI apps that opens the picked app's setup
// in Connect an Agent, and records the answer for Home's agent row.

import 'package:flutter/material.dart';

import 'package:omi/pages/settings/connect_agent/connect_agent_page.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_card.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// One tile on the step: an app or agent, or Other.
class AiToolChoice {
  const AiToolChoice._(this.id, this.tool, this.start);

  /// Stable key part for tests.
  final String id;

  /// What the answer means for Home's agent card ([AgentCardGate.aiTools]).
  final AiTool tool;

  /// The setup Connect an Agent opens on arrival; null opens the full list (Other).
  final ConnectAgentStart? start;

  static const chatGpt = AiToolChoice._('chatgpt', AiTool.chatgpt, ConnectAgentStart.chatGpt);
  static const claude = AiToolChoice._('claude', AiTool.claude, ConnectAgentStart.claude);
  static const muse = AiToolChoice._('muse', AiTool.personalAgents, ConnectAgentStart.muse);
  static const grokBot = AiToolChoice._('grok_bot', AiTool.personalAgents, ConnectAgentStart.grokBot);
  static const instinct = AiToolChoice._('instinct', AiTool.personalAgents, ConnectAgentStart.instinct);
  static const hermes = AiToolChoice._('hermes', AiTool.personalAgents, ConnectAgentStart.hermes);
  static const openClaw = AiToolChoice._('openclaw', AiTool.personalAgents, ConnectAgentStart.openClaw);
  static const other = AiToolChoice._('other', AiTool.other, null);

  static const all = [chatGpt, claude, muse, grokBot, instinct, hermes, openClaw, other];
}

/// Onboarding's last step: which AI the person uses, as a grid of app icons. Tapping one opens its
/// setup in Connect an Agent right away; Other opens the full list (coding agents, any MCP agent,
/// the developer keys). When Connect an Agent closes, onboarding moves on.
///
/// "I don't use AI tools" keeps Home's agent card away. The answer is kept on the device for Home
/// ([AgentCardGate.aiTools]) and sent as one analytics event; Skip records nothing.
class AiToolsStep extends StatefulWidget {
  const AiToolsStep({super.key, required this.goNext, this.gate, this.openConnect});

  final VoidCallback goNext;

  /// Test seam; defaults to [AgentCardGate.instance].
  final AgentCardGate? gate;

  /// Test seam; defaults to opening Connect an Agent at [AiToolChoice.start].
  final Future<void> Function(BuildContext context, AiToolChoice choice)? openConnect;

  @override
  State<AiToolsStep> createState() => _AiToolsStepState();
}

class _AiToolsStepState extends State<AiToolsStep> {
  bool _busy = false;

  void _record(AiTool tool) {
    (widget.gate ?? AgentCardGate.instance).saveAiTools({tool});
    const TypedEvents().emit(OnboardingAiToolsAnswered(
      chatgpt: tool == AiTool.chatgpt,
      claude: tool == AiTool.claude,
      codingAgents: tool == AiTool.codingAgents,
      personalAgents: tool == AiTool.personalAgents,
      other: tool == AiTool.other,
      none: tool == AiTool.none,
    ));
  }

  Future<void> _pick(AiToolChoice choice) async {
    if (_busy) return;
    OmiHaptics.selection();
    setState(() => _busy = true);
    _record(choice.tool);
    final open = widget.openConnect ??
        (context, choice) => routeToPage(
              context,
              ConnectAgentPage(surface: AgentConnectOptionTappedSurface.onboarding, start: choice.start),
            );
    await open(context, choice);
    if (!mounted) return;
    setState(() => _busy = false);
    widget.goNext();
  }

  void _noAi() {
    if (_busy) return;
    OmiHaptics.selection();
    _record(AiTool.none);
    widget.goNext();
  }

  void _skip() {
    if (_busy) return;
    OmiHaptics.selection();
    widget.goNext();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final labelStyle = OmiType.callout
        .copyWith(fontWeight: FontWeight.w600, fontFamily: Theme.of(context).textTheme.labelLarge?.fontFamily);
    final tiles = [
      for (final choice in AiToolChoice.all)
        _ToolTile(
          key: ValueKey('ai_tools_${choice.id}'),
          label: switch (choice.start) {
            ConnectAgentStart.chatGpt => chatGptBrandName,
            ConnectAgentStart.claude => claudeBrandName,
            ConnectAgentStart.muse => museBrandName,
            final start? => start.agent!.brandName,
            null => l10n.onboardingAiToolsOther,
          },
          logo: switch (choice.start) {
            ConnectAgentStart.chatGpt => AgentLogos.chatGpt,
            ConnectAgentStart.claude => AgentLogos.claude,
            ConnectAgentStart.muse => AgentLogos.muse,
            final start? => AgentLogos.forAgent(KeyAgent.listed(start.agent!)),
            null => null,
          },
          onTap: _busy ? null : () => _pick(choice),
        ),
    ];
    const perRow = 4;
    return OnboardingStep(
      card: OnboardingCard(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.xl, OmiSpacing.xl, OmiSpacing.xl, 0),
        content: [
          Semantics(
            header: true,
            child: Text(l10n.onboardingAiToolsTitle, style: OmiType.title1, textAlign: TextAlign.center),
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            l10n.onboardingAiToolsPick,
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: OmiSpacing.xl),
          for (var row = 0; row < tiles.length; row += perRow) ...[
            if (row > 0) const SizedBox(height: OmiSpacing.md),
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                for (final tile in tiles.skip(row).take(perRow)) Expanded(child: tile),
              ],
            ),
          ],
          const SizedBox(height: OmiSpacing.lg),
        ],
        footer: [
          const SizedBox(height: OmiSpacing.sm),
          OmiButton(
            key: const Key('ai_tools_none'),
            variant: OmiButtonVariant.secondary,
            labelStyle: labelStyle,
            label: l10n.onboardingAiToolsNone,
            expand: true,
            onPressed: _busy ? null : _noAi,
          ),
          OmiButton(
            key: const Key('ai_tools_skip'),
            variant: OmiButtonVariant.tertiary,
            labelStyle: labelStyle,
            label: l10n.skip,
            expand: true,
            onPressed: _busy ? null : _skip,
          ),
        ],
      ),
    );
  }
}

/// An app icon with its name under it.
class _ToolTile extends StatelessWidget {
  const _ToolTile({super.key, required this.label, required this.logo, required this.onTap});

  final String label;
  final String? logo;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: label,
      excludeSemantics: true,
      child: InkWell(
        onTap: onTap,
        borderRadius: OmiRadius.lgAll,
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xs),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              AgentLogo(logo, size: 56, icon: Icons.more_horiz),
              const SizedBox(height: OmiSpacing.xs),
              Text(
                label,
                style: OmiType.footnote.copyWith(fontWeight: FontWeight.w600),
                textAlign: TextAlign.center,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ],
          ),
        ),
      ),
    );
  }
}
