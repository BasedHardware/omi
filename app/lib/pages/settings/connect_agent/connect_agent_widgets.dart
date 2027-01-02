import 'package:flutter/material.dart';

import 'package:omi/gen/assets.gen.dart';
import 'package:omi/pages/settings/connect_agent/agents_controller.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';

/// Bundled app icons for Omi and the apps and agents it connects to (assets/agent_logos): each
/// product's own full-bleed icon (App Store or official site), or its mark on its brand's backing,
/// so every logo is a clean square that the widget alone rounds.
abstract final class AgentLogos {
  static String get omi => Assets.agentLogos.omi.path;
  static String get chatGpt => Assets.agentLogos.chatgpt.path;
  static String get claude => Assets.agentLogos.claude.path;
  static String get dot => Assets.agentLogos.dot.path;
  static String get duet => Assets.agentLogos.duet.path;
  static String get muse => Assets.agentLogos.muse.path;

  /// Null for an agent the person named, which shows a terminal glyph.
  static String? forAgent(ConnectableAgent agent) => switch (agent) {
        HostedAgent.chatGpt => chatGpt,
        HostedAgent.claude => claude,
        KeyAgent() when agent == KeyAgent.muse => muse,
        KeyAgent(:final listed) => switch (listed) {
            ComputerAgent.grokBot => Assets.agentLogos.grokBot.path,
            ComputerAgent.instinct => Assets.agentLogos.instinct.path,
            ComputerAgent.hermes => Assets.agentLogos.hermes.path,
            ComputerAgent.openClaw => Assets.agentLogos.openclaw.path,
            null => null,
          },
      };

  static String forGuest(GuestAgent guest) => switch (guest) {
        GuestAgent.dot => dot,
        GuestAgent.duet => duet,
      };
}

/// An app's icon as a rounded square, or [icon] (a terminal glyph by default) on a neutral tile when
/// [asset] is null. Decorative: the name beside it carries the identity for screen readers.
class AgentLogo extends StatelessWidget {
  const AgentLogo(this.asset, {super.key, this.size = 32, this.icon = Icons.terminal});

  AgentLogo.forAgent(ConnectableAgent agent, {Key? key, double size = 32})
      : this(AgentLogos.forAgent(agent), key: key, size: size);

  AgentLogo.forGuest(GuestAgent guest, {Key? key, double size = 32})
      : this(AgentLogos.forGuest(guest), key: key, size: size);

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

/// The top of a setup sheet: Omi and [agent] (or [guest]), and what the sheet does.
class AgentSetupHeader extends StatelessWidget {
  const AgentSetupHeader({super.key, required this.agent, this.guest, required this.title});

  final ConnectableAgent agent;
  final GuestAgent? guest;
  final String title;

  @override
  Widget build(BuildContext context) {
    final guest = this.guest;
    return Column(
      children: [
        const SizedBox(height: OmiSpacing.sm),
        Row(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            AgentLogo(AgentLogos.omi, size: 56),
            const Padding(
              padding: EdgeInsets.symmetric(horizontal: OmiSpacing.md),
              child: Icon(Icons.sync_alt, semanticLabel: null),
            ),
            guest != null ? AgentLogo.forGuest(guest, size: 56) : AgentLogo.forAgent(agent, size: 56),
          ],
        ),
        const SizedBox(height: OmiSpacing.lg),
        Text(title, style: OmiType.title2, textAlign: TextAlign.center),
        const SizedBox(height: OmiSpacing.xl),
      ],
    );
  }
}

/// Follows [agents] in a setup sheet, and closes the sheet with `true` once [isSetUp]. The last step happens in
/// another app, so nothing on the sheet can say that it is done.
mixin ClosesWhenSetUp<T extends StatefulWidget> on State<T> {
  AgentsController get agents;

  bool isSetUp(AgentConnections connections);

  bool _closed = false;

  @override
  void initState() {
    super.initState();
    agents.addListener(_onChange);
  }

  @override
  void dispose() {
    agents.removeListener(_onChange);
    super.dispose();
  }

  void _onChange() {
    if (!mounted || _closed) return;
    final connections = agents.connections;
    // Closing under a question the sheet asked would answer that question instead.
    if (connections != null && isSetUp(connections) && (ModalRoute.of(context)?.isCurrent ?? false)) {
      _closed = true;
      Navigator.of(context).pop(true);
    } else {
      setState(() {});
    }
  }
}

/// One numbered step in a setup sheet.
class AgentSetupStep extends StatelessWidget {
  const AgentSetupStep({super.key, required this.number, required this.title, this.detail, this.done = false});

  final int number;
  final String title;

  /// Shows a check in place of the number.
  final bool done;

  /// A value to type, shown in monospace under the title.
  final String? detail;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: detail == null ? CrossAxisAlignment.center : CrossAxisAlignment.start,
      children: [
        Semantics(
          checked: done ? true : null,
          child: Container(
            width: 28,
            height: 28,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: done ? OmiColors.successSurface : OmiColors.surface2,
              shape: BoxShape.circle,
            ),
            child: done
                ? Icon(Icons.check, size: 18, color: OmiColors.success)
                : ExcludeSemantics(
                    // Large text would be cut off by the circle.
                    child: MediaQuery.withNoTextScaling(
                      child: Text('$number', style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
                    ),
                  ),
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
