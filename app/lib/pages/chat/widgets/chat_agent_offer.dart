// Where chat says what a connected agent does: the chip in the composer, and the offer under an answer.
// AgentCardGate decides who sees an offer; both open Integrations.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/chat/widgets/chat_composer_parts.dart';
import 'package:omi/pages/chat/widgets/content_blocks/chat_block_chrome.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/services/agent_connect/lead_agent_state.dart';
import 'package:omi/services/agent_connect/pendant_press.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// Opens Integrations, on the setup of the agent the person named in onboarding while nothing is connected.
Future<void> _openIntegrations(BuildContext context, {HostedAgent? start}) =>
    routeToPage(context, IntegrationsPage(surface: AgentConnectOptionTappedSurface.chat, start: start));

/// The composer's chip. Nothing connected: connect an agent. Connected: what the pendant button does with it.
/// Empty when there is nothing true to say, so an answer Omi could not get never reads as "not connected".
class ChatAgentChip extends StatefulWidget {
  const ChatAgentChip({super.key});

  @override
  State<ChatAgentChip> createState() => _ChatAgentChipState();
}

class _ChatAgentChipState extends State<ChatAgentChip> {
  Future<void> _open({HostedAgent? start}) async {
    OmiHaptics.selection();
    FocusScope.of(context).unfocus();
    await _openIntegrations(context, start: start);
    // Something may have been connected, or the button moved.
    AgentCardGate.instance.refresh();
    if (mounted) setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final gate = AgentCardGate.instance;
    final lead = HostedAgent.byId(LeadAgentState.instance.keyId);
    if (lead != null && pendantPressAsks()) {
      return ChatComposerChip(
        key: const ValueKey('chat_agent_button_chip'),
        leading: AgentLogo.forAgent(lead, size: 20),
        label: l10n.pendantButtonPressOnce(lead.displayName),
        onPressed: _open,
      );
    }
    return FutureBuilder<bool?>(
      // Another account starts from "unknown", never from the last one's answer.
      key: ValueKey(SharedPreferencesUtil().uid),
      future: gate.anyConnected(),
      builder: (context, snapshot) {
        if (snapshot.data == false && !gate.usesNoAi) {
          final named = gate.namedAgent;
          return ChatComposerChip(
            key: const ValueKey('chat_connect_ai_chip'),
            leading: named != null ? AgentLogo.forAgent(named, size: 20) : const _AgentLogoPair(size: 20),
            label: named != null ? l10n.connectAgentNamed(named.displayName) : l10n.connectYourAi,
            onPressed: () => _open(start: named),
          );
        }
        if (snapshot.data == true && pendantPressAsks()) {
          return ChatComposerChip(
            key: const ValueKey('chat_pendant_button_chip'),
            leading: Icon(Icons.touch_app_outlined, size: 18, color: OmiColors.textSecondary),
            label: l10n.pendantButtonTitle,
            onPressed: _open,
          );
        }
        return const SizedBox.shrink();
      },
    );
  }
}

/// ChatGPT's and Claude's logos, one over the other's edge.
class _AgentLogoPair extends StatelessWidget {
  const _AgentLogoPair({required this.size});

  final double size;

  @override
  Widget build(BuildContext context) => SizedBox(
        width: size * 1.7,
        height: size,
        child: Stack(
          children: [
            AgentLogo.forAgent(HostedAgent.chatGpt, size: size),
            PositionedDirectional(end: 0, child: AgentLogo.forAgent(HostedAgent.claude, size: size)),
          ],
        ),
      );
}

/// The offer under Omi's answer while nothing is connected. [onDone] takes it away: after a dismissal, or once
/// the person comes back from Integrations.
class ChatAgentOffer extends StatelessWidget {
  const ChatAgentOffer({super.key, required this.onDone});

  final VoidCallback onDone;

  Future<void> _open(BuildContext context) async {
    await _openIntegrations(context, start: AgentCardGate.instance.namedAgent);
    AgentCardGate.instance.refresh();
    onDone();
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return ChatBlockCard(
      semanticsLabel: '${l10n.chatAgentOfferTitle}, ${l10n.chatAgentOfferSubtitle}',
      explicitChildNodes: true,
      padding: const EdgeInsetsDirectional.fromSTEB(OmiSpacing.sm, OmiSpacing.xs, 0, OmiSpacing.xs),
      onTap: () => unawaited(_open(context)),
      child: Row(
        children: [
          const _AgentLogoPair(size: 28),
          const SizedBox(width: OmiSpacing.sm),
          Expanded(
            child: ExcludeSemantics(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(l10n.chatAgentOfferTitle, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
                  Text(l10n.chatAgentOfferSubtitle, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
                ],
              ),
            ),
          ),
          OmiIconButton(
            key: const ValueKey('chat_agent_offer_dismiss'),
            icon: const Icon(Icons.close_rounded, size: 18),
            label: MaterialLocalizations.of(context).closeButtonTooltip,
            color: OmiColors.textTertiary,
            onPressed: () {
              AgentCardGate.instance.dismissChatOffer();
              onDone();
            },
          ),
        ],
      ),
    );
  }
}
