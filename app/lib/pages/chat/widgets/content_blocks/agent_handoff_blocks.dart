import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/agent_delivery.dart';
import 'package:omi/backend/schema/chat_content_block.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/connect_agent/connect_agent_widgets.dart';
import 'package:omi/pages/settings/connect_agent/open_agent.dart';
import 'package:omi/pages/settings/integrations_page.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/services/agent_connect/agent_connections.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';

import 'chat_block_chrome.dart';

/// "Sent to ChatGPT", the request, and whether it arrived. A tap opens the agent; when the request did not arrive, it
/// sends it again.
class AgentHandoffBlock extends StatefulWidget {
  const AgentHandoffBlock({super.key, required this.block, required this.writtenAt});

  final AgentHandoffContentBlock block;
  final DateTime writtenAt;

  @override
  State<AgentHandoffBlock> createState() => _AgentHandoffBlockState();
}

class _AgentHandoffBlockState extends State<AgentHandoffBlock> {
  /// An agent that has not taken a request for this long is not about to.
  static const _followFor = Duration(minutes: 10);

  bool _busy = false;

  /// The person was sent to Integrations to connect the agent again, so the next tap tries the request.
  bool _wentToReconnect = false;

  AgentHandoffContentBlock get _block => widget.block;

  @override
  void initState() {
    super.initState();
    final chat = context.read<MessageProvider>();
    final state = (chat.deliveryOf(_block.messageId) ?? _block.delivery).state;
    if (state == AgentDeliveryState.queued && DateTime.now().difference(widget.writtenAt) < _followFor) {
      chat.followHandoff(_block.messageId);
    }
  }

