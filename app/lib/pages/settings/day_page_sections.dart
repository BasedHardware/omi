// The Day page's own sections, under the recap's: the day's conversations (with Try Again on one
// that failed where trying again can help) and a one-line note when Dream changed things that day.

import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/conversations.dart' show ReprocessResult;
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/activity/needs_attention_section.dart'
    show canRetryFailedConversation, retryFailedConversation;
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversations/home_rows.dart' show isFailedConversation;
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// The day's conversations, newest first. Background ones keep their own section below.
class DayConversationsSection extends StatelessWidget {
  const DayConversationsSection({
    super.key,
    required this.title,
    required this.conversations,
    this.reprocess,
    this.onRetried,
  });

  /// The section heading, in the recap page's own section style.
  final Widget title;
  final List<ServerConversation> conversations;
  final Future<ReprocessResult> Function(String id)? reprocess;

  /// After a Try Again, so the page can read the day again.
  final VoidCallback? onRetried;

  @override
  Widget build(BuildContext context) {
    return Column(
      key: const ValueKey('day_conversations_section'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Semantics(header: true, child: title),
        const SizedBox(height: 12),
        Material(
          color: OmiColors.surface1,
          borderRadius: OmiRadius.lgAll,
          clipBehavior: Clip.antiAlias,
          child: Column(
            children: [
              for (var i = 0; i < conversations.length; i++) ...[
                if (i > 0) Divider(height: 1, thickness: 1, indent: OmiSpacing.md, color: OmiColors.surface2),
                _DayConversationRow(
                  key: ValueKey('day_conversation_${conversations[i].id}'),
                  conversation: conversations[i],
                  reprocess: reprocess,
                  onRetried: onRetried,
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }
}

class _DayConversationRow extends StatefulWidget {
  const _DayConversationRow({super.key, required this.conversation, this.reprocess, this.onRetried});

  final ServerConversation conversation;
  final Future<ReprocessResult> Function(String id)? reprocess;
  final VoidCallback? onRetried;

  @override
  State<_DayConversationRow> createState() => _DayConversationRowState();
}

class _DayConversationRowState extends State<_DayConversationRow> {
  bool _busy = false;

  Future<void> _retry() async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await retryFailedConversation(context, widget.conversation.id, reprocess: widget.reprocess);
      widget.onRetried?.call();
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final c = widget.conversation;
    final dates = OmiDateFormat.of(context);
    final at = (c.startedAt ?? c.createdAt).toLocal();
    final failed = isFailedConversation(c);
    // Its summary failed: the conversation is there, and Try Again redoes the summary.
    final summaryFailed = c.showsSummaryRetry;
    final title = c.isLocked ? '' : c.structured.title.trim();
    final seconds = c.getDurationInSeconds();
    final subtitle = summaryFailed
        ? l10n.conversationSummaryFailed
        : failed
            ? l10n.processingFailed
            : [
                dates.time(at),
                if (seconds > 0) OmiDuration.compact(seconds < 60 ? seconds : (seconds ~/ 60) * 60, l10n),
              ].join(' · ');
    final retry = (failed || summaryFailed) && canRetryFailedConversation(c);
    return InkWell(
      onTap: () => routeToPage(context, ConversationDetailPage(conversation: c)),
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 56),
        child: Padding(
          padding: const EdgeInsetsDirectional.fromSTEB(OmiSpacing.md, 12, OmiSpacing.sm, 12),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      title.isEmpty ? l10n.dayPageRecordingAt(dates.time(at)) : title,
                      style: OmiType.body.copyWith(fontWeight: FontWeight.w600),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                    const SizedBox(height: 3),
                    Text(subtitle, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
                  ],
                ),
              ),
              if (_busy)
                const Padding(
                  padding: EdgeInsets.symmetric(horizontal: OmiSpacing.sm),
                  child: OmiSpinner(size: OmiSpinnerSize.small),
                )
              else if (retry)
                OmiButton(
                  key: ValueKey('day_conversation_retry_${c.id}'),
                  label: l10n.tryAgain,
                  variant: OmiButtonVariant.secondary,
                  size: OmiButtonSize.compact,
                  pill: true,
                  onPressed: _retry,
                ),
            ],
          ),
        ),
      ),
    );
  }
}

/// "Dream tidied up 24 people · Review": one quiet line when Omi changed things on its own that
/// day. Review opens the Activity log.
class DreamDayRow extends StatelessWidget {
  const DreamDayRow({super.key, required this.people, required this.other, required this.onReview});

  final int people;
  final int other;
  final VoidCallback onReview;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final text = people > 0 ? l10n.dayPageDreamPeople(people) : l10n.dayPageDreamChanges(other);
    return Material(
      key: const ValueKey('day_dream_row'),
      color: OmiColors.surface1,
      borderRadius: OmiRadius.mdAll,
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onReview,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 48),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
            child: Row(
              children: [
                ExcludeSemantics(child: Icon(Icons.auto_fix_high_outlined, size: 16, color: OmiColors.textSecondary)),
                const SizedBox(width: 10),
                Expanded(child: Text(text, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary))),
                Text(l10n.reviewAction, style: OmiType.footnote.copyWith(fontWeight: FontWeight.w600)),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
