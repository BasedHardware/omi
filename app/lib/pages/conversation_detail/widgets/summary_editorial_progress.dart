import 'package:flutter/material.dart';

import 'package:omi/pages/conversation_detail/widgets/conversation_markdown_widget.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// A summary being written, as a sliver: the one waiting surface of the Summary tab, for the reader's
/// own Generate and for a conversation the server is still summarizing.
///
/// It names the step and who writes, then shows the text as it arrives over a few thin lines where
/// the rest will be. [SummaryEditorialProgress.stages] is the same wait for a request that answers
/// all at once: three steps, since there is no text to show.
class SummaryEditorialProgress extends StatelessWidget {
  const SummaryEditorialProgress({
    super.key,
    required this.sourceName,
    this.stage,
    this.markdown = '',
    this.safeToLeave = false,
    this.showLines = true,
  }) : _stages = false;

  const SummaryEditorialProgress.stages({super.key, required this.sourceName})
      : _stages = true,
        stage = null,
        markdown = '',
        safeToLeave = false,
        showLines = true;

  /// Omi, or the template that writes the summary.
  final String sourceName;

  /// The server's step: `reading`, `writing` or `finalizing`.
  final String? stage;

  /// The summary so far.
  final String markdown;

  /// The server writes this summary whether or not the page stays open.
  final bool safeToLeave;

  /// Off while an older summary already fills the space below.
  final bool showLines;

  final bool _stages;

  @override
  Widget build(BuildContext context) {
    final hasText = markdown.trim().isNotEmpty;
    return SliverMainAxisGroup(
      slivers: [
        SliverToBoxAdapter(child: _stages ? _StageRail(sourceName: sourceName) : _status(context, hasText)),
        if (hasText)
          TweenAnimationBuilder<double>(
            tween: Tween(begin: 0, end: 1),
            duration: OmiMotion.of(context).standard,
            curve: OmiMotion.standardCurve,
            builder: (context, opacity, sliver) => SliverOpacity(opacity: opacity, sliver: sliver),
            child: ConversationMarkdownSliver(key: const Key('live_summary_sections'), content: markdown),
          ),
        if (showLines) SliverToBoxAdapter(child: _PlaceholderLines(tail: hasText)),
      ],
    );
  }

  Widget _status(BuildContext context, bool hasText) {
    final l10n = context.l10n;
    final label = switch (stage) {
      'reading' when !hasText => l10n.summaryReadingTranscript,
      'finalizing' => l10n.episodeFinishingUp,
      _ => l10n.writingSummaryStatus,
    };
    return Padding(
      padding: const EdgeInsets.only(top: OmiSpacing.xxs, bottom: OmiSpacing.md),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            key: const Key('live_summary_writing'),
            children: [
              Icon(Icons.auto_awesome, size: 14, color: OmiColors.textSecondary),
              const SizedBox(width: OmiSpacing.xs),
              Expanded(
                flex: 3,
                child: Semantics(
                  liveRegion: true,
                  child: OmiCrossFade(
                    child: Align(
                      key: ValueKey(label),
                      alignment: AlignmentDirectional.centerStart,
                      child: OmiLightSweepText(label, style: OmiType.subhead),
                    ),
                  ),
                ),
              ),
              const SizedBox(width: OmiSpacing.xs),
              Expanded(
                flex: 2,
                child: Text(
                  sourceName,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  textAlign: TextAlign.end,
                  style: OmiType.footnote,
                ),
              ),
            ],
          ),
          if (safeToLeave)
            Padding(
              padding: const EdgeInsets.only(top: OmiSpacing.xxs),
              child: Text(
                l10n.summarySafeToLeave,
                key: const Key('summary_safe_to_leave'),
                style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
              ),
            ),
        ],
      ),
    );
  }
}

enum _StepState { done, active, pending }

/// The three steps of a summary that arrives whole. The server reports no progress on this path, so
/// the second step stays the running one until the answer replaces the card.
class _StageRail extends StatelessWidget {
  const _StageRail({required this.sourceName});

