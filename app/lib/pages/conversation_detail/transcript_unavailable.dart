import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/conversation_open.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversations/home/home_older_notes_row.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// A link without a local copy must not manufacture a conversation to open the detail page.
class TranscriptUnavailablePage extends StatefulWidget implements OmiPanePage {
  const TranscriptUnavailablePage({super.key, required this.id, required this.read, required this.canOpen});

  final String id;
  final Future<ConversationOpen> Function(String) read;
  final bool Function() canOpen;

  @override
  Object get paneGroup => ConversationDetailPage.group;
  @override
  Object get paneKey => id;

  @override
  State<TranscriptUnavailablePage> createState() => _TranscriptUnavailablePageState();
}

class _TranscriptUnavailablePageState extends State<TranscriptUnavailablePage> {
  ServerConversation? _found;

  Future<void> _retry() async {
    if (!widget.canOpen()) return;
    final answer = await widget.read(widget.id);
    if (!mounted || !widget.canOpen()) return;
    switch (answer) {
      case ConversationOpenFound(:final conversation):
        setState(() => _found = conversation);
      case ConversationOpenTranscriptUnavailable():
        return;
      case ConversationOpenUnreachable():
        OmiMissingTarget.offline.show(context);
      case ConversationOpenGone():
        OmiMissingTarget.conversationGone.show(context);
      case ConversationOpenLocked():
        OmiMissingTarget.conversationLocked.show(context);
      case ConversationOpenOlderThanPlan():
        await showOlderNotesInfo(context);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_found case final conversation?) return ConversationDetailPage(conversation: conversation);
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: AppBar(leading: const Center(child: OmiBackButton.circled())),
      body: SafeArea(child: TranscriptReadError(onRetry: _retry)),
    );
  }
}

class TranscriptReadError extends StatelessWidget {
  const TranscriptReadError({super.key, required this.onRetry});

  final Future<void> Function() onRetry;

  @override
  Widget build(BuildContext context) => OmiErrorState(
        message: context.l10n.transcriptReadUnavailable,
        messageColor: OmiColors.textPrimary,
        onRetry: onRetry,
      );
}