  Future<void> _run(Future<void> Function() action) async {
    if (action == _reconnect) return action();
    setState(() => _busy = true);
    try {
      await action();
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _sendAgain() async {
    try {
      final sent = await context.read<MessageProvider>().retryHandoff(_block.messageId);
      if (!sent && mounted) {
        OmiFeedback.error(context, context.l10n.agentHandoffNotConnected(_block.delivery.agentName));
      }
    } catch (error) {
      Logger.debug('Sending to the agent again failed: ${error.runtimeType}');
      if (mounted) OmiFeedback.error(context, context.l10n.cantConnectRightNow, icon: Icons.cloud_off_rounded);
    }
  }

  Future<void> _reconnect() async {
    await routeToPage(context, const IntegrationsPage());
    if (mounted) setState(() => _wentToReconnect = true);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final delivery =
        context.select<MessageProvider, AgentDelivery?>((chat) => chat.deliveryOf(_block.messageId)) ?? _block.delivery;
    final reconnect = delivery.state == AgentDeliveryState.notConnected && !_wentToReconnect;
    final (String actionTitle, Future<void> Function() action) = switch (delivery.state) {
      _ when reconnect => (l10n.reconnect, _reconnect),
      final state when state.isUndelivered => (l10n.tryAgain, _sendAgain),
      _ => (l10n.open, () => openAgentById(context, delivery.agentId)),
    };
    final name = delivery.agentName;
    return ChatBlockActionCard(
      key: Key('chat-block-agentHandoff-${_block.id}'),
      actionTitle: actionTitle,
      actionIcon: delivery.state.isUndelivered ? null : Icons.chevron_right,
      isBusy: _busy,
      onAction: () => unawaited(_run(action)),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _agentLogo(delivery.agentId, delivery.agentName),
          const SizedBox(width: OmiSpacing.sm),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  switch (delivery.state) {
                    AgentDeliveryState.unconfirmed => l10n.agentHandoffUnconfirmedTitle,
                    final state when state.isUndelivered => name,
                    _ => l10n.leadAgentSentTo(name),
                  },
                  style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600),
                ),
                if (_block.task.isNotEmpty)
                  Text(
                    _block.task,
                    maxLines: 3,
                    overflow: TextOverflow.ellipsis,
                    style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                  ),
                const SizedBox(height: OmiSpacing.xs),
                _status(l10n, delivery),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _status(AppLocalizations l10n, AgentDelivery delivery) {
    final (icon, color, label) = switch (delivery.state) {
      AgentDeliveryState.delivered => (Icons.check_circle, OmiColors.success, l10n.pendantButtonTestDelivered),
      AgentDeliveryState.queued => (Icons.schedule, OmiColors.textSecondary, l10n.onTheWayDayQueued),
      AgentDeliveryState.failed => (Icons.error, OmiColors.danger, l10n.agentHandoffNotDelivered),
      AgentDeliveryState.unconfirmed => (
          Icons.help_outline,
          OmiColors.textSecondary,
          l10n.agentHandoffUnconfirmed(delivery.agentName),
        ),
      AgentDeliveryState.atLimit => (
          Icons.error,
          OmiColors.danger,
          l10n.agentHandoffAtLimit(delivery.agentName),
        ),
      AgentDeliveryState.notConnected => (
          Icons.error,
          OmiColors.danger,
          l10n.agentHandoffNotConnected(delivery.agentName),
        ),
    };
    return Row(
      children: [
        Icon(icon, size: 14, color: color),
        const SizedBox(width: OmiSpacing.xxs),
        Flexible(child: Text(label, style: OmiType.caption.copyWith(color: OmiColors.textSecondary))),
      ],
    );
  }
}

Widget _agentLogo(String agentId, String agentName) => AgentLogo(
      AgentLogos.forAgent(HostedAgent.byId(agentId) ?? KeyAgent.named(agentName)),
      icon: Icons.smart_toy_outlined,
    );

/// Under "Send this to ChatGPT?": the request and the two answers. A yes turns it into the card of a sent request.
class AskAgentBlock extends StatefulWidget {
  const AskAgentBlock({super.key, required this.block, required this.writtenAt});

  final AskAgentContentBlock block;
  final DateTime writtenAt;

  @override
  State<AskAgentBlock> createState() => _AskAgentBlockState();
}

class _AskAgentBlockState extends State<AskAgentBlock> {
  bool _busy = false;

  Future<void> _answer({required bool send}) async {
    if (_busy) return;
    setState(() => _busy = true);
    final chat = context.read<MessageProvider>();
    try {
      final tookButton = await chat.answerHandoff(widget.block, send: send);
      if (tookButton && mounted) _sayButtonMoved();
    } on HandoffNotSentException {
      final id = widget.block.messageId;
      final cardSaysIt = chat.deliveryOf(id) != null || chat.declinedHandoff(id) || chat.includedHandoff(id);
      if (!cardSaysIt && mounted) {
        OmiFeedback.error(context, context.l10n.agentHandoffNotConnected(widget.block.agentName));
      }
    } catch (error) {
      Logger.debug('Answering the agent question failed: ${error.runtimeType}');
      if (mounted) OmiFeedback.error(context, context.l10n.cantConnectRightNow, icon: Icons.cloud_off_rounded);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// One tap on Undo gives the pendant button back to Omi.
  void _sayButtonMoved() {
    final chat = context.read<MessageProvider>();
    // The offer stays on screen when the person scrolls this card away or leaves the chat.
    final app = Navigator.of(context, rootNavigator: true).context;
    OmiFeedback.undo(
      context,
      context.l10n.pendantButtonPressOnce(widget.block.agentName),
      icon: Icons.touch_app_outlined,
      onUndo: () {
        if (!app.mounted) return;
        applyOmiSetting<String?>(
          app,
          setting: 'pendant_button',
          previous: widget.block.agentId,
          next: null,
          show: (_) {},
          save: (id) async {
            await chat.savePendantButton(id);
            return true;
          },
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final block = widget.block;
    final delivery = context.select<MessageProvider, AgentDelivery?>((chat) => chat.deliveryOf(block.messageId));
    if (delivery != null) {
      return AgentHandoffBlock(
        block: AgentHandoffContentBlock(
          id: block.id,
          messageId: block.messageId,
          task: block.task,
          delivery: delivery,
        ),
        writtenAt: widget.writtenAt,
      );
    }
    final declined = context.select<MessageProvider, bool>((chat) => chat.declinedHandoff(block.messageId));
    final included = context.select<MessageProvider, bool>((chat) => chat.includedHandoff(block.messageId));
    final open = !declined && !included;
    final notes = [
      if (included) l10n.agentHandoffIncluded else if (declined) l10n.agentHandoffDeclined,
      if (open && block.earlierMessages) l10n.agentHandoffEarlierMessages,
      if (open) l10n.agentHandoffAsksOnce,
      if (open && block.takesButton) l10n.agentHandoffTakesButton(block.agentName),
    ];
    return ChatBlockCard(
      key: Key('chat-block-askAgent-${block.id}'),
      explicitChildNodes: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _agentLogo(block.agentId, block.agentName),
              const SizedBox(width: OmiSpacing.sm),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(block.agentName, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
                    if (block.task.isNotEmpty)
                      Text(
                        block.task,
                        maxLines: 3,
                        overflow: TextOverflow.ellipsis,
                        style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                      ),
                    for (final note in notes) ...[
                      const SizedBox(height: OmiSpacing.xs),
                      Text(note, style: OmiType.caption.copyWith(color: OmiColors.textSecondary)),
                    ],
                  ],
                ),
              ),
            ],
          ),
          if (open) ...[
            const SizedBox(height: OmiSpacing.sm),
            Row(
              children: [
                Expanded(
                  child: OmiButton.secondary(
                    label: l10n.notNow,
                    size: OmiButtonSize.compact,
                    onPressed: _busy ? null : () => _answer(send: false),
                  ),
                ),
                const SizedBox(width: OmiSpacing.xs),
                Expanded(
                  child: OmiButton(
                    label: l10n.send,
                    size: OmiButtonSize.compact,
                    onPressed: _busy ? null : () => _answer(send: true),
                  ),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

/// Under "Connect an agent and I'll pass this on". Gone once the chat asks whether to send the request, or the request
/// went along with a later one.
class ConnectAgentBlock extends StatelessWidget {
  const ConnectAgentBlock({super.key, required this.block});

  final ConnectAgentContentBlock block;

  Future<void> _connect(BuildContext context) async {
    final chat = context.read<MessageProvider>();
    await routeToPage(context, const IntegrationsPage());
    // For the agent that was just connected Omi adds "Send this to ChatGPT?"; the chat only has to show that.
    chat.followHandoff(block.messageId);
  }

  @override
  Widget build(BuildContext context) {
    final taken = context.select<MessageProvider, bool>(
        (chat) => chat.hasHandoffCard(block.messageId) || chat.includedHandoff(block.messageId));
    if (taken) return const SizedBox.shrink();
    final l10n = context.l10n;
    return ChatBlockActionCard(
      key: Key('chat-block-connectAgent-${block.id}'),
      actionTitle: l10n.open,
      actionIcon: Icons.chevron_right,
      onAction: () => unawaited(_connect(context)),
      child: Row(
        children: [
          for (final logo in [AgentLogos.chatGpt, AgentLogos.claude, AgentLogos.muse]) ...[
            AgentLogo(logo, size: 26),
            const SizedBox(width: OmiSpacing.xxs),
          ],
          const SizedBox(width: OmiSpacing.xs),
          Expanded(
            child: Text(l10n.connectAnAgent, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
          ),
        ],
      ),
    );
  }
}
