import 'package:flutter/material.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Bundled app icons for Omi and the apps and agents it connects to (assets/agent_logos): each
/// product's own full-bleed icon (App Store or official site), or its mark on its brand's backing,
/// so every logo is a clean square that the widget alone rounds.
abstract final class AgentLogos {
  static String get omi => Assets.agentLogos.omi.path;
  static String get chatGpt => Assets.agentLogos.chatgpt.path;
  static String get claude => Assets.agentLogos.claude.path;

  /// Null for the catch-all, which shows a terminal glyph.
  static String? forAgent(ComputerAgent agent) => switch (agent) {
        ComputerAgent.grokBot => Assets.agentLogos.grokBot.path,
        ComputerAgent.muse => Assets.agentLogos.muse.path,
        ComputerAgent.instinct => Assets.agentLogos.instinct.path,
        ComputerAgent.hermes => Assets.agentLogos.hermes.path,
        ComputerAgent.openClaw => Assets.agentLogos.openclaw.path,
        ComputerAgent.other => null,
      };
}

/// An app's icon as a rounded square, or a terminal glyph on a neutral tile when [asset] is null.
/// Decorative: the name beside it carries the identity for screen readers.
class AgentLogo extends StatelessWidget {
  const AgentLogo(this.asset, {super.key, this.size = 32});

  AgentLogo.forAgent(ComputerAgent agent, {Key? key, double size = 32})
      : this(AgentLogos.forAgent(agent), key: key, size: size);

  final String? asset;
  final double size;

  @override
  Widget build(BuildContext context) {
    final asset = this.asset;
    return ExcludeSemantics(
      child: Container(
        width: size,
        height: size,
        clipBehavior: Clip.antiAlias,
        decoration: BoxDecoration(
          color: OmiColors.surface3,
          // The iOS app-icon proportion, so every logo reads as an app. No outline: the icons are
          // full-bleed, and a hairline over a clipped edge reads as a cut-off border.
          borderRadius: BorderRadius.circular(size * 0.225),
        ),
        child: asset == null
            ? Icon(Icons.terminal, size: size * 0.5, color: OmiColors.textPrimary)
            : Image.asset(asset, width: size, height: size, fit: BoxFit.cover),
      ),
    );
  }
}

/// What an agent's row says under its name: the catch-all lists examples until it holds a key;
/// a key the agent has not used yet means the prompt was not run, not that it is connected.
String? agentRowSubtitle(BuildContext context, ComputerAgent agent, AgentConnections connections) {
  final l10n = context.l10n;
  final key = connections.agentKeys[agent];
  if (key == null) return agent == ComputerAgent.other ? l10n.connectAgentOtherAgentDetail : null;
  final lastUsed = key.lastUsedAt;
  if (lastUsed == null) return l10n.connectAgentWaiting;
  return '${l10n.connectAgentKeyActive} · '
      '${l10n.connectAgentLastUsed(OmiDateFormat.of(context).timestamp(lastUsed.toLocal()))}';
}

/// One numbered step in a setup sheet.
class AgentSetupStep extends StatelessWidget {
  const AgentSetupStep({super.key, required this.number, required this.title, required this.body});

  final int number;
  final String title;
  final String body;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        ExcludeSemantics(
          child: Container(
            width: 28,
            height: 28,
            alignment: Alignment.center,
            decoration: BoxDecoration(color: OmiColors.surface2, shape: BoxShape.circle),
            child: Text('$number', style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
          ),
        ),
        const SizedBox(width: OmiSpacing.md),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: OmiType.callout.copyWith(fontWeight: FontWeight.w600)),
              const SizedBox(height: 2),
              Text(body, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
            ],
          ),
        ),
      ],
    );
  }
}

/// A read-only block of prompt text, scrollable when long.
class AgentPromptPreview extends StatelessWidget {
  const AgentPromptPreview({super.key, required this.prompt, this.maxHeight = 220});

  final String prompt;
  final double maxHeight;

  @override
  Widget build(BuildContext context) {
    return Container(
      constraints: BoxConstraints(maxHeight: maxHeight),
      decoration: BoxDecoration(
        color: OmiColors.surface0,
        borderRadius: OmiRadius.mdAll,
        border: Border.all(color: OmiColors.border),
      ),
      child: Scrollbar(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(OmiSpacing.md),
          child: Text(
            prompt,
            style: OmiType.footnote.copyWith(
              fontFamily: 'monospace',
              fontFamilyFallback: const ['Menlo', 'Courier'],
              height: 1.45,
              color: OmiColors.textSecondary,
            ),
          ),
        ),
      ),
    );
  }
}
