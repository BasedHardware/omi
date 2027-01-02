import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/agent_delivery.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/pages/chat/widgets/files_handler_widget.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/widgets/extensions/string.dart';
import 'package:omi/widgets/text_selection_controls.dart';

class HumanMessage extends StatelessWidget {
  final ServerMessage message;
  final Function(String)? onAskOmi;

  const HumanMessage({super.key, required this.message, this.onAskOmi});

  @override
  Widget build(BuildContext context) {
    String text = message.text.decodeString;
    String? contextText;
    String messageText = text;

    final contextRegex = RegExp(r'^Context: "([\s\S]+?)"\n\n');
    final match = contextRegex.firstMatch(text);

    if (match != null) {
      contextText = match.group(1);
      messageText = text.substring(match.end);
    }

    return Padding(
      padding: const EdgeInsets.only(left: 40),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          FilesHandlerWidget(message: message),
          if (contextText != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 6.0, right: 4.0),
              child: Container(
                constraints: const BoxConstraints(maxWidth: 300),
                padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: OmiSpacing.xs),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.subdirectory_arrow_right, size: 14, color: OmiColors.textTertiary),
                    const SizedBox(width: OmiSpacing.xs),
                    Flexible(
                      child: Text(
                        contextText.length > 50 ? '${contextText.substring(0, 50)}…' : contextText,
                        style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          Wrap(
            alignment: WrapAlignment.end,
            children: [
              Container(
                decoration: BoxDecoration(color: OmiColors.messageSurface, borderRadius: OmiRadius.lgAll),
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
                child: SelectableText(
                  messageText.trimRight(),
                  style: OmiType.callout.copyWith(height: 1.4),
                  contextMenuBuilder: (context, editableTextState) {
                    return omiSelectionMenuBuilder(context, editableTextState, (text) {
                      onAskOmi?.call(text);
                    });
                  },
                ),
              ),
            ],
          ),
          if (message.routedToAgentName case final String agent)
            // Omi's card under this message says it better.
            if (!context.select<MessageProvider?, bool>((chat) => chat?.hasHandoffCard(message.id) ?? false))
              Padding(
                padding: const EdgeInsets.only(top: OmiSpacing.xs),
                child: _SentToAgentLabel(key: ValueKey(message.id), agent: agent, message: message),
              ),
        ],
      ),
    );
  }
}

/// Which agent a pendant voice question went to, and whether it has it yet.
class _SentToAgentLabel extends StatefulWidget {
  const _SentToAgentLabel({super.key, required this.agent, required this.message});

  final String agent;
  final ServerMessage message;

  @override
  State<_SentToAgentLabel> createState() => _SentToAgentLabelState();
}

class _SentToAgentLabelState extends State<_SentToAgentLabel> {
  @override
  void initState() {
    super.initState();
    // The chat keeps its loaded messages, so without a new look a taken question would stay "Queued".
    if (widget.message.deliveryStatus == 'pending') {
      context.read<MessageProvider?>()?.followHandoff(widget.message.id, untilCard: false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final agent = widget.agent;
    final delivered = context.select<MessageProvider?, bool>(
        (chat) => chat?.deliveryOf(widget.message.id)?.state == AgentDeliveryState.delivered);
    final deliveryStatus = delivered ? 'delivered' : widget.message.deliveryStatus;
    return Container(
      key: const ValueKey('sent_to_agent'),
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: OmiSpacing.xxs),
      decoration: BoxDecoration(color: OmiColors.messageSurface, borderRadius: OmiRadius.pillAll),
      child: Text(
        switch (deliveryStatus) {
          'delivered' => l10n.leadAgentSentDelivered(agent),
          'pending' => l10n.leadAgentSentQueued(agent),
          _ => l10n.leadAgentSentTo(agent),
        },
        style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
      ),
    );
  }
}
