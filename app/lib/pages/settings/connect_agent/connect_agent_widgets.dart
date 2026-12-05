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
  static String get muse => Assets.agentLogos.muse.path;

  /// Null for an agent the person named, which shows a terminal glyph.
  static String? forAgent(KeyAgent agent) => switch (agent.listed) {
        ComputerAgent.grokBot => Assets.agentLogos.grokBot.path,
        ComputerAgent.instinct => Assets.agentLogos.instinct.path,
        ComputerAgent.hermes => Assets.agentLogos.hermes.path,
        ComputerAgent.openClaw => Assets.agentLogos.openclaw.path,
        null => null,
      };
}

/// An app's icon as a rounded square, or [icon] (a terminal glyph by default) on a neutral tile when
/// [asset] is null. Decorative: the name beside it carries the identity for screen readers.
class AgentLogo extends StatelessWidget {
  const AgentLogo(this.asset, {super.key, this.size = 32, this.icon = Icons.terminal});

  AgentLogo.forAgent(KeyAgent agent, {Key? key, double size = 32})
      : this(AgentLogos.forAgent(agent), key: key, size: size);

  final String? asset;
  final double size;
  final IconData icon;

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
          // full-bleed, and a hairline over a clipped edge reads as a cut-off border. In light mode
          // a soft shadow keeps white icons from melting into a white surface.
          borderRadius: BorderRadius.circular(size * 0.225),
          boxShadow: Theme.of(context).brightness == Brightness.light
              ? [
                  BoxShadow(
                      color: OmiColors.textPrimary.withValues(alpha: 0.14), blurRadius: 3, offset: const Offset(0, 1))
                ]
              : null,
        ),
        child: asset == null
            ? Icon(icon, size: size * 0.5, color: OmiColors.textPrimary)
            : Image.asset(asset, width: size, height: size, fit: BoxFit.cover),
      ),
    );
  }
}

/// The apps and agents Omi connects to, as one icon: up to nine logos in a 3×3 grid on a rounded
/// tile, like a folder of apps on a phone's home screen.
class AgentAppsTile extends StatelessWidget {
  const AgentAppsTile({super.key, required this.logos, this.size = 48});

  /// Logo assets in reading order; null shows the terminal glyph (any other agent).
  final List<String?> logos;
  final double size;

  @override
  Widget build(BuildContext context) {
    final pad = size * 0.1;
    final gap = size * 0.05;
    final cell = (size - pad * 2 - gap * 2) / 3;
    final shown = logos.take(9).toList();
    return ExcludeSemantics(
      child: Container(
        width: size,
        height: size,
        padding: EdgeInsets.all(pad),
        decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: BorderRadius.circular(size * 0.225)),
        child: Wrap(
          spacing: gap,
          runSpacing: gap,
          children: [for (final logo in shown) AgentLogo(logo, size: cell)],
        ),
      ),
    );
  }
}

/// What an agent's row says under its name. A key the agent has not used yet means the prompt was
/// not run, not that it is connected.
String? agentRowSubtitle(BuildContext context, KeyAgent agent, AgentConnections connections) {
  final l10n = context.l10n;
  final key = connections.keyFor(agent);
  if (key == null) return null;
  final lastUsed = key.lastUsedAt;
  if (lastUsed == null) return l10n.connectAgentWaitingToConnect;
  return l10n.connectAgentLastUsed(OmiDateFormat.of(context).timestamp(lastUsed.toLocal()));
}

/// One numbered step in a setup sheet.
class AgentSetupStep extends StatelessWidget {
  const AgentSetupStep({super.key, required this.number, required this.title, this.detail});

  final int number;
  final String title;

  /// A value to type, shown in monospace under the title.
  final String? detail;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: detail == null ? CrossAxisAlignment.center : CrossAxisAlignment.start,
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
              if (detail case final detail?) ...[
                const SizedBox(height: 2),
                SelectableText(
                  detail,
                  style: OmiType.subhead.copyWith(
                    fontFamily: 'monospace',
                    fontFamilyFallback: const ['Menlo', 'Courier'],
                    color: OmiColors.textSecondary,
                  ),
                ),
              ],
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
