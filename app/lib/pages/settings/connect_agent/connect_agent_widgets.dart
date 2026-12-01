import 'package:flutter/material.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Bundled app icons for Omi and the apps and agents it connects to (assets/agent_logos). Each is
/// a square tile already: transparent marks sit on their brand's own backing, so they read on light
/// and dark surfaces alike. Codex uses the OpenAI mark and Claude Code the Claude mark, as on macOS.
abstract final class AgentLogos {
  static String get omi => Assets.agentLogos.omi.path;
  static String get chatGpt => Assets.agentLogos.chatgpt.path;
  static String get claude => Assets.agentLogos.claude.path;

  /// Null for the catch-all, which shows a terminal glyph.
  static String? forAgent(ComputerAgent agent) => switch (agent) {
        ComputerAgent.claudeCode => Assets.agentLogos.claude.path,
        ComputerAgent.codex => Assets.agentLogos.chatgpt.path,
        ComputerAgent.cursor => Assets.agentLogos.cursor.path,
        ComputerAgent.openClaw => Assets.agentLogos.openclaw.path,
        ComputerAgent.hermes => Assets.agentLogos.hermes.path,
        ComputerAgent.grokBot => Assets.agentLogos.grok.path,
        ComputerAgent.muse => Assets.agentLogos.muse.path,
        ComputerAgent.instinct => Assets.agentLogos.instinct.path,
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
          // The iOS app-icon proportion, so every logo reads as an app.
          borderRadius: BorderRadius.circular(size * 0.225),
          border: Border.all(color: OmiColors.border, width: 0.5),
        ),
        child: asset == null
            ? Icon(Icons.terminal, size: size * 0.5, color: OmiColors.textPrimary)
            : Image.asset(asset, width: size, height: size, fit: BoxFit.cover),
      ),
    );
  }
}

/// The agents that run on their own computer as a grid of app icons. Tapping one opens its
/// Copy Prompt sheet (or, once it holds a key, its status). A tile says Waiting until the agent
/// first uses its key, then Connected.
class AgentTileGrid extends StatelessWidget {
  const AgentTileGrid({super.key, required this.connections, required this.onTap, this.keyPrefix = 'connect_agent'});

  final AgentConnections connections;
  final ValueChanged<ComputerAgent> onTap;

  /// Tile keys are `<keyPrefix>_<agent.name>`.
  final String keyPrefix;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, constraints) {
      final large = MediaQuery.textScalerOf(context).scale(1) > 1.3;
      final columns = large || constraints.maxWidth < 300 ? 3 : 4;
      const gap = OmiSpacing.sm;
      final width = (constraints.maxWidth - gap * (columns - 1)) / columns;
      return Wrap(
        spacing: gap,
        runSpacing: gap,
        children: [
          for (final agent in ComputerAgent.values)
            SizedBox(
              width: width,
              child: _AgentTile(
                key: ValueKey('${keyPrefix}_${agent.name}'),
                agent: agent,
                connections: connections,
                onTap: () => onTap(agent),
              ),
            ),
        ],
      );
    });
  }
}

/// "Agents With Their Own Computer": the section header, its one-line explanation, and the grid.
class AgentGridSection extends StatelessWidget {
  const AgentGridSection({super.key, required this.connections, required this.onTap, this.keyPrefix = 'connect_agent'});

  final AgentConnections connections;
  final ValueChanged<ComputerAgent> onTap;
  final String keyPrefix;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        OmiSectionHeader(l10n.connectAgentComputerAgents),
        Text(
          l10n.connectAgentComputerAgentsSubtitle,
          style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
        ),
        const SizedBox(height: OmiSpacing.md),
        AgentTileGrid(connections: connections, onTap: onTap, keyPrefix: keyPrefix),
      ],
    );
  }
}

class _AgentTile extends StatelessWidget {
  static TextStyle get _nameStyle => OmiType.footnote.copyWith(fontWeight: FontWeight.w500, height: 1.15);

  const _AgentTile({super.key, required this.agent, required this.connections, required this.onTap});

  final ComputerAgent agent;
  final AgentConnections connections;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final name = agent.brandName ?? l10n.connectAgentOtherAgent;
    final key = connections.agentKeys[agent];
    final String? state = key == null ? null : (key.lastUsedAt == null ? l10n.connectAgentTileWaiting : l10n.connected);
    return Semantics(
      button: true,
      label: state == null ? name : '$name, $state',
      excludeSemantics: true,
      child: Material(
        color: OmiColors.surface1,
        borderRadius: OmiRadius.mdAll,
        child: InkWell(
          borderRadius: OmiRadius.mdAll,
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.xxs, OmiSpacing.md, OmiSpacing.xxs, OmiSpacing.sm),
            child: Column(
              children: [
                AgentLogo.forAgent(agent, size: 44),
                const SizedBox(height: OmiSpacing.xs),
                // Two lines reserved for every name, so "Claude Code" does not make its tile taller
                // than the rest of the row.
                SizedBox(
                  height: MediaQuery.textScalerOf(context).scale(_nameStyle.fontSize! * _nameStyle.height!) * 2,
                  child: Align(
                    alignment: Alignment.topCenter,
                    child: Text(
                      name,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      textAlign: TextAlign.center,
                      style: _nameStyle,
                    ),
                  ),
                ),
                // Reserved even when empty, for the same reason.
                Text(
                  state ?? ' ',
                  maxLines: 1,
                  textAlign: TextAlign.center,
                  style: OmiType.caption.copyWith(
                    color: key?.lastUsedAt != null ? OmiColors.success : OmiColors.textSecondary,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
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
