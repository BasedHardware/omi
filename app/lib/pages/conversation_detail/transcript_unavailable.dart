import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/conversation_open.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/conversation_detail/conversation_summary_selection.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_action_items_section.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_header.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_tabs.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_markdown_widget.dart';
import 'package:omi/pages/conversation_detail/widgets/note_sections_sliver.dart';
import 'package:omi/utils/conversations/conversation_title.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart';
import 'package:omi/pages/conversations/home/home_older_notes_row.dart';
import 'package:omi/pages/home/widgets/page_rail_foot.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// Opens an uncached conversation link when only the note is available.
/// The preview stays on this route until a successful retry can open the editable detail.
class TranscriptUnavailablePage extends StatefulWidget implements OmiPanePage {
  const TranscriptUnavailablePage(
      {super.key, required this.id, required this.read, required this.canOpen, this.preview});

  final String id;
  final ServerConversation? preview;
  final Future<ConversationOpen> Function(String) read;
  final bool Function() canOpen;

  @override
  Object get paneGroup => ConversationDetailPage.group;
  @override
  Object get paneKey => id;
  @override
  bool get sideRail => true; // As the conversation has, which a retry opens in place.

  @override
  State<TranscriptUnavailablePage> createState() => _TranscriptUnavailablePageState();
}

class _TranscriptUnavailablePageState extends State<TranscriptUnavailablePage> {
  ServerConversation? _found;
  late ServerConversation? _preview = widget.preview;

  Future<void> _retry() async {
    if (!widget.canOpen()) return;
    final answer = await widget.read(widget.id);
    if (!mounted || !widget.canOpen()) return;
    if (answer is ConversationOpenLocked || answer is ConversationOpenOlderThanPlan || answer is ConversationOpenGone) {
      setState(() => _preview = null);
    }
    switch (answer) {
      case ConversationOpenFound(:final conversation):
        setState(() => _found = conversation);
      case ConversationOpenTranscriptUnavailable(:final preview):
        if (preview != null) setState(() => _preview = preview);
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
    if (_found case final conversation?) {
      return ConversationDetailPage(conversation: conversation, initialTab: ConversationTab.transcript);
    }
    final rail = OmiSideRail.shownIn(context);
    return OmiSideRail(
      leave: const OmiBackButton.circled(diameter: kOmiMinTapTarget),
      foot: rail ? pageRailFoot(context) : const [],
      child: Scaffold(
        backgroundColor: OmiColors.surface0,
        appBar: rail ? null : const OmiPageBar(leading: Center(child: OmiBackButton.circled())),
        body: SafeArea(
          minimum: rail ? const EdgeInsets.only(top: OmiSpacing.md) : EdgeInsets.zero,
          child: _preview == null
              ? TranscriptReadError(onRetry: _retry)
              : _ReadOnlyDetail(conversation: _preview!, onRetry: _retry),
        ),
      ),
    );
  }
}

/// Keep the failure out of the shared detail provider, which can write through to Home.
class _ReadOnlyDetail extends StatelessWidget {
  const _ReadOnlyDetail({required this.conversation, required this.onRetry});

  final ServerConversation conversation;
  final Future<void> Function() onRetry;

  @override
  Widget build(BuildContext context) {
    final summary = ConversationSummarySelection.select(conversation);
    final title = presentableConversationTitle(conversation);
    return DefaultTabController(
      length: 2,
      child: NestedScrollView(
        headerSliverBuilder: (context, _) => [
          SliverToBoxAdapter(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xxs, OmiSpacing.md, OmiSpacing.sm),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(
                    conversation.discarded
                        ? context.l10n.discardedConversation
                        : title.isNotEmpty
                            ? title
                            : recordingFallbackTitle(conversation, context.l10n, dates: OmiDateFormat.of(context)),
                    style: OmiType.title1.copyWith(height: 1.15, letterSpacing: -0.4)),
                const SizedBox(height: 14),
                ConversationDetailHeader.dateChip(context, conversation),
              ]),
            ),
          ),
          SliverToBoxAdapter(
              child: ConversationDetailTabs(
                  controller: DefaultTabController.of(context), onTap: (_) {}, showVisibility: false)),
        ],
        body: TabBarView(children: [
          CustomScrollView(slivers: [
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(OmiSpacing.md, 18, OmiSpacing.md, OmiSpacing.md),
              sliver: SliverMainAxisGroup(slivers: [
                if (summary.sections.isNotEmpty)
                  NoteSectionsSliver(sections: summary.sections, transcriptSegments: const [])
                else if (summary.content.isNotEmpty)
                  ConversationMarkdownSliver(content: summary.content)
                else
                  SliverToBoxAdapter(child: Text(context.l10n.noSummaryYet, style: OmiType.body)),
                ConversationActionItemsSection(
                    items: conversation.structured.actionItems,
                    conversationId: conversation.id,
                    readOnly: true,
                    onShowInTranscript: (_) {}),
              ]),
            ),
          ]),
          TranscriptReadError(onRetry: onRetry),
        ]),
      ),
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