  final String sourceName;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final writing = l10n.summarySummarizingWith(sourceName);
    return Semantics(
      liveRegion: true,
      label: writing,
      child: ExcludeSemantics(
        child: Container(
          key: const Key('summary_stage_rail'),
          margin: const EdgeInsets.only(top: OmiSpacing.xxs, bottom: OmiSpacing.lg),
          padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.sm),
          decoration: BoxDecoration(
            color: OmiColors.surface1,
            borderRadius: OmiRadius.lgAll,
            border: Border.all(color: OmiColors.border, width: 0.5),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _step(l10n.summaryStageTranscriptReady, _StepState.done),
              _link(),
              _step(writing, _StepState.active),
              _link(),
              _step(l10n.summaryStageTitleAndActionItems, _StepState.pending),
            ],
          ),
        ),
      ),
    );
  }

  static const double _mark = 18;

  Widget _link() => Align(
        alignment: AlignmentDirectional.centerStart,
        child: Container(
          width: 1,
          height: OmiSpacing.xs,
          margin: const EdgeInsetsDirectional.only(start: _mark / 2 - 0.5),
          color: OmiColors.border,
        ),
      );

  Widget _step(String label, _StepState state) {
    final done = state == _StepState.done;
    return Row(
      children: [
        Container(
          width: _mark,
          height: _mark,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: done ? OmiColors.surface3 : null,
            border: done ? null : Border.all(color: OmiColors.border, width: 1.5),
          ),
          child: switch (state) {
            _StepState.done => Icon(Icons.check_rounded, size: 12, color: OmiColors.textPrimary),
            _StepState.active => const OmiLiveDot(live: true, size: 6),
            _StepState.pending => null,
          },
        ),
        const SizedBox(width: OmiSpacing.sm),
        Expanded(
          child: Align(
            alignment: AlignmentDirectional.centerStart,
            child: state == _StepState.active
                ? OmiLightSweepText(label, style: OmiType.subhead)
                : Text(
                    label,
                    style: OmiType.subhead.copyWith(color: done ? OmiColors.textPrimary : OmiColors.textTertiary),
                  ),
          ),
        ),
      ],
    );
  }
}

/// Thin breathing lines where text will be: two short paragraphs before any arrives, then ([tail]) a
/// fading pair under the text so far.
class _PlaceholderLines extends StatelessWidget {
  const _PlaceholderLines({required this.tail});

  final bool tail;

  @override
  Widget build(BuildContext context) {
    Widget line(double width, {double ink = 1}) => FractionallySizedBox(
          alignment: AlignmentDirectional.centerStart,
          widthFactor: width,
          child: Container(
            height: 10,
            margin: const EdgeInsets.symmetric(vertical: 7),
            decoration: BoxDecoration(
              color: OmiColors.surface3.withValues(alpha: OmiColors.surface3.a * ink),
              borderRadius: OmiRadius.smAll,
            ),
          ),
        );
    final lines = ExcludeSemantics(
      child: Padding(
        padding: EdgeInsets.only(top: tail ? OmiSpacing.xs : 0, bottom: OmiSpacing.xl),
        child: Column(
          key: tail ? const Key('live_summary_tail') : const Key('live_summary_skeleton'),
          crossAxisAlignment: CrossAxisAlignment.start,
          children: tail
              ? [line(0.86, ink: 0.7), line(0.48, ink: 0.4)]
              : [
                  line(1),
                  line(0.94),
                  line(0.62),
                  const SizedBox(height: OmiSpacing.md),
                  line(0.97, ink: 0.7),
                  line(0.84, ink: 0.55),
                  line(0.4, ink: 0.4),
                ],
        ),
      ),
    );
    return OmiLoop(
      duration: const Duration(milliseconds: 1400),
      reverse: true,
      builder: (context, animation) => animation == null
          ? lines
          : FadeTransition(opacity: Tween<double>(begin: 1, end: 0.5).animate(animation), child: lines),
    );
  }
}
