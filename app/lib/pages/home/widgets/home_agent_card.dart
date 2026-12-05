// Home's card that offers Connect an Agent. It replaces the full-screen page that opened once a day
// after onboarding: it waits in Home's prompt slot, after every more urgent prompt, until the person
// connects something or dismisses it. The X points at the Settings gear, where Connect an Agent
// stays.

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/settings/connect_agent/connect_agent_page.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/connect_agent/settings_gear_hint.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// Shows the card when [AgentCardGate] allows it and a conversation exists; otherwise [fallback].
class HomeAgentCard extends StatefulWidget {
  const HomeAgentCard({super.key, required this.fallback, this.gate, this.openConnect, this.hasConversation});

  /// What the slot shows when the card does not.
  final Widget fallback;

  /// Test seam; defaults to [AgentCardGate.instance].
  final AgentCardGate? gate;

  /// Test seam; defaults to opening Connect an Agent.
  final Future<void> Function(BuildContext context)? openConnect;

  /// Test seam; defaults to whether Home's conversation list has any.
  final bool? hasConversation;

  @override
  State<HomeAgentCard> createState() => _HomeAgentCardState();
}

class _HomeAgentCardState extends State<HomeAgentCard> {
  AgentCardGate get _gate => widget.gate ?? AgentCardGate.instance;

  Future<void> _open() async {
    const TypedEvents().emit(const HomeAgentCardTapped());
    final open = widget.openConnect ??
        (context) => routeToPage(context, const ConnectAgentPage(surface: AgentConnectOptionTappedSurface.homeCard));
    await open(context);
    // Whatever happened there, look again: a connection made there retires the card.
    _gate.refresh();
    if (mounted) setState(() {});
  }

  Future<void> _dismiss() async {
    const TypedEvents().emit(const HomeAgentCardDismissed());
    _gate.dismiss();
    setState(() {});
    final l10n = context.l10n;
    final anchor = SettingsGearAnchor.current;
    final pointed =
        anchor != null && await showSettingsGearHint(context, anchorKey: anchor, message: l10n.connectAiPromptGearHint);
    if (!pointed && mounted) OmiFeedback.info(context, l10n.connectAiPromptGearHint);
  }

  @override
  Widget build(BuildContext context) {
    final gate = _gate;
    final hasConversation = widget.hasConversation ??
        context.select<ConversationProvider?, bool>((c) => c?.conversations.isNotEmpty ?? false);
    if (gate.isDone || !hasConversation) return widget.fallback;
    return FutureBuilder<bool>(
      future: gate.nothingConnected(),
      builder: (context, snapshot) {
        if (snapshot.data != true || gate.isDone) return widget.fallback;
        return _AgentCard(onOpen: _open, onDismiss: _dismiss, gate: gate);
      },
    );
  }
}

class _AgentCard extends StatefulWidget {
  const _AgentCard({required this.onOpen, required this.onDismiss, required this.gate});

  final VoidCallback onOpen;
  final VoidCallback onDismiss;
  final AgentCardGate gate;

  @override
  State<_AgentCard> createState() => _AgentCardState();
}

class _AgentCardState extends State<_AgentCard> {
  @override
  void initState() {
    super.initState();
    if (widget.gate.takeShownToday()) const TypedEvents().emit(const HomeAgentCardShown());
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final tools = widget.gate.aiTools ?? const <AiTool>{};
    final chatApps = [AgentLogos.chatGpt, AgentLogos.claude];
    // Lead with what the person said they use in onboarding.
    final logos = <String?>[
      ...(tools.contains(AiTool.claude) && !tools.contains(AiTool.chatgpt) ? chatApps.reversed : chatApps),
      AgentLogos.muse,
      for (final agent in ComputerAgent.values) AgentLogos.forAgent(KeyAgent.listed(agent)),
      null,
    ];
    return Padding(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, 0),
      child: DecoratedBox(
        key: const ValueKey('home_agent_card'),
        decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.xlAll),
        child: Padding(
          padding: const EdgeInsetsDirectional.fromSTEB(OmiSpacing.md, OmiSpacing.xxs, OmiSpacing.xxs, OmiSpacing.md),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                children: [
                  Expanded(child: _LogoRow(logos: logos)),
                  const SizedBox(width: OmiSpacing.xs),
                  OmiIconButton(
                    key: const ValueKey('home_agent_card_dismiss'),
                    icon: const Icon(Icons.close_rounded, size: 18),
                    label: l10n.dismiss,
                    color: OmiColors.textTertiary,
                    onPressed: widget.onDismiss,
                  ),
                ],
              ),
              Padding(
                padding: const EdgeInsetsDirectional.only(end: OmiSpacing.sm),
                child: Row(
                  children: [
                    Expanded(child: Text(l10n.homeAgentCardTitle, style: OmiType.headline)),
                    const SizedBox(width: OmiSpacing.md),
                    OmiButton.secondary(
                      key: const ValueKey('home_agent_card_connect'),
                      label: l10n.connect,
                      size: OmiButtonSize.compact,
                      pill: true,
                      onPressed: widget.onOpen,
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// The apps and agents Omi connects to, side by side; they overlap only when the row is too narrow
/// for all of them.
class _LogoRow extends StatelessWidget {
  const _LogoRow({required this.logos});

  final List<String?> logos;

  static const _size = 28.0;
  static const _ring = 2.0;
  static const _gap = 4.0;

  @override
  Widget build(BuildContext context) {
    const tile = _size + _ring * 2;
    return LayoutBuilder(
      builder: (context, constraints) {
        final room = (constraints.maxWidth - tile) / (logos.length - 1);
        final step = room.clamp(tile * 0.55, tile + _gap - _ring * 2);
        return SizedBox(
          height: tile,
          width: tile + step * (logos.length - 1),
          child: Stack(
            // The first ring sits outside the row, so the first icon lines up with the title.
            clipBehavior: Clip.none,
            children: [
              for (var i = 0; i < logos.length; i++)
                PositionedDirectional(
                  start: step * i - _ring,
                  child: Container(
                    padding: const EdgeInsets.all(_ring),
                    decoration: BoxDecoration(
                      color: OmiColors.surface1,
                      borderRadius: BorderRadius.circular(tile * 0.225),
                    ),
                    child: AgentLogo(logos[i], size: _size),
                  ),
                ),
            ],
          ),
        );
      },
    );
  }
}
