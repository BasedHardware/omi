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

/// Onboarding's last step: which AI tools the person uses. Someone who uses any can connect it right
/// away (Connect an Agent opens over onboarding); "I don't use AI tools" keeps Home's agent card
/// away. The answer is kept on the device for Home ([AgentCardGate.aiTools]) and sent as one
/// analytics event; it is optional, and Skip records nothing.
class AiToolsStep extends StatefulWidget {
  const AiToolsStep({super.key, required this.goNext, this.gate, this.openConnect});

  final VoidCallback goNext;

  /// Test seam; defaults to [AgentCardGate.instance].
  final AgentCardGate? gate;

  /// Test seam; defaults to opening Connect an Agent.
  final Future<void> Function(BuildContext context)? openConnect;

  @override
  State<AiToolsStep> createState() => _AiToolsStepState();
}

class _AiToolsStepState extends State<AiToolsStep> {
  final Set<AiTool> _selected = {};
  bool _busy = false;

  bool get _usesAi => _selected.isNotEmpty && !_selected.contains(AiTool.none);

  void _toggle(AiTool tool) {
    OmiHaptics.light();
    setState(() {
      if (tool == AiTool.none) {
        // "None" stands alone.
        final wasOn = _selected.contains(AiTool.none);
        _selected.clear();
        if (!wasOn) _selected.add(AiTool.none);
      } else {
        _selected.remove(AiTool.none);
        if (!_selected.remove(tool)) _selected.add(tool);
      }
    });
  }

  void _record() {
    (widget.gate ?? AgentCardGate.instance).saveAiTools(_selected);
    const TypedEvents().emit(OnboardingAiToolsAnswered(
      chatgpt: _selected.contains(AiTool.chatgpt),
      claude: _selected.contains(AiTool.claude),
      codingAgents: _selected.contains(AiTool.codingAgents),
      personalAgents: _selected.contains(AiTool.personalAgents),
      other: _selected.contains(AiTool.other),
      none: _selected.contains(AiTool.none),
    ));
  }

  Future<void> _connect() async {
    if (_busy) return;
    setState(() => _busy = true);
    _record();
    final open = widget.openConnect ??
        (context) => routeToPage(context, const ConnectAgentPage(surface: AgentConnectOptionTappedSurface.onboarding));
    await open(context);
    if (!mounted) return;
    setState(() => _busy = false);
    widget.goNext();
  }

  void _continue() {
    if (_busy) return;
    if (_selected.isNotEmpty) _record();
    OmiHaptics.selection();
    widget.goNext();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final options = <(AiTool, String, String?, String?)>[
      (AiTool.chatgpt, chatGptBrandName, null, AgentLogos.chatGpt),
      (AiTool.claude, claudeBrandName, null, AgentLogos.claude),
      (AiTool.codingAgents, l10n.onboardingAiToolsCoding, l10n.connectAgentOtherAgentDetail, null),
      (AiTool.personalAgents, l10n.onboardingAiToolsPersonal, l10n.onboardingAiToolsPersonalDetail, null),
      (AiTool.other, l10n.onboardingAiToolsOther, null, null),
      (AiTool.none, l10n.connectAiPromptNoAiTools, null, null),
    ];
    final labelStyle = OmiType.callout
        .copyWith(fontWeight: FontWeight.w600, fontFamily: Theme.of(context).textTheme.labelLarge?.fontFamily);
    return OnboardingStep(
      card: OnboardingCard(
        padding: const EdgeInsets.fromLTRB(OmiSpacing.xxl, OmiSpacing.xl, OmiSpacing.xxl, 0),
        content: [
          Semantics(
            header: true,
            child: Text(l10n.onboardingAiToolsTitle, style: OmiType.title1, textAlign: TextAlign.center),
          ),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            l10n.onboardingAiToolsSubtitle,
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: OmiSpacing.lg),
          for (final (tool, title, detail, logo) in options) ...[
            _ToolTile(
              key: ValueKey('ai_tools_${tool.name}'),
              title: title,
              detail: detail,
              logo: logo,
              icon: switch (tool) {
                AiTool.codingAgents => Icons.terminal,
                AiTool.personalAgents => Icons.smart_toy_outlined,
                AiTool.other => Icons.more_horiz,
                _ => Icons.block,
              },
              selected: _selected.contains(tool),
              onTap: () => _toggle(tool),
            ),
            const SizedBox(height: OmiSpacing.xs),
          ],
        ],
        footer: [
          const SizedBox(height: OmiSpacing.sm),
          OmiButton(
            key: const Key('ai_tools_primary'),
            labelStyle: labelStyle,
            label: _usesAi ? l10n.onboardingAiToolsConnect : l10n.continueButton,
            expand: true,
            isLoading: _busy,
            onPressed: _selected.isEmpty || _busy ? null : (_usesAi ? _connect : _continue),
          ),
          OmiButton(
            key: const Key('ai_tools_secondary'),
            variant: OmiButtonVariant.tertiary,
            labelStyle: labelStyle,
            label: _usesAi ? l10n.onboardingAiToolsLater : l10n.skip,
            expand: true,
            onPressed: _busy ? null : _continue,
          ),
        ],
      ),
    );
  }
}

class _ToolTile extends StatelessWidget {
  const _ToolTile({
    super.key,
    required this.title,
    required this.detail,
    required this.logo,
    required this.icon,
    required this.selected,
    required this.onTap,
  });

  final String title;
  final String? detail;
  final String? logo;
  final IconData icon;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final detail = this.detail;
    return Semantics(
      button: true,
      selected: selected,
      child: Material(
        color: OmiColors.surface1,
        shape: RoundedRectangleBorder(
          borderRadius: OmiRadius.lgAll,
          side: BorderSide(color: selected ? OmiColors.accent : OmiColors.border, width: selected ? 2 : 1),
        ),
        child: InkWell(
          customBorder: const RoundedRectangleBorder(borderRadius: OmiRadius.lgAll),
          onTap: onTap,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 52),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
              child: Row(
                children: [
                  AgentLogo(logo, size: 28, icon: icon),
                  const SizedBox(width: OmiSpacing.md),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(title, style: OmiType.callout.copyWith(fontWeight: FontWeight.w600)),
                        if (detail != null)
                          Text(detail, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
                      ],
                    ),
                  ),
                  ExcludeSemantics(
                    child: Icon(
                      selected ? Icons.check_circle : Icons.circle_outlined,
                      size: 22,
                      color: selected ? OmiColors.accent : OmiColors.textTertiary,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
