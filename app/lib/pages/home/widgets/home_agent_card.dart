// Home's card that offers Connect an Agent. It replaces the full-screen page that opened once a day
// after onboarding: it waits in Home's prompt slot, after every more urgent prompt, until the person
// connects something or swipes it away. Dismissing points at the Settings gear, where Connect an
// Agent stays. For a person who named ChatGPT or Claude in onboarding it is about that one, and opens its setup.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/pages/capture/widgets/widgets.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/pages/settings/connect_agent/settings_gear_hint.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// Shows the card when [AgentCardGate] allows it and a conversation exists; otherwise [fallback].
class HomeAgentCard extends StatefulWidget {
  const HomeAgentCard({
    super.key,
    required this.fallback,
    this.gate,
    this.openConnect,
    this.hasConversation,
    this.choose,
    this.title,
    this.subtitle,
  });

  /// What the slot shows when the card does not.
  final Widget fallback;
  final Widget Function(Widget? agent)? choose;

  /// The card's text when its rule sends one; the app's own title otherwise.
  final String? title;
  final String? subtitle;

  /// Test seam; defaults to [AgentCardGate.instance].
  final AgentCardGate? gate;

  /// Test seam; defaults to opening Integrations.
  final Future<void> Function(BuildContext context)? openConnect;

  /// Test seam; defaults to whether Home's conversation list has any.
  final bool? hasConversation;

  @override
  State<HomeAgentCard> createState() => _HomeAgentCardState();
}

class _HomeAgentCardState extends State<HomeAgentCard> {
  Timer? _eligibilityTimer;

  @override
  void dispose() {
    _eligibilityTimer?.cancel();
    super.dispose();
  }

  AgentCardGate get _gate => widget.gate ?? AgentCardGate.instance;

  Future<void> _open() async {
    const TypedEvents().emit(const HomeAgentCardTapped());
    final open = widget.openConnect ??
        (context) => routeToPage(
              context,
              IntegrationsPage(surface: AgentConnectOptionTappedSurface.homeCard, start: _gate.namedAgent),
            );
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
    _eligibilityTimer?.cancel();
    if (!hasConversation || gate.isDone) return widget.choose?.call(null) ?? widget.fallback;
    final wait = gate.timeUntilEligible;
    if (wait > Duration.zero) {
      _eligibilityTimer = Timer(wait, () => setState(() {}));
      return widget.choose?.call(null) ?? widget.fallback;
    }
    return FutureBuilder<bool>(
      future: gate.nothingConnected(),
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) return widget.fallback;
        final agent = snapshot.data == true && !gate.isDone
            ? _AgentCard(
                onOpen: _open,
                onDismiss: _dismiss,
                gate: gate,
                title: widget.title,
                subtitle: widget.subtitle,
              )
            : null;
        return widget.choose?.call(agent) ?? agent ?? widget.fallback;
      },
    );
  }
}

class _AgentCard extends StatefulWidget {
  const _AgentCard({required this.onOpen, required this.onDismiss, required this.gate, this.title, this.subtitle});

  final VoidCallback onOpen;
  final VoidCallback onDismiss;
  final AgentCardGate gate;
  final String? title;
  final String? subtitle;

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
    final named = widget.gate.namedAgent;
    return HomePromptCardRow(
      key: const ValueKey('home_agent_card'),
      icon: Icons.link,
      label: widget.title ?? (named != null ? l10n.connectAgentNamed(named.displayName) : l10n.connectAgentIntroTitle),
      subtitle: widget.subtitle,
      onTap: widget.onOpen,
      onDismiss: widget.onDismiss,
    );
  }
}
